"""RestaurantAgent: one object that owns the graph, thread state and long-term memory.

The CLI, the demo script, the tests and (later) the web interface all use this.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from app.agents.llm import RestaurantLLM
from app.memory import MemoryManager
from app.tools.feedback_tool import FeedbackTool
from app.tools.menu_tool import MenuTool
from app.tools.order_board import OrderBoard
from app.workflows.graph import build_graph
from app.workflows.nodes import RestaurantNodes


@dataclass
class TurnResult:
    response: str
    awaiting_approval: bool
    state: dict = field(repr=False)

    @property
    def trace(self) -> list[str]:
        return self.state.get("trace", [])


class RestaurantAgent:
    def __init__(self, llm: RestaurantLLM | None = None, menu: MenuTool | None = None,
                 store: BaseStore | None = None):
        self.menu = menu or MenuTool()
        self.llm = llm or RestaurantLLM()
        self.store = store or InMemoryStore()          # long-term memory (cross-thread)
        self.checkpointer = InMemorySaver()            # thread-specific state
        self.order_board = OrderBoard()
        self.feedback = FeedbackTool(self.store, self.menu)
        self.nodes = RestaurantNodes(self.llm, self.menu, self.order_board, self.feedback)
        self.graph = build_graph(self.nodes, self.checkpointer, self.store)

    @staticmethod
    def _config(customer_id: str, thread_id: str) -> dict:
        return {"configurable": {"customer_id": customer_id, "thread_id": thread_id}}

    def memory(self, customer_id: str) -> MemoryManager:
        return MemoryManager(self.store, customer_id, self.menu.cuisines())

    def set_memory_consent(self, customer_id: str, consent: bool) -> None:
        self.memory(customer_id).set_consent(consent)

    def awaiting_approval(self, customer_id: str, thread_id: str) -> bool:
        snapshot = self.graph.get_state(self._config(customer_id, thread_id))
        return any(task.interrupts for task in snapshot.tasks)

    def chat(self, customer_id: str, thread_id: str, message: str) -> TurnResult:
        """Send a customer message. If an order is waiting for approval in this
        thread, the message is treated as the answer to it."""
        if self.awaiting_approval(customer_id, thread_id):
            return self.answer_approval(customer_id, thread_id, message)
        config = self._config(customer_id, thread_id)
        self.graph.invoke({"user_input": message}, config)
        return self._result(config)

    def answer_approval(self, customer_id: str, thread_id: str, answer: Any) -> TurnResult:
        config = self._config(customer_id, thread_id)
        self.graph.invoke(Command(resume=answer), config)
        return self._result(config)

    def _result(self, config: dict) -> TurnResult:
        snapshot = self.graph.get_state(config)
        state = dict(snapshot.values)
        interrupts = [i for task in snapshot.tasks for i in task.interrupts]
        if interrupts:
            return TurnResult(interrupts[0].value["message"], True, state)
        return TurnResult(state.get("response", ""), False, state)
