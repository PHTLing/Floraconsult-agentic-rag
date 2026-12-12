from __future__ import annotations

import re
from langchain_core.messages import BaseMessage

from backend.agent.prompts import INTENT_CLASSIFIER_PROMPT
from backend.agent.state import AgentState
from backend.core.llm import invoke_structured
from backend.core.logging import logger
from backend.domain.parsers_vi import classify_confirmation_action, normalize_text
from backend.domain.schemas import LLMIntentOutput

VALID_INTENTS = {
    "search_flower",
    "flower_detail",
    "checkout",
    "order_tracking",
    "customer_profile",
    "smalltalk",
    "fallback",
}


def get_last_user_text(state: AgentState) -> str:
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, dict) and msg.get("role") in {"user", "human"}:
            return str(msg.get("content") or "")
        if isinstance(msg, BaseMessage) and getattr(msg, "type", "") == "human":
            return str(msg.content or "")
    return ""


def _rule_fast_route(norm_text: str) -> str | None:
    if not norm_text:
        return "smalltalk"

    # 1. Khiếu nại / Gặp nhân viên -> fallback ngay (0 LLM)
    if any(
        kw in norm_text
        for kw in [
            "khiếu nại",
            "hoàn tiền",
            "hoa héo",
            "hoa hư",
            "giao sai",
            "nhân viên",
            "người thật",
            "tư vấn viên",
        ]
    ):
        return "fallback"

    # 2. Tra cứu / Hủy đơn hàng đã tạo
    if re.search(r"\bflora-[a-z0-9\-]+\b", norm_text) or any(
        kw in norm_text
        for kw in [
            "tra cứu đơn",
            "kiểm tra đơn",
            "kiểm tra tình trạng đơn",
            "đơn hàng của tôi",
            "tình trạng đơn",
            "đơn đã đặt",
            "theo dõi đơn",
        ]
    ):
        return "order_tracking"

    # 3. Hồ sơ khách hàng / Lưu dịp kỷ niệm
    if any(
        kw in norm_text
        for kw in [
            "hạng thành viên",
            "hồ sơ thành viên",
            "hồ sơ khách hàng",
            "hồ sơ của tôi",
            "thông tin thành viên",
            "nhắc lịch",
            "lưu ngày",
            "lưu dịp",
            "lịch sử mua",
        ]
    ):
        return "customer_profile"

    # 4. Chào hỏi / FAQ ngắn gọn (0 LLM)
    if norm_text in {"hi", "hello", "alo", "xin chào", "chào", "chào shop", "cảm ơn", "thanks"} or any(
        kw in norm_text
        for kw in ["bạn là ai", "shop ở đâu", "phí ship", "giao hàng mất bao lâu", "thanh toán thế nào"]
    ):
        return "smalltalk"

    # 5. Đặt hàng rõ ràng (ưu tiên trước flower_detail để bắt câu như "đặt cho mình 1 bó mẫu đầu tiên")
    if re.search(r"\b(?:đặt|lấy|mua|chốt|order)\b", norm_text) and not re.search(
        r"\b(?:cách|hướng\s*dẫn|chính\s*sách|phí|đơn\s+đã\s+đặt)\b", norm_text
    ):
        return "checkout"

    # 6. Xin xem thêm / mẫu khác -> luôn về search_flower (ưu tiên trước flower_detail)
    if re.search(
        r"\b(?:mẫu\s*(?:nào\s*)?khác|xem\s*thêm|gợi\s*ý\s*thêm|còn\s*(?:mẫu|bó|giỏ|loại)\s*nào(?:\s*khác)?)\b",
        norm_text,
    ):
        return "search_flower"

    # 7. Xem chi tiết / kiểm tra tồn kho 1 mẫu cụ thể
    if (
        any(
            kw in norm_text
            for kw in [
                "chi tiết",
                "thành phần",
                "gồm những hoa gì",
                "gồm hoa gì",
                "còn hàng không",
                "mẫu này",
                "mẫu đó",
                "mẫu thứ",
                "mẫu đầu",
            ]
        )
        or re.search(r"\b(?:mã|mã số|id)\s*[:\-]?\s*\d{3,7}\b", norm_text)
        or re.search(r"\b(?:xem|còn)\s+(?:mẫu|bó|giỏ)\b", norm_text)
        or (
            re.match(r"^mẫu\s+\S+", norm_text)
            and len(norm_text.split()) <= 6
            and not any(
                kw in norm_text
                for kw in ["nào", "khác", "dưới", "trên", "khoảng", "tặng", "sinh nhật", "khai trương"]
            )
        )
    ):
        return "flower_detail"

    # 8. Tìm kiếm rõ ràng
    if any(
        kw in norm_text
        for kw in [
            "tìm ",
            "gợi ý",
            "tư vấn hoa",
            "có mẫu",
            "dưới ",
            "trên ",
            "khoảng ",
            "sinh nhật",
            "khai trương",
            "tình yêu",
            "chia buồn",
            "tặng ",
        ]
    ):
        return "search_flower"

    return None


def intent_classifier_node(state: AgentState) -> dict:
    ui_action = state.get("ui_action")
    if ui_action:
        act = ui_action.get("action")
        if act == "view_detail":
            return {"current_intent": "flower_detail"}
        if act == "order_flower":
            return {"current_intent": "checkout"}

    user_text = get_last_user_text(state)
    norm_text = normalize_text(user_text)
    checkout_stage = state.get("checkout_stage") or "IDLE"

    # Nếu đang trong quy trình checkout, cho phép thoát linh hoạt khi khách chuyển ý định rõ ràng
    if checkout_stage in {"COLLECTING", "REVIEWING"}:
        conf_action = classify_confirmation_action(norm_text)
        if conf_action != "UNKNOWN":
            return {"current_intent": "checkout"}

        fast_escape = _rule_fast_route(norm_text)
        if fast_escape in {"fallback", "order_tracking", "customer_profile"}:
            logger.info(f"[Router] Escape checkout -> {fast_escape}")
            return {"current_intent": fast_escape}

        if re.search(
            r"\b(?:tìm\s*(?:mẫu|hoa|bó|giỏ)|xem\s*(?:mẫu\s*khác|thêm)|gợi\s*ý\s*(?:mẫu|thêm)|còn\s*mẫu\s*nào\s*khác)\b",
            norm_text,
        ):
            logger.info("[Router] Escape checkout -> search_flower")
            return {"current_intent": "search_flower", "checkout_stage": "IDLE"}

        return {"current_intent": "checkout"}

    # Fast-path rule (0 LLM call)
    fast_intent = _rule_fast_route(norm_text)
    if fast_intent:
        logger.info(f"[Router] Fast-rule intent={fast_intent}")
        return {"current_intent": fast_intent}

    # Structured LLM fallback cho câu hỏi tự do mơ hồ
    prompt = INTENT_CLASSIFIER_PROMPT.format(
        selected_flower=(state.get("selected_flower") or {}).get("name", "Chưa chọn"),
        checkout_stage=checkout_stage,
        user_text=user_text,
    )
    llm_out = invoke_structured(prompt, LLMIntentOutput)
    intent = llm_out.intent if llm_out and llm_out.intent in VALID_INTENTS else "search_flower"
    logger.info(f"[Router] LLM intent={intent}")
    return {"current_intent": intent}


def route_by_intent(state: AgentState) -> str:
    intent = state.get("current_intent") or "fallback"
    return intent if intent in VALID_INTENTS else "fallback"