"""FastAPI entry point for the versioned BillGuard business API."""

import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
)
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from app.auth.dependencies import (
    AuthContext,
    api_key_header,
    authenticated_principal,
    require_capability,
)
from app.auth.entra import EntraTokenValidator
from app.auth.principal import Capability, Principal
from app.auth.settings import AuthMode, AuthSettings

from app.api_extra import build_router as build_extra_router
from app.api_feedback import build_feedback_router
from app.api_learning import build_learning_router
from app.api_quality import build_quality_router
from app.config import (
    AGENT_API_KEY,
    AUTO_VALIDATE,
    API_KEY,
    APPROVAL_OWNER_EMAIL,
    DATA_DIR,
    OWNER_PASSWORD,
    SESSION_SECRET,
    SESSION_TTL_MINUTES,
)
from app import observability, security_checks
from app.database.dialect import DB_ERRORS
from app.services.collections_service import CollectionsService
from app.domain.models import ApprovalRequest
from app.services.orchestrator import PrebillOrchestrator
from app.services.repository import InvoiceStateConflictError, Repository
from app.schemas import (
    ApprovalCreate,
    ApprovalResponse,
    CollectionActivityCreate,
    CollectionActivityResponse,
    CollectionActivityUpdate,
    CustomerCreate,
    CustomerResponse,
    CustomerWrite,
    InvoiceCreate,
    InvoiceResponse,
    InvoiceSummary,
    Page,
    PaymentCreate,
    PaymentResponse,
    PrincipalResponse,
    PurchaseOrderCreate,
    PurchaseOrderResponse,
    PurchaseOrderWrite,
    ValidationResultResponse,
)

logger = logging.getLogger("billguard.api")

READ = require_capability(Capability.READ)
WRITE = require_capability(Capability.WRITE)
APPROVE = require_capability(Capability.APPROVE)


def _repository(request: Request) -> Repository:
    return request.app.state.repository


def _orchestrator(request: Request) -> PrebillOrchestrator:
    return request.app.state.orchestrator


