import pytest

from app.adapters.woocommerce_adapter import MockWooAdapter
from app.agents.crm_agent import CRMWorkflowAgent
from app.repositories.crm_repository import CRMRepository
from app.repositories.database import get_connection, init_db
from app.services.crm_service import CRMService


@pytest.fixture
def service():
    conn = get_connection(":memory:")
    init_db(conn)
    svc = CRMService(CRMRepository(conn), MockWooAdapter(), CRMWorkflowAgent())
    yield svc
    conn.close()


def _payload(order_id=101, email="guest@example.com", status="processing", total="1500.00"):
    return {
        "id": order_id,
        "customer_id": 0,
        "status": status,
        "total": total,
        "currency": "INR",
        "billing": {"first_name": "Priya", "last_name": "Kamat", "email": email},
        "line_items": [{"name": "Smart Plug", "quantity": 1}],
    }


def test_same_payload_twice_creates_single_draft(service):
    r1 = service.process_order_event(_payload())
    r2 = service.process_order_event(_payload())
    assert r1["draft_created"] is True
    assert r2["draft_created"] is False
    assert len(service.list_communications()) == 1


def test_cancelled_order_creates_no_draft(service):
    res = service.process_order_event(_payload(status="cancelled"))
    assert res["draft_created"] is False
    assert len(service.list_communications()) == 0


def test_transition_to_on_hold_creates_second_draft(service):
    service.process_order_event(_payload(order_id=202, status="processing"))
    r2 = service.process_order_event(_payload(order_id=202, status="on-hold"))
    assert r2["draft_created"] is True
    actions = {c["action_type"] for c in service.list_communications()}
    assert actions == {"FIRST_ORDER_WELCOME", "ON_HOLD_APOLOGY"}


def test_guest_checkout_deduplicates_email_case(service):
    service.process_order_event(_payload(order_id=301, email="Guest@Example.com"))
    service.process_order_event(_payload(order_id=302, email="guest@example.com"))
    assert len(service.list_customers()) == 1


def test_cancellation_auto_rejects_pending_draft(service):
    service.process_order_event(_payload(order_id=401, status="pending"))
    res = service.process_order_event(_payload(order_id=401, status="cancelled"))
    assert res["auto_rejected_drafts"] == 1
    comms = service.list_communications()
    assert comms[0]["status"] == "REJECTED"
    assert "Auto-rejected" in comms[0]["reasoning"]


def test_agent_failure_rolls_back_order_and_customer(service, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("Simulated agent failure")

    monkeypatch.setattr(service.agent, "decide", boom)

    with pytest.raises(RuntimeError, match="Simulated agent failure"):
        service.process_order_event(_payload(order_id=999, email="rollback@example.com"))

    assert len(service.list_orders()) == 0
    assert len(service.list_customers()) == 0
    assert len(service.list_communications()) == 0