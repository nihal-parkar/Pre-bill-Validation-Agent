# Pre-Bill rules evaluation

Evaluated: 2026-12-29T06:20:18.764480+00:00  |  Rules version: `818144cb05d9`

## shipped_sample (410 invoices, 58 with labelled defects)

Overall: accuracy 0.9902, precision 0.9355, recall 1.0, F1 0.9667, FPR 0.0114, FNR 0.0, confusion {'tp': 58, 'fp': 4, 'fn': 0, 'tn': 348}

| Category | Support | Accuracy | Precision | Recall | F1 | FPR | FNR | Confusion (tp/fp/fn/tn) |
|---|---|---|---|---|---|---|---|---|
| price_mismatch | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |
| quantity_overbilled | 10 | 0.9878 | 0.6667 | 1.0 | 0.8 | 0.0125 | 0.0 | 10/5/0/395 |
| freight_when_included | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |
| missing_acceptance | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |
| wrong_payment_terms | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |
| duplicate_invoice | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |

## holdout_generated (410 invoices, 56 with labelled defects)

Overall: accuracy 0.9927, precision 0.9492, recall 1.0, F1 0.9739, FPR 0.0085, FNR 0.0, confusion {'tp': 56, 'fp': 3, 'fn': 0, 'tn': 351}

| Category | Support | Accuracy | Precision | Recall | F1 | FPR | FNR | Confusion (tp/fp/fn/tn) |
|---|---|---|---|---|---|---|---|---|
| price_mismatch | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |
| quantity_overbilled | 10 | 0.9927 | 0.7692 | 1.0 | 0.8695 | 0.0075 | 0.0 | 10/3/0/397 |
| freight_when_included | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |
| missing_acceptance | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |
| wrong_payment_terms | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |
| duplicate_invoice | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 10/0/0/400 |

## Limits

- Labels come from the synthetic data generator that injected the defects. They are NOT independent human labels.
- The holdout comes from the same generator with another seed, so it checks overfitting to the shipped examples, not real-world accuracy.
- Only the 6 labelled defect types are measured; other rule codes have no labels in this dataset.
- LLM, dispute-classification, collections and RAG-grounding accuracy need live model calls or separate labelled data and are NOT measured here.
- quantity_overbilled precision is lowered because the rule checks CUMULATIVE quantity on a PO line, so it also flags the later invoice that pushes a line over its PO quantity, while the label marks only the invoice where the generator injected the excess (verified for INV-0016 vs INV-0015). Whether that extra flag is right is a business-rule question, not a measured error.