def create_app(
    repository: Repository | None = None,
    orchestrator: PrebillOrchestrator | None = None,
    *,
    api_key: str | None = None,
    agent_api_key: str | None = None,
    owner_password: str | None = None,
    session_secret: str | None = None,
    auth_settings: AuthSettings | None = None,
    token_validator: EntraTokenValidator | None = None,
) -> FastAPI:
    """Build the app with API-key auth by default or explicitly configured Entra auth."""
    security_checks.validate_production_settings()  # no-op unless BILLGUARD_ENV=production
    repo = repository or Repository()
    prebill_orchestrator = orchestrator or PrebillOrchestrator(repo)
    seed_data = repository is None

    settings = auth_settings or AuthSettings.from_environment()
    if settings.mode is AuthMode.ENTRA:
        auth_context = AuthContext(
            mode=AuthMode.ENTRA,
            validator=token_validator or EntraTokenValidator(settings.entra),
        )
    else:
        auth_context = AuthContext(
            mode=AuthMode.API_KEY,
            api_key=API_KEY if api_key is None else api_key,
            agent_key=AGENT_API_KEY if agent_api_key is None else agent_api_key,
            session_secret=session_secret or SESSION_SECRET,
            owner_email=APPROVAL_OWNER_EMAIL,
        )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if seed_data:
            repo.seed_from_files(DATA_DIR)
            application.state.collections.seed(DATA_DIR)
            if AUTO_VALIDATE:
                _validate_pending(repo, prebill_orchestrator)
        yield

    application = FastAPI(
        title="BillGuard Backend API",
        version="1.0.0",
        description=(
            "Versioned business APIs for invoices, customers, purchase orders, "
            "payments, collections, validation results, approvals, and audit events."
        ),
        lifespan=lifespan,
    )
    application.state.repository = repo
    application.state.orchestrator = prebill_orchestrator
    application.state.auth = auth_context
    application.state.api_key = auth_context.api_key
    application.state.collections = CollectionsService(repo)

    metrics = observability.ApiMetrics()
    application.state.metrics = metrics
    origins = [o.strip() for o in (os.environ.get("CORS_ALLOWED_ORIGINS") or "").split(",") if o.strip()]
    observability.install(application, metrics, origins)

    @application.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, error: Exception):
        """Never leak internals: log the error type, return a generic message and the correlation id."""
        correlation_id = getattr(request.state, "correlation_id", "")
        is_db = isinstance(error, DB_ERRORS)
        with metrics._lock:
            if is_db:
                metrics.database_failures += 1
            else:
                metrics.unhandled_errors += 1
        driver_error_type = getattr(error, "driver_error_type", None) or "-"
        logger.error(
            "unhandled_error type=%s database=%s driver_error_type=%s correlation_id=%s",
            type(error).__name__,
            is_db,
            driver_error_type,
            correlation_id,
        )
        return JSONResponse(status_code=503 if is_db else 500, content={"error": {
            "code": "database_error" if is_db else "internal_error",
            "message": "The database is temporarily unavailable." if is_db else "An unexpected error occurred.",
            "correlation_id": correlation_id}})

    @application.exception_handler(HTTPException)
    async def http_error_handler(request: Request, error: HTTPException):
        if request.url.path.startswith("/api/v1/"):
            error_codes = {
                401: "unauthorized",
                403: "forbidden",
                404: "not_found",
                409: "conflict",
                422: "invalid_request",
                503: "service_unavailable",
            }
            return JSONResponse(
                status_code=error.status_code,
                headers=error.headers,
                content={
                    "error": {
                        "code": error_codes.get(error.status_code, "request_failed"),
                        "message": str(error.detail),
                    }
                },
            )
        return JSONResponse(
            status_code=error.status_code,
            headers=error.headers,
            content={"detail": error.detail},
        )

    @application.exception_handler(RequestValidationError)
    async def request_error_handler(request: Request, error: RequestValidationError):
        if request.url.path.startswith("/api/v1/"):
            return JSONResponse(
                status_code=422,
                content={
                    "error": {
                        "code": "invalid_request",
                        "message": "Request validation failed.",
                        "details": jsonable_encoder(error.errors()),
                    }
                },
            )
        return await request_validation_exception_handler(request, error)

    @application.get("/api/health")
    @application.get("/api/v1/health")
    def health() -> dict[str, str]:
        """Liveness: process is up. Does not touch the database."""
        return {"status": "ok", "stage": "prebill_validation"}

    @application.get("/api/v1/health/ready")
    def ready(request: Request):
        """Readiness: can the app reach its database right now?"""
        try:
            with request.app.state.repository.connection() as conn:
                conn.execute("SELECT 1").fetchone()
        except Exception:  # noqa: BLE001
            return JSONResponse(status_code=503, content={"status": "not_ready", "database": "unavailable"})
        return {"status": "ready", "database": "ok"}

    @application.get("/api/v1/metrics", dependencies=[Depends(READ)])
    def api_metrics(request: Request) -> dict[str, Any]:
        """Measured (not configured) API latency per route plus failure counters; per process, reset on restart."""
        return request.app.state.metrics.snapshot()

    @application.get("/api/invoices")
    def legacy_invoices(
        status: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        _: Principal = Depends(READ),
        repo_dep: Repository = Depends(_repository),
    ):
        return repo_dep.list_invoices(status=status, limit=limit, offset=offset)

    @application.post("/api/invoices/{invoice_id}/check")
    def legacy_check_invoice(
        invoice_id: str,
        _: Principal = Depends(WRITE),
        agent: PrebillOrchestrator = Depends(_orchestrator),
    ) -> dict[str, Any]:
        try:
            return agent.check_invoice(invoice_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Invoice not found.") from error
        except InvoiceStateConflictError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (ValueError, RuntimeError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @application.post("/api/invoices/{invoice_id}/approve-release")
    def legacy_approve_invoice(
        invoice_id: str,
        approval: ApprovalRequest,
        principal: Principal = Depends(APPROVE),
        repo_dep: Repository = Depends(_repository),
    ) -> dict[str, str]:
        owner = _approval_owner(principal, approval.owner_email)
        try:
            repo_dep.approve_invoice(
                invoice_id,
                owner,
                approval.note,
                actor=None if principal.kind == "api_key" else principal.audit_actor,
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Invoice not found.") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return {
            "status": "released",
            "invoice_id": invoice_id,
            "delivery": "mock_business_system",
        }

    @application.get("/api/audit")
    def legacy_audit(
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        _: Principal = Depends(READ),
        repo_dep: Repository = Depends(_repository),
    ):
        return repo_dep.list_audit(limit=limit, offset=offset)

    application.include_router(
        build_extra_router(
            read=READ, write=WRITE, approve=APPROVE, repository=repo,
            orchestrator=prebill_orchestrator, collections=application.state.collections,
            approval_owner=_approval_owner, owner_email=APPROVAL_OWNER_EMAIL,
            owner_password=OWNER_PASSWORD if owner_password is None else owner_password,
            session_secret=auth_context.session_secret or "",
            session_ttl_seconds=SESSION_TTL_MINUTES * 60,
            enable_login=settings.mode is not AuthMode.ENTRA,
        )
    )
    application.include_router(build_quality_router(read=READ))
    application.include_router(
        build_learning_router(
            read=READ, write=WRITE, approve=APPROVE, repository=repo,
            approval_owner=_approval_owner,
        )
    )
    # Owner feedback and the human-approved learning loop (docs/feedback_learning.md).
    application.include_router(
        build_feedback_router(
            read=READ, write=WRITE, approve=APPROVE, repository=repo,
            approval_owner=_approval_owner,
        )
    )
    versioned = APIRouter(prefix="/api/v1")
    versioned_read = APIRouter(prefix="/api/v1")
    versioned_write = APIRouter(prefix="/api/v1")
    versioned_approve = APIRouter(prefix="/api/v1")

    @versioned.get("/me", response_model=PrincipalResponse)
    def me(principal: Principal = Depends(authenticated_principal)):
        return PrincipalResponse(
            kind=principal.kind,
            subject=principal.subject,
            identity=principal.identity,
            roles=sorted(principal.roles),
            scopes=sorted(principal.scopes),
            capabilities=sorted(capability.value for capability in principal.capabilities),
        )

    @versioned_read.get(
        "/customers",
        response_model=Page[CustomerResponse],
        dependencies=[Depends(READ)],
    )
    def customers(
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        repo_dep: Repository = Depends(_repository),
    ):
        items = repo_dep.list_customers(limit=limit, offset=offset)
        return Page(items=items, limit=limit, offset=offset, count=len(items))

    @versioned_read.get(
        "/customers/{customer_id}",
        response_model=CustomerResponse,
        dependencies=[Depends(READ)],
    )
    def customer(customer_id: str, repo_dep: Repository = Depends(_repository)):
        result = repo_dep.get_customer(customer_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Customer not found.")
        return result

    @versioned_write.post("/customers", response_model=CustomerResponse, status_code=201)
    def create_customer(
        customer: CustomerCreate,
        principal: Principal = Depends(WRITE),
        repo_dep: Repository = Depends(_repository),
    ):
        try:
            return repo_dep.create_customer(
                customer.model_dump(mode="json"), actor=principal.audit_actor
            )
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @versioned_write.put("/customers/{customer_id}", response_model=CustomerResponse)
    def update_customer(
        customer_id: str,
        customer: CustomerWrite,
        principal: Principal = Depends(WRITE),
        repo_dep: Repository = Depends(_repository),
    ):
        try:
            return repo_dep.update_customer(
                customer_id,
                customer.model_dump(mode="json"),
                actor=principal.audit_actor,
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @versioned_read.get(
        "/purchase-orders",
        response_model=Page[PurchaseOrderResponse],
        dependencies=[Depends(READ)],
    )
    def purchase_orders(
        customer_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        repo_dep: Repository = Depends(_repository),
    ):
        items = repo_dep.list_purchase_orders(
            customer_id=customer_id, limit=limit, offset=offset
        )
        return Page(items=items, limit=limit, offset=offset, count=len(items))

    @versioned_read.get(
        "/purchase-orders/{po_number}",
        response_model=PurchaseOrderResponse,
        dependencies=[Depends(READ)],
    )
    def purchase_order(po_number: str, repo_dep: Repository = Depends(_repository)):
        result = repo_dep.get_purchase_order(po_number)
        if result is None:
            raise HTTPException(status_code=404, detail="Purchase order not found.")
        return result

    @versioned_write.post(
        "/purchase-orders",
        response_model=PurchaseOrderResponse,
        status_code=201,
    )
    def create_purchase_order(
        purchase_order: PurchaseOrderCreate,
        principal: Principal = Depends(WRITE),
        repo_dep: Repository = Depends(_repository),
    ):
        try:
            return repo_dep.create_purchase_order(
                purchase_order.model_dump(mode="json"), actor=principal.audit_actor
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @versioned_write.put(
        "/purchase-orders/{po_number}", response_model=PurchaseOrderResponse
    )
    def update_purchase_order(
        po_number: str,
        purchase_order: PurchaseOrderWrite,
        principal: Principal = Depends(WRITE),
        repo_dep: Repository = Depends(_repository),
    ):
        try:
            return repo_dep.update_purchase_order(
                po_number,
                purchase_order.model_dump(mode="json"),
                actor=principal.audit_actor,
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @versioned_read.get(
        "/invoices", response_model=Page[InvoiceSummary], dependencies=[Depends(READ)]
    )
    def invoices(
        status: Literal["pending", "passed", "flagged", "released"] | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        repo_dep: Repository = Depends(_repository),
    ):
        items = repo_dep.list_invoices(status=status, limit=limit, offset=offset)
        return Page(items=items, limit=limit, offset=offset, count=len(items))

    @versioned_write.post("/invoices", response_model=InvoiceResponse, status_code=201)
    def create_invoice(
        invoice: InvoiceCreate,
        principal: Principal = Depends(WRITE),
        repo_dep: Repository = Depends(_repository),
    ):
        try:
            return repo_dep.create_invoice(
                invoice.model_dump(mode="json"), actor=principal.audit_actor
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @versioned_read.get(
        "/invoices/{invoice_id}",
        response_model=InvoiceResponse,
        dependencies=[Depends(READ)],
    )
    def invoice(invoice_id: str, repo_dep: Repository = Depends(_repository)):
        result = repo_dep.get_invoice(invoice_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        return result

    @versioned_write.post("/invoices/{invoice_id}/validate")
    def validate_invoice(
        invoice_id: str,
        engine: Literal["rules", "llm"] = Query(default="rules"),
        _: Principal = Depends(WRITE),
        agent: PrebillOrchestrator = Depends(_orchestrator),
    ):
        try:
            return agent.check_invoice(invoice_id, engine=engine)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Invoice not found.") from error
        except InvoiceStateConflictError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except (ValueError, RuntimeError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @versioned_read.get(
        "/invoices/{invoice_id}/validation",
        response_model=ValidationResultResponse,
        dependencies=[Depends(READ)],
    )
    def latest_validation(
        invoice_id: str, repo_dep: Repository = Depends(_repository)
    ):
        if repo_dep.get_invoice(invoice_id) is None:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        result = repo_dep.get_latest_validation(invoice_id)
        if result is None:
            raise HTTPException(
                status_code=404, detail="No validation result exists for this invoice."
            )
        return result

    @versioned_read.get(
        "/payments", response_model=Page[PaymentResponse], dependencies=[Depends(READ)]
    )
    def payments(
        invoice_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        repo_dep: Repository = Depends(_repository),
    ):
        items = repo_dep.list_payments(
            invoice_id=invoice_id, limit=limit, offset=offset
        )
        return Page(items=items, limit=limit, offset=offset, count=len(items))

    @versioned_write.post("/payments", response_model=PaymentResponse, status_code=201)
    def create_payment(
        payment: PaymentCreate,
        principal: Principal = Depends(WRITE),
        repo_dep: Repository = Depends(_repository),
    ):
        try:
            return repo_dep.create_payment(
                payment.model_dump(mode="json"), actor=principal.audit_actor
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @versioned_read.get(
        "/payments/{payment_id}",
        response_model=PaymentResponse,
        dependencies=[Depends(READ)],
    )
    def payment(payment_id: str, repo_dep: Repository = Depends(_repository)):
        result = repo_dep.get_payment(payment_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Payment not found.")
        return result

    @versioned_read.get(
        "/collections",
        response_model=Page[CollectionActivityResponse],
        dependencies=[Depends(READ)],
    )
    def collection_activities(
        invoice_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        repo_dep: Repository = Depends(_repository),
    ):
        items = repo_dep.list_collection_activities(
            invoice_id=invoice_id, limit=limit, offset=offset
        )
        return Page(items=items, limit=limit, offset=offset, count=len(items))

    @versioned_write.post(
        "/collections",
        response_model=CollectionActivityResponse,
        status_code=201,
    )
    def create_collection_activity(
        activity: CollectionActivityCreate,
        principal: Principal = Depends(WRITE),
        repo_dep: Repository = Depends(_repository),
    ):
        try:
            return repo_dep.create_collection_activity(
                activity.model_dump(mode="json"), actor=principal.audit_actor
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @versioned_read.get(
        "/collections/{activity_id}",
        response_model=CollectionActivityResponse,
        dependencies=[Depends(READ)],
    )
    def collection_activity(
        activity_id: str, repo_dep: Repository = Depends(_repository)
    ):
        result = repo_dep.get_collection_activity(activity_id)
        if result is None:
            raise HTTPException(
                status_code=404, detail="Collection activity not found."
            )
        return result

    @versioned_write.patch(
        "/collections/{activity_id}", response_model=CollectionActivityResponse
    )
    def update_collection_activity(
        activity_id: str,
        changes: CollectionActivityUpdate,
        principal: Principal = Depends(WRITE),
        repo_dep: Repository = Depends(_repository),
    ):
        try:
            return repo_dep.update_collection_activity(
                activity_id,
                changes.model_dump(mode="json", exclude_unset=True),
                actor=principal.audit_actor,
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @versioned_read.get(
        "/approvals",
        response_model=Page[ApprovalResponse],
        dependencies=[Depends(READ)],
    )
    def approvals(
        invoice_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        repo_dep: Repository = Depends(_repository),
    ):
        items = repo_dep.list_approvals(
            invoice_id=invoice_id, limit=limit, offset=offset
        )
        return Page(items=items, limit=limit, offset=offset, count=len(items))

    @versioned_approve.post(
        "/invoices/{invoice_id}/approvals",
        response_model=ApprovalResponse,
        status_code=201,
    )
    def approve_invoice(
        invoice_id: str,
        approval: ApprovalCreate,
        principal: Principal = Depends(APPROVE),
        repo_dep: Repository = Depends(_repository),
    ):
        if approval.invoice_id not in (None, invoice_id):
            raise HTTPException(
                status_code=422, detail="Path invoice_id must match request invoice_id."
            )
        owner = _approval_owner(principal, approval.owner_email)
        try:
            return repo_dep.approve_invoice(
                invoice_id,
                owner,
                approval.note,
                actor=None if principal.kind == "api_key" else principal.audit_actor,
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Invoice not found.") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @versioned_read.get(
        "/audit",
        response_model=Page[dict[str, Any]],
        dependencies=[Depends(READ)],
    )
    def audit(
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        repo_dep: Repository = Depends(_repository),
    ):
        items = repo_dep.list_audit(limit=limit, offset=offset)
        return Page(items=items, limit=limit, offset=offset, count=len(items))

    application.include_router(versioned)
    application.include_router(versioned_read)
    application.include_router(versioned_write)
    application.include_router(versioned_approve)
    return application


def _validate_pending(repo: Repository, orchestrator: PrebillOrchestrator) -> None:
    """Run the deterministic rules engine over invoices that were never validated.

    Local-demo convenience (BILLGUARD_AUTO_VALIDATE=0 disables it). It only saves
    Pre-Bill results; it never approves or releases anything.
    """
    for item in repo.list_invoices(limit=100000):
        if item.get("status", "pending") == "pending":
            try:
                orchestrator.check_invoice(item["invoice_id"])
            except Exception:  # noqa: BLE001 - one bad invoice must not stop startup
                logger.exception("Auto-validation failed for %s", item["invoice_id"])


def _approval_owner(principal: Principal, supplied_email: str | None) -> str:
    if not principal.is_human:
        logger.warning(
            "owner_action_denied principal_kind=%s reason=human_owner_required",
            principal.kind,
        )
        raise HTTPException(
            status_code=403,
            detail="Owner approval requires a signed-in human user.",
        )
    if supplied_email and supplied_email.strip().casefold() not in principal.emails:
        logger.warning(
            "owner_action_denied principal_kind=user reason=owner_identity_mismatch"
        )
        raise HTTPException(
            status_code=403,
            detail="owner_email does not match the authenticated user.",
        )
    return principal.identity


app = create_app()
