"""ManagerAgent: the management side of the restaurant (Menu agent + specials board).

The manager talks to the Menu agent in plain words; approved specials are written to
the shared board that the Waiter agent (RestaurantAgent) reads for every guest.
Only a signed-in manager or team head (see app/staff.py) may use it, and their name
is recorded on every special they approve, correct or withdraw.
Used by `python -m app.manager`, the demo script and the tests.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.base import BaseStore
from langgraph.types import Command

from app.access import Principal, ScopedStore
from app.agents.menu_llm import MenuAgentLLM
from app.clock import Clock
from app.staff import NotAllowed, StaffSession
from app.storage import Storage, open_storage
from app.tools.menu_tool import MenuTool
from app.tools.specials_board import SpecialsBoard
from app.workflows.manager_graph import ManagerNodes, build_manager_graph, describe


@dataclass
class ManagerResult:
    response: str
    waiting_for: str | None          # None | "missing_info" | "manager_approval"
    state: dict = field(repr=False)

    @property
    def trace(self) -> list[str]:
        return self.state.get("trace", [])


class ManagerAgent:
    def __init__(self, staff: StaffSession | None, llm: MenuAgentLLM | None = None,
                 menu: MenuTool | None = None, store: BaseStore | None = None,
                 db_path: str | Path | None = None):
        """staff: who is signed in. Only a manager or team head may change the menu."""
        if staff is None or not staff.can_edit_menu:
            raise NotAllowed("Only a manager or team head can change the menu.")
        self.staff = staff
        self.menu = menu or MenuTool()
        self.llm = llm or MenuAgentLLM()
        self.storage = Storage(store, InMemorySaver()) if store is not None else open_storage(db_path)
        self.store = self.storage.store
        scoped = ScopedStore(self.store, Principal.manager())     # every write is access-checked
        self.clock = Clock(scoped)
        self.board = SpecialsBoard(scoped, self.clock)
        if self.menu.specials is None:
            self.menu.attach_specials(self.board)
        self.nodes = ManagerNodes(self.llm, self.menu, self.board, scoped, approver=staff.label)
        self.graph = build_manager_graph(self.nodes, self.storage.checkpointer, self.store)

    def close(self) -> None:
        self.storage.close()

    @staticmethod
    def new_session() -> str:
        return "manager-" + uuid.uuid4().hex[:6]

    def _config(self, thread_id: str) -> dict:
        return {"configurable": {"thread_id": thread_id, "customer_id": self.staff.username}}

    # ------------------------------------------------------------ talking
    def pending(self, thread_id: str) -> dict | None:
        snapshot = self.graph.get_state(self._config(thread_id))
        for task in snapshot.tasks:
            if task.interrupts:
                return task.interrupts[0].value
        return None

    def send(self, thread_id: str, text: str) -> ManagerResult:
        """A note for the Menu agent, or the answer to the question it is waiting on."""
        config = self._config(thread_id)
        if self.pending(thread_id):
            self.graph.invoke(Command(resume=text), config)
        else:
            self.graph.invoke({"note": text}, config)
        snapshot = self.graph.get_state(config)
        state = dict(snapshot.values)
        interrupts = [i for t in snapshot.tasks for i in t.interrupts]
        if interrupts:
            return ManagerResult(interrupts[0].value["message"], interrupts[0].value["type"], state)
        return ManagerResult(state.get("response", ""), None, state)

    # ------------------------------------------------------- screens (no LLM)
    def specials_text(self) -> str:
        records = self.board.all()
        if not records:
            return "No specials yet. Type a note, e.g. 'Tonight: Goan Fish Curry 21.50 hot, 12 portions'."
        lines = [f"📋 Specials board (clock: {self.clock.now():%a %Y-%m-%d %H:%M}"
                 f"{', simulated' if self.clock.simulated else ''})"]
        for r in records:
            left = self.board.portions_left(r)
            stock = "" if left is None else f" · {left} left"
            lines.append(f"  {r['special_id']} v{r['version']}  [{self.board.status(r):<9}] "
                         f"{describe({k: r[k] for k in ('name', 'price', 'vegetarian', 'vegan', 'spice_level', 'spice_adjustable')}, r['window'])}{stock}")
        return "\n".join(lines)

    def history_text(self, key: str) -> str:
        record = self.board.get(key.upper()) or self.board.find_current(key) or next(
            (r for r in reversed(self.board.all()) if r["name"].lower() == key.strip().lower()), None)
        if not record:
            return f"No special called '{key}'."
        lines = [f"🕘 History of {record['name']} ({record['special_id']}), now v{record['version']}",
                 f"  v1  published by {record['approved_by']} at {record['approved_at']}"]
        for h in record["history"]:
            changes = ", ".join(f"{k}: {c['old']} → {c['new']}" for k, c in h["changes"].items())
            lines.append(f"  v{h['version'] + 1}  {changes}  (by {h['by']} at {h['at']})")
        return "\n".join(lines)
