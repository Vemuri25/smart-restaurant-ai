"""The Menu agent (manager side) and how the Waiter agent uses what it publishes."""

import pytest
from langgraph.store.memory import InMemoryStore

from app.access import AccessDenied, Principal, ScopedStore
from app.agent import RestaurantAgent
from app.manager_agent import ManagerAgent
from app.staff import NotAllowed, StaffSession
from app.tools.menu_tool import MenuTool
from app.tools.specials_board import SpecialsBoard, window_bounds
from app.workflows.manager_graph import NS_DRAFTS
from tests.fakes import FakeLLM, FakeMenuLLM, special, understanding

SATURDAY_7PM, MONDAY_NOON, THURSDAY = "2026-12-26 19:00", "2026-12-28 12:00", "2026-12-24 12:00"
KEEMA = special("Mutton Keema", price=18.99, portions=20, vegetarian=False, spice_level="medium",
                spice_adjustable=True, cuisine="Indian", description="Minced mutton with peas.")
NOTES = {
    "weekend": {"action": "add", "window": "weekend", "specials": [KEEMA]},
    "two dishes, details missing": {"action": "add", "window": "weekend", "specials": [
        special("Goan Fish Curry", price=21.5, vegetarian=False, spice_level="hot"),
        special("Paneer Lababdar")]},
    "no window": {"action": "add", "specials": [KEEMA]},
    "clash": {"action": "add", "window": "tonight", "specials": [{**KEEMA, "name": "Chicken Biryani"}]},
    "two portions": {"action": "add", "window": "tonight", "specials": [{**KEEMA, "portions": 2}]},
    "keema is 17.99": {"action": "correct", "target": "Mutton Keema",
                       "specials": [special("Mutton Keema", price=17.99)]},
    "remove the keema": {"action": "withdraw", "target": "Mutton Keema", "specials": []},
    "change the lobster": {"action": "correct", "target": "Lobster", "specials": [special("Lobster", price=9)]},
    "hello": {"action": "other", "specials": []},
}
HEAD = StaffSession("priya", "Priya Rao", "team_head")      # signed-in team head
GUEST = {"One Mutton Keema please": understanding("order", items=[{"name": "Mutton Keema", "quantity": 1}]),
         "Two Mutton Keema please": understanding("order", items=[{"name": "Mutton Keema", "quantity": 2}])}


@pytest.fixture
def restaurant():
    """One shared database: the manager's Menu agent and the guests' Waiter agent."""
    store = InMemoryStore()
    manager = ManagerAgent(HEAD, llm=FakeMenuLLM(NOTES), menu=MenuTool(), store=store)
    waiter = RestaurantAgent(llm=FakeLLM(GUEST), menu=MenuTool(), store=store)
    manager.clock.set(SATURDAY_7PM)
    waiter.set_memory_consent("ASHA", True)
    return manager, waiter


def publish(manager, note, *answers):
    s = manager.new_session()
    r = manager.send(s, note)
    for a in answers:
        r = manager.send(s, a)
    return r


# ------------------------------------------------- the collaborative task
def test_manager_note_becomes_a_special_the_guest_can_order(restaurant):
    manager, waiter = restaurant
    s = manager.new_session()
    r = manager.send(s, "weekend")
    assert r.waiting_for == "manager_approval" and "NEW      Mutton Keema · $18.99 · non-veg" in r.response
    assert "Mutton Keema" not in waiter.menu_text()          # not visible before approval
    r = manager.send(s, "y")
    assert r.trace[-1] == "publish" and "SP001 v1  Mutton Keema  [active]" in r.response
    assert manager.board.get("SP001")["approved_by"] == "priya (team_head)"      # who approved it

    # the Waiter agent reads the shared board: the guest sees and orders the special
    assert "⭐ WEEKEND SPECIALS" in waiter.welcome("ASHA") and "Mutton Keema" in waiter.menu_text()
    waiter.chat("ASHA", "v1", "One Mutton Keema please")
    done = waiter.chat("ASHA", "v1", "y")
    assert done.trace[-1] == "submit_order" and "Mutton Keema" in done.response
    assert manager.board.sold("SP001") == 1


