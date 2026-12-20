"""Tests for the dining session: welcome screen, browsing the menu, feedback, bill and payment."""

import pytest

from app.agent import RestaurantAgent
from app.tools.menu_tool import MenuTool
from tests.fakes import FakeLLM, understanding

C = "CUST_001"
SCRIPT = {
    "I love Indian food, medium spicy. Recommend dinner?":
        understanding("recommend", prefs={"cuisine": "Indian", "spice_level": "medium"}),
    "show me the menu": understanding("browse_menu"),
    "what desserts do you have?": understanding("browse_menu", filters={"categories": ["desserts"]}),
    "I'm done, bill please": understanding("request_bill"),
    "I'll have the Gulab Jamun": understanding("order", items=[{"name": "Gulab Jamun", "quantity": 1}]),
}


@pytest.fixture
def agent():
    a = RestaurantAgent(llm=FakeLLM(SCRIPT), menu=MenuTool())
    a.set_memory_consent(C, True)
    return a


def order_and_eat(agent, thread="t1"):
    agent.chat(C, thread, "I love Indian food, medium spicy. Recommend dinner?")
    return agent.chat(C, thread, "yes")


# --------------------------------------------------------------- welcome
def test_welcome_shows_top_dishes_for_a_new_guest(agent):
    text = agent.welcome("NEW_GUEST", table="12")
    assert "Table 12" in text and "Top dishes tonight" in text
    assert "Picked for you" not in text                      # no history yet
    assert "[1] Menu" in text and "[2] Call waiter" in text


def test_welcome_back_shows_personal_picks(agent):
    order_and_eat(agent)
    text = agent.welcome(C, table="12")
    assert "Welcome back" in text and "Picked for you (medium, Indian)" in text


# ----------------------------------------------------------- browse menu
def test_browse_button_shows_full_menu_without_llm(agent):
    r = agent.chat(C, "t1", "Browse menu", intent="browse_menu")
    assert r.trace == ["load_memory", "understand_request[button:browse_menu]", "update_memory", "show_menu"]
    for title in ("APPETIZERS", "VEG MAINS", "NON-VEG MAINS", "BREADS & NAANS",
                  "DRINKS & BEVERAGES", "DESSERTS & ICE CREAMS"):
        assert title in r.response
    assert "Butter Chicken" in r.response and "SOLD OUT" in r.response


def test_browse_in_words_can_filter_by_course(agent):
    r = agent.chat(C, "t1", "what desserts do you have?")
    assert "DESSERTS" in r.response and "MAINS" not in r.response
    assert agent.order_board.orders == []                    # browsing never orders


# ------------------------------------------------- feedback before the bill
def test_bill_request_pauses_for_feedback(agent):
    order_and_eat(agent)
    r = agent.chat(C, "t1", "I'm done, bill please")
    assert r.waiting_for == "feedback"
    assert {d["name"] for d in r.pending["dishes"]} >= {"Chicken Biryani"}


def test_submitted_feedback_updates_ratings_then_shows_bill(agent):
    order_and_eat(agent)
    r = agent.chat(C, "t1", "I'm done, bill please")
    dish_ids = [d["id"] for d in r.pending["dishes"]]
    before = agent.menu.get_item(dish_ids[0]).review_count
    r = agent.submit_feedback(C, "t1", {dish_ids[0]: {"stars": 5, "comment": "Superb", "photo": "dish.jpg"},
                                        dish_ids[1]: {"stars": 2, "comment": "Too salty"}},
                              overall={"stars": 4})
    assert r.waiting_for == "payment" and r.trace[-2:] == ["collect_feedback[submitted]", "billing"]
    assert "Thank you for your feedback" in r.response and "TOTAL" in r.response
    assert "'cash'" in r.response and "'online'" in r.response
    assert agent.menu.get_item(dish_ids[0]).review_count == before + 1
    assert agent.feedback.experience_summary()["overall_average"] == 4.0


def test_low_ratings_are_accepted_in_the_flow(agent):
    order_and_eat(agent)
    r = agent.chat(C, "t1", "I'm done, bill please")
    first = r.pending["dishes"][0]["id"]
    agent.submit_feedback(C, "t1", {first: {"stars": 1, "comment": "Cold"}})
    assert agent.feedback.dish_reviews(first)[0]["stars"] == 1


def test_skip_goes_straight_to_the_bill(agent):
    order_and_eat(agent)
    agent.chat(C, "t1", "I'm done, bill please")
    r = agent.chat(C, "t1", "skip")
    assert r.trace[-2:] == ["collect_feedback[skipped]", "billing"] and "TOTAL" in r.response
    assert agent.feedback.experience_summary()["feedback_skipped"] == 1


