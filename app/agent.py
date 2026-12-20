"""RestaurantAgent: one object that owns the graph, thread state and long-term memory.

The terminal chat, the demo script, the tests and (later) the web interface all use this.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.base import BaseStore
from langgraph.types import Command

from app.access import Principal, ScopedStore
from app.clock import Clock
from app.agents.llm import RestaurantLLM
from app.memory import MemoryManager
from app.presenters import format_menu, format_top_dishes, format_welcome
from app.storage import Storage, open_storage
from app.tools.feedback_tool import FeedbackTool
from app.tools.menu_tool import MenuTool
from app.tools.order_board import OrderBoard
from app.tools.specials_board import SpecialsBoard
from app.workflows.graph import build_graph
from app.workflows.session_nodes import SessionNodes

SKIP = re.compile(r"^\s*(skip|no|no thanks|not now|later)\b", re.I)


@dataclass
class TurnResult:
    response: str
    waiting_for: str | None          # None | "order_approval" | "replacement" | "feedback" | "payment"
    state: dict = field(repr=False)
    pending: dict | None = None      # the interrupt payload (e.g. dishes to rate)

    @property
    def awaiting_approval(self) -> bool:
        return self.waiting_for == "order_approval"

    @property
    def trace(self) -> list[str]:
        return self.state.get("trace", [])


class RestaurantAgent:
    def __init__(self, llm: RestaurantLLM | None = None, menu: MenuTool | None = None,
                 store: BaseStore | None = None, db_path: str | Path | None = None):
        """db_path=None keeps everything in memory (tests); a path stores it in SQLite."""
        self.menu = menu or MenuTool()
        self.llm = llm or RestaurantLLM()
        if store is not None:
            self.storage = Storage(store, InMemorySaver())
        else:
            self.storage = open_storage(db_path)
        self.store = self.storage.store                # long-term memory (cross-thread)
        self.checkpointer = self.storage.checkpointer  # thread-specific state
        self.order_board = OrderBoard(self.store)
        # The Waiter agent reads the specials the Menu agent published. As the "waiter" principal it
        # can count portions sold, but it can never write a special or read a guest's private memory.
        waiter = ScopedStore(self.store, Principal.waiter())
        self.clock = Clock(waiter)
        self.specials = SpecialsBoard(waiter, self.clock)
        self.menu.attach_specials(self.specials)
        self.feedback = FeedbackTool(self.store, self.menu)
        self.feedback.reload_live_ratings()            # ratings saved before a restart
        self.nodes = SessionNodes(self.llm, self.menu, self.order_board, self.feedback)
        self.graph = build_graph(self.nodes, self.checkpointer, self.store)

    def close(self) -> None:
        """Close the database connections (SQLite storage only)."""
        self.storage.close()

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _config(customer_id: str, thread_id: str) -> dict:
        return {"configurable": {"customer_id": customer_id, "thread_id": thread_id}}

    def memory(self, customer_id: str, requester: str | None = None) -> MemoryManager:
        """Private memory of `customer_id`, as seen by `requester` (default: the guest themself).
        Reading another guest's memory raises AccessDenied."""
        owner = Principal.guest(customer_id)
        who = Principal.of(requester) if requester else owner
        return MemoryManager(ScopedStore(self.store, who), owner.user_id, self.menu.cuisines())

    def previous_orders(self, customer_id: str, requester: str | None = None,
                        offset: int = 0, limit: int = 5) -> tuple[list[dict], int]:
        """A page of the guest's own order history, newest first."""
        return self.memory(customer_id, requester).get_order_history(offset, limit)

    def set_memory_consent(self, customer_id: str, consent: bool) -> None:
        self.memory(customer_id).set_consent(consent)

    def pending(self, customer_id: str, thread_id: str) -> dict | None:
        """The question the graph is paused on in this thread, if any."""
        snapshot = self.graph.get_state(self._config(customer_id, thread_id))
        for task in snapshot.tasks:
            if task.interrupts:
                return task.interrupts[0].value
        return None

    def session_orders(self, customer_id: str, thread_id: str) -> list[str]:
        """Order ids placed during this visit (thread)."""
        return self.graph.get_state(self._config(customer_id, thread_id)).values.get("thread_orders", [])

    def has_unpaid_orders(self, customer_id: str, thread_id: str) -> bool:
        return bool(self.order_board.unpaid(self.session_orders(customer_id, thread_id)))

    def awaiting_approval(self, customer_id: str, thread_id: str) -> bool:
        p = self.pending(customer_id, thread_id)
        return bool(p and p["type"] == "order_approval")

    # ------------------------------------------------------- screens (no LLM)
    def welcome(self, customer_id: str, table: str = "1") -> str:
        mm = self.memory(customer_id)
        prefs = mm.get_preference_values() if mm.has_consent() else None
        return format_welcome(self.menu, self.feedback, table, prefs)

    def menu_text(self, categories: list[str] | None = None) -> str:
        return format_menu(self.menu, categories)

    def top_dishes_text(self) -> str:
        return format_top_dishes(self.feedback)

    # ------------------------------------------------------------ talking
    def chat(self, customer_id: str, thread_id: str, message: str, intent: str | None = None) -> TurnResult:
        """Send a customer message. `intent` is set by buttons (e.g. "browse_menu",
        "request_bill") so no LLM call is needed. If the graph is paused on a
        question in this thread, the message answers that question."""
        waiting = self.pending(customer_id, thread_id)
        if waiting and waiting["type"] in ("order_approval", "replacement", "payment"):
            return self._resume(customer_id, thread_id, message)
        if waiting and waiting["type"] == "feedback":
            if SKIP.search(message):
                return self._resume(customer_id, thread_id, {"skip": True})
            config = self._config(customer_id, thread_id)
            return TurnResult("Please rate your dishes with the feedback form, or type 'skip'.",
                              "feedback", dict(self.graph.get_state(config).values), waiting)
        config = self._config(customer_id, thread_id)
        self.graph.invoke({"user_input": message, "forced_intent": intent}, config)
        return self._result(config)

    def answer_approval(self, customer_id: str, thread_id: str, answer: Any) -> TurnResult:
        return self._resume(customer_id, thread_id, answer)

    def submit_feedback(self, customer_id: str, thread_id: str, dishes: dict[str, dict],
                        overall: dict | None = None) -> TurnResult:
        """dishes: {"M001": {"stars": 5, "comment": "...", "photo": "..."}}; overall: {"stars": 4}"""
        return self._resume(customer_id, thread_id, {"dishes": dishes, "overall": overall})

    def skip_feedback(self, customer_id: str, thread_id: str) -> TurnResult:
        return self._resume(customer_id, thread_id, {"skip": True})

    def _resume(self, customer_id: str, thread_id: str, value: Any) -> TurnResult:
        config = self._config(customer_id, thread_id)
        self.graph.invoke(Command(resume=value), config)
        return self._result(config)

    def _result(self, config: dict) -> TurnResult:
        snapshot = self.graph.get_state(config)
        state = dict(snapshot.values)
        interrupts = [i for task in snapshot.tasks for i in task.interrupts]
        if interrupts:
            payload = interrupts[0].value
            return TurnResult(payload["message"], payload["type"], state, payload)
        return TurnResult(state.get("response", ""), None, state)