def test_menu_agent_asks_for_missing_details_and_never_guesses(restaurant):
    manager, _ = restaurant
    s = manager.new_session()
    r = manager.send(s, "two dishes, details missing")
    assert r.waiting_for == "missing_info" and "How many portions of Goan Fish Curry" in r.response
    r = manager.send(s, "about a dozen")                     # not a number: asked again
    assert "Please type a number" in r.response
    for answer, expected_next in [("12", "price of Paneer Lababdar"), ("16.50", "portions of Paneer Lababdar"),
                                  ("unlimited", "Is Paneer Lababdar vegetarian"),
                                  ("y", "How spicy is Paneer Lababdar")]:
        r = manager.send(s, answer)
        assert expected_next in r.response
    r = manager.send(s, "m")
    assert r.waiting_for == "manager_approval"
    assert "Goan Fish Curry · $21.50 · non-veg · hot · 12 portions" in r.response
    assert "Paneer Lababdar · $16.50 · veg · medium · unlimited portions" in r.response


def test_window_is_asked_when_the_note_has_none(restaurant):
    manager, _ = restaurant
    s = manager.new_session()
    assert "When should these specials be on the menu" in manager.send(s, "no window").response
    assert "Please type one of" in manager.send(s, "sometime").response
    assert manager.send(s, "tonight").waiting_for == "manager_approval"


def test_special_cannot_reuse_a_regular_dish_name(restaurant):
    manager, _ = restaurant
    s = manager.new_session()
    assert "'Chicken Biryani' is already a regular dish" in manager.send(s, "clash").response
    r = manager.send(s, "Hyderabadi Dum Biryani")
    assert r.waiting_for == "manager_approval" and "Hyderabadi Dum Biryani" in r.response


def test_no_means_nothing_is_published_and_the_draft_is_gone(restaurant):
    manager, waiter = restaurant
    r = publish(manager, "weekend", "n")
    assert r.trace[-1] == "discard" and manager.board.all() == []
    assert list(manager.store.search(NS_DRAFTS)) == []
    assert "Mutton Keema" not in waiter.menu_text()


def test_unclear_note_and_llm_outage_publish_nothing(restaurant):
    manager, _ = restaurant
    assert "I can add specials" in publish(manager, "hello").response
    broken = ManagerAgent(HEAD, llm=FakeMenuLLM(NOTES, fail=True), menu=MenuTool(), store=InMemoryStore())
    assert "couldn't read that note" in publish(broken, "weekend").response
    assert broken.board.all() == []


# ------------------------------------------------------ sharing policy
def test_drafts_are_private_to_the_manager(restaurant):
    manager, _ = restaurant
    s = manager.new_session()
    manager.send(s, "weekend")                                # waiting for approval
    with pytest.raises(AccessDenied):
        ScopedStore(manager.store, Principal.guest("ASHA")).search(NS_DRAFTS)
    with pytest.raises(AccessDenied):
        ScopedStore(manager.store, Principal.waiter()).search(NS_DRAFTS)


def test_only_the_manager_can_write_specials(restaurant):
    manager, waiter = restaurant
    for who in (Principal.guest("ASHA"), Principal.waiter()):
        board = SpecialsBoard(ScopedStore(manager.store, who), manager.clock)
        with pytest.raises(AccessDenied):
            board.publish(KEEMA, "tonight", who.user_id)
    with pytest.raises(AccessDenied):
        waiter.clock.set(MONDAY_NOON)                         # nor change the clock


@pytest.mark.parametrize("role", ["waiter", "chef", "cashier"])
def test_only_a_manager_or_team_head_can_open_the_menu_agent(role):
    with pytest.raises(NotAllowed):
        ManagerAgent(StaffSession("sam", "Sam", role), llm=FakeMenuLLM(NOTES), store=InMemoryStore())
    with pytest.raises(NotAllowed):
        ManagerAgent(None, llm=FakeMenuLLM(NOTES), store=InMemoryStore())


def test_correction_is_a_new_version_with_history(restaurant):
    manager, waiter = restaurant
    publish(manager, "weekend", "y")
    r = publish(manager, "keema is 17.99")
    assert "UPDATE   Mutton Keema (SP001 v1 → v2): price 18.99 → 17.99" in r.state["preview"]
    publish(manager, "keema is 17.99", "y")
    record = manager.board.get("SP001")
    assert record["version"] == 2 and record["price"] == 17.99
    assert record["history"][0]["changes"]["price"] == {"old": 18.99, "new": 17.99}
    assert "17.99" in waiter.menu_text() and "18.99" not in waiter.menu_text()
    assert "price: 18.99 → 17.99  (by priya (team_head)" in manager.history_text("Mutton Keema")


def test_correcting_an_unknown_special_is_refused(restaurant):
    manager, _ = restaurant
    assert "no current special called 'Lobster'" in publish(manager, "change the lobster").response


def test_guest_keeps_the_price_they_were_shown(restaurant):
    manager, waiter = restaurant
    publish(manager, "weekend", "y")
    waiter.chat("ASHA", "v1", "One Mutton Keema please")      # shown at 18.99
    publish(manager, "keema is 17.99", "y")                   # manager lowers the price meanwhile
    done = waiter.chat("ASHA", "v1", "y")
    assert done.trace[-1] == "submit_order"
    assert waiter.order_board.orders[-1]["bill"]["lines"][0]["unit_price"] == 18.99


def test_withdrawn_special_disappears_and_blocks_a_pending_order(restaurant):
    manager, waiter = restaurant
    publish(manager, "weekend", "y")
    waiter.chat("ASHA", "v1", "One Mutton Keema please")
    r = publish(manager, "remove the keema", "y")
    assert "[withdrawn]" in r.response
    assert "Mutton Keema" not in waiter.menu_text()
    done = waiter.chat("ASHA", "v1", "y")
    assert done.trace[-1] == "submit_order[blocked]" and "no longer available" in done.response


def test_specials_only_show_inside_their_window(restaurant):
    manager, waiter = restaurant
    publish(manager, "weekend", "y")
    manager.clock.set(MONDAY_NOON)
    assert manager.board.status(manager.board.get("SP001")) == "expired"
    assert "Mutton Keema" not in waiter.menu_text()
    manager.clock.set(SATURDAY_7PM)
    assert "Mutton Keema" in waiter.menu_text()


def test_weekend_window_is_friday_evening_to_sunday_night():
    from datetime import datetime
    start, end = window_bounds("weekend", datetime(2026, 12, 24, 12))          # a Thursday
    assert (start, end) == (datetime(2026, 12, 25, 17), datetime(2026, 12, 27, 23, 59, 59))
    assert window_bounds("weekend", datetime(2026, 12, 27, 10))[0] == start      # Sunday: same weekend


def test_portions_count_down_to_sold_out(restaurant):
    manager, waiter = restaurant
    publish(manager, "two portions", "y")
    assert "only 2 left" in waiter.menu_text()
    waiter.chat("ASHA", "v1", "Two Mutton Keema please")
    waiter.chat("ASHA", "v1", "y")
    assert manager.board.status(manager.board.get("SP001")) == "sold_out"
    assert "SOLD OUT" in waiter.menu_text()


def test_cannot_order_more_portions_than_are_left(restaurant):
    manager, waiter = restaurant
    publish(manager, "two portions", "y")
    waiter.chat("BEN", "b1", "One Mutton Keema please")      # Ben is deciding...
    waiter.chat("ASHA", "v1", "Two Mutton Keema please")
    waiter.chat("ASHA", "v1", "y")                            # ...Asha takes the last two
    done = waiter.chat("BEN", "b1", "y")
    assert done.trace[-1] == "submit_order[blocked]"


def test_specials_survive_a_restart(tmp_path):
    db = tmp_path / "r.db"
    manager = ManagerAgent(HEAD, llm=FakeMenuLLM(NOTES), menu=MenuTool(), db_path=db)
    manager.clock.set(SATURDAY_7PM)
    publish(manager, "weekend", "y")
    manager.close()
    waiter = RestaurantAgent(llm=FakeLLM(GUEST), menu=MenuTool(), db_path=db)   # a fresh process
    assert "Mutton Keema" in waiter.menu_text()
    waiter.close()
