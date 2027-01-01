"""Guard rails for the CI/CD files: production deploys only from main, no secrets in YAML."""

import json
import re
from pathlib import Path

import yaml

from scripts.check_coverage_gate import check

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = ROOT / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def triggers(workflow):
    return workflow.get("on") or workflow.get(True)  # YAML reads a bare `on:` key as boolean True


def test_deploy_runs_only_from_main_and_needs_ci_and_approval_environment():
    deploy = load("deploy.yml")
    assert triggers(deploy)["push"]["branches"] == ["main"]
    assert "pull_request" not in triggers(deploy)
    job = deploy["jobs"]["deploy"]
    assert job["if"] == "github.ref == 'refs/heads/main'"
    assert job["needs"] == "ci" and job["environment"]["name"] == "production"
    assert deploy["jobs"]["ci"]["uses"] == "./.github/workflows/ci.yml"


def test_no_workflow_uses_pull_request_target_or_stored_azure_credentials():
    for path in WORKFLOWS.glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        assert "pull_request_target" not in text, path.name
        assert not re.search(r"AZURE_CREDENTIALS|client-secret|password:", text), path.name
        assert not re.search(r"secrets\.(?!GITHUB_TOKEN)", text), f"{path.name} reads a repository secret directly"


def test_oidc_is_requested_only_by_the_deploy_job_and_ci_is_read_only():
    ci, deploy = load("ci.yml"), load("deploy.yml")
    assert ci["permissions"] == {"contents": "read"}
    assert all("permissions" not in job or "id-token" not in job["permissions"] for job in ci["jobs"].values())
    assert deploy["permissions"] == {"contents": "read"}  # workflow level stays read-only
    assert deploy["jobs"]["deploy"]["permissions"]["id-token"] == "write"
    assert any(step.get("uses", "").startswith("azure/login@") for step in deploy["jobs"]["deploy"]["steps"])


def test_ci_runs_for_pull_requests_and_builds_without_pushing():
    ci = load("ci.yml")
    assert "pull_request" in triggers(ci) and "workflow_call" in triggers(ci)
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert "docker push" not in text and "azure/login" not in text


def test_deploy_keeps_email_simulated_and_migrates_once_before_health_check():
    steps = [s.get("name", "") for s in load("deploy.yml")["jobs"]["deploy"]["steps"]]
    assert steps.index("Run database migrations once (manual job, not on every replica)") < steps.index("Health check (liveness and readiness)")
    assert "emailProvider=simulated" in (WORKFLOWS / "deploy.yml").read_text(encoding="utf-8")


def test_coverage_gate_passes_good_reports_and_names_each_failure():
    gate = json.loads((ROOT / "config" / "quality_gate.json").read_text(encoding="utf-8"))
    good = {"coverage": {"line_percent": 90, "branch_percent": 80, "critical_modules": {
        name: {"line_percent": 100, "branch_percent": 100} for name in gate["critical_modules"]}}, "tests": {"failed": 0}}
    assert check(good, gate) == []
    bad = json.loads(json.dumps(good))
    bad["coverage"]["line_percent"] = 50
    bad["coverage"]["critical_modules"]["agents/prebill/rules_engine.py"]["branch_percent"] = 10
    del bad["coverage"]["critical_modules"]["backend/app/security_checks.py"]
    bad["tests"]["failed"] = 2
    problems = check(bad, gate)
    assert any("overall line coverage 50%" in p for p in problems)
    assert any("rules_engine.py: branch coverage 10%" in p for p in problems)
    assert any("security_checks.py: no coverage measured" in p for p in problems)
    assert any("2 test(s) failed" in p for p in problems)


def test_bicep_template_has_no_secret_values_and_uses_key_vault_references():
    bicep = (ROOT / "deploy" / "bicep" / "main.bicep").read_text(encoding="utf-8")
    assert "keyVaultUrl" in bicep and "activeRevisionsMode: 'Multiple'" in bicep
    assert "allowInsecure: false" in bicep and "param emailProvider string = 'simulated'" in bicep
    assert not re.search(r"(?i)(password|secret|key)\s*[:=]\s*'[A-Za-z0-9+/]{16,}'", bicep)


def test_container_files_run_as_non_root_and_exclude_secrets():
    api = (ROOT / "deploy" / "Dockerfile.backend").read_text(encoding="utf-8")
    assert re.search(r"^USER 10001", api, re.M) and "requirements.lock.txt" in api and "COPY .env" not in api
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignore and ".env.*" in ignore and "!.env.example" in ignore
