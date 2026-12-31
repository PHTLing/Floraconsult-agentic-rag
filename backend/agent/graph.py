from __future__ import annotations

import sqlite3
from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from backend.agent.nodes import (
    advisor_node,
    checkout_node,
    customer_profile_node,
    detail_node,
    human_handoff_node,
    order_tracking_node,
    search_node,
    smalltalk_node,
)
from backend.agent.router import intent_classifier_node, route_by_intent
from backend.agent.state import AgentState
from backend.core.config import settings


def demo_help(state: AgentState) -> dict:
    return {
        "messages": [AIMessage(content=(
            "Đây là bản demo 🌷 Hãy thử tìm hoa theo dịp và ngân sách, xem chi tiết "
            "hoặc đặt thử với dữ liệu mẫu. Không nhập thông tin cá nhân hay chuyển tiền."
        ))],
        "frontend_cards": [], "payment_qr": None,
    }


def build_agent_graph():
    settings.ensure_directories()
    conn = sqlite3.connect(str(settings.checkpoint_db_path), check_same_thread=False)
    conn.execute("PRAGMA journal_mode = WAL;")
    checkpointer = SqliteSaver(conn)

    workflow = StateGraph(AgentState)
    workflow.add_node("intent_classifier", intent_classifier_node)
    workflow.add_node("search_flower", search_node)
    workflow.add_node("flower_detail", detail_node)
    workflow.add_node("checkout", checkout_node)
    workflow.add_node("order_tracking", demo_help if settings.space_demo else order_tracking_node)
    workflow.add_node("customer_profile", demo_help if settings.space_demo else customer_profile_node)
    workflow.add_node("smalltalk", demo_help if settings.space_demo else smalltalk_node)
    workflow.add_node("floral_advisor", advisor_node)
    workflow.add_node("human_handoff", demo_help if settings.space_demo else human_handoff_node)

    workflow.add_edge(START, "intent_classifier")
    workflow.add_conditional_edges(
        "intent_classifier",
        route_by_intent,
        {
            "search_flower": "search_flower",
            "flower_detail": "flower_detail",
            "checkout": "checkout",
            "order_tracking": "order_tracking",
            "customer_profile": "customer_profile",
            "smalltalk": "smalltalk",
            "floral_advisor": "floral_advisor",
            "human_handoff": "human_handoff",
            "fallback": "human_handoff",
        },
    )

    for node_name in [
        "search_flower",
        "flower_detail",
        "checkout",
        "order_tracking",
        "customer_profile",
        "smalltalk",
        "floral_advisor",
        "human_handoff",
    ]:
        workflow.add_edge(node_name, END)

    return workflow.compile(checkpointer=checkpointer)


agent_graph = build_agent_graph()