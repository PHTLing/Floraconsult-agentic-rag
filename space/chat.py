"""Translate the Gradio controls to session-scoped Floral Assistant events."""
import asyncio
import logging
import time
from uuid import uuid4

from backend.api.routes import ChatRequest, api_mock_confirm_qr_payment, chat_with_agent
from backend.domain.parsers_vi import format_vnd, parse_rule_search_filters
from semantic import rank

BUDGETS = [
    ("Mọi mức giá", ""),
    ("Dưới 500.000 ₫", "dưới 500k"),
    ("500.000 ₫ – 1 triệu", "từ 500k đến 1 triệu"),
    ("Trên 1 triệu", "trên 1 triệu"),
]
FOLLOW_UPS = {"Xác nhận", "Hủy đơn", "Xem thêm mẫu khác", "Có mẫu nào rẻ hơn không?"}


def fresh():
    return {
        "session": str(uuid4()), "history": [], "cards": {}, "payment": None,
        "review": False, "query": "", "shortlist": [], "last_rank": 0.0,
    }


async def compare(state):
    cards = state["shortlist"]
    if not cards or state["payment"] or state["review"]:
        raise ValueError()
    if state["last_rank"] and time.monotonic() - state["last_rank"] < 10:
        return "So sánh", "Bạn đợi vài giây rồi thử so sánh tiếp nhé.", []
    state["last_rank"] = time.monotonic()
    descriptions = [c["name"] + " " + c["description"] for c in cards]
    try:
        scores = await asyncio.to_thread(rank, state["query"], descriptions)
    except Exception as exc:
        logging.warning("Comparison unavailable: %s", type(exc).__name__)
        return "So sánh", "Chưa thể so sánh trên GPU. Bạn vẫn có thể chọn các mẫu vừa tìm.", []
    pick = cards[max(range(len(cards)), key=scores.__getitem__)]
    return ("Mẫu nào hợp nhất?", f"Trong {len(cards)} gợi ý, **{pick['name']}** có mô tả "
            "gần nhất với yêu cầu của bạn.", [pick])


async def answer(state, data):
    action = data.get("action")
    if action == "pay" and state["payment"]:
        await api_mock_confirm_qr_payment(state["payment"], state["session"])
        state["payment"] = None
        return "Thanh toán thử", "Đã mô phỏng thanh toán. Không trừ tiền và không giao hàng thật.", []
    if action == "rank":
        return await compare(state)

    ui = None
    if action in ("detail", "order"):
        key = str(data.get("id"))
        if key not in state["cards"]:
            raise ValueError()
        text = ("Xem chi tiết " if action == "detail" else "Đặt 1 ") + state["cards"][key]
        ui = {"action": "view_detail" if action == "detail" else "order_flower", "flower_id": key}
    elif action == "message":
        text = str(data.get("text", "")).strip()
        if not text or len(text) > 1000:
            raise ValueError()
        budget = dict(BUDGETS).get(str(data.get("budget", "")))
        filters = parse_rule_search_filters(text)
        if (budget and not state["review"] and text not in FOLLOW_UPS
                and not {"min_price", "max_price"}.intersection(filters)):
            text += " " + budget
    else:
        raise ValueError()

    result = await chat_with_agent(ChatRequest(session_id=state["session"], message=text, ui_action=ui))
    cards = result.frontend_cards[:3]
    for card in cards:
        state["cards"][str(card["id"])] = card["name"]
    message = result.reply
    if result.intent == "search_flower":
        state["shortlist"] = cards if len(cards) > 1 else []
        if text not in FOLLOW_UPS or not state["query"]:
            state["query"] = text
        # The fallback already lists every name and price. Show them once in the cards.
        if cards and "\n- **" in message:
            message = message.split("\n- **", 1)[0]
    state["review"] = result.checkout_stage == "REVIEWING"
    state["payment"] = (result.payment_qr or {}).get("order_id")
    if state["payment"]:
        payment = result.payment_qr
        message = (f"Đơn thử **{state['payment']}** đã được tạo. Tổng cộng "
                   f"**{format_vnd(payment['amount'])}**. Chọn thanh toán mô phỏng để hoàn tất. "
                   "Không chuyển tiền thật.")
    return text, message, cards
