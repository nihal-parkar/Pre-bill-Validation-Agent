import json
from pathlib import Path

REPORT = Path(__file__).resolve().parents[2] / "reports" / "evaluation_report.json"


def test_report_has_measured_prebill_metrics():
    pre = json.loads(REPORT.read_text(encoding="utf-8"))["prebill"]
    assert pre["invoices_evaluated"] > 0
    assert pre["defect_detection_rate"] >= 0.9
    assert pre["false_flag_rate"] <= 0.05
