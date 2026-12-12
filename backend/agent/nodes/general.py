from __future__ import annotations

from langchain_core.messages import AIMessage

from backend.agent.router import get_last_user_text
from backend.agent.state import AgentState
from backend.core.config import settings
from backend.domain.parsers_vi import normalize_text


def smalltalk_node(state: AgentState) -> dict:
    norm = normalize_text(get_last_user_text(state))

    if any(k in norm for k in ["phí ship", "giao hàng", "bao lâu"]):
        reply = (
            "Dạ tiệm hỗ trợ giao tiêu chuẩn (từ **30.000đ**, miễn phí cho đơn từ **1.500.000đ**) "
            "và **giao hỏa tốc nội thành chỉ từ 60–90 phút** ạ 🌷\n"
            "Anh/chị cho em xin quận/địa chỉ nhận hoa để em báo phí chính xác nhé!"
        )
    elif any(k in norm for k in ["thanh toán", "chuyển khoản", "cod"]):
        reply = (
            "Dạ tiệm hỗ trợ **chuyển khoản VietQR tự động xác nhận 24/7** và **thanh toán khi nhận hàng (COD)** ạ 🌷"
        )
    elif any(k in norm for k in ["cảm ơn", "thanks"]):
        reply = "Dạ em cảm ơn anh/chị ạ 🌷 Cần tìm mẫu hoa hoặc đặt giao tận nơi anh/chị cứ nhắn em nhé!"
    else:
        reply = (
            "Dạ em chào anh/chị 🌷 Em là trợ lý tư vấn của **FloraConsult**.\n"
            "Em có thể giúp anh/chị **tìm mẫu hoa theo ngân sách/dịp tặng**, **kiểm tra tồn kho hoa tươi**, "
            "**đặt giao hỏa tốc** hoặc **tra cứu đơn hàng** ạ!"
        )

    return {"messages": [AIMessage(content=reply)], "frontend_cards": [], "payment_qr": None}


def fallback_node(state: AgentState) -> dict:
    reply = (
        "Dạ trường hợp này em xin chuyển bộ phận chăm sóc khách hàng hỗ trợ trực tiếp cho anh/chị ạ 🌷\n"
        f"Anh/chị có thể để lại **SĐT + mã đơn hàng** tại đây hoặc gọi nhanh hotline **{settings.shop_hotline}** để được xử lý ngay nhé!"
    )
    return {"messages": [AIMessage(content=reply)], "frontend_cards": [], "payment_qr": None}