"""Tests for the cross-thread memory manager."""

import json

import pytest
from langgraph.store.memory import InMemoryStore

from app.memory import MemoryManager, detect_sensitive
from app.tools.menu_tool import MenuTool

CUISINES = MenuTool().cuisines()


@pytest.fixture
def store():
    return InMemoryStore()


@pytest.fixture
def mm(store):
    manager = MemoryManager(store, "CUST_001", CUISINES)
    manager.set_consent(True)
    return manager


def test_two_preferences_are_saved(mm):
    report = mm.apply_updates({"cuisine": "indian", "spice_level": "medium"}, "", "thread_001")
    assert len(report["saved"]) == 2
    assert mm.get_preference_values() == {"cuisine": "Indian", "spice_level": "medium"}


def test_memory_is_shared_across_threads(store, mm):
    mm.apply_updates({"cuisine": "Indian", "spice_level": "medium"}, "", "thread_001")
    # A brand-new manager, as a new conversation would create, reads the same store.
    later = MemoryManager(store, "CUST_001", CUISINES)
    assert later.get_preference_values() == {"cuisine": "Indian", "spice_level": "medium"}
    assert later.get_preferences()["cuisine"]["source_thread"] == "thread_001"


def test_customers_do_not_see_each_others_memory(store, mm):
    mm.apply_updates({"cuisine": "Indian"}, "", "thread_001")
    other = MemoryManager(store, "CUST_002", CUISINES)
    assert other.get_preference_values() == {}


def test_correction_replaces_value_and_keeps_history(mm):
    mm.apply_updates({"spice_level": "medium"}, "", "thread_001")
    report = mm.apply_updates({"spice_level": "mild"}, "", "thread_003")
    assert report["corrected"] == [{"field": "spice_level", "old": "medium", "new": "mild"}]
    record = mm.get_preferences()["spice_level"]
    assert record["value"] == "mild"
    assert record["history"][0]["value"] == "medium"
    assert record["history"][0]["set_in_thread"] == "thread_001"


def test_repeating_a_preference_changes_nothing(mm):
    mm.apply_updates({"cuisine": "Indian"}, "", "thread_001")
    report = mm.apply_updates({"cuisine": "indian"}, "", "thread_002")
    assert report["unchanged"] and not report["corrected"]


def test_synonyms_are_normalised(mm):
    mm.apply_updates({"spice_level": "spicy", "dietary": "veg"}, "", "thread_001")
    assert mm.get_preference_values() == {"spice_level": "hot", "dietary": "vegetarian"}


def test_invalid_and_unknown_fields_are_rejected(mm):
    report = mm.apply_updates(
        {"cuisine": "Martian", "spice_level": "nuclear", "home_address": "1 Main St"}, "", "thread_001")
    assert len(report["rejected"]) == 3
    assert mm.get_preferences() == {}


def test_sensitive_details_are_detected_and_never_stored(store, mm):
    message = "I like Italian food. Card 4111 1111 1111 1111, phone 312-555-0199, I'm allergic to nuts"
    report = mm.apply_updates({"cuisine": "Italian"}, message, "thread_001")
    assert set(report["sensitive_discarded"]) == {"payment card", "phone", "health"}
    everything = json.dumps([i.value for i in store.search(("customers",), limit=100)])
    assert "4111" not in everything and "555-0199" not in everything and "allergic" not in everything
    assert mm.get_preference_values() == {"cuisine": "Italian"}


def test_detect_sensitive_ignores_normal_text():
    assert detect_sensitive("I would like 2 mango lassi and a biryani") == []


def test_no_consent_means_nothing_is_stored(store):
    guest = MemoryManager(store, "GUEST", CUISINES)
    report = guest.apply_updates({"dietary": "vegan"}, "", "thread_001")
    assert report["skipped_no_consent"] is True
    assert guest.get_preferences() == {}
    assert guest.record_order("ORD-1", ["Kulfi"], "thread_001") is False


def test_order_history_keeps_no_payment_details(mm):
    mm.record_order("ORD-1", ["Chicken Biryani", "Mango Lassi"], "thread_001", total=22.66)
    order = mm.get_recent_orders()[0]
    assert order["dishes"] == ["Chicken Biryani", "Mango Lassi"]
    assert set(order) == {"order_id", "dishes", "lines", "total", "created_at", "created_ns", "source_thread"}


def test_forget_all_deletes_everything_and_turns_memory_off(mm):
    mm.apply_updates({"cuisine": "Indian", "spice_level": "medium"}, "", "thread_001")
    mm.record_order("ORD-1", ["Kulfi"], "thread_001")
    assert mm.forget_all() == 3
    assert mm.get_preferences() == {} and mm.get_recent_orders() == []
    assert mm.has_consent() is False