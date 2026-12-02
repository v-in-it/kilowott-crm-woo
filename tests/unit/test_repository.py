import pytest

from app.models.schemas import AgentDecision, NormalizedWooOrder
from app.repositories.crm_repository import CRMRepository
from app.repositories.database import get_connection, init_db


@pytest.fixture
def repo():
    conn = get_connection(":memory:")
    init_db(conn)
    yield CRMRepository(conn)
    conn.close()


def make_order(woo_id="WC-1", status="processing", amount=250000):
    return NormalizedWooOrder(
        woo_order_id=woo_id,
        customer_email="test@example.com",
        customer_name="Vinit",
        status=status,
        total_amount_minor=amount,
    )


def test_customer_email_is_normalized_and_deduplicated(repo):
    a = repo.upsert_customer("Test@Example.com", "Vinit")
    b = repo.upsert_customer("  test@example.com ", "Vinit")
    assert a["id"] == b["id"]
    assert len(repo.list_customers()) == 1


def test_repeated_order_event_does_not_double_count(repo):
    c = repo.upsert_customer("test@example.com", "Vinit")
    repo.upsert_order(c["id"], make_order())
    _, is_new, prev_status = repo.upsert_order(c["id"], make_order())
    stats = repo.recompute_customer_stats(c["id"])
    assert is_new is False
    assert prev_status == "processing"
    assert stats["total_orders"] == 1
    assert stats["total_spent_minor"] == 250000


def test_cancelled_orders_are_excluded_from_totals(repo):
    c = repo.upsert_customer("test@example.com", "Vinit")
    repo.upsert_order(c["id"], make_order("WC-1", amount=250000))
    repo.upsert_order(c["id"], make_order("WC-2", amount=100000))
    repo.upsert_order(c["id"], make_order("WC-2", status="cancelled", amount=100000))
    stats = repo.recompute_customer_stats(c["id"])
    assert stats["total_orders"] == 1
    assert stats["total_spent_minor"] == 250000


def test_duplicate_draft_is_blocked(repo):
    c = repo.upsert_customer("test@example.com", "Vinit")
    o, _, _ = repo.upsert_order(c["id"], make_order())
    d = AgentDecision(
        segment="FIRST_TIME",
        action_type="FIRST_ORDER_WELCOME",
        subject="Welcome",
        body="Hi",
        reasoning="First order",
    )
    assert repo.create_communication_if_not_exists(c["id"], o["id"], d) is not None
    assert repo.create_communication_if_not_exists(c["id"], o["id"], d) is None