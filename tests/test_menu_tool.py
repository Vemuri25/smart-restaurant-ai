"""Tests for the menu lookup tool."""

import json

import pytest

from app.tools.menu_tool import MenuTool, spice_levels_up_to


@pytest.fixture
def menu():
    return MenuTool()


def test_menu_loads(menu):
    assert menu.restaurant == "Smart Restaurant"
    assert len(menu.all_items()) >= 20            # grows when dishes are added
    assert "Indian" in menu.cuisines()


def test_spice_levels_up_to():
    assert spice_levels_up_to("mild") == ["mild"]
    assert spice_levels_up_to("medium") == ["mild", "medium"]
    assert spice_levels_up_to("hot") == ["mild", "medium", "hot"]
    assert spice_levels_up_to(None) is None


def test_search_by_cuisine_and_spice(menu):
    results = menu.search(cuisine="Indian", max_spice="medium")
    assert results, "expected some Indian mild/medium dishes"
    assert all(r.cuisine == "Indian" and r.spice_level in ("mild", "medium") for r in results)
    assert results[0].name == "Chicken Biryani"        # highest rated available


def test_search_hides_unavailable_dishes(menu):
    names = [r.name for r in menu.search(cuisine="Indian")]
    assert "Butter Chicken" not in names                 # sold out in menu.json
    assert "Butter Chicken" in [r.name for r in menu.search(cuisine="Indian", only_available=False)]


def test_search_dietary_and_category(menu):
    vegan_mains = menu.search(vegan=True, categories=["main_course"])
    assert vegan_mains and all(r.vegan and r.category == "main_course" for r in vegan_mains)


def test_search_excludes_ids(menu):
    results = menu.search(cuisine="Indian", exclude_ids=["M001"])
    assert "M001" not in [r.id for r in results]


def test_find_by_name_is_case_insensitive(menu):
    assert menu.find_by_name("  mango LASSI ").id == "B001"
    assert menu.find_by_name("Golden Dragon Steak") is None


def test_kitchen_can_mark_dish_sold_out(menu):
    menu.set_available("M001", False)
    assert menu.get_item("M001").available is False
    assert "M001" not in [r.id for r in menu.search(cuisine="Indian")]


def test_bill_is_calculated_by_code(menu):
    bill = menu.price_order([{"item_id": "M001", "quantity": 2}, {"item_id": "B001", "quantity": 1}])
    assert bill["subtotal"] == 36.97            # 15.99 * 2 + 4.99
    assert bill["tax"] == 2.96                  # 8% of 36.97, rounded
    assert bill["total"] == 39.93


def test_bill_rejects_unknown_items(menu):
    with pytest.raises(ValueError):
        menu.price_order([{"item_id": "FAKE01", "quantity": 1}])


GOOD_ITEM = {"id": "X001", "name": "Test Dish", "category": "main_course", "cuisine": "Indian",
             "spice_level": "mild", "vegetarian": True, "vegan": False, "price": 9.99, "rating": 4.0,
             "review_count": 1, "available": True, "station": "kitchen", "description": "A test dish."}


def write_menu(tmp_path, items):
    path = tmp_path / "menu.json"
    path.write_text(json.dumps({"restaurant": "T", "currency": "USD", "tax_rate": 0.08, "items": items}))
    return path


def test_valid_custom_menu_loads(tmp_path):
    assert MenuTool(write_menu(tmp_path, [GOOD_ITEM])).get_item("X001").name == "Test Dish"


@pytest.mark.parametrize("change, error", [
    ({"spice_level": "extreme"}, "spice_level"),
    ({"category": "snacks"}, "category"),
    ({"station": "grill"}, "station"),
    ({"price": -1}, "price"),
    ({"vegetarian": "yes"}, "true or false"),
    ({"vegetarian": False, "vegan": True}, "vegan"),
    ({"calories": 500}, "unknown field"),
])
def test_bad_menu_items_give_clear_errors(tmp_path, change, error):
    with pytest.raises(ValueError, match=error):
        MenuTool(write_menu(tmp_path, [{**GOOD_ITEM, **change}]))


def test_missing_field_gives_clear_error(tmp_path):
    item = {k: v for k, v in GOOD_ITEM.items() if k != "price"}
    with pytest.raises(ValueError, match="missing field"):
        MenuTool(write_menu(tmp_path, [item]))


def test_duplicate_ids_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="duplicate id"):
        MenuTool(write_menu(tmp_path, [GOOD_ITEM, {**GOOD_ITEM, "name": "Other"}]))
