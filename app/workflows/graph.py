"""The LangGraph workflow: nodes, edges and conditional routes."""

from __future__ import annotations

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore

from app.workflows.session_nodes import SessionNodes
from app.workflows.state import RestaurantState

TERMINAL_NODES = ("forget_memory", "confirm_preferences", "general_reply", "ask_clarification",
                  "submit_order", "handle_rejection", "show_menu", "nothing_to_order")


def build_graph(nodes: SessionNodes, checkpointer: BaseCheckpointSaver, store: BaseStore):
    g = StateGraph(RestaurantState)

    for name in ("load_memory", "understand_request", "update_memory", "menu_lookup",
                 "check_availability", "find_alternatives", "recommend", "confirm_replacement",
                 "price_order", "human_approval", "collect_feedback", "billing", "payment",
                 *TERMINAL_NODES):
        g.add_node(name, getattr(nodes, name))

    g.add_edge(START, "load_memory")
    g.add_edge("load_memory", "understand_request")
    g.add_conditional_edges("understand_request", nodes.route_after_understanding,
                            ["update_memory", "forget_memory"])
    g.add_conditional_edges("update_memory", nodes.route_after_memory,
                            ["confirm_preferences", "general_reply", "menu_lookup",
                             "show_menu", "collect_feedback"])
    g.add_edge("menu_lookup", "check_availability")
    g.add_conditional_edges("check_availability", nodes.route_after_validation,
                            ["recommend", "find_alternatives"])
    g.add_conditional_edges("find_alternatives", nodes.route_after_alternatives,
                            ["recommend", "ask_clarification"])
    # a sold-out dish is only replaced after the guest says yes (one question per dish)
    g.add_conditional_edges("recommend", nodes.route_after_recommend,
                            ["confirm_replacement", "price_order", "nothing_to_order"])
    g.add_conditional_edges("confirm_replacement", nodes.route_after_recommend,
                            ["confirm_replacement", "price_order", "nothing_to_order"])
    g.add_edge("price_order", "human_approval")
    g.add_conditional_edges("human_approval", nodes.route_after_approval,
                            ["submit_order", "handle_rejection"])
    g.add_edge("collect_feedback", "billing")
    g.add_conditional_edges("billing", nodes.route_after_billing, ["payment", END])
    g.add_conditional_edges("payment", nodes.route_after_payment, ["payment", END])
    for name in TERMINAL_NODES:
        g.add_edge(name, END)

    return g.compile(checkpointer=checkpointer, store=store)
