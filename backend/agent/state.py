from __future__ import annotations

from typing import Annotated, Literal, TypedDict
from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages

CheckoutStage = Literal["IDLE", "COLLECTING", "REVIEWING", "CONFIRMED", "CANCELLED"]


class AgentState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    session_id: str
    current_intent: str
    ui_action: dict | None  # VD: {"action": "view_detail" | "order_flower", "flower_id": "10676"}

    # Search & Product Context
    search_filters: dict
    search_results: list[dict]
    recommended_results: list[dict]
    selected_flower: dict | None

    # Checkout State Machine
    checkout_stage: CheckoutStage
    order_draft: dict
    pending_missing_fields: list[str]
    last_order: dict | None
    last_delivery_info: dict | None

    # Frontend Payload
    frontend_cards: list[dict]
    payment_qr: dict | None

    # Human Handoff State
    handoff_active: bool
    handoff_ticket: dict | None