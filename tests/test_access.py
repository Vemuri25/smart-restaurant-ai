"""Identities and access control: private memory per guest, shared memory for everyone."""

import pytest
from langgraph.store.memory import InMemoryStore

from app.access import AccessDenied, Principal, ScopedStore, can_read, can_write
from app.agent import RestaurantAgent
from app.tools.menu_tool import MenuTool
from tests.fakes import FakeLLM, understanding

SCRIPT = {
    "I'll have the Chicken Biryani": understanding("order", items=[{"name": "Chicken Biryani", "quantity": 1}]),
    "I'll have the Palak Paneer": understanding("order", items=[{"name": "Palak Paneer", "quantity": 1}]),
    "I love Indian food, medium spicy. Recommend dinner?":
        understanding("recommend", prefs={"cuisine": "Indian", "spice_level": "medium"}),
}
ASHA, BEN, MANAGER = Principal.guest("asha"), Principal.guest("ben"), Principal.manager()


@pytest.fixture
def agent():
    a = RestaurantAgent(llm=FakeLLM(SCRIPT), menu=MenuTool())
    a.set_memory_consent("ASHA", True)
    a.set_memory_consent("BEN", True)
    return a


def order(agent, guest, thread, message):
    agent.chat(guest, thread, message)
    return agent.chat(guest, thread, "y")


# --------------------------------------------------------------- the policy
def test_policy_table():
    assert can_read(ASHA, ("customers", "ASHA", "orders"))
    assert not can_read(ASHA, ("customers", "BEN", "orders"))
    assert not can_read(MANAGER, ("customers", "ASHA", "orders"))      # manager never sees guest data
    assert not can_read(ASHA, ("manager", "drafts"))
    assert can_read(MANAGER, ("manager", "drafts"))
    assert can_read(ASHA, ("restaurant", "specials")) and can_read(BEN, ("feedback", "orders"))
    assert can_write(MANAGER, ("restaurant", "specials")) and not can_write(ASHA, ("restaurant", "specials"))


def test_guest_ids_are_normalised_and_manager_is_reserved():
    assert Principal.guest(" asha ").user_id == "ASHA"
    with pytest.raises(ValueError):
        Principal.guest("manager")


def test_scoped_store_blocks_every_kind_of_access():
    store = InMemoryStore()
    ScopedStore(store, ASHA).put(("customers", "ASHA", "orders"), "o1", {"x": 1})
    ben = ScopedStore(store, BEN)
    for call in (lambda: ben.get(("customers", "ASHA", "orders"), "o1"),
                 lambda: ben.search(("customers", "ASHA", "orders")),
                 lambda: ben.put(("customers", "ASHA", "orders"), "o2", {"x": 2}),
                 lambda: ben.delete(("customers", "ASHA", "orders"), "o1")):
        with pytest.raises(AccessDenied):
            call()


# -------------------------------------------------------- through the agent
def test_ben_cannot_read_ashas_private_memory(agent):
    order(agent, "ASHA", "asha-1", "I'll have the Chicken Biryani")
    with pytest.raises(AccessDenied):
        agent.previous_orders("ASHA", requester="BEN")
    with pytest.raises(AccessDenied):
        agent.memory("ASHA", requester="BEN").get_preferences()


def test_ben_cannot_change_ashas_preferences(agent):
    with pytest.raises(AccessDenied):
        agent.memory("ASHA", requester="BEN").apply_updates({"spice_level": "hot"}, "", "ben-1")


def test_manager_cannot_read_guest_private_memory(agent):
    order(agent, "ASHA", "asha-1", "I'll have the Chicken Biryani")
    with pytest.raises(AccessDenied):
        agent.previous_orders("ASHA", requester="MANAGER")


def test_each_guest_sees_only_their_own_orders(agent):
    order(agent, "ASHA", "asha-1", "I'll have the Chicken Biryani")
    order(agent, "BEN", "ben-1", "I'll have the Palak Paneer")
    asha_page, asha_total = agent.previous_orders("ASHA")
    ben_page, ben_total = agent.previous_orders("BEN")
    assert asha_total == ben_total == 1
    assert asha_page[0]["dishes"] == ["Chicken Biryani"] and ben_page[0]["dishes"] == ["Palak Paneer"]
    # the shared order board still holds both (anonymous kitchen tickets)
    assert len(agent.order_board.orders) == 2


def test_graph_sessions_write_only_to_their_own_namespace(agent):
    agent.chat("ASHA", "asha-1", "I love Indian food, medium spicy. Recommend dinner?")
    owners = {ns[1] for ns in agent.store.list_namespaces(prefix=("customers",))}
    assert owners == {"ASHA", "BEN"}                    # BEN only has his consent record
    assert agent.memory("BEN").get_preferences() == {}


def test_previous_orders_are_newest_first_five_per_page(agent):
    mm = agent.memory("ASHA")
    for n in range(7):
        mm.record_order(f"ORD-{n}", [f"Dish {n}"], "t", total=10.0 + n)
    page, total = agent.previous_orders("ASHA")
    assert total == 7 and len(page) == 5 and page[0]["order_id"] == "ORD-6"
    rest, _ = agent.previous_orders("ASHA", offset=5)
    assert len(rest) == 2 and rest[-1]["order_id"] == "ORD-0"


def test_order_history_is_saved_only_with_consent(agent):
    agent.set_memory_consent("GUEST", False)
    order(agent, "GUEST", "g-1", "I'll have the Chicken Biryani")
    assert agent.previous_orders("GUEST")[1] == 0


def test_private_history_survives_a_restart_and_stays_private(tmp_path):
    db = tmp_path / "r.db"
    first = RestaurantAgent(llm=FakeLLM(SCRIPT), menu=MenuTool(), db_path=db)
    first.set_memory_consent("ASHA", True)
    order(first, "ASHA", "asha-1", "I'll have the Chicken Biryani")
    first.close()
    second = RestaurantAgent(llm=FakeLLM(SCRIPT), menu=MenuTool(), db_path=db)
    assert second.previous_orders("ASHA")[1] == 1
    with pytest.raises(AccessDenied):
        second.previous_orders("ASHA", requester="BEN")
    second.close()
