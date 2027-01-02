from __future__ import annotations

import json
from typing import Any

from .models import EvidenceSource
from .service import EvidenceExtractionUnavailable, EvidenceSourceError


def sources_from_invoice_record(
    record: dict[str, Any], *, tenant_id: str
) -> list[EvidenceSource]:
    """Build evidence only from existing structured business records."""
    customer_id = str(record.get("customer_id") or "").strip()
    invoice_id = str(record.get("invoice_id") or "").strip()
    if not customer_id or not invoice_id or not tenant_id.strip():
        raise EvidenceSourceError("Tenant, customer and invoice identifiers are required.")

    sources = [
        _source(
            tenant_id=tenant_id,
            customer_id=customer_id,
            document_type="invoice",
            source_document_id=invoice_id,
            source_reference=invoice_id,
            invoice_id=invoice_id,
            po_number=_optional_string(record.get("po_number")),
            content=_json_text(
                record,
                (
                    "invoice_id",
                    "invoice_number",
                    "invoice_date",
                    "due_date",
                    "payment_terms",
                    "currency",
                    "lines",
                    "freight",
                    "stated_total",
                ),
            ),
        )
    ]

    po = record.get("po")
    if isinstance(po, dict):
        po_number = str(record.get("po_number") or "").strip()
        po_customer = str(po.get("customer_id") or customer_id).strip()
        if po_customer != customer_id:
            raise EvidenceSourceError(
                "Purchase-order customer does not match the invoice customer."
            )
        if po_number:
            sources.append(
                _source(
                    tenant_id=tenant_id,
                    customer_id=customer_id,
                    document_type="purchase_order",
                    source_document_id=po_number,
                    source_reference=po_number,
                    invoice_id=invoice_id,
                    po_number=po_number,
                    content=_json_text(po, ("terms", "freight_included", "lines")),
                )
            )

    shipment = record.get("shipment")
    if isinstance(shipment, dict) and record.get("shipment_id"):
        shipment_id = str(record["shipment_id"])
        shipment_po = str(shipment.get("po_number") or record.get("po_number") or "")
        if shipment_po != str(record.get("po_number") or ""):
            raise EvidenceSourceError(
                "Shipment purchase order does not match the invoice purchase order."
            )
        sources.append(
            _source(
                tenant_id=tenant_id,
                customer_id=customer_id,
                document_type="shipment",
                source_document_id=shipment_id,
                source_reference=shipment_id,
                invoice_id=invoice_id,
                po_number=_optional_string(record.get("po_number")),
                content=_json_text(shipment, ("shipment_id", "lines")),
            )
        )

    acceptance = record.get("acceptance")
    if isinstance(acceptance, dict) and record.get("acceptance_id"):
        acceptance_id = str(record["acceptance_id"])
        acceptance_invoice = str(acceptance.get("invoice_id") or invoice_id)
        if acceptance_invoice != invoice_id:
            raise EvidenceSourceError(
                "Acceptance invoice does not match the current invoice."
            )
        reference = str(acceptance.get("document_path") or acceptance_id)
        sources.append(
            _source(
                tenant_id=tenant_id,
                customer_id=customer_id,
                document_type="acceptance_certificate",
                source_document_id=acceptance_id,
                source_reference=reference,
                invoice_id=invoice_id,
                po_number=_optional_string(record.get("po_number")),
                content=_json_text(acceptance, ("acceptance_id", "signed")),
            )
        )
    return sources


def source_from_document_analysis(
    analysis: dict[str, Any],
    *,
    tenant_id: str,
    customer_id: str,
    invoice_id: str | None = None,
    po_number: str | None = None,
) -> EvidenceSource:
    """Turn an existing successful DI response into searchable structured evidence."""
    if analysis.get("status") != "complete":
        raise EvidenceExtractionUnavailable(
            "Only complete Document Intelligence results can be indexed."
        )
    document_type = analysis.get("document_type")
    blob_name = str(analysis.get("blob_name") or "").strip()
    if document_type not in {"acceptance_certificate", "contract"} or not blob_name:
        raise EvidenceSourceError(
            "Document Intelligence result is missing a supported type or Blob reference."
        )
    fields = analysis.get("fields")
    if not isinstance(fields, dict):
        raise EvidenceSourceError("Document Intelligence result has no extracted fields.")
    extracted_customer = fields.get("customer_id")
    if (
        isinstance(extracted_customer, dict)
        and extracted_customer.get("status") == "extracted"
        and extracted_customer.get("value")
        and str(extracted_customer["value"]).strip() != customer_id
    ):
        raise EvidenceSourceError(
            "Extracted customer does not match the authorized customer scope."
        )
    extracted_po = fields.get("po_id")
    if (
        po_number
        and isinstance(extracted_po, dict)
        and extracted_po.get("status") == "extracted"
        and extracted_po.get("value")
        and str(extracted_po["value"]).strip() != po_number
    ):
        raise EvidenceSourceError(
            "Extracted purchase order does not match the invoice scope."
        )
    lines = []
    for field_name, field in fields.items():
        if not isinstance(field, dict) or field.get("status") != "extracted":
            continue
        value = field.get("value")
        evidence = field.get("evidence")
        if value:
            line = f"{field_name}: {value}"
            if evidence:
                line += f" (source excerpt: {evidence})"
            lines.append(line)
    if not lines:
        raise EvidenceExtractionUnavailable(
            "Document Intelligence returned no extracted fields to index."
        )
    document_id = str(
        next(
            (
                field.get("value")
                for name, field in fields.items()
                if name in {"certificate_id", "contract_id"}
                and isinstance(field, dict)
                and field.get("status") == "extracted"
                and field.get("value")
            ),
            blob_name,
        )
    )
    return _source(
        tenant_id=tenant_id,
        customer_id=customer_id,
        document_type=document_type,
        source_document_id=document_id,
        source_reference=blob_name,
        invoice_id=invoice_id,
        po_number=po_number,
        content="\n".join(lines),
    )


def _source(
    *,
    tenant_id: str,
    customer_id: str,
    document_type: str,
    source_document_id: str,
    source_reference: str,
    invoice_id: str | None,
    po_number: str | None,
    content: str,
) -> EvidenceSource:
    if not content.strip():
        raise EvidenceSourceError("Evidence source has no indexable content.")
    return EvidenceSource(
        tenant_id=tenant_id,
        customer_id=customer_id,
        document_type=document_type,
        source_document_id=source_document_id,
        source_reference=source_reference,
        invoice_id=invoice_id,
        po_number=po_number,
        text=content,
    )


def _json_text(data: dict[str, Any], fields: tuple[str, ...]) -> str:
    selected = {field: data[field] for field in fields if field in data}
    return json.dumps(selected, ensure_ascii=True, sort_keys=True, default=str)


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
