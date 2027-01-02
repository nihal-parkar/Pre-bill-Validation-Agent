from datetime import date
from decimal import Decimal

import pytest

from agents.collections import analytics
from agents.collections.rules_classifier import classify


@pytest.mark.parametrize("days,bucket", [(-5, "current"), (0, "current"), (1, "1-30"), (30, "1-30"),
                                         (31, "31-60"), (60, "31-60"), (61, "61-90"), (90, "61-90"), (91, "90+")])
def test_ageing_bucket_boundaries(days, bucket):
    assert analytics.ageing_bucket(days) == bucket


def test_days_overdue_and_dso():
    assert analytics.days_overdue(date(2026, 4, 18), date(2026, 5, 10)) == 22
    assert analytics.dso_days(Decimal("9262528.00"), Decimal("50734755.80")) == Decimal("66.64")
    assert analytics.dso_days(Decimal("10"), Decimal("0")) == Decimal("0.00")


def test_risk_score_rises_with_age_and_flags():
    low = analytics.risk_score(0, Decimal(0), Decimal(100), 20, False, False)
    high = analytics.risk_score(120, Decimal(100), Decimal(100), 60, True, True)
    assert low < 30 <= analytics.risk_score(60, Decimal(50), Decimal(100), 45, False, False) < high <= 100
    assert analytics.risk_level(high) == "high" and analytics.risk_level(low) == "low"


AS_OF = date(2026, 5, 10)


def test_next_action_sequence_never_repeats_a_step():
    args = dict(dispute_open=False, promise_date=None, as_of=AS_OF)
    assert analytics.next_action(10, [], ["I1"], **args)[0] == "reminder"
    assert analytics.next_action(10, ["I1:reminder"], ["I1"], **args)[0] == "firm_reminder"
    assert analytics.next_action(20, ["I1:reminder", "I1:firm_reminder"], ["I1"], **args)[0] == "escalation"
    assert analytics.next_action(75, [], ["I1"], **args)[0] == "escalation"
    assert analytics.next_action(75, ["I1:escalation"], ["I1"], **args)[0] == "human_review"


def test_dispute_promise_and_pending_draft_rules():
    assert analytics.next_action(40, [], ["I1"], True, None, AS_OF)[0] == "human_review"
    assert analytics.next_action(40, [], ["I1"], False, date(2026, 5, 20), AS_OF)[0] == "none"
    action, reason = analytics.next_action(40, [], ["I1"], False, date(2026, 5, 1), AS_OF)
    assert action == "human_review" and "missed promise" in reason
    assert analytics.next_action(40, [], ["I1"], False, None, AS_OF, pending_draft=True)[0] == "none"
    assert analytics.next_action(0, [], [], False, None, AS_OF)[0] == "none"


@pytest.mark.parametrize("body,category", [
    ("We will pay invoice IN-1 by 5 May 2026.", "promise_to_pay"),
    ("Payment for invoice IN-1 is approved and will reach you on 16 May 2026.", "promise_to_pay"),
    ("Invoice IN-1 is wrong. We were charged freight, but our contract includes it.", "dispute"),
    ("We cannot pay invoice IN-1. The price does not match our purchase order.", "dispute"),
    ("We dispute invoice IN-1. The quantity billed is more than we received.", "dispute"),
    ("We already paid invoice IN-1. Please check your bank records.", "already_paid"),
    ("Invoice IN-1 was settled last week by bank transfer.", "already_paid"),
    ("Can you please resend a copy of invoice IN-1?", "query"),
    ("Please share the bank details to use for invoice IN-1.", "query"),
    ("Lorem ipsum", "other"),
])
def test_reply_classifier(body, category):
    assert classify(body)["category"] == category


def test_promise_date_is_extracted_and_uncertain_goes_to_review():
    assert classify("We will pay by 5 May 2026.")["promised_date"] == date(2026, 5, 5)
    assert classify("Lorem ipsum")["confidence"] < 0.8
