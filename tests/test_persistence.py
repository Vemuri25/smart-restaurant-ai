"""SQLite persistence: memory, conversations, orders and ratings survive a restart."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.agent import RestaurantAgent
from app.tools.menu_tool import MenuTool
from tests.fakes import FakeLLM, understanding

ROOT = Path(__file__).resolve().parent.parent
C = "CUST_001"
SCRIPT = {
    "I love Indian food, medium spicy. Recommend dinner?":
        understanding("recommend", prefs={"cuisine": "Indian", "spice_level": "medium"}),
    "What do you recommend today?": understanding("recommend"),
    "I'm done, bill please": understanding("request_bill"),
}


@pytest.fixture
def db(tmp_path):
    return tmp_path / "restaurant.db"


def open_agent(db_path):
    """A brand-new agent on the same database file = the app after a restart."""
    return RestaurantAgent(llm=FakeLLM(SCRIPT), menu=MenuTool(), db_path=db_path)


def test_memory_survives_a_restart(db):
    first = open_agent(db)
    first.set_memory_consent(C, True)
    first.chat(C, "visit-1", "I love Indian food, medium spicy. Recommend dinner?")
    first.close()

    second = open_agent(db)
    assert second.memory(C).has_consent()
    assert second.memory(C).get_preference_values() == {"cuisine": "Indian", "spice_level": "medium"}
    r = second.chat(C, "visit-2", "What do you recommend today?")
    assert r.state["memory_prefs"] == {"cuisine": "Indian", "spice_level": "medium"}
    second.close()


def test_order_waiting_for_approval_survives_a_restart(db):
    first = open_agent(db)
    first.set_memory_consent(C, True)
    r = first.chat(C, "visit-1", "I love Indian food, medium spicy. Recommend dinner?")
    assert r.waiting_for == "order_approval"
    first.close()

    second = open_agent(db)
    assert second.pending(C, "visit-1")["type"] == "order_approval"     # the question is still open
    r = second.chat(C, "visit-1", "y")
    assert r.state["order_status"] == "submitted"
    assert len(second.order_board.orders) == 1
    second.close()


def test_unpaid_order_can_be_billed_after_a_restart(db):
    first = open_agent(db)
    first.set_memory_consent(C, True)
    first.chat(C, "visit-1", "I love Indian food, medium spicy. Recommend dinner?")
    first.chat(C, "visit-1", "y")
    first.close()

    second = open_agent(db)
    assert second.has_unpaid_orders(C, "visit-1")
    second.chat(C, "visit-1", "I'm done, bill please")
    r = second.chat(C, "visit-1", "skip")
    assert "TOTAL" in r.response
    r = second.chat(C, "visit-1", "cash")
    assert r.trace[-1] == "payment[cash]" and not second.has_unpaid_orders(C, "visit-1")
    second.close()


def test_ratings_survive_and_are_reapplied_to_the_menu(db):
    first = open_agent(db)
    first.feedback.register_order("ORD-1", C, ["M010"])
    first.feedback.submit("ORD-1", {"M010": {"stars": 5}})
    rating = first.menu.get_item("M010").rating
    first.close()

    second = open_agent(db)                                            # fresh MenuTool, same database
    assert second.menu.get_item("M010").rating == rating != 4.2
    assert second.feedback.dish_score("M010")["new_reviews"] == 1
    second.close()


def test_records_are_readable_from_a_fresh_python_process(db):
    agent = open_agent(db)
    agent.set_memory_consent(C, True)
    agent.chat(C, "visit-1", "I love Indian food, medium spicy. Recommend dinner?")
    agent.close()

    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1]);"
        "from app.agent import RestaurantAgent;"
        "from app.tools.menu_tool import MenuTool;"
        "a = RestaurantAgent(llm=object(), menu=MenuTool(), db_path=sys.argv[2]);"
        "print(json.dumps(a.memory('CUST_001').get_preference_values()));"
        "a.close()"
    )
    out = subprocess.run([sys.executable, "-c", code, str(ROOT), str(db)],
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {"cuisine": "Indian", "spice_level": "medium"}


def test_in_memory_mode_keeps_nothing():
    first = RestaurantAgent(llm=FakeLLM(SCRIPT), menu=MenuTool())
    first.set_memory_consent(C, True)
    second = RestaurantAgent(llm=FakeLLM(SCRIPT), menu=MenuTool())
    assert not second.memory(C).has_consent()
