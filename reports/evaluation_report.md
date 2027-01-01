# BillGuard evaluation report

Generated: 2026-12-16T05:33:31.703711+00:00  
Engine: deterministic rules (Python); no LLM used

## Pre-Bill validation

- Invoices evaluated: 410
- Defect detection rate: **100.0%** (60/60 labelled defects)
- False-flag rate: **1.1%** (4/352 clean invoices flagged)
- Variance accuracy (price and quantity amounts): **100.0%** (20 checked)
- Decisions: {'passed': 348, 'held': 35, 'flagged': 27}

| Defect | Labelled | Detected |
|---|---|---|
| duplicate_invoice | 10 | 10 |
| freight_when_included | 10 | 10 |
| missing_acceptance | 10 | 10 |
| price_mismatch | 10 | 10 |
| quantity_overbilled | 10 | 10 |
| wrong_payment_terms | 10 | 10 |

False-flag examples (invoice, codes, decision): ('INV-0016', ['quantity_overbilled'], 'held'); ('INV-0078', ['quantity_overbilled'], 'held'); ('INV-0146', ['quantity_overbilled'], 'held'); ('INV-0200', ['quantity_overbilled'], 'held')

## Collections

- As-of date: 2026-05-10
- Ageing accuracy (days, bucket, amount all correct): **100.0%** (35/35)
- DSO accuracy (within 0.01 day): **100.0%** (15/15 customers)
- Reply classification accuracy: **100.0%** (25/25)
- Promise-date extraction: 100.0% (8/8)

## Cost per invoice

- Rules engine: 0.00 (no model calls)
- LLM path: not measured: no model credentials were available when this report was generated

## Notes

- Ground-truth labels are read only by this evaluation script, never by the engines.
- The Pre-Bill ground truth has 60 labelled defect instances; counts are small, so rates are coarse.
- Caution: the rules and reply patterns were written after inspecting this synthetic, template-generated dataset, so 100% here is largely in-sample and is not evidence of accuracy on real invoices or free-text replies.
- Held-out split: ground-truth files contain dev and test splits; this report covers all rows.
