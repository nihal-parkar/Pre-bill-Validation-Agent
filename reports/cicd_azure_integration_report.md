# CI/CD, Azure deployment, cost and quality work: report

Measured on a Linux sandbox with network access blocked (no Azure, Graph or model calls). Re-run on your own
machine and in CI before relying on any figure.

| Item | Result |
|---|---|
| Python tests | 885 passed, 5 skipped, 43 subtests (junit counts 933 cases incl. subtests) |
| Coverage (whole project) | 84.34% lines, 75.68% branches. Targets 95% / 90% are NOT met |
| Coverage gate floors (`config/quality_gate.json`) | passed |
| Frontend | typecheck clean, 22 tests passed, production build succeeds |
| Pre-Bill rules accuracy, shipped sample (410 invoices) | accuracy 0.9902, precision 0.9355, recall 1.0 |
| Pre-Bill rules accuracy, generated holdout seed 777001 (410 invoices) | accuracy 0.9927, precision 0.9492, recall 1.0 |
| Bicep | compiles with `bicep build` (not deployed) |
| Workflows | parse as YAML and pass the policy tests (not run on GitHub) |
| Docker images | not built here (no Docker daemon) |
| Token cost / caching | prompt-size ESTIMATES only; no measured usage; caching savings NOT measured |

Accuracy labels are synthetic (from the data generator) and the holdout comes from the same generator.
See docs/quality_and_benchmarks.md and docs/deployment.md.
