"""Measure tests, coverage and accuracy and write reports/quality/<environment>.json.

    python -m scripts.quality_report --environment testing      (CI)
    python -m scripts.quality_report --environment development  (your laptop)

The dashboard (GET /api/v1/quality, "Quality" page) shows only what these files contain.
Production is refused on purpose: running the test suite is not a production measurement.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENTS = ("development", "testing", "staging", "production")
TARGETS = {"line_coverage_percent": 95.0, "branch_coverage_percent": 90.0, "accuracy_percent": 90.0}
# Critical business/security logic: reported separately, never excluded from the total.
CRITICAL_MODULES = (
    "agents/prebill/rules_engine.py", "agents/prebill/llm_agent.py", "backend/app/auth/dependencies.py",
    "backend/app/security_checks.py", "backend/app/services/email_provider.py", "backend/app/services/feedback_learning.py",
    "backend/app/services/repository.py", "integrations/azure_foundry/cost.py",
)


def parse_junit(path: Path) -> dict:
    root = ET.parse(path).getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    total, failed, errors, skipped = (int(suite.get(k, 0)) for k in ("tests", "failures", "errors", "skipped"))
    return {"total": total, "passed": total - failed - errors - skipped, "failed": failed + errors, "skipped": skipped}


def parse_coverage(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    totals = data["totals"]
    branch = round(100 * totals["covered_branches"] / totals["num_branches"], 2) if totals.get("num_branches") else None
    critical = {}
    for name in CRITICAL_MODULES:
        entry = next((v["summary"] for k, v in data["files"].items() if k.replace("\\", "/").endswith(name)), None)
        if entry:
            critical[name] = {"line_percent": round(entry["percent_covered"], 2),
                              "branch_percent": round(100 * entry["covered_branches"] / entry["num_branches"], 2) if entry["num_branches"] else None}
    return {"line_percent": round(totals["percent_covered"], 2), "branch_percent": branch, "critical_modules": critical}


def accuracy_summary() -> dict | None:
    path = ROOT / "reports" / "evaluation" / "prebill_evaluation.json"
    if not path.exists():
        return None
    report = json.loads(path.read_text(encoding="utf-8"))
    return {"evaluated_on": report["evaluated_on"], "rules_version": report["rules_version"],
            "datasets": {name: {"invoices": d["invoices"], "accuracy": d["overall_defect_detection"]["accuracy"],
                                "precision": d["overall_defect_detection"]["precision"], "recall": d["overall_defect_detection"]["recall"]}
                         for name, d in report["datasets"].items()},
            "note": "synthetic labels from the data generator; not independent human labels"}


def build(environment: str, junit: Path, coverage: Path) -> dict:
    cov = parse_coverage(coverage)
    return {
        "environment": environment, "status": "measured", "generated_at": datetime.now(UTC).isoformat(),
        "measured_by": "pytest + coverage.py", "measured_on": f"{platform.system()} {platform.release()}, Python {platform.python_version()}", "tests": parse_junit(junit), "coverage": cov,
        "targets": TARGETS, "meets_targets": {
            "line": cov["line_percent"] >= TARGETS["line_coverage_percent"],
            "branch": cov["branch_percent"] is not None and cov["branch_percent"] >= TARGETS["branch_coverage_percent"]},
        "accuracy": accuracy_summary(),
        "deployment": {"status": os.getenv("DEPLOYMENT_STATUS") or "not_reported", "commit": os.getenv("GITHUB_SHA"),
                       "url": os.getenv("DEPLOYMENT_URL"), "workflow_run": os.getenv("GITHUB_RUN_ID")},
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--environment", choices=ENVIRONMENTS, default="development")
    parser.add_argument("--out", default=str(ROOT / "reports" / "quality"))
    parser.add_argument("--junit", help="existing junit xml (skips running tests)")
    parser.add_argument("--coverage-json", help="existing coverage json (skips running tests)")
    args = parser.parse_args()
    if args.environment == "production":
        print("Refused: tests cannot measure production. Production stays 'unavailable' until real instrumentation exists.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    junit, coverage = Path(args.junit or out / "_junit.xml"), Path(args.coverage_json or out / "_coverage.json")
    if not (args.junit and args.coverage_json):
        run = subprocess.run([sys.executable, "-m", "pytest", "-q", "--cov", f"--cov-config={ROOT / '.coveragerc'}",
                              f"--cov-report=json:{coverage}", f"--junitxml={junit}"], cwd=ROOT)
        if not junit.exists() or not coverage.exists():
            print("Test run produced no report files.")
            return 1
    report = build(args.environment, junit, coverage)
    (out / f"{args.environment}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for temp in (out / "_junit.xml", out / "_coverage.json"):
        if not (args.junit or args.coverage_json):
            temp.unlink(missing_ok=True)
    t, c = report["tests"], report["coverage"]
    print(f"{args.environment}: tests {t['passed']}/{t['total']} passed, {t['failed']} failed, {t['skipped']} skipped; "
          f"coverage lines {c['line_percent']}% branches {c['branch_percent']}%")
    return 0 if t["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
