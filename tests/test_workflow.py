"""End-to-end tests of the LangGraph workflow, using the scripted FakeLLM."""

import pytest

from app.agent import RestaurantAgent
from app.tools.menu_tool import MenuTool
from tests.fakes import FakeLLM, understanding

C = "CUST_001"

SCRIPT = {
    "I love Indian food, medium spicy. Recommend dinner?":
        understanding("recommend", prefs={"cuisine": "Indian", "spice_level": "medium"}),
    "What do you recommend today?": understanding("recommend"),
    "I prefer mild food now": understanding("update_preferences", prefs={"spice_level": "mild"}),
    "I'd like Butter Chicken and 2 Mango Lassi":
        understanding("order", items=[{"name": "Butter Chicken", "quantity": 1},
                                      {"name": "Mango Lassi", "quantity": 2}]),
    "I'll have the Gulab Jamun": understanding("order", items=[{"name": "Gulab Jamun", "quantity": 1}]),
    "I'll have the Butter Chicken": understanding("order", items=[{"name": "Butter Chicken", "quantity": 1}]),
    "A vegan Chinese dessert please":
        understanding("recommend", filters={"cuisine": "Chinese", "dietary": "vegan", "categories": ["desserts"]}),
    "I'll have the Dragon Steak": understanding("order", items=[{"name": "Dragon Steak", "quantity": 1}]),
    "Forget everything about me": understanding("forget"),
    "hello": understanding("other"),
}


def make_agent(**llm_kwargs):
    agent = RestaurantAgent(llm=FakeLLM(SCRIPT, **llm_kwargs), menu=MenuTool())
    agent.set_memory_consent(C, True)
    return agent


@pytest.fixture
def agent():
    return make_agent()


# ---------------------------------------------------------- scenario 1: normal
def test_recommendation_pauses_for_approval(agent):
    r = agent.chat(C, "t1", "I love Indian food, medium spicy. Recommend dinner?")
    assert r.awaiting_approval and r.state["order_status"] == "pending_approval"
    assert agent.order_board.orders == []                      # nothing submitted yet
    assert all(c["cuisine"] == "Indian" and c["spice_level"] in ("mild", "medium")
               for c in r.state["candidates"])
    assert r.trace[-1] == "price_order" and "Proposed order" in r.response


def test_approved_order_is_submitted(agent):
    agent.chat(C, "t1", "I love Indian food, medium spicy. Recommend dinner?")
    r = agent.chat(C, "t1", "yes please")
    assert r.state["order_status"] == "submitted"
    assert len(agent.order_board.orders) == 1
    assert r.trace[-2:] == ["human_approval[approve]", "submit_order"]
    order_id = r.state["order_id"]
    assert agent.feedback.rateable_dishes(order_id)             # rateable after the meal
    assert agent.memory(C).get_recent_orders()[0]["order_id"] == order_id


# ---------------------------------------------------- scenario 2: memory
def test_new_thread_uses_saved_preferences(agent):
    agent.chat(C, "t1", "I love Indian food, medium spicy. Recommend dinner?")
    r = agent.chat(C, "t2", "What do you recommend today?")
    assert r.state["memory_prefs"] == {"cuisine": "Indian", "spice_level": "medium"}
    assert all(c["cuisine"] == "Indian" for c in r.state["candidates"])
    assert agent.llm.recommend_calls[-1]["preferences"] == {"cuisine": "Indian", "spice_level": "medium"}
    assert len(r.state["messages"]) == 2                        # t2 has its own history only


def test_correction_is_used_in_the_next_thread(agent):
    agent.chat(C, "t1", "I love Indian food, medium spicy. Recommend dinner?")
    r = agent.chat(C, "t2", "I prefer mild food now")
    assert "from medium to mild" in r.response
    r = agent.chat(C, "t3", "What do you recommend today?")
    assert {c["spice_level"] for c in r.state["candidates"]} == {"mild"}


def test_without_consent_preferences_apply_to_this_visit_only(agent):
    agent.set_memory_consent("GUEST", False)
    r = agent.chat("GUEST", "t1", "I love Indian food, medium spicy. Recommend dinner?")
    assert all(c["cuisine"] == "Indian" for c in r.state["candidates"])
    assert agent.memory("GUEST").get_preferences() == {}


# ------------------------------------------- scenario 3: rejection / changes
def test_rejection_does_not_submit(agent):
    agent.chat(C, "t1", "What do you recommend today?")
    r = agent.chat(C, "t1", "no, I don't want that")
    assert r.state["order_status"] == "rejected"
    assert agent.order_board.orders == []
    assert "NOT placed" in r.response
    assert r.trace[-2:] == ["human_approval[reject]", "handle_rejection"]


