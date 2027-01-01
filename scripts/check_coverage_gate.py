"""Fail (exit 1) if measured coverage drops below the floors in config/quality_gate.json.

    python -m scripts.check_coverage_gate reports/quality/testing.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

GATE = Path(__file__).resolve().parents[1] / "config" / "quality_gate.json"


def check(report: dict, gate: dict) -> list[str]:
    """Return a list of human-readable failures (empty = gate passed)."""
    problems: list[str] = []
    coverage = report.get("coverage") or {}
    for key, label in (("line_percent", "line"), ("branch_percent", "branch")):
        floor, actual = gate["overall"][key], coverage.get(key)
        if actual is None:
            problems.append(f"overall {label} coverage was not measured")
        elif actual < floor:
            problems.append(f"overall {label} coverage {actual}% is below the floor {floor}%")
    modules = coverage.get("critical_modules", {})
    for name, floors in gate["critical_modules"].items():
        measured = modules.get(name)
        if measured is None:
            problems.append(f"{name}: no coverage measured")
            continue
        for key, label in (("line_percent", "line"), ("branch_percent", "branch")):
            actual = measured.get(key)
            if actual is not None and actual < floors[key]:
                problems.append(f"{name}: {label} coverage {actual}% is below the floor {floors[key]}%")
    tests = report.get("tests") or {}
    if tests.get("failed"):
        problems.append(f"{tests['failed']} test(s) failed")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    problems = check(json.loads(Path(argv[1]).read_text(encoding="utf-8")), json.loads(GATE.read_text(encoding="utf-8")))
    for problem in problems:
        print("GATE FAILED:", problem)
    print("Coverage gate passed." if not problems else f"{len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
