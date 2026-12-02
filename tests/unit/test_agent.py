from datetime import datetime, timedelta, timezone
import pytest

from app.agents.crm_agent import CRMWorkflowAgent
from app.models.schemas import NormalizedWooOrder
from app.repositories.crm_repository import CRMRepository
from app.repositories.database import get_connection, init_db


@pytest.fixture
def env():
    conn = get_connection(":memory:")
    init_db(conn)
    repo = CRMRepository(conn)
    agent = CRMWorkflowAgent()
    yield repo, agent
    conn.close()


def _add_order(repo, customer_id, woo_id, amount, status="processing", days_ago=0):
    ts = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
    order, _, _ = repo.upsert_order(
        customer_id,
        NormalizedWooOrder(
            woo_order_id=woo_id,
            customer_email="buyer@example.com",
            customer_name="Rohan",
            status=status,
            total_amount_minor=amount,
            order_created_at=ts,
        ),
    )
    customer = repo.recompute_customer_stats(customer_id)
    return customer, order


def test_first_order_welcome_records_tool_trace(env):
    repo, agent = env
    c = repo.upsert_customer("buyer@example.com", "Rohan")
    c, o = _add_order(repo, c["id"], "W-1", amount=150000)
    decision = agent.decide(c, o, repo)
    assert decision.action_type == "FIRST_ORDER_WELCOME"
    assert decision.segment == "FIRST_TIME"
    assert len(decision.tool_calls) == 2


def test_repeat_buyer_discount(env):
    repo, agent = env
    c = repo.upsert_customer("buyer@example.com", "Rohan")
    _add_order(repo, c["id"], "W-1", amount=150000, days_ago=10)
    c, o = _add_order(repo, c["id"], "W-2", amount=200000, days_ago=0)
    decision = agent.decide(c, o, repo)
    assert decision.action_type == "REPEAT_DISCOUNT"
    assert decision.segment == "REPEAT"


def test_vip_by_spend_threshold(env):
    repo, agent = env
    c = repo.upsert_customer("buyer@example.com", "Rohan")
    c, o = _add_order(repo, c["id"], "W-1", amount=1000000)
    decision = agent.decide(c, o, repo)
    assert decision.action_type == "VIP_THANK_YOU"
    assert decision.segment == "VIP"


def test_welcome_back_after_90_day_gap_preserves_vip_tier(env):
    repo, agent = env
    c = repo.upsert_customer("buyer@example.com", "Rohan")
    _add_order(repo, c["id"], "W-1", amount=1200000, days_ago=120)
    c, o = _add_order(repo, c["id"], "W-2", amount=150000, days_ago=0)
    decision = agent.decide(c, o, repo)
    assert decision.action_type == "WELCOME_BACK"
    assert decision.segment == "VIP"


def test_on_hold_takes_highest_priority(env):
    repo, agent = env
    c = repo.upsert_customer("buyer@example.com", "Rohan")
    c, o = _add_order(repo, c["id"], "W-1", amount=1500000, status="on-hold")
    decision = agent.decide(c, o, repo)
    assert decision.action_type == "ON_HOLD_APOLOGY"