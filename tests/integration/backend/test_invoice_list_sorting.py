"""Invoice list: combined filters, numeric sorting across pages, and input checks."""

import importlib
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

AGENT = {"X-API-Key": "agent"}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("list")
    repo_root = Path(__file__).resolve().parents[3]
    mp = pytest.MonkeyPatch()
    for name, value in {
        "DATABASE_PROVIDER": "sqlite", "DATABASE_PATH": str(tmp / "l.db"), "DATA_DIR": str(repo_root / "data_improved"),
        "BILLGUARD_AUTO_VALIDATE": "1", "AUTH_MODE": "api_key", "AZURE_KEY_VAULT_URL": "", "BILLGUARD_API_KEY": "admin",
        "BILLGUARD_AGENT_API_KEY": "agent", "OWNER_PASSWORD": "pw", "BILLGUARD_SESSION_SECRET": "test-only-session-secret",
    }.items():
        mp.setenv(name, value)
    import app.config
    importlib.reload(app.config)
    import app.main
    importlib.reload(app.main)
    with TestClient(app.main.create_app()) as c:
        yield c
    mp.undo()


def get(client, **params):
    response = client.get("/api/v1/prebill/invoices", params=params, headers=AGENT)
    assert response.status_code == 200, response.text
    return response.json()


def test_amount_sorts_numerically_not_alphabetically(client):
    amounts = [Decimal(str(i["amount"])) for i in get(client, sort_by="amount", order="asc", limit=500)["items"]]
    assert amounts == sorted(amounts) and len(amounts) == 410
    descending = [Decimal(str(i["amount"])) for i in get(client, sort_by="amount", order="desc", limit=500)["items"]]
    assert descending == sorted(amounts, reverse=True)
    assert max(amounts) > Decimal("99999")  # includes values where text sorting would differ


def test_sorting_covers_all_pages_not_just_the_current_one(client):
    everything = [i["invoice_id"] for i in get(client, sort_by="amount", order="desc", limit=500)["items"]]
    page1 = [i["invoice_id"] for i in get(client, sort_by="amount", order="desc", limit=20, offset=0)["items"]]
    page2 = [i["invoice_id"] for i in get(client, sort_by="amount", order="desc", limit=20, offset=20)["items"]]
    assert page1 + page2 == everything[:40]


def test_filters_combine(client):
    flagged_high = get(client, severity="high", limit=500)
    assert flagged_high["count"] > 0 and all(i["severity"] == "high" for i in flagged_high["items"])
    ranged = get(client, min_amount="50000", max_amount="100000", limit=500)
    assert ranged["count"] > 0 and all(50000 <= Decimal(str(i["amount"])) <= 100000 for i in ranged["items"])
    customer = ranged["items"][0]["customer_id"]
    both = get(client, min_amount="50000", max_amount="100000", customer_id=customer, limit=500)
    assert 0 < both["count"] <= ranged["count"] and {i["customer_id"] for i in both["items"]} == {customer}


def test_severity_sort_orders_by_seriousness_and_dates_sort(client):
    items = get(client, sort_by="severity", order="desc", limit=500)["items"]
    rank = {None: -1, "none": 0, "low": 1, "medium": 2, "high": 3}
    ranks = [rank[i["severity"]] for i in items]
    assert ranks == sorted(ranks, reverse=True)
    dates = [i["due_date"] for i in get(client, sort_by="due_date", limit=500)["items"]]
    assert dates == sorted(dates)


def test_default_call_is_unchanged_and_bad_input_is_rejected(client):
    default = get(client, limit=5)
    assert [i["invoice_id"] for i in default["items"]] == ["INV-0001", "INV-0002", "INV-0003", "INV-0004", "INV-0005"]
    for bad in ({"sort_by": "password"}, {"order": "sideways"}, {"severity": "extreme"}, {"min_amount": "-1"},
                {"min_amount": "10", "max_amount": "5"}):
        assert client.get("/api/v1/prebill/invoices", params=bad, headers=AGENT).status_code == 422, bad
    assert client.get("/api/v1/prebill/invoices").status_code == 401