def test_rejected_dishes_are_excluded_in_the_same_thread_only(agent):
    first = agent.chat(C, "t1", "What do you recommend today?")
    rejected = {l["item_id"] for l in first.state["proposed_order"]}
    agent.chat(C, "t1", "no")
    again = agent.chat(C, "t1", "What do you recommend today?")
    assert rejected.isdisjoint(c["id"] for c in again.state["candidates"])
    other = agent.chat(C, "t2", "What do you recommend today?")
    assert other.state["excluded_items"] == []


def test_unavailable_dish_asks_before_replacing(agent):
    r = agent.chat(C, "t1", "I'd like Butter Chicken and 2 Mango Lassi")
    assert "check_availability[invalid]" in r.trace and r.trace[-1] == "recommend[replacement]"
    assert r.waiting_for == "replacement"                         # nothing swapped yet
    assert "Butter Chicken is sold out" in r.response and "(y/n)" in r.response
    assert r.state["proposed_order"] == [{"item_id": "B001", "quantity": 2}]
    assert agent.order_board.orders == []


def test_yes_adds_the_replacement_then_asks_for_order_approval(agent):
    r = agent.chat(C, "t1", "I'd like Butter Chicken and 2 Mango Lassi")
    offered = r.pending["offer"]["options"][0]
    r = agent.chat(C, "t1", "y")
    assert r.waiting_for == "order_approval"
    assert {"item_id": offered["id"], "quantity": 1} in r.state["proposed_order"]
    assert "M002" not in [l["item_id"] for l in r.state["proposed_order"]]
    assert f"Added {offered['name']} in place of Butter Chicken" in r.response


def test_guest_can_pick_the_second_option_by_name(agent):
    r = agent.chat(C, "t1", "I'll have the Butter Chicken")
    second = r.pending["offer"]["options"][1]
    r = agent.chat(C, "t1", second["name"].lower())
    assert r.state["proposed_order"] == [{"item_id": second["id"], "quantity": 1}]


def test_no_keeps_the_rest_of_the_order(agent):
    agent.chat(C, "t1", "I'd like Butter Chicken and 2 Mango Lassi")
    r = agent.chat(C, "t1", "n")
    assert r.waiting_for == "order_approval"
    assert r.state["proposed_order"] == [{"item_id": "B001", "quantity": 2}]
    assert "I left out Butter Chicken" in r.response


def test_no_when_nothing_else_was_ordered(agent):
    agent.chat(C, "t1", "I'll have the Butter Chicken")
    r = agent.chat(C, "t1", "no thanks")
    assert r.waiting_for is None and r.trace[-1] == "nothing_to_order"
    assert "Nothing has been ordered" in r.response and agent.order_board.orders == []


def test_dish_selling_out_during_approval_blocks_the_order(agent):
    agent.chat(C, "t1", "I'll have the Gulab Jamun")
    agent.menu.set_available("D001", False)
    r = agent.chat(C, "t1", "approve")
    assert r.state["order_status"] == "cancelled" and agent.order_board.orders == []


def test_no_match_relaxes_filters_but_never_dietary(agent):
    r = agent.chat(C, "t1", "A vegan Chinese dessert please")
    assert any(t.startswith("find_alternatives") for t in r.trace)
    assert r.state["candidates"] and all(c["vegan"] for c in r.state["candidates"])


def test_dish_not_on_menu_becomes_a_recommendation(agent):
    r = agent.chat(C, "t1", "I'll have the Dragon Steak")
    assert r.state["intent"] == "recommend"
    assert "not on our menu" in " ".join(r.state["notes"])


# ------------------------------------------------------------- guardrails
def test_invented_dish_ids_from_the_llm_are_dropped():
    agent = make_agent(recommend_ids=["FAKE01", "M001"])
    r = agent.chat(C, "t1", "What do you recommend today?")
    assert [l["item_id"] for l in r.state["proposed_order"]] == ["M001"]


def test_llm_outage_gives_a_safe_answer():
    agent = make_agent(fail=True)
    r = agent.chat(C, "t1", "What do you recommend today?")
    assert r.trace[-1] == "general_reply" and "didn't quite catch" in r.response
    assert not r.awaiting_approval


def test_forget_and_small_talk_routes(agent):
    agent.chat(C, "t1", "I love Indian food, medium spicy. Recommend dinner?")
    r = agent.chat(C, "t2", "Forget everything about me")
    assert r.trace[-1] == "forget_memory" and agent.memory(C).get_preferences() == {}
    assert agent.chat(C, "t3", "hello").trace[-1] == "general_reply"


def test_graph_has_the_expected_nodes(agent):
    nodes = set(agent.graph.get_graph().nodes) - {"__start__", "__end__"}
    assert {"load_memory", "understand_request", "update_memory", "menu_lookup",
            "check_availability", "recommend", "price_order", "human_approval",
            "submit_order", "handle_rejection"} <= nodes
