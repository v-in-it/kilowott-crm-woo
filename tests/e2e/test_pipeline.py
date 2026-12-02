import json
import pytest
from fastapi.testclient import TestClient

from app.adapters.woocommerce_adapter import sign_woo_payload
from app.main import create_app

TEST_SECRET = "test-e2e-secret"


@pytest.fixture
def client():
    app = create_app(db_path=":memory:", webhook_secret=TEST_SECRET, seed_demo=False)
    with TestClient(app) as c:
        yield c


def _signed_headers(raw_body: bytes, topic: str = "order.created") -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-WC-Webhook-Topic": topic,
        "X-WC-Webhook-Signature": sign_woo_payload(raw_body, TEST_SECRET),
    }


def test_activation_ping_returns_200_without_creating_records(client):
    res = client.post("/webhooks/woocommerce/order", content=b"webhook_id=42")
    assert res.status_code == 200
    assert res.json()["status"] == "ignored"
    assert client.get("/orders").json() == []


def test_invalid_signature_returns_401(client):
    body = json.dumps({"id": 7001, "total": "100.00"}).encode("utf-8")
    res = client.post(
        "/webhooks/woocommerce/order",
        content=body,
        headers={
            "X-WC-Webhook-Topic": "order.created",
            "X-WC-Webhook-Signature": "bad-signature",
        },
    )
    assert res.status_code == 401


def test_signed_nan_total_returns_400_not_500(client):
    payload = {
        "id": 7002,
        "status": "processing",
        "total": "NaN",
        "billing": {"email": "nan@example.com"},
    }
    raw = json.dumps(payload).encode("utf-8")
    res = client.post(
        "/webhooks/woocommerce/order", content=raw, headers=_signed_headers(raw)
    )
    assert res.status_code == 400


def test_full_signed_webhook_to_human_approval_pipeline(client):
    payload = {
        "id": 8001,
        "customer_id": 0,
        "status": "processing",
        "total": "2499.50",
        "currency": "INR",
        "billing": {
            "first_name": "Kavya",
            "last_name": "Shenoy",
            "email": "Kavya@Example.com",
        },
        "line_items": [{"name": "Smart Plug", "quantity": 1}],
    }
    raw = json.dumps(payload).encode("utf-8")

    # 1. Signed webhook creates customer, order, and PENDING_APPROVAL draft
    r1 = client.post(
        "/webhooks/woocommerce/order", content=raw, headers=_signed_headers(raw)
    )
    assert r1.status_code == 200
    assert r1.json()["draft_created"] is True

    # 2. Duplicate delivery is idempotent
    r2 = client.post(
        "/webhooks/woocommerce/order", content=raw, headers=_signed_headers(raw)
    )
    assert r2.status_code == 200
    assert r2.json()["draft_created"] is False

    customers = client.get("/customers").json()
    assert len(customers) == 1
    assert customers[0]["total_orders"] == 1
    assert customers[0]["total_spent_minor"] == 249950

    comms = client.get("/communications?status=PENDING_APPROVAL").json()
    assert len(comms) == 1
    comm_id = comms[0]["id"]
    assert "get_customer_history" in comms[0]["tool_trace"]

    # 3. Human approves draft -> SENT (mock-outbox)
    approve = client.post(f"/communications/{comm_id}/approve")
    assert approve.status_code == 200
    assert approve.json()["communication"]["status"] == "SENT"
    assert approve.json()["delivery_mode"] == "mock-outbox"

    # 4. Double-click approve returns 409; unknown ID returns 404
    assert client.post(f"/communications/{comm_id}/approve").status_code == 409
    assert client.post("/communications/99999/approve").status_code == 404


def test_reject_then_approve_returns_409(client):
    sim = client.post("/simulate/order", json={"scenario": "first_time"})
    assert sim.status_code == 200
    comm_id = sim.json()["communication"]["id"]

    rej = client.post(f"/communications/{comm_id}/reject")
    assert rej.status_code == 200
    assert rej.json()["communication"]["status"] == "REJECTED"

    approve_after_reject = client.post(f"/communications/{comm_id}/approve")
    assert approve_after_reject.status_code == 409


def test_simulate_order_and_cancellation_auto_rejects_draft(client):
    sim1 = client.post("/simulate/order", json={"scenario": "first_time"})
    assert sim1.status_code == 200
    assert sim1.json()["draft_created"] is True

    sim_cancel = client.post("/simulate/order", json={"scenario": "cancel_latest"})
    assert sim_cancel.status_code == 200
    assert sim_cancel.json()["auto_rejected_drafts"] == 1

    comms = client.get("/communications?status=REJECTED").json()
    assert len(comms) == 1
    assert "Auto-rejected" in comms[0]["reasoning"]


def test_dashboard_serves_html(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "Kilowott WooCommerce AI CRM" in res.text