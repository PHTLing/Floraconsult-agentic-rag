from __future__ import annotations

import re
from langchain_core.messages import AIMessage

from backend.agent.nodes.search import _to_card_dict
from backend.agent.router import get_last_user_text
from backend.agent.state import AgentState
from backend.domain.flower_matcher import FlowerMatchResult, resolve_flower_reference
from backend.domain.parsers_vi import normalize_text
from backend.services.catalog_service import get_flower_detail


def _resolve_target_flower(user_text: str, state: AgentState) -> FlowerMatchResult:
    norm = normalize_text(user_text)
    visible = state.get("recommended_results") or state.get("search_results") or []

    # Hỗ trợ thêm cách gọi ngắn "cái 2", "sản phẩm 3", "bó 1" từ phiên bản cũ
    ord_match = re.search(r"(?:mẫu|cái|sản phẩm|bó|giỏ)\s*(?:thứ\s*)?(\d{1,2})\b", norm)
    if ord_match and not re.search(r"\b(?:id|mã|mã số)\s*[:\-]?\s*\d", norm):
        idx = int(ord_match.group(1))
        if 1 <= idx <= len(visible):
            detail = get_flower_detail(flower_id=str(visible[idx - 1]["id"]))
            if detail:
                return FlowerMatchResult(
                    flower=detail.model_dump(),
                    detail_obj=detail,
                    quantity=1,
                    match_type="exact",
                    score=1.0,
                )

    is_pronoun_ref = any(
        kw in norm for kw in ["mẫu này", "mẫu đó", "bó này", "giỏ này", "cái này", "sản phẩm này"]
    )

    match = resolve_flower_reference(
        user_text,
        state,
        expected_ui_action="view_detail",
        allow_fallback=is_pronoun_ref,
    )

    # Nếu khách chỉ hỏi chung chung ("còn hàng không?", "thành phần gồm gì?") mà không gõ tên mẫu nào
    # -> dùng mẫu đang xem gần nhất nếu có
    if match.match_type == "none" and not match.query_term:
        sel = state.get("selected_flower")
        if sel and sel.get("id"):
            detail = get_flower_detail(flower_id=str(sel["id"]))
            if detail:
                return FlowerMatchResult(
                    flower=detail.model_dump(),
                    detail_obj=detail,
                    quantity=1,
                    match_type="fallback",
                    score=0.0,
                )

    return match


def detail_node(state: AgentState) -> dict:
    user_text = get_last_user_text(state)
    match = _resolve_target_flower(user_text, state)

    # Trường hợp gõ sai chính tả ở mức vừa phải -> gợi ý xác nhận thay vì bốc bừa mẫu khác
    if match.match_type == "suggest" and match.flower:
        cand = match.flower
        return {
            "messages": [
                AIMessage(
                    content=(
                        f"Em chưa tìm thấy chính xác mẫu **{match.query_term}**, "
                        f"ý anh/chị đang hỏi mẫu **{cand['name']}** ({cand['price_display']}) phải không ạ? "
                        "Anh/chị bấm vào thẻ bên dưới để xem chi tiết hoặc đặt ngay nhé 🌷"
                    )
                )
            ],
            "selected_flower": cand,
            "frontend_cards": [_to_card_dict(cand)],
            "payment_qr": None,
            "ui_action": None,
        }

    detail = match.detail_obj
    if not detail:
        if not match.query_term:
            msg = "Anh/chị muốn xem chi tiết mẫu hoa nào ạ? Hãy cho em xin tên hoặc mã mẫu nhé 🌷"
        else:
            msg = f"Xin lỗi, tiệm chưa tìm thấy thông tin cho mẫu '{match.query_term}' ạ. Anh/chị kiểm tra lại tên/mã mẫu hoặc nhắn em tìm mẫu tương tự nhé 🌷"
        return {
            "messages": [AIMessage(content=msg)],
            "frontend_cards": [],
            "payment_qr": None,
            "ui_action": None,
        }

    d = detail.model_dump()
    stock_badge = (
        f"Còn hàng (đủ nguyên liệu làm tối đa **{d['available_qty']}** mẫu)"
        if d["in_stock"]
        else "**Tạm hết nguyên liệu tươi** trong kho"
    )

    fuzzy_prefix = (
        f"*(Em hiểu ý anh/chị đang xem mẫu **{d['name']}** nhé ạ)*\n\n"
        if match.match_type == "fuzzy"
        else ""
    )

    reply = (
        f"{fuzzy_prefix}"
        f"### 🌸 {d['name']} (Mã: {d['id']})\n"
        f"- **Giá bán:** {d['price_display']}\n"
        f"- **Tình trạng kho:** {stock_badge}\n"
        f"- **Thời gian cắm dự kiến:** ~{d['prep_minutes']} phút\n"
        f"- **Thành phần hoa:** {d['components_text']}\n"
        f"- **Mô tả:** {d['description']}\n\n"
        + (
            "Anh/chị muốn đặt mẫu này thì nhắn số lượng cùng thông tin nhận hàng nhé ạ 🌷"
            if d["in_stock"]
            else "Mẫu này hiện tạm hết hoa tươi, anh/chị xem các mẫu tương tự hoặc nhắn em tìm mẫu khác nhé ạ!"
        )
    )

    return {
        "messages": [AIMessage(content=reply)],
        "selected_flower": d,
        "frontend_cards": [_to_card_dict(d)],
        "payment_qr": None,
        "ui_action": None,
    }