from __future__ import annotations

import re
import unicodedata
from langchain_core.messages import BaseMessage

from backend.agent.prompts import INTENT_CLASSIFIER_PROMPT
from backend.agent.state import AgentState
from backend.core.llm import invoke_structured
from backend.core.logging import logger
from backend.domain.parsers_vi import classify_confirmation_action, normalize_text
from backend.domain.schemas import LLMIntentOutput
from backend.services.handoff_service import get_active_ticket_for_session

VALID_INTENTS = {
    "search_flower",
    "flower_detail",
    "checkout",
    "order_tracking",
    "customer_profile",
    "smalltalk",
    "floral_advisor",
    "human_handoff",
    "fallback",
}

ADVISOR_INTENT_TARGET = "floral_advisor"

_COMPLAINT_OR_AGENT_RE = re.compile(
    r"\b(?:"
    r"khiếu\s+nại|hoàn\s+tiền|đổi\s+trả|"
    r"hoa\s+(?:héo|hư(?:\s+hỏng)?|dập)|"
    r"giao\s+(?:sai|trễ|muộn)|"
    r"nhân\s+viên|người\s+thật|tư\s+vấn\s+viên"
    r")\b",
    flags=re.IGNORECASE,
)

_EXIT_HANDOFF_RE = re.compile(
    r"\b(?:quay\s+lại\s+(?:trợ\s+lý|ai|bot)|thoát\s+hỗ\s+trợ|kết\s+thúc\s+hỗ\s+trợ|gặp\s+ai|dùng\s+ai)\b",
    flags=re.IGNORECASE,
)

_NEGATION_CHECKOUT_RE = re.compile(
    r"\b(?:chưa|không|ko|k|đừng|khoan|thôi|chẳng)\s+"
    r"(?:muốn\s+|cần\s+|vội\s+)?(?:đặt|lấy|mua|chốt|order)\b"
    r"|\b(?:chỉ\s+hỏi|hỏi\s+thử|xem\s+thôi|tham\s+khảo\s+thôi)\b",
    flags=re.IGNORECASE,
)

_CUSTOM_DESIGN_RE = re.compile(
    r"\b(?:"
    r"(?:cắm|bó|làm|thiết\s*kế|mix|phối)\s+(?:theo\s+yêu\s*cầu|riêng|giống\s+(?:ảnh|hình)|theo\s+(?:ảnh|hình|mẫu\s+ảnh))"
    r"|yêu\s*cầu\s+(?:cắm\s+)?riêng"
    r"|thiết\s*kế\s+mẫu\s+riêng"
    r"|(?:thêm|bớt|bỏ|thay)\s+(?:bớt\s+)?(?:hoa|lá|phụ\s+kiện)\s+(?:vào|trong)\s+(?:bó|giỏ|hộp|kệ)"
    r")\b",
    flags=re.IGNORECASE,
)

_FLORAL_ADVICE_RE = re.compile(
    r"\b(?:"
    r"cách\s+(?:chăm\s*sóc|bảo\s*quản|giữ|dưỡng)\s+hoa"
    r"|chăm\s*sóc\s+hoa"
    r"|bảo\s*quản\s+hoa"
    r"|giữ\s+(?:hoa\s+)?tươi"
    r"|(?:tươi|để|chơi)\s+được\s+(?:bao\s+lâu|mấy\s+ngày)"
    r"|ý\s+nghĩa\s+(?:của\s+)?hoa"
    r"|tượng\s+trưng\s+cho\s+gì"
    r"|(?:nên\s+)?tặng\s+hoa\s+gì\s+(?:cho\s+)?(?:hợp|ý\s+nghĩa)"
    r"|hoa\s+nào\s+(?:hợp|ý\s+nghĩa)"
    r")\b",
    flags=re.IGNORECASE,
)


def _canon_nfc(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "").lower()).strip()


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

    # 1. Khiếu nại / Gặp nhân viên / Yêu cầu cắm thiết kế riêng -> fallback (0 LLM)
    if _COMPLAINT_OR_AGENT_RE.search(norm_text) or _CUSTOM_DESIGN_RE.search(norm_text):
        return "human_handoff"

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

    # 4. Hỏi chăm sóc hoa / ý nghĩa hoa / tư vấn kiến thức hoa
    if _FLORAL_ADVICE_RE.search(norm_text):
        return ADVISOR_INTENT_TARGET

    # 5. Chào hỏi / FAQ ngắn gọn (0 LLM)
    if norm_text in {"hi", "hello", "alo", "xin chào", "chào", "chào shop", "cảm ơn", "thanks"} or any(
        kw in norm_text
        for kw in [
            "bạn là ai",
            "shop ở đâu",
            "địa chỉ shop",
            "phí ship",
            "phí giao",
            "giao hàng mất bao lâu",
            "thanh toán thế nào",
            "có cod không",
        ]
    ):
        return "smalltalk"

    # 6. Đặt hàng rõ ràng (chặn câu phủ định như "chưa đặt", "không mua", "khoan chốt")
    if (
        re.search(r"\b(?:đặt|lấy|mua|chốt|order)\b", norm_text)
        and not _NEGATION_CHECKOUT_RE.search(norm_text)
        and not re.search(
            r"\b(?:cách|hướng\s*dẫn|chính\s*sách|phí|đơn\s+đã\s+đặt|tình\s+trạng\s+đơn)\b",
            norm_text,
        )
    ):
        return "checkout"

    # 7. Xin xem thêm / mẫu khác / lọc lại -> về search_flower (ưu tiên trước flower_detail)
    if re.search(
        r"\b(?:mẫu\s*(?:nào\s*)?khác|xem\s*thêm|gợi\s*ý\s*thêm|còn\s*(?:mẫu|bó|giỏ|loại)\s*nào(?:\s*khác)?|(?:rẻ|mềm|thấp|đắt|cao|sang)\s*hơn)\b",
        norm_text,
    ):
        return "search_flower"

    # 8. Xem chi tiết / kiểm tra tồn kho 1 mẫu cụ thể (loại trừ câu chứa từ khóa tìm kiếm/số nhiều)
    has_search_filter_hint = any(
        kw in norm_text
        for kw in [
            "nào",
            "khác",
            "dưới",
            "trên",
            "khoảng",
            "tầm",
            "sinh nhật",
            "khai trương",
            "tình yêu",
            "chia buồn",
            "tặng",
            "gợi ý",
            "tư vấn",
            "những mẫu",
            "các mẫu",
        ]
    )
    if not has_search_filter_hint and (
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
        or re.search(r"\b(?:xem|còn)\s+(?:mẫu|bó|giỏ|hộp|kệ)\b", norm_text)
        or (re.match(r"^mẫu\s+\S+", norm_text) and len(norm_text.split()) <= 6)
    ):
        return "flower_detail"

    # 9. Tìm kiếm rõ ràng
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
            "tầm ",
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
    norm_text = _canon_nfc(normalize_text(user_text))
    checkout_stage = state.get("checkout_stage") or "IDLE"

    # Nếu phiên đang ở chế độ chờ/chat với nhân viên
    if state.get("handoff_active"):
        if _EXIT_HANDOFF_RE.search(norm_text):
            logger.info("[Router] Customer exited human handoff -> resume AI")
            return {"handoff_active": False, "current_intent": "smalltalk"}
        active_tkt = get_active_ticket_for_session(str(state.get("session_id") or ""))
        if active_tkt:
            logger.info(f"[Router] Active handoff ticket {active_tkt['ticket_id']} -> human_handoff")
            return {"current_intent": "human_handoff"}
        # Ticket đã được nhân viên RESOLVED/CLOSED -> tự động quay lại AI
        logger.info("[Router] Previous handoff ticket closed -> auto resume AI")

    # Đang trong quy trình checkout: cho phép chuyển ý định hoặc hỏi xen ngang mà không mất đơn nháp
    if checkout_stage in {"COLLECTING", "REVIEWING"}:
        conf_action = classify_confirmation_action(norm_text)
        if conf_action != "UNKNOWN":
            return {"current_intent": "checkout"}

        fast_escape = _rule_fast_route(norm_text)
        if fast_escape in {
            "human_handoff",
            "fallback",
            "order_tracking",
            "customer_profile",
            "smalltalk",
            "flower_detail",
            "floral_advisor",
        }:
            logger.info(f"[Router] Side-route/Escape checkout -> {fast_escape} (giữ checkout_stage={checkout_stage})")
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
    intent = state.get("current_intent") or "human_handoff"
    if intent == "fallback":
        return "human_handoff"
    return intent if intent in VALID_INTENTS else "human_handoff"