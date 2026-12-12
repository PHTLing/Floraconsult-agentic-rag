from __future__ import annotations

import re
from langchain_core.messages import AIMessage

from backend.agent.router import get_last_user_text
from backend.agent.state import AgentState
from backend.domain.parsers_vi import format_vnd, normalize_text, parse_phone_vi
from backend.services.crm_aftercare_service import get_customer_profile, save_customer_occasion
from backend.services.order_service import cancel_order, get_order_tracking


def order_tracking_node(state: AgentState) -> dict:
    user_text = get_last_user_text(state)
    norm = normalize_text(user_text)

    oid_match = re.search(r"\b(flora-[a-z0-9\-]+)\b", norm)
    order_id = oid_match.group(1).upper() if oid_match else None

    phone_match = re.search(r"(0|\+84)[\d\s.\-]{8,13}", user_text)
    phone, _ = parse_phone_vi(phone_match.group()) if phone_match else (None, None)

    # Nếu khách yêu cầu hủy đơn đã đặt kèm mã đơn
    if order_id and any(kw in norm for kw in ["hủy đơn", "hủy mã", "cancel"]):
        res = cancel_order(order_id, reason="Khách yêu cầu hủy qua chatbot")
        if res.get("success"):
            reply = f"Dạ em đã hủy đơn hàng **`{order_id}`** và hoàn trả nguyên liệu về kho rồi ạ 🌷"
        else:
            reply = f"⚠️ {res.get('error', 'Không thể hủy đơn hàng này.')}"
        return {"messages": [AIMessage(content=reply)], "frontend_cards": [], "payment_qr": None}

    if not order_id and not phone:
        last_ord = state.get("last_order")
        if last_ord and last_ord.get("order_id"):
            order_id = last_ord["order_id"]
        else:
            return {
                "messages": [
                    AIMessage(
                        content="Anh/chị cho em xin **mã đơn hàng** (ví dụ `FLORA-...`) hoặc **số điện thoại đặt hàng** để em kiểm tra giúp mình nhé ạ 🌷"
                    )
                ],
                "frontend_cards": [],
                "payment_qr": None,
            }

    orders = get_order_tracking(order_id=order_id, phone=phone)
    if not orders:
        return {
            "messages": [
                AIMessage(content="Em chưa tìm thấy đơn hàng nào khớp với thông tin anh/chị cung cấp ạ.")
            ],
            "frontend_cards": [],
            "payment_qr": None,
        }

    blocks = []
    qr_payload = None
    for idx, o in enumerate(orders):
        items_str = ", ".join(f"{it['flower_name']} (×{it['quantity']})" for it in o.get("items") or [])
        line = (
            f"📦 **Đơn `{o['order_id']}`** — Trạng thái: **{o['order_status']}** | Thanh toán: **{o['payment_status']}**\n"
            f"- Sản phẩm: {items_str}\n"
            f"- Giao lúc: {o['delivery_time']} ngày {o['delivery_date']} tới {o['delivery_address']}\n"
            f"- Tổng tiền: **{format_vnd(o['total_amount'])}**"
        )
        blocks.append(line)
        if idx == 0 and o.get("payment") and o["payment"].get("status") == "PENDING":
            qr_payload = o["payment"]

    return {
        "messages": [AIMessage(content="\n\n".join(blocks))],
        "frontend_cards": [],
        "payment_qr": qr_payload,
    }


def customer_profile_node(state: AgentState) -> dict:
    user_text = get_last_user_text(state)
    phone_match = re.search(r"(0|\+84)[\d\s.\-]{8,13}", user_text)
    phone, _ = parse_phone_vi(phone_match.group()) if phone_match else (None, None)

    if not phone and state.get("last_delivery_info"):
        phone = state["last_delivery_info"].get("phone")

    if not phone:
        return {
            "messages": [
                AIMessage(
                    content="Anh/chị cho em xin **số điện thoại** để tra cứu hồ sơ thành viên và lịch sử đơn hàng nhé ạ 🌷"
                )
            ],
            "frontend_cards": [],
            "payment_qr": None,
        }

    profile = get_customer_profile(phone)
    if not profile:
        return {
            "messages": [
                AIMessage(
                    content=f"Số điện thoại `{phone}` chưa có giao dịch tại tiệm ạ. Khi anh/chị đặt đơn đầu tiên, hệ thống sẽ tự động tạo hồ sơ tích điểm thành viên nhé 🌷"
                )
            ],
            "frontend_cards": [],
            "payment_qr": None,
        }

    # Hỗ trợ lưu nhanh dịp kỷ niệm: "lưu dịp sinh nhật mẹ 20/10 cho SĐT ..."
    occ_match = re.search(r"(?:lưu dịp|nhắc lịch)\s+(.+?)\s+(\d{1,2})[/\-](\d{1,2})", user_text, re.IGNORECASE)
    occ_note = ""
    if occ_match:
        occ_name = occ_match.group(1).strip()
        mm_dd = f"{int(occ_match.group(3)):02d}-{int(occ_match.group(2)):02d}"
        save_customer_occasion(phone=phone, occasion_name=occ_name, occasion_date=mm_dd)
        occ_note = f"\n✅ Đã lưu nhắc lịch **{occ_name}** vào ngày **{occ_match.group(2)}/{occ_match.group(3)}** hàng năm!\n"
        profile = get_customer_profile(phone) or profile

    occasions_str = (
        ", ".join(f"{o['occasion_name']} ({o['occasion_date']})" for o in profile.get("occasions") or [])
        or "Chưa lưu dịp nào"
    )
    reply = (
        f"👤 **Hồ sơ khách hàng: {profile['full_name']}** (`{profile['phone']}`)\n"
        f"- **Hạng thành viên:** **{profile['tier']}**\n"
        f"- **Tổng đơn đã hoàn tất:** {profile['total_orders']} đơn — **Chi tiêu tích lũy:** {format_vnd(profile['total_spent'])}\n"
        f"- **Địa chỉ mặc định:** {profile.get('default_address') or 'Chưa có'}\n"
        f"- **Dịp đặc biệt đã lưu:** {occasions_str}\n"
        f"{occ_note}"
    )
    return {"messages": [AIMessage(content=reply)], "frontend_cards": [], "payment_qr": None}