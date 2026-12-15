from __future__ import annotations

import re

from langchain_core.messages import AIMessage

from backend.agent.router import get_last_user_text
from backend.agent.state import AgentState
from backend.core.config import settings
from backend.domain.flower_matcher import canon_vi
from backend.domain.parsers_vi import parse_phone_vi
from backend.services.handoff_service import (
    add_ticket_message,
    create_support_ticket,
    get_active_ticket_for_session,
)

_COMPLAINT_RE = re.compile(
    r"\b(?:"
    r"khiếu\s+nại|hoàn\s+tiền|đổi\s+trả|"
    r"hoa\s+(?:héo|hư(?:\s+hỏng)?|dập)|"
    r"giao\s+(?:sai|trễ|muộn)|thái\s+độ"
    r")\b",
    flags=re.IGNORECASE,
)

_CUSTOM_DESIGN_RE = re.compile(
    r"\b(?:"
    r"(?:cắm|bó|làm|thiết\s*kế|mix|phối)\s+(?:theo\s+yêu\s*cầu|riêng|giống\s+(?:ảnh|hình)|theo\s+(?:ảnh|hình|mẫu\s+ảnh))"
    r"|yêu\s*cầu\s+(?:cắm\s+)?riêng|thiết\s*kế\s+mẫu\s+riêng"
    r"|(?:thêm|bớt|bỏ|thay)\s+(?:bớt\s+)?(?:hoa|lá|phụ\s+kiện)\s+(?:vào|trong)\s+(?:bó|giỏ|hộp|kệ)"
    r")\b",
    flags=re.IGNORECASE,
)

def _classify_ticket(norm_text: str) -> tuple[str, str]:
    if _COMPLAINT_RE.search(norm_text):
        return "COMPLAINT", "HIGH"
    if _CUSTOM_DESIGN_RE.search(norm_text):
        return "CUSTOM_DESIGN", "NORMAL"
    return "HUMAN_AGENT", "NORMAL"

def _extract_contact_context(user_text: str, state: AgentState) -> tuple[str, str, str]:
    draft = state.get("order_draft") or {}
    last_order = state.get("last_order") or {}
    last_delivery = state.get("last_delivery_info") or {}

    phone = ""
    for cand in re.findall(r"(?:\+?84|0)[\d\s.\-]{8,13}", user_text):
        clean_p, err = parse_phone_vi(cand)
        if clean_p and not err:
            phone = clean_p
            break
    if not phone:
        phone = str(draft.get("phone") or last_delivery.get("phone") or "")

    customer_name = str(draft.get("customer_name") or last_delivery.get("customer_name") or "")

    oid_match = re.search(r"\b(flora-[a-z0-9\-]+)\b", user_text, flags=re.IGNORECASE)
    order_id = oid_match.group(1).upper() if oid_match else str(last_order.get("order_id") or "")

    return phone, customer_name, order_id


def human_handoff_node(state: AgentState) -> dict:
    user_text = get_last_user_text(state).strip()
    norm_text = canon_vi(user_text)
    session_id = str(state.get("session_id") or "anonymous")
    hotline = getattr(settings, "shop_hotline", "1900 633 045")

    phone, customer_name, order_id = _extract_contact_context(user_text, state)
    active_ticket = get_active_ticket_for_session(session_id)

    # 1. Đã có ticket đang mở trong phiên -> ghi tiếp tin nhắn vào luồng nhân viên
    if active_ticket:
        updated = add_ticket_message(
            ticket_id=active_ticket["ticket_id"],
            sender_role="CUSTOMER",
            sender_name=customer_name or "Khách hàng",
            content=user_text,
        )
        msg = (
            f"Em đã chuyển tiếp tin nhắn này vào phiếu hỗ trợ **`{updated['ticket_id']}`** cho nhân viên phụ trách rồi ạ 🌷\n"
            "Anh/chị có thể nhắn thêm thông tin (SĐT, mã đơn hoặc yêu cầu chi tiết) tại đây, "
            'hoặc nhắn **"Quay lại trợ lý AI"** bất cứ lúc nào để tiếp tục tìm hoa tự động nhé.'
        )
        return {
            "handoff_active": True,
            "handoff_ticket": updated,
            "frontend_cards": [],
            "payment_qr": None,
            "ui_action": None,
            "messages": [AIMessage(content=msg)],
        }

    # 2. Tạo ticket hỗ trợ mới
    category, priority = _classify_ticket(norm_text)
    ticket = create_support_ticket(
        session_id=session_id,
        summary=user_text or "Khách hàng yêu cầu gặp nhân viên tư vấn",
        category=category,
        priority=priority,
        phone=phone,
        customer_name=customer_name,
        order_id=order_id,
        initial_message=user_text or "Yêu cầu kết nối nhân viên tư vấn.",
    )

    if category == "COMPLAINT":
        opening = (
            "Em rất xin lỗi về trải nghiệm chưa trọn vẹn của anh/chị ạ 🙏 "
            "Em đã tạo **phiếu ưu tiên cao** và chuyển ngay cho quản lý chăm sóc khách hàng xử lý."
        )
    elif category == "CUSTOM_DESIGN":
        opening = (
            "Dạ với yêu cầu **cắm/phối hoa thiết kế riêng**, em đã chuyển trực tiếp cho thợ cắm hoa (florist) "
            "của tiệm để tư vấn nguyên liệu và báo giá chính xác nhất cho anh/chị ạ 💐"
        )
    else:
        opening = "Dạ em đã kết nối yêu cầu của anh/chị đến **tư vấn viên của FloraConsult** rồi ạ 🌷"

    extra_ask = (
        ""
        if phone
        else "\n- Anh/chị nhắn thêm **số điện thoại** (và **mã đơn** nếu có) để nhân viên gọi hỗ trợ nhanh nhất nhé!"
    )

    msg = (
        f"{opening}\n\n"
        f"- **Mã phiếu hỗ trợ:** `{ticket['ticket_id']}`\n"
        f"- **Hotline khẩn cấp:** `{hotline}`{extra_ask}\n\n"
        '*(Phiên chat hiện đang chuyển sang chế độ hỗ trợ nhân viên — anh/chị có thể nhắn tiếp tại đây hoặc nhắn **"Quay lại trợ lý AI"** bất cứ lúc nào)*'
    )

    return {
        "handoff_active": True,
        "handoff_ticket": ticket,
        "frontend_cards": [],
        "payment_qr": None,
        "ui_action": None,
        "messages": [AIMessage(content=msg)],
    }


# Alias tương thích ngược cho các module cũ đang import fallback_node
fallback_node = human_handoff_node