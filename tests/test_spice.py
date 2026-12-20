"""Menu sections (breads, ice creams, veg / non-veg) and the l / m / h spice choice per dish."""

import json

import pytest

from app.agent import RestaurantAgent
from app.presenters import format_menu, format_previous_orders
from app.tools.menu_tool import MenuTool, parse_spice
from tests.fakes import FakeLLM, understanding

BIRYANI = {"name": "Chicken Biryani", "quantity": 1}
SCRIPT = {
    "Chicken Biryani and a Mango Lassi": understanding("order", items=[BIRYANI, {"name": "Mango Lassi", "quantity": 1}]),
    "Chicken Biryani extra hot": understanding("order", items=[{**BIRYANI, "spice": "hot"}]),
    "A Butter Naan, extra hot": understanding("order", items=[{"name": "Butter Naan", "quantity": 1, "spice": "hot"}]),
    "I prefer mild food": understanding("update_preferences", prefs={"spice_level": "mild"}),
}


@pytest.fixture
def agent():
    a = RestaurantAgent(llm=FakeLLM(SCRIPT), menu=MenuTool())
    a.set_memory_consent("ASHA", True)
    return a


def ticket_line(agent, item_id):
    order = agent.order_board.orders[-1]
    return next(l for t in order["station_tickets"].values() for l in t if l["item_id"] == item_id)


# ------------------------------------------------------------------- the menu
def test_menu_has_breads_and_ice_creams():
    menu = MenuTool()
    breads = {i.name for i in menu.search(categories=["breads"])}
    assert {"Butter Naan", "Garlic Naan", "Tandoori Roti", "Laccha Paratha"} <= breads
    assert any("Ice Cream" in i.name for i in menu.search(categories=["desserts"]))


def test_menu_screen_has_the_new_sections_in_order():
    text = format_menu(MenuTool())
    titles = ["APPETIZERS", "VEG MAINS", "NON-VEG MAINS", "BREADS & NAANS",
              "DRINKS & BEVERAGES", "DESSERTS & ICE CREAMS"]
    assert [text.index(t) for t in titles] == sorted(text.index(t) for t in titles)
    veg = text[text.index("VEG MAINS"):text.index("NON-VEG MAINS")]
    assert "Palak Paneer" in veg and "Chicken Biryani" not in veg
    assert "l/m/h" in text and "NEW" in text            # adjustable marker, unrated new dish


def test_spice_adjustable_is_optional_in_menu_json(tmp_path):
    item = {"id": "X001", "name": "Test Dish", "category": "breads", "cuisine": "Indian",
            "spice_level": "mild", "vegetarian": True, "vegan": False, "price": 3.0, "rating": 0,
            "review_count": 0, "available": True, "station": "kitchen", "description": "t"}
    path = tmp_path / "menu.json"
    path.write_text(json.dumps({"restaurant": "R", "currency": "USD", "tax_rate": 0.08, "items": [item]}))
    assert MenuTool(path).get_item("X001").spice_adjustable is False
    path.write_text(json.dumps({"restaurant": "R", "currency": "USD", "tax_rate": 0.08,
                                "items": [{**item, "spice_adjustable": "yes"}]}))
    with pytest.raises(ValueError, match="spice_adjustable"):
        MenuTool(path)


@pytest.mark.parametrize("text, level", [
    ("l", "mild"), ("m", "medium"), ("h", "hot"), ("H", "hot"), ("not spicy", "mild"),
    ("low please", "mild"), ("extra hot", "hot"), ("medium", "medium"), ("", None), ("yes", None),
])
def test_parse_spice(text, level):
    assert parse_spice(text) == level


def test_spice_never_changes_the_price_and_only_applies_to_adjustable_dishes():
    menu = MenuTool()
    plain = menu.price_order([{"item_id": "M001"}, {"item_id": "N001"}])
    spicy = menu.price_order([{"item_id": "M001", "spice": "hot"}, {"item_id": "N001", "spice": "hot"}])
    assert plain["total"] == spicy["total"]
    assert [l["spice"] for l in spicy["lines"]] == ["hot", None]      # naan can't be made hot


# ------------------------------------------------------------- the workflow
def test_only_adjustable_dishes_are_offered_a_spice_choice(agent):
    r = agent.chat("ASHA", "v1", "Chicken Biryani and a Mango Lassi")
    options = r.pending["spice_options"]
    assert options == [{"item_id": "M001", "name": "Chicken Biryani", "default": "medium",
                        "why": "chef's standard"}]
    assert "Chicken Biryani · medium spice" in r.response and "Mango Lassi ·" not in r.response


def test_chosen_spice_reaches_the_kitchen_ticket_and_private_history(agent):
    agent.chat("ASHA", "v1", "Chicken Biryani and a Mango Lassi")
    r = agent.answer_approval("ASHA", "v1", {"decision": "approve", "feedback": "y", "spice": {"M001": "h"}})
    assert r.trace[-1] == "submit_order" and "Chicken Biryani · hot spice" in r.response
    assert ticket_line(agent, "M001")["spice"] == "hot"
    assert ticket_line(agent, "B001")["spice"] is None
    page, _ = agent.previous_orders("ASHA")
    assert {"item_id": "M001", "name": "Chicken Biryani", "quantity": 1, "spice": "hot"} in page[0]["lines"]
    assert "Chicken Biryani (hot)" in format_previous_orders(page, 1, 0)


def test_plain_yes_keeps_the_default(agent):
    agent.chat("ASHA", "v1", "Chicken Biryani and a Mango Lassi")
    agent.chat("ASHA", "v1", "y")
    assert ticket_line(agent, "M001")["spice"] == "medium"


def test_spice_said_with_the_yes(agent):
    agent.chat("ASHA", "v1", "Chicken Biryani and a Mango Lassi")
    agent.chat("ASHA", "v1", "yes, make it mild")
    assert ticket_line(agent, "M001")["spice"] == "mild"


def test_spice_said_in_the_order_is_not_asked_again(agent):
    r = agent.chat("ASHA", "v1", "Chicken Biryani extra hot")
    assert r.pending["spice_options"] == []
    agent.chat("ASHA", "v1", "y")
    assert ticket_line(agent, "M001")["spice"] == "hot"


def test_spice_words_are_ignored_for_dishes_that_cannot_change(agent):
    r = agent.chat("ASHA", "v1", "A Butter Naan, extra hot")
    assert r.pending["spice_options"] == [] and r.pending["bill"]["lines"][0]["spice"] is None


def test_next_visit_defaults_to_the_guests_last_choice(agent):
    agent.chat("ASHA", "v1", "Chicken Biryani and a Mango Lassi")
    agent.answer_approval("ASHA", "v1", {"decision": "approve", "spice": {"M001": "h"}})
    r = agent.chat("ASHA", "v2", "Chicken Biryani and a Mango Lassi")
    assert r.pending["spice_options"][0] == {"item_id": "M001", "name": "Chicken Biryani",
                                             "default": "hot", "why": "your last choice"}


def test_without_consent_there_is_no_remembered_spice(agent):
    agent.set_memory_consent("BEN", False)
    agent.chat("BEN", "v1", "Chicken Biryani and a Mango Lassi")
    agent.answer_approval("BEN", "v1", {"decision": "approve", "spice": {"M001": "h"}})
    r = agent.chat("BEN", "v2", "Chicken Biryani and a Mango Lassi")
    assert r.pending["spice_options"][0]["why"] == "chef's standard"


def test_heads_up_when_a_mild_guest_chooses_hot(agent):
    agent.chat("ASHA", "v1", "I prefer mild food")
    agent.chat("ASHA", "v1", "Chicken Biryani and a Mango Lassi")
    r = agent.answer_approval("ASHA", "v1", {"decision": "approve", "spice": {"M001": "h"}})
    assert "you usually prefer mild" in r.response


def test_terminal_spice_form(monkeypatch):
    from app.main import spice_form
    answers = iter(["x", "h", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    options = [{"item_id": "M001", "name": "Chicken Biryani", "default": "medium", "why": "chef's standard"},
               {"item_id": "M004", "name": "Lamb Vindaloo", "default": "hot", "why": "chef's standard"}]
    assert spice_form(options) == {"M001": "h"}          # "x" is re-asked, Enter keeps the default
