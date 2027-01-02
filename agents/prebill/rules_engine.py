"""Deterministic Pre-Bill rules engine (pure Python, no model, no network).

This sits next to the LLM agent in ``llm_agent.py`` and does not replace it. All
money maths is done here with ``Decimal`` so the decision is reproducible and
backed by evidence. The decision vocabulary is:

* ``passed``       - no variances and every supporting document is present.
* ``flagged``      - money/terms variances a person should correct (price, freight,
                     tax, total, payment terms, due date).
* ``held``         - blocking exceptions: duplicate invoice, missing acceptance
                     certificate, missing shipment, or over-billed quantity.
* ``needs_review`` - the engine cannot be sure (PO missing, line cannot be matched).

The input is the record returned by ``Repository.get_invoice`` (plus optional
``related_invoices`` from ``context.add_related_invoices``).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from .models import PrebillResult
from .validators import money

ZERO = Decimal("0")

HOLD_CODES = {
    "duplicate_invoice",
    "missing_acceptance",
    "missing_shipment",
    "quantity_overbilled",
}
SEVERITY = {
    "duplicate_invoice": "high",
    "missing_acceptance": "high",
    "missing_shipment": "high",
    "quantity_overbilled": "high",
    "quantity_exceeds_shipment": "medium",
    "price_mismatch": "high",
    "freight_when_included": "medium",
    "wrong_payment_terms": "medium",
    "wrong_due_date": "medium",
    "tax_mismatch": "medium",
    "line_amount_mismatch": "medium",
    "total_mismatch": "medium",
    "unmatched_line": "high",
}
FIX_TEXT = {
    "duplicate_invoice": "Cancel this invoice; an earlier invoice already uses this invoice number.",
    "missing_acceptance": "Obtain the signed acceptance certificate before issuing the invoice.",
    "missing_shipment": "Attach a shipment record that supports the invoiced goods.",
    "quantity_overbilled": "Reduce the invoiced quantity so total billing does not exceed the PO/shipment.",
    "quantity_exceeds_shipment": "Confirm delivery: invoiced quantity is above the quantity shipped so far; bill only shipped goods or attach proof of delivery.",
    "price_mismatch": "Correct the unit price to the agreed PO price.",
    "freight_when_included": "Remove the freight charge; the contract includes freight in the unit price.",
    "wrong_payment_terms": "Correct the payment terms to match the contract.",
    "wrong_due_date": "Correct the due date to invoice date plus the contract payment terms.",
    "tax_mismatch": "Recalculate tax using the PO tax rate.",
    "line_amount_mismatch": "Recalculate the line amount (quantity x unit price + tax).",
    "total_mismatch": "Correct the invoice total to the recalculated amount.",
    "unmatched_line": "Match this line to a purchase-order line or remove it.",
}


def _dec(value: Any, default: Decimal = ZERO) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001 - bad data becomes a safe default
        return default


def _terms_days(terms: str | None) -> int | None:
    match = re.search(r"\d+", terms or "")
    return int(match.group()) if match else None


def _fmt(value: Decimal) -> str:
    return f"{money(value):.2f}"


def _billed_quantities(record: dict[str, Any]) -> dict[str, Decimal]:
    """Quantity billed per PO line across distinct invoices on the PO.

    Duplicate invoices (same customer and number as an earlier invoice id) are
    not counted again: the duplicate is reported on its own, and counting it
    would wrongly make the genuine invoices look over-billed.
    """
    if "related_invoices" not in record:
        return {}
    invoices = [
        {"invoice_id": record["invoice_id"], "customer_id": record["customer_id"],
         "invoice_number": record["invoice_number"], "lines": record.get("lines", [])}
    ] + [r for r in record["related_invoices"] if r.get("po_number") == record.get("po_number")]
    first_seen: dict[tuple[str, str], str] = {}
    for inv in invoices:
        key = (inv["customer_id"], inv["invoice_number"])
        if key not in first_seen or inv["invoice_id"] < first_seen[key]:
            first_seen[key] = inv["invoice_id"]
    totals: dict[str, Decimal] = {}
    for inv in invoices:
        if first_seen[(inv["customer_id"], inv["invoice_number"])] != inv["invoice_id"]:
            continue
        for line in inv["lines"]:
            if line.get("po_line_id"):
                totals[line["po_line_id"]] = totals.get(line["po_line_id"], ZERO) + _dec(line["quantity"])
    # A duplicate invoice reports against the original's quantities, not its own.
    return totals


def evaluate(record: dict[str, Any]) -> dict[str, Any]:
    """Validate one invoice record and return a structured, evidence-backed result."""
    invoice_id = str(record.get("invoice_id", "unknown"))
    po = record.get("po")
    shipment = record.get("shipment")
    acceptance = record.get("acceptance")
    variances: list[dict[str, Any]] = []
    evidence: list[dict[str, str]] = []
    working: list[str] = []
    line_rows: list[dict[str, Any]] = []
    uncertain: list[str] = []

    def add(code: str, description: str, expected=None, actual=None,
            amount: Decimal = ZERO, proof: list[str] | None = None) -> None:
        if code in ("price_mismatch", "tax_mismatch", "line_amount_mismatch"):
            expected = _fmt(expected) if isinstance(expected, Decimal) else expected
            actual = _fmt(actual) if isinstance(actual, Decimal) else actual
        variances.append(
            {
                "code": code,
                "description": description,
                "expected": None if expected is None else str(expected),
                "actual": None if actual is None else str(actual),
                "amount": _fmt(amount),
                "severity": SEVERITY[code],
                "evidence": proof or [],
            }
        )

    if not po or not po.get("lines"):
        uncertain.append("purchase-order evidence is missing")
    po_lines = {line["po_line_id"]: line for line in (po or {}).get("lines", [])}
    shipped: dict[str, Decimal] = {}
    if shipment:
        for line in shipment.get("lines", []):
            shipped[line["po_line_id"]] = _dec(line["quantity"])

    expected_total = ZERO
    invoiced_lines = record.get("lines", [])
    billed_by_line = _billed_quantities(record)
    for line in invoiced_lines:
        po_line = po_lines.get(line.get("po_line_id") or "")
        quantity = _dec(line["quantity"])
        unit_price = _dec(line["unit_price"])
        tax_rate_inv = _dec(line.get("tax_rate", 0))
        tax_actual = _dec(line.get("tax_amount", 0))
        amount_actual = _dec(line["amount"])
        if po_line is None:
            uncertain.append(f"line '{line['description']}' cannot be matched to a PO line")
            add("unmatched_line", f"Invoice line '{line['description']}' has no matching PO line.",
                proof=[f"Invoice line po_line_id={line.get('po_line_id')}"])
            line_rows.append({"description": line["description"], "po_line_id": line.get("po_line_id"),
                              "po_quantity": None, "invoiced_quantity": str(quantity),
                              "shipped_quantity": None, "po_unit_price": None,
                              "invoiced_unit_price": str(unit_price), "quantity_variance": None,
                              "price_variance": None, "line_amount_variance": None,
                              "status": "variance"})
            continue

        po_qty = _dec(po_line["quantity"])
        po_price = _dec(po_line["unit_price"])
        tax_rate = _dec(po_line.get("tax_rate", 0))
        total_invoiced = billed_by_line.get(
            po_line["po_line_id"], _dec(po_line.get("total_invoiced_quantity", quantity))
        )
        shipped_qty = shipped.get(po_line["po_line_id"])
        proof_base = f"PO line {po_line['po_line_id']}"

        corrected_tax = money(quantity * po_price * tax_rate)
        corrected_line = money(quantity * po_price + corrected_tax)
        expected_total += corrected_line
        working.append(
            f"{line['description']}: {quantity} x {po_price} = {_fmt(quantity * po_price)}"
            f" + tax {_fmt(corrected_tax)} = {_fmt(corrected_line)}"
        )

        price_var = money((unit_price - po_price) * quantity)
        if unit_price != po_price:
            add("price_mismatch",
                f"Unit price {unit_price} differs from PO price {po_price} for '{line['description']}'.",
                expected=po_price, actual=unit_price, amount=price_var,
                proof=[f"{proof_base} agreed unit_price={po_price}", f"Invoice unit_price={unit_price}"])

        qty_var = max(total_invoiced - po_qty, ZERO)
        over = qty_var
        if over > 0:
            add("quantity_overbilled",
                f"Total invoiced quantity {total_invoiced} exceeds PO quantity {po_qty} "
                f"for '{line['description']}'.",
                expected=po_qty, actual=total_invoiced, amount=money(over * po_price),
                proof=[f"{proof_base} ordered quantity={po_qty}",
                       f"Quantity invoiced across invoices on this PO line={total_invoiced}"])
        elif shipped_qty is not None and total_invoiced > shipped_qty:
            add("quantity_exceeds_shipment",
                f"Total invoiced quantity {total_invoiced} exceeds quantity shipped so far {shipped_qty} "
                f"for '{line['description']}' (PO quantity {po_qty}).",
                expected=shipped_qty, actual=total_invoiced,
                amount=money((total_invoiced - shipped_qty) * po_price),
                proof=[f"{proof_base} ordered quantity={po_qty}", f"Shipped quantity={shipped_qty}",
                       f"Quantity invoiced across invoices on this PO line={total_invoiced}"])

        if tax_rate_inv != tax_rate or money(tax_actual) != corrected_tax:
            if unit_price == po_price:  # tax only; price already explains the rest
                add("tax_mismatch", f"Tax on '{line['description']}' does not match the PO tax rate.",
                    expected=corrected_tax, actual=tax_actual, amount=money(tax_actual - corrected_tax),
                    proof=[f"{proof_base} tax_rate={tax_rate}", f"Invoice tax_rate={tax_rate_inv}"])
        line_expected_actual = money(quantity * unit_price + tax_actual)
        line_amount_var = money(amount_actual - corrected_line)
        if money(amount_actual) != line_expected_actual:
            add("line_amount_mismatch",
                f"Line amount {amount_actual} is not quantity x price + tax ({line_expected_actual}).",
                expected=line_expected_actual, actual=amount_actual,
                amount=money(amount_actual - line_expected_actual),
                proof=[f"Invoice line amount={amount_actual}"])
        line_rows.append(
            {
                "description": line["description"],
                "po_line_id": po_line["po_line_id"],
                "po_quantity": str(po_qty),
                "invoiced_quantity": str(quantity),
                "shipped_quantity": None if shipped_qty is None else str(shipped_qty),
                "po_unit_price": str(po_price),
                "invoiced_unit_price": str(unit_price),
                "quantity_variance": str(qty_var),
                "price_variance": _fmt(price_var),
                "line_amount_variance": _fmt(line_amount_var),
                "status": "variance" if (unit_price != po_price or over > 0 or line_amount_var or (shipped_qty is not None and total_invoiced > shipped_qty)) else "match",
            }
        )

    freight = _dec(record.get("freight", 0))
    freight_included = bool((po or {}).get("freight_included"))
    if freight_included and freight > 0:
        add("freight_when_included",
            f"Freight {_fmt(freight)} is charged but the contract includes freight in the price.",
            expected="0.00", actual=_fmt(freight), amount=money(freight),
            proof=["Contract freight_included_in_price=True", f"Invoice freight={_fmt(freight)}"])
    elif not freight_included:
        expected_total += freight
    working.append(f"Freight allowed: {'0.00 (included in price)' if freight_included else _fmt(freight)}")
    expected_total = money(expected_total)
    stated_total = money(_dec(record.get("stated_total", 0)))
    total_var = money(stated_total - expected_total)
    working.append(f"Recalculated total {_fmt(expected_total)} vs stated {_fmt(stated_total)}")
    if total_var != 0:
        add("total_mismatch", f"Stated total {_fmt(stated_total)} differs from recalculated {_fmt(expected_total)}.",
            expected=_fmt(expected_total), actual=_fmt(stated_total), amount=total_var,
            proof=[f"Recalculated from PO prices and quantities = {_fmt(expected_total)}"])

    # Payment terms and due date.
    contract_days = _terms_days((po or {}).get("terms"))
    invoice_days = _terms_days(record.get("payment_terms"))
    if contract_days is not None and invoice_days is not None and contract_days != invoice_days:
        add("wrong_payment_terms",
            f"Invoice terms {invoice_days} days differ from contract terms {contract_days} days.",
            expected=f"{contract_days} days", actual=f"{invoice_days} days",
            proof=[f"Contract payment terms={contract_days} days", f"Invoice payment terms={invoice_days} days"])
    elif contract_days is not None:
        try:
            expected_due = date.fromisoformat(str(record["invoice_date"])) + timedelta(days=contract_days)
            if expected_due.isoformat() != str(record["due_date"]):
                add("wrong_due_date", f"Due date {record['due_date']} should be {expected_due.isoformat()}.",
                    expected=expected_due.isoformat(), actual=str(record["due_date"]),
                    proof=[f"invoice_date {record['invoice_date']} + {contract_days} days"])
        except (KeyError, ValueError):
            uncertain.append("invoice or due date is invalid")

    # Documents: acceptance and shipment are exceptions when missing.
    if not record.get("acceptance_id") or not record.get("acceptance_received"):
        reason = ("no acceptance certificate is linked to the invoice"
                  if not record.get("acceptance_id") else "the acceptance certificate file was not found")
        add("missing_acceptance", f"Acceptance certificate missing: {reason}.",
            proof=[f"acceptance_id={record.get('acceptance_id') or '<missing>'}"])
    if not shipment:
        add("missing_shipment", "No shipment record supports this invoice.", proof=["shipment=<missing>"])

    # Duplicates: only an *earlier* invoice id for the same customer and number counts.
    for other in record.get("related_invoices", []):
        if (other["customer_id"] == record["customer_id"]
                and other["invoice_number"] == record["invoice_number"]
                and other["invoice_id"] < invoice_id):
            add("duplicate_invoice",
                f"Invoice number {record['invoice_number']} was already used by {other['invoice_id']}.",
                expected="unique invoice number", actual=record["invoice_number"],
                proof=[f"Earlier invoice {other['invoice_id']} has the same customer and number"])
            break

    codes = {v["code"] for v in variances}
    if uncertain:
        decision = "needs_review"
    elif codes & HOLD_CODES:
        decision = "held"
    elif variances:
        decision = "flagged"
    else:
        decision = "passed"
    severity = "none"
    for level in ("high", "medium", "low"):
        if any(v["severity"] == level for v in variances):
            severity = level
            break
    if decision == "needs_review" and severity == "none":
        severity = "high"

    evidence.append({"source": "purchase_order", "detail": f"PO {record.get('po_number')} terms={(po or {}).get('terms', 'n/a')}"})
    evidence.append({"source": "shipment", "detail": "Shipment record found" if shipment else "No shipment record"})
    evidence.append({"source": "acceptance",
                     "detail": f"Certificate {record.get('acceptance_id')} "
                               f"{'received' if record.get('acceptance_received') else 'not received'}"})
    for item in variances:
        for proof in item["evidence"]:
            evidence.append({"source": item["code"], "detail": proof})

    if decision == "passed":
        explanation = "All rule checks passed: prices, quantities, tax, freight, terms, documents and duplicates."
        fix = "No correction needed. Awaiting owner approval before release."
    else:
        explanation = " ".join(v["description"] for v in variances) or "; ".join(uncertain)
        if uncertain and decision == "needs_review":
            explanation = "Uncertain result: " + "; ".join(uncertain) + ". " + explanation
        fix = " ".join(dict.fromkeys(FIX_TEXT[v["code"]] for v in variances)) or "A person must review this invoice."

    return {
        "invoice_id": invoice_id,
        "decision": decision,
        "severity": severity,
        "explanation": explanation,
        "variances": variances,
        "draft_fix": fix,
        "calculated_total": _fmt(expected_total),
        "calculation_working": "\n".join(working) or "Not completed.",
        "confidence": 0.5 if decision == "needs_review" else 0.95,
        "independently_verified": True,
        "engine": "rules",
        "line_comparison": line_rows,
        "evidence": evidence,
        "financials": {
            "calculated_total": _fmt(expected_total),
            "stated_total": _fmt(stated_total),
            "total_variance": _fmt(total_var),
            "working": "\n".join(working),
        },
    }


class RulesPrebillAgent:
    """Adapter with the same ``run(record)`` interface as ``LLMPrebillAgent``."""

    def run(self, record: dict[str, Any]) -> PrebillResultWithExtras:
        return PrebillResultWithExtras.model_validate(evaluate(record))


class PrebillResultWithExtras(PrebillResult):
    """PrebillResult plus evidence fields kept in the stored JSON."""

    model_config = {"extra": "allow"}
    # Variances carry extra keys (evidence list), so accept plain dicts here.
    variances: list[dict[str, Any]]  # type: ignore[assignment]