def test_bill_button_works_without_llm_and_without_orders(agent):
    r = agent.chat(C, "t1", "Bill please", intent="request_bill")
    assert "haven't placed an order" in r.response and r.waiting_for is None


def test_bill_covers_every_order_in_the_session(agent):
    order_and_eat(agent)
    agent.chat(C, "t1", "I'll have the Gulab Jamun")
    agent.chat(C, "t1", "yes")
    agent.chat(C, "t1", "I'm done, bill please")
    r = agent.chat(C, "t1", "skip")
    expected = round(sum(o["bill"]["total"] for o in agent.order_board.orders), 2)
    assert f"${expected:>7.2f}" in r.response
    state = agent.graph.get_state(agent._config(C, "t1")).values
    assert len(state["thread_orders"]) == 2


def test_typing_during_feedback_asks_for_the_form(agent):
    order_and_eat(agent)
    agent.chat(C, "t1", "I'm done, bill please")
    r = agent.chat(C, "t1", "it was nice")
    assert r.waiting_for == "feedback" and "skip" in r.response


def test_bill_button_appears_only_after_an_order(agent):
    from app.presenters import shortcuts
    assert "[4]" not in shortcuts(bool(agent.session_orders(C, "t1")))
    order_and_eat(agent)
    assert "[4] I'm done, bill please" in shortcuts(bool(agent.session_orders(C, "t1")))
    assert "[4]" not in agent.welcome(C)                     # welcome screen is before any order


def test_after_ordering_the_guest_is_asked_what_next(agent):
    from app.presenters import shortcuts
    r = order_and_eat(agent)
    assert "anything else, or are you all set?" in r.response
    menu = shortcuts(True)
    assert "[1] Order more" in menu and "[2] Call waiter" in menu and "[5] That's all for now" in menu


# ---------------------------------------------------------------- payment
def go_to_payment(agent):
    order_and_eat(agent)
    agent.chat(C, "t1", "I'm done, bill please")
    return agent.chat(C, "t1", "skip")


def test_cash_payment_calls_a_waiter_and_closes_the_bill(agent):
    r = go_to_payment(agent)
    assert r.waiting_for == "payment"
    r = agent.chat(C, "t1", "cash")
    assert r.waiting_for is None and r.trace[-1] == "payment[cash]"
    assert "waiter is on the way" in r.response
    assert agent.order_board.orders[0]["payment"] == "cash_requested"
    assert not agent.has_unpaid_orders(C, "t1")


def test_online_payment_gives_a_receipt(agent):
    go_to_payment(agent)
    r = agent.chat(C, "t1", "I'll pay online with my card")
    assert r.trace[-1] == "payment[online]" and "Receipt PAY-" in r.response
    assert agent.order_board.orders[0]["payment"] == "online"


def test_unclear_payment_answer_asks_again(agent):
    go_to_payment(agent)
    r = agent.chat(C, "t1", "hmm what?")
    assert r.waiting_for == "payment" and "Please type 'online' or 'cash'" in r.response
    r = agent.chat(C, "t1", "cash")
    assert r.trace[-1] == "payment[cash]"


def test_after_paying_the_bill_is_settled(agent):
    from app.presenters import shortcuts
    go_to_payment(agent)
    agent.chat(C, "t1", "cash")
    r = agent.chat(C, "t1", "Bill please", intent="request_bill")
    assert "already settled" in r.response
    assert "[4]" not in shortcuts(agent.has_unpaid_orders(C, "t1"))
    assert shortcuts(True, "payment") == "Type: online   or   cash"



def test_approval_question_uses_y_n(agent):
    from app.presenters import shortcuts
    r = agent.chat(C, "t1", "I love Indian food, medium spicy. Recommend dinner?")
    assert r.response.endswith("Shall I place this order? (y/n)")
    assert shortcuts(False, r.waiting_for) == "Type: y (place the order)   or   n (change it)"
    assert agent.chat(C, "t1", "y").state["order_status"] == "submitted"


def test_n_rejects_and_brings_back_the_buttons(agent):
    from app.presenters import shortcuts
    agent.chat(C, "t2", "I love Indian food, medium spicy. Recommend dinner?")
    r = agent.chat(C, "t2", "n")
    assert r.state["order_status"] == "rejected" and r.waiting_for is None
    assert shortcuts(agent.has_unpaid_orders(C, "t2"), r.waiting_for).startswith("[1] Menu")
