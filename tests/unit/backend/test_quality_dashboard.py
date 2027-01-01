"""Quality dashboard data: honest per-environment reporting."""

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api_quality import build_quality_router, load_environment
from scripts.quality_report import build, parse_coverage, parse_junit

JUNIT = '<testsuites><testsuite tests="10" failures="1" errors="1" skipped="2"></testsuite></testsuites>'
COVERAGE = {"totals": {"percent_covered": 91.234, "covered_branches": 80, "num_branches": 100},
            "files": {"agents/prebill/rules_engine.py": {"summary": {"percent_covered": 95.5, "covered_branches": 9, "num_branches": 10}}}}


def write(tmp_path):
    (tmp_path / "j.xml").write_text(JUNIT)
    (tmp_path / "c.json").write_text(json.dumps(COVERAGE))
    return tmp_path / "j.xml", tmp_path / "c.json"


def test_test_counts_come_from_the_junit_file(tmp_path):
    junit, _ = write(tmp_path)
    assert parse_junit(junit) == {"total": 10, "passed": 6, "failed": 2, "skipped": 2}


def test_coverage_is_read_not_invented(tmp_path):
    _, cov = write(tmp_path)
    parsed = parse_coverage(cov)
    assert parsed["line_percent"] == 91.23 and parsed["branch_percent"] == 80.0
    assert parsed["critical_modules"]["agents/prebill/rules_engine.py"] == {"line_percent": 95.5, "branch_percent": 90.0}


def test_report_says_when_targets_are_not_met(tmp_path):
    junit, cov = write(tmp_path)
    report = build("testing", junit, cov)
    assert report["environment"] == "testing" and report["meets_targets"] == {"line": False, "branch": False}
    assert report["deployment"]["status"] in ("not_reported", "success", "failure") or isinstance(report["deployment"]["status"], str)


def test_missing_and_foreign_reports_are_unavailable(tmp_path):
    assert load_environment(tmp_path, "staging")["status"] == "unavailable"
    (tmp_path / "staging.json").write_text(json.dumps({"environment": "testing"}))  # wrong slot
    assert "different environment" in load_environment(tmp_path, "staging")["reason"]
    (tmp_path / "testing.json").write_text("{not json")
    assert "could not be read" in load_environment(tmp_path, "testing")["reason"]


def test_production_is_never_shown_from_a_test_run(tmp_path):
    (tmp_path / "production.json").write_text(json.dumps({"environment": "production", "coverage": {"line_percent": 99}}))
    result = load_environment(tmp_path, "production")
    assert result["status"] == "unavailable" and "coverage" not in result
    (tmp_path / "production.json").write_text(json.dumps({"environment": "production", "measured_in_production": True, "status": "measured"}))
    assert load_environment(tmp_path, "production")["status"] == "measured"


def test_endpoint_lists_all_four_environments(tmp_path):
    app = FastAPI()
    app.include_router(build_quality_router(read=lambda: None, directory=tmp_path))
    body = TestClient(app).get("/api/v1/quality").json()
    assert [e["environment"] for e in body["environments"]] == ["development", "testing", "staging", "production"]
    assert all(e["status"] == "unavailable" for e in body["environments"])
