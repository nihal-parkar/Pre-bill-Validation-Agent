"""Metric maths and the shipped-dataset quality gate for the Pre-Bill rules."""

import pytest

from scripts.evaluation_report import binary_metrics, evaluate_dataset, ROOT


def test_binary_metrics_known_values():
    m = binary_metrics(tp=8, fp=2, fn=2, tn=88)
    assert m["accuracy"] == 0.96 and m["precision"] == 0.8 and m["recall"] == 0.8 and m["f1"] == 0.8
    assert m["false_positive_rate"] == pytest.approx(0.0222, abs=1e-4)
    assert m["false_negative_rate"] == 0.2 and m["support_positive"] == 10


def test_binary_metrics_perfect_and_empty_cases():
    perfect = binary_metrics(tp=5, fp=0, fn=0, tn=5)
    assert perfect["f1"] == 1.0 and perfect["false_positive_rate"] == 0.0
    nothing_flagged = binary_metrics(tp=0, fp=0, fn=3, tn=7)
    assert nothing_flagged["precision"] is None and nothing_flagged["recall"] == 0.0 and nothing_flagged["f1"] == 0.0
    assert binary_metrics(0, 0, 0, 0)["accuracy"] is None  # no data: undefined, not 0 or 1


def test_shipped_dataset_meets_the_quality_gate():
    """Regression guard: rules must keep finding every labelled defect with few false alarms."""
    report = evaluate_dataset(ROOT / "data_improved")
    overall = report["overall_defect_detection"]
    assert report["invoices"] == 410
    assert overall["recall"] == 1.0 and overall["false_negative_rate"] == 0.0
    assert overall["accuracy"] >= 0.95 and overall["false_positive_rate"] <= 0.02
    for code, metrics in report["per_category"].items():
        assert metrics["recall"] == 1.0, code


def test_rules_engine_helpers_handle_bad_numbers_safely():
    from decimal import Decimal
    from agents.prebill.rules_engine import _dec, _terms_days

    assert _dec("12.50") == Decimal("12.50")
    assert _dec("not-a-number") == Decimal("0")          # bad data becomes the safe default
    assert _dec(None, Decimal("5")) == Decimal("5")
    assert _terms_days("Net 45") == 45 and _terms_days("on receipt") is None and _terms_days(None) is None
