from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from langchain_core.messages import AIMessage

from backend.agent.router import get_last_user_text
from backend.agent.state import AgentState
from backend.core.config import settings
from backend.core.llm import invoke_structured
from backend.core.logging import logger
from backend.domain.flower_matcher import canon_vi, resolve_flower_reference
from backend.domain.parsers_vi import (
    classify_confirmation_action,
    extract_date_time_from_sentence,
    format_date_plus_days,
    format_vnd,
    get_days_until_delivery,
    parse_phone_vi,
)
from backend.domain.schemas import LLMOrderExtractionOutput, OrderDraft, OrderItemInput
from backend.services.catalog_service import get_flower_detail
from backend.services.order_service import create_realtime_order
from backend.services.shipping_payment_service import calculate_shipping_quote

_ADDRESS_MARKER_RE = re.compile(
    r"\b(?:"
    r"phường|p\.\s*\d+|xã|thị\s*trấn|"
    r"quận|q\.\s*\d+|huyện|thành\s*phố|tp\.?\s*(?:hcm|hồ\s*chí\s*minh|thủ\s*đức)|thủ\s*đức|"
    r"khu\s*đô\s*thị|kđt|khu\s*phố|kp\.?\s*\d+|ấp|tổ\s*\d+|"
    r"đường|hẻm|ngõ|ngách|quốc\s*lộ|tỉnh\s*lộ|xa\s*lộ|đại\s*lộ|"
    r"tòa\s*nhà|chung\s*cư|căn\s*hộ|block|lô\s+[a-z0-9]+|"
    r"đhqg|đại\s*học|ký\s*túc\s*xá|ktx|bệnh\s*viện|sân\s*bay|nhà\s*ga|bến\s*xe|"
    r"vincom|vinhomes|landmark|aeon|gigamall|crescent|estella|takashimaya|bitexco"
    r")\b",
    flags=re.IGNORECASE,
)

def _unaccent_vi(text: str) -> str:
    nfc = unicodedata.normalize("NFC", text or "").lower().replace("đ", "d")
    nfd = unicodedata.normalize("NFD", nfc)
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", stripped).strip()


def _get_last_user_text(state_or_messages: Any) -> str:
    if isinstance(state_or_messages, dict):
        return get_last_user_text(state_or_messages).strip()
    return get_last_user_text({"messages": state_or_messages}).strip()


def _merge_address_edit(old_address: str, new_fragment: str) -> str:
    clean_new = new_fragment.strip().strip(".,;!?")
    if not clean_new:
        return old_address

    house_only = re.match(r"^(?:số\s*)?(\d+[a-zA-Z0-9/\-]*)$", clean_new, flags=re.IGNORECASE)
    if house_only and old_address:
        old_street = re.match(
            r"^(?:số\s*)?\d+[a-zA-Z0-9/\-]*\s+(.+)$", old_address.strip(), flags=re.IGNORECASE
        )
        if old_street:
            return f"{house_only.group(1)} {old_street.group(1)}"

    return clean_new

def _extract_standalone_address(text: str, current_draft: dict) -> str:
    norm = canon_vi(text)
    if re.search(r"\b(?:phí\s*ship|bao\s*nhiêu|mất\s*bao\s*lâu)\b", norm):
        return ""
    if not _ADDRESS_MARKER_RE.search(text):
        return ""

    # Loại bỏ các phần thông tin không phải địa chỉ nếu khách nhập gộp nhiều trường
    cleaned = text.strip()
    cleaned = re.sub(
        r"(?:(?:đổi|sửa|cập\s*nhật)\s+)?(?:tên(?:\s+người\s+nhận)?|người\s+nhận)\s*(?:là|thành|sang|qua|:)?\s*[^,;\n]+",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"(?:sđt|số\s+điện\s+thoại|điện\s+thoại)?\s*(?:\+?84|0)[\d\s.\-]{8,13}",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"(?:lời\s*chúc|nội\s*dung\s*thiệp|ghi\s*thiệp)\s*(?:là|thành|:)?\s*[\"']?.+?[\"']?$",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b(?:vào\s+lúc|lúc)\s+\d{1,2}(?::\d{2}|h\d{0,2}|g\d{0,2})\b|\b(?:ngày\s+)?\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b(?:hôm\s+nay|ngày\s+mai|ngày\s+mốt)\b|\b(?:giao\s+)?(?:hỏa\s+tốc|tiêu\s+chuẩn)\b|\b(?:thanh\s+toán\s+)?(?:cod|vietqr|chuyển\s+khoản|tiền\s+mặt)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s*,\s*(?:,\s*)+", ", ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:-\n\t")

    if len(cleaned) >= 6 and _ADDRESS_MARKER_RE.search(cleaned):
        return _merge_address_edit(current_draft.get("delivery_address", ""), cleaned)
    return ""

def _detect_flower_change_request(
    user_text: str, norm_text: str, stage: str, draft_dict: dict, action: str
) -> tuple[bool, str]:
    """
    Nhận diện ý định đổi mẫu hoa ở cả COLLECTING lẫn REVIEWING:
    - 'đổi sang Nắng Mai', 'thay bằng Tulip Hồng', 'chuyển qua mã 15676', 'đổi sang mẫu thứ 2'
    - 'lấy mẫu thứ 2 đi', 'chọn Bó Hồng Đỏ nhé' (khi đã có sản phẩm trong giỏ nháp và không phải ADD_MORE)
    Trả về (is_flower_change, extracted_target_phrase).
    """
    if not draft_dict.get("items") or stage not in {"COLLECTING", "REVIEWING"} or action == "ADD_MORE":
        return False, ""

    # Loại trừ các lệnh đổi trường giao nhận (địa chỉ, tên, sđt, ngày giờ, thiệp, thanh toán)
    non_flower_edit_re = re.compile(
        r"\b(?:đổi|thay|chuyển|sửa|cập\s*nhật)\s+(?:lại\s+)?"
        r"(?:địa\s*chỉ|nơi\s*nhận|chỗ\s*giao|tên|người\s*nhận|sđt|số\s*điện\s*thoại|"
        r"ngày|giờ|thời\s*gian|lời\s*chúc|thiệp|thanh\s*toán|hình\s*thức\s*giao)\b",
        flags=re.IGNORECASE,
    )
    if non_flower_edit_re.search(norm_text):
        return False, ""

    # 1. Lệnh đổi/thay/chuyển sang mẫu khác hoặc tên hoa trực tiếp
    swap_m = re.search(
        r"\b(?:đổi|thay|chuyển|sửa)\s+(?:lại\s+)?(?:mẫu\s+)?(?:sang|qua|thành|bằng|lấy)\s+([^,;\n]+)",
        user_text.strip(),
        flags=re.IGNORECASE,
    )
    if swap_m:
        target = re.split(
            r"\b(?:và|rồi|với|giao\s+(?:tới|đến|qua|về)|lúc|ngày|địa\s+chỉ|sđt|người\s+nhận)\b",
            swap_m.group(1).strip(),
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip(" .!?")
        # Tránh nhầm với "đổi sang số 30 Nguyễn Đình Chiểu" hoặc "đổi sang giao hỏa tốc" / "đổi sang COD"
        if target and not re.match(
            r"^(?:số\s+\d+\s+\S+|giao\s+|hỏa\s+tốc|tiêu\s+chuẩn|cod|vietqr|chuyển\s+khoản|tiền\s+mặt)",
            target,
            flags=re.IGNORECASE,
        ):
            return True, target

    # 2. Khách chọn lại một mẫu cụ thể khi đã có giỏ nháp ("lấy mẫu thứ 2 đi", "đặt Bó Hồng Đỏ nhé")
    reselect_m = re.search(
        r"\b(?:lấy|chọn|đặt|mua)\s+(?:lại\s+)?((?:mẫu\s+(?:đầu|thứ|số)\S*|mã\s*[:\-]?\s*\d{3,7}|(?:bó|giỏ|hộp|kệ|lẵng|bình|chậu)\s+\S+)[^,;\n]*)",
        user_text.strip(),
        flags=re.IGNORECASE,
    )
    if reselect_m:
        return True, reselect_m.group(1).strip(" .!?")

    return False, ""


def _extract_quantity_update(norm_text: str) -> int | None:
    m = re.search(
        r"\b(?:đổi|sửa|chỉnh|cập\s*nhật|tăng|giảm|lấy)\s+(?:số\s+lượng\s+)?(?:lên|xuống|thành|là)?\s*(\d{1,2})\s*(?:bó|giỏ|hộp|kệ|lẵng|bình|chậu|mẫu|cái)?\b",
        norm_text,
    )
    if m:
        val = int(m.group(1))
        if 1 <= val <= 50:
            return val
    return None


def _extract_fields_rule_based(text: str, current_draft: dict) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    norm = canon_vi(text)

    # 1. Tên người nhận (hỗ trợ cả nhập mới và "đổi tên người nhận thành ...")
    name_match = re.search(
        r"(?:(?:đổi|sửa|cập\s*nhật)\s+)?(?:tên(?:\s+người\s+nhận)?|người\s+nhận)\s*(?:là|thành|sang|qua|:)?\s*([^,;\n]+)",
        text.strip(),
        flags=re.IGNORECASE,
    )
    if name_match:
        raw_name = re.split(
            r"\b(?:sđt|số\s+điện\s+thoại|điện\s+thoại|giao\s+(?:tới|đến|qua|về)|địa\s+chỉ|lúc|ngày)\b",
            name_match.group(1).strip(),
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip(" ,.;:")
        if raw_name and len(raw_name) >= 2:
            updates["customer_name"] = raw_name

    # 2. Số điện thoại
    phone_candidates = re.findall(r"(?:\+?84|0)[\d\s.\-]{8,13}", text)
    for cand in phone_candidates:
        clean_p, err = parse_phone_vi(cand)
        if clean_p and not err:
            updates["phone"] = clean_p
            break

    # 3. Ngày & giờ giao hàng
    d_val, t_val = extract_date_time_from_sentence(text)
    if d_val:
        updates["delivery_date"] = d_val
    if t_val:
        updates["delivery_time"] = t_val

    # 4. Hình thức giao hàng
    if any(k in norm for k in ["hỏa tốc", "giao nhanh", "gấp", "express"]):
        updates["delivery_type"] = "EXPRESS"
    elif any(k in norm for k in ["tiêu chuẩn", "giao thường", "standard"]):
        updates["delivery_type"] = "STANDARD"

    # 5. Phương thức thanh toán
    if any(k in norm for k in ["cod", "tiền mặt", "thanh toán khi nhận", "nhận hàng trả tiền"]):
        updates["payment_method"] = "COD"
    elif any(k in norm for k in ["vietqr", "chuyển khoản", "quét mã", "qr"]):
        updates["payment_method"] = "VIETQR"

    # 6. Đổi / nhập địa chỉ
    addr_match = re.search(
        r"(?:đổi|sửa|chuyển|cập\s*nhật)\s+(?:địa\s*chỉ|nơi\s*nhận|chỗ\s*giao)\s*(?:sang|qua|thành|về|tới|đến|là|:)?\s*(.+)$",
        text.strip(),
        flags=re.IGNORECASE,
    )
    if not addr_match:
        addr_match = re.search(
            r"(?:giao\s+(?:tới|đến|qua|về)|địa\s*chỉ\s*(?:là|:)?)\s+([^;\n]+)",
            text.strip(),
            flags=re.IGNORECASE,
        )
    if not addr_match:
        addr_match = re.search(
            r"\bgiao\s+(\d+[a-zA-Z0-9/\-]*\s+[^;\n]+)$",
            text.strip(),
            flags=re.IGNORECASE,
        )

    if addr_match:
        raw_addr = addr_match.group(1).strip()
        raw_addr = re.split(
            r"(?:,\s*|\s+)(?:lúc|vào\s+lúc|ngày|hôm\s+nay|ngày\s+mai|giao\s+hỏa\s+tốc|giao\s+tiêu\s+chuẩn|sđt|điện\s+thoại|thanh\s+toán|cod|vietqr)\b",
            raw_addr,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip(" ,.;")
        if raw_addr:
            updates["delivery_address"] = _merge_address_edit(
                current_draft.get("delivery_address", ""), raw_addr
            )
    else:
        standalone_addr = _extract_standalone_address(text, current_draft)
        if standalone_addr:
            updates["delivery_address"] = standalone_addr

    # 7. Lời chúc trên thiệp
    card_match = re.search(
        r"(?:lời\s*chúc|nội\s*dung\s*thiệp|ghi\s*thiệp)\s*(?:là|thành|:)?\s*[\"']?(.+?)[\"']?$",
        text.strip(),
        flags=re.IGNORECASE,
    )
    if card_match:
        updates["card_message"] = card_match.group(1).strip()

    return updates


def _extract_fields_with_llm(
    text: str, current_draft: dict, pending_missing: list[str] | None = None
) -> dict[str, Any]:
    missing_hint = (
        f"Hệ thống vừa hỏi khách bổ sung: {', '.join(pending_missing)}. "
        "Nếu tin nhắn là tên địa danh, tòa nhà, khu đô thị hoặc khu vực giao hàng thì gán vào delivery_address.\n"
        if pending_missing
        else ""
    )
    prompt = (
        "Trích xuất các trường thông tin đặt hoa CÓ XUẤT HIỆN hoặc ĐƯỢC YÊU CẦU SỬA từ tin nhắn khách hàng.\n"
        f"{missing_hint}"
        "Trường nào không nhắc tới thì để null, tuyệt đối không suy đoán.\n"
        "Nếu khách sửa một phần dựa trên thông tin đơn hiện tại (ví dụ địa chỉ cũ là '29 Nguyễn Đình Chiểu' "
        "và khách nói 'đổi qua số 30'), trả về đầy đủ '30 Nguyễn Đình Chiểu'.\n\n"
        f"Đơn nháp hiện tại: {json.dumps(current_draft, ensure_ascii=False)}\n"
        f'Tin nhắn khách: "{text}"'
    )
    try:
        parsed = invoke_structured(prompt, LLMOrderExtractionOutput)
        if not parsed:
            return {}

        data = parsed.model_dump(exclude_none=True)
        cleaned: dict[str, Any] = {}

        if data.get("customer_name") and str(data["customer_name"]).strip():
            cleaned["customer_name"] = str(data["customer_name"]).strip()

        if data.get("phone"):
            p, err = parse_phone_vi(str(data["phone"]))
            if p and not err:
                cleaned["phone"] = p

        if data.get("delivery_address") and str(data["delivery_address"]).strip():
            cleaned["delivery_address"] = _merge_address_edit(
                current_draft.get("delivery_address", ""),
                str(data["delivery_address"]),
            )

        if data.get("delivery_date"):
            d_val, _ = extract_date_time_from_sentence(str(data["delivery_date"]))
            if d_val:
                cleaned["delivery_date"] = d_val

        if data.get("delivery_time"):
            _, t_val = extract_date_time_from_sentence(str(data["delivery_time"]))
            if t_val:
                cleaned["delivery_time"] = t_val

        if data.get("delivery_type") in {"STANDARD", "EXPRESS"}:
            cleaned["delivery_type"] = data["delivery_type"]

        if data.get("payment_method") in {"VIETQR", "COD"}:
            cleaned["payment_method"] = data["payment_method"]

        if data.get("card_message") and str(data["card_message"]).strip():
            cleaned["card_message"] = str(data["card_message"]).strip()

        return cleaned
    except Exception as exc:
        logger.warning(f"LLM checkout extraction fallback error: {exc}")
        return {}


def _resolve_target_flower(
    text: str, state: AgentState, allow_fallback: bool = True
) -> tuple[dict | None, int, str]:
    match = resolve_flower_reference(
        text,
        state,
        expected_ui_action="order_flower",
        allow_fallback=allow_fallback,
    )
    return match.flower, match.quantity, match.match_type


def _evaluate_stock_and_preorder(draft: dict) -> tuple[str, str, dict]:
    items = draft.get("items") or []
    if not items:
        return "NEED_ITEM", "", draft

    updated_draft = {**draft}
    has_shortage = False
    shortage_desc = ""
    max_prep = 30

    for it in items:
        detail = get_flower_detail(flower_id=str(it["flower_id"]))
        if not detail:
            return (
                "REJECTED",
                f"⚠️ Mẫu **{it['flower_name']}** hiện đã ngừng kinh doanh, anh/chị chọn mẫu khác giúp em nhé ạ!",
                {**updated_draft, "items": []},
            )
        max_prep = max(max_prep, int(detail.prep_minutes or 45))
        avail = int(getattr(detail, "available_qty", 0))
        req = int(it.get("quantity", 1))
        if avail < req:
            has_shortage = True
            shortage_desc = f"**{detail.name}** (kho hiện còn {avail}, đơn cần {req})"

    if not has_shortage:
        updated_draft["is_preorder"] = False
        updated_draft["_max_prep"] = max_prep
        return "OK", "", updated_draft

    delivery_date = updated_draft.get("delivery_date")
    min_date_str = format_date_plus_days(settings.preorder_min_days)
    if not delivery_date:
        updated_draft["is_preorder"] = True
        updated_draft["payment_method"] = "VIETQR"
        updated_draft["_max_prep"] = max_prep
        return (
            "NEED_PREORDER_DATE",
            (
                f"🌸 Mẫu {shortage_desc} hiện tạm hết hoa tươi giao ngay trong kho. "
                f"Tiệm có nhận **đặt trước nhập hoa mới** nếu ngày giao từ **{min_date_str}** trở đi "
                f"(cách hôm nay ít nhất {settings.preorder_min_days} ngày, thanh toán trước qua VietQR) ạ!"
            ),
            updated_draft,
        )

    days_ahead = get_days_until_delivery(delivery_date)
    if days_ahead is None or days_ahead < settings.preorder_min_days:
        return (
            "REJECTED",
            (
                f"⚠️ Mẫu {shortage_desc} hiện không đủ hoa tươi giao ngay vào ngày **{delivery_date}**. "
                f"Để tiệm kịp nhập hoa mới cho đơn đặt trước, anh/chị chọn ngày giao từ **{min_date_str}** "
                f"trở đi hoặc chọn mẫu khác còn sẵn giúp em nhé ạ!"
            ),
            updated_draft,
        )

    updated_draft["is_preorder"] = True
    updated_draft["payment_method"] = "VIETQR"
    updated_draft["_max_prep"] = max_prep
    return "OK", "", updated_draft


def _build_review_message(draft: dict) -> tuple[str, Any]:
    items = draft.get("items") or []
    subtotal = sum(int(it["unit_price"]) * int(it["quantity"]) for it in items)
    max_prep = int(draft.get("_max_prep", 45))

    quote = calculate_shipping_quote(
        address=draft["delivery_address"],
        delivery_type=draft.get("delivery_type", "STANDARD"),
        delivery_time=draft.get("delivery_time", "10:00"),
        subtotal=subtotal,
        max_prep_minutes=max_prep,
    )
    if not quote.is_deliverable or quote.needs_address_clarification:
        return "", quote

    total = subtotal + quote.final_fee

    items_lines = "\n".join(
        f"- **{it['flower_name']}** × {it['quantity']}: {format_vnd(int(it['unit_price']) * int(it['quantity']))}"
        for it in items
    )
    if settings.space_demo:
        return (
            f"**Kiểm tra đơn đặt thử**\n{items_lines}\n"
            f"Phí giao hàng giả lập: {format_vnd(quote.final_fee)}\n"
            f"Tổng cộng: **{format_vnd(total)}**\n\n"
            "Đã điền sẵn người nhận và địa chỉ mẫu. Không cần nhập thông tin cá nhân.",
            quote,
        )
    ship_type_label = "Giao hỏa tốc" if quote.delivery_type == "EXPRESS" else "Giao tiêu chuẩn"
    pay_label = (
        "Thanh toán khi nhận hàng (COD)"
        if draft.get("payment_method") == "COD"
        else "Chuyển khoản VietQR"
    )
    preorder_tag = (
        "\n- **Loại đơn:** Đặt trước nhập hoa tươi mới (cần thanh toán trước qua VietQR)"
        if draft.get("is_preorder")
        else ""
    )
    card_line = f'\n- **Lời chúc thiệp:** "{draft["card_message"]}"' if draft.get("card_message") else ""

    resolved_note = (
        f" *(≈ {quote.distance_km:.1f} km)*"
        if quote.distance_km is not None
        else ""
    )

    msg = (
        "Em tổng hợp thông tin đơn hàng để anh/chị kiểm tra trước khi chốt nhé 🌷\n\n"
        f"**1. Sản phẩm:**\n{items_lines}\n\n"
        "**2. Giao nhận & Thanh toán:**\n"
        f"- **Người nhận:** {draft['customer_name']} — SĐT: `{draft['phone']}`\n"
        f"- **Địa chỉ:** {draft['delivery_address']}{resolved_note}\n"
        f"- **Thời gian nhận:** {draft['delivery_time']} ngày {draft['delivery_date']}\n"
        f"- **Hình thức giao:** {ship_type_label} ({quote.zone_label}) — Phí ship: **{format_vnd(quote.final_fee)}** *(Dự kiến ~{quote.eta_minutes} phút)*\n"
        f"- **Thanh toán:** {pay_label}{preorder_tag}{card_line}\n\n"
        f"💰 **Tổng thanh toán:** **{format_vnd(total)}**\n\n"
        '👉 Nhắn **"Xác nhận"** để lên đơn, nhắn phần cần sửa nếu muốn đổi thông tin, hoặc nhắn **"Hủy đơn"** nếu chưa đặt ạ.'
    )
    return msg, quote


def checkout_node(state: AgentState) -> dict:
    user_text = _get_last_user_text(state)
    norm_text = canon_vi(user_text)
    stage = state.get("checkout_stage") or "IDLE"
    draft_dict: dict = dict(state.get("order_draft") or {})

    if stage in {"CONFIRMED", "CANCELLED"}:
        draft_dict = {}
        stage = "IDLE"

    action = classify_confirmation_action(user_text)

    # 1. Hủy đơn nháp
    if action == "CANCEL" and stage in {"COLLECTING", "REVIEWING"}:
        return {
            "checkout_stage": "CANCELLED",
            "order_draft": {},
            "frontend_cards": [],
            "payment_qr": None,
            "ui_action": None,
            "messages": [
                AIMessage(
                    content="Dạ em đã hủy đơn nháp này rồi ạ 🌷 Khi nào cần tìm hoặc đặt mẫu khác anh/chị cứ nhắn em nhé!"
                )
            ],
        }

    # 2. Xác nhận chốt đơn khi đang ở REVIEWING
    if action == "CONFIRM" and stage == "REVIEWING":
        try:
            order_obj = OrderDraft(
                customer_name=draft_dict.get("customer_name", ""),
                phone=draft_dict.get("phone", ""),
                delivery_address=draft_dict.get("delivery_address", ""),
                delivery_date=draft_dict.get("delivery_date", ""),
                delivery_time=draft_dict.get("delivery_time", ""),
                delivery_type=draft_dict.get("delivery_type", "STANDARD"),
                payment_method=draft_dict.get("payment_method", "VIETQR"),
                card_message=draft_dict.get("card_message", ""),
                is_preorder=bool(draft_dict.get("is_preorder", False)),
                items=[
                    OrderItemInput(
                        flower_id=str(it["flower_id"]),
                        flower_name=it["flower_name"],
                        quantity=int(it["quantity"]),
                    )
                    for it in (draft_dict.get("items") or [])
                ],
            )
            res = create_realtime_order(order_obj, session_id=state.get("session_id", ""))
            if not res.get("success"):
                return {
                    "checkout_stage": "COLLECTING",
                    "order_draft": draft_dict,
                    "frontend_cards": [],
                    "payment_qr": None,
                    "ui_action": None,
                    "messages": [AIMessage(content=f"⚠️ {res.get('error', 'Không thể tạo đơn hàng.')}")],
                }

            oid = res["order_id"]
            total_fmt = format_vnd(res["total_amount"])
            pay = res.get("payment")
            if pay:
                msg = (
                    f"🎉 **Đặt hàng thành công!** Mã đơn của anh/chị là **`{oid}`**.\n"
                    f"- **Tổng thanh toán:** {total_fmt}\n"
                    f"- **Nội dung chuyển khoản:** `{pay['transfer_content']}`\n"
                    f"- **Giữ lịch đơn đến:** `{pay['expires_at']}`\n\n"
                    + ("Bấm nút xác nhận mô phỏng bên dưới. Không chuyển tiền thật."
                       if settings.space_demo else "Anh/chị quét mã VietQR để thanh toán nhé.")
                )
            else:
                msg = (
                    f"🎉 **Đặt hàng thành công!** Mã đơn của anh/chị là **`{oid}`**.\n"
                    f"- **Tổng thanh toán (COD):** {total_fmt}\n"
                    f"- **Thời gian giao dự kiến:** ~{res.get('eta_minutes', 60)} phút\n\n"
                    "Tiệm đã tiếp nhận đơn và đang chuẩn bị hoa tươi cho anh/chị ạ 🌷"
                )

            return {
                "checkout_stage": "CONFIRMED",
                "order_draft": draft_dict,
                "last_order": res,
                "last_delivery_info": {
                    "customer_name": draft_dict.get("customer_name", ""),
                    "phone": draft_dict.get("phone", ""),
                    "delivery_address": draft_dict.get("delivery_address", ""),
                },
                "frontend_cards": [],
                "payment_qr": pay,
                "ui_action": None,
                "messages": [AIMessage(content=msg)],
            }
        except Exception as exc:
            logger.exception(f"Order confirmation error: {exc}")
            return {
                "checkout_stage": "REVIEWING",
                "order_draft": draft_dict,
                "frontend_cards": [],
                "ui_action": None,
                "messages": [AIMessage(content=f"⚠️ Có lỗi khi lên đơn: {exc}")],
            }

    # 3. Đổi mẫu hoa, cập nhật số lượng hoặc thêm sản phẩm vào giỏ nháp (hỗ trợ cả COLLECTING & REVIEWING)
    is_flower_change, change_target = _detect_flower_change_request(
        user_text, norm_text, stage, draft_dict, action
    )
    flower_just_added = False
    fuzzy_note = ""
    previous_items = [dict(x) for x in (draft_dict.get("items") or [])]

    if is_flower_change:
        new_flower, new_qty, match_type = _resolve_target_flower(
            change_target or user_text, state, allow_fallback=False
        )
        if not new_flower and change_target and change_target != user_text:
            new_flower, new_qty, match_type = _resolve_target_flower(
                user_text, state, allow_fallback=False
            )

        if match_type == "suggest" and new_flower:
            return {
                "checkout_stage": stage,
                "order_draft": draft_dict,
                "frontend_cards": [],
                "payment_qr": None,
                "ui_action": None,
                "messages": [
                    AIMessage(
                        content=(
                            f"Em chưa tìm thấy chính xác tên mẫu vừa nhắn, ý anh/chị muốn đổi sang mẫu "
                            f"**{new_flower['name']}** ({format_vnd(int(new_flower['price']))}) phải không ạ? "
                            "Anh/chị nhắn lại tên mẫu hoặc mã số giúp em nhé 🌷"
                        )
                    )
                ],
            }
        if not new_flower:
            return {
                "checkout_stage": stage,
                "order_draft": draft_dict,
                "frontend_cards": [],
                "payment_qr": None,
                "ui_action": None,
                "messages": [
                    AIMessage(
                        content=(
                            "Dạ anh/chị muốn đổi sang mẫu hoa nào ạ? "
                            "Anh/chị nhắn tên mẫu, mã số hoặc số thứ tự mẫu trong danh sách gợi ý giúp em nhé 🌷"
                        )
                    )
                ],
            }

        # Nếu khách không gõ số lượng mới khi đổi mẫu, giữ nguyên số lượng của mẫu trước đó
        has_explicit_qty = bool(
            re.search(r"\b\d{1,2}\s*(?:bó|giỏ|hộp|kệ|lẵng|bình|chậu|mẫu|cái)\b", norm_text)
        )
        final_qty = new_qty if has_explicit_qty else int(previous_items[0].get("quantity", 1))

        draft_dict["items"] = [
            {
                "flower_id": str(new_flower["id"]),
                "flower_name": new_flower["name"],
                "quantity": final_qty,
                "unit_price": int(new_flower["price"]),
            }
        ]
        draft_dict.pop("is_preorder", None)
        flower_just_added = True
        if match_type == "fuzzy":
            fuzzy_note = f"*(Em hiểu ý anh/chị muốn đổi sang mẫu **{new_flower['name']}** nhé ạ)*\n"
    elif not draft_dict.get("items") or action == "ADD_MORE":
        flower, qty, match_type = _resolve_target_flower(
            user_text, state, allow_fallback=True
        )
        if match_type == "suggest" and flower:
            return {
                "checkout_stage": "COLLECTING",
                "order_draft": draft_dict,
                "frontend_cards": [],
                "payment_qr": None,
                "ui_action": None,
                "messages": [
                    AIMessage(
                        content=(
                            f"Em chưa tìm thấy chính xác tên mẫu vừa nhắn, ý anh/chị muốn đặt mẫu "
                            f"**{flower['name']}** ({format_vnd(int(flower['price']))}) phải không ạ? "
                            "Nếu đúng anh/chị nhắn xác nhận tên mẫu giúp em nhé 🌷"
                        )
                    )
                ],
            }
        if not flower:
            return {
                "checkout_stage": "COLLECTING",
                "order_draft": draft_dict,
                "frontend_cards": [],
                "payment_qr": None,
                "ui_action": None,
                "messages": [
                    AIMessage(
                        content="Anh/chị muốn đặt mẫu hoa nào ạ? Hãy chọn từ danh sách gợi ý hoặc nhắn tên/mã mẫu giúp em nhé 🌷"
                    )
                ],
            }
        items = list(draft_dict.get("items") or [])
        merged = False
        for existing in items:
            if str(existing["flower_id"]) == str(flower["id"]):
                existing["quantity"] = int(existing["quantity"]) + qty
                merged = True
                break
        if not merged:
            items.append(
                {
                    "flower_id": str(flower["id"]),
                    "flower_name": flower["name"],
                    "quantity": qty,
                    "unit_price": int(flower["price"]),
                }
            )
        draft_dict["items"] = items
        flower_just_added = True
    elif draft_dict.get("items"):
        updated_qty = _extract_quantity_update(norm_text)
        if updated_qty is not None:
            draft_dict["items"][0]["quantity"] = updated_qty
            flower_just_added = True

    # 4. Trích xuất thông tin mới hoặc thông tin cần chỉnh sửa
    rule_updates = {} if settings.space_demo else _extract_fields_rule_based(user_text, draft_dict)
    draft_dict.update(rule_updates)

    required_fields = ["customer_name", "phone", "delivery_address", "delivery_date", "delivery_time"]
    missing_before_llm = [f for f in required_fields if not draft_dict.get(f)]

    # Tránh gọi LLM thừa khi lượt vừa rồi khách chỉ chọn/đổi hoa và không nhập kèm thông tin giao nhận
    has_delivery_hint = bool(
        rule_updates
        or re.search(r"\d{4,}", user_text)
        or any(
            kw in norm_text
            for kw in [
                ",", "đường", "quận", "phường", "giao", "tên", "người nhận",
                "sđt", "điện thoại", "lúc", "ngày", "hôm nay", "mai", "địa chỉ", "thiệp",
            ]
        )
    )
    need_llm_for_edit = (
        stage == "REVIEWING" and action == "UNKNOWN" and not rule_updates and not flower_just_added
    )
    need_llm_for_missing = (
        len(missing_before_llm) > 0
        and (not flower_just_added or has_delivery_hint)
        and len(user_text.split()) >= 2
    )

    if not settings.space_demo and (need_llm_for_edit or need_llm_for_missing):
        llm_updates = _extract_fields_with_llm(
            user_text, draft_dict, state.get("pending_missing_fields")
        )
        for k, v in llm_updates.items():
            if k not in rule_updates:
                draft_dict[k] = v

    if settings.space_demo:
        draft_dict.update(
            customer_name="Khách Demo", phone="0000000000",
            delivery_address="Vườn Hoa Demo, Quận 3, TP.HCM",
            delivery_date=format_date_plus_days(4), delivery_time="10:00",
            payment_method="VIETQR", card_message="",
        )

    # 5. Kiểm tra tồn kho & điều kiện đặt trước (>= 3 ngày)
    stock_status, stock_msg, draft_dict = _evaluate_stock_and_preorder(draft_dict)
    if stock_status == "REJECTED":
        return {
            "checkout_stage": "COLLECTING" if draft_dict.get("items") else "IDLE",
            "order_draft": draft_dict,
            "frontend_cards": [],
            "payment_qr": None,
            "ui_action": None,
            "messages": [AIMessage(content=stock_msg)],
        }

    # 6. Kiểm tra các trường còn thiếu
    field_labels = {
        "customer_name": "tên người nhận",
        "phone": "số điện thoại",
        "delivery_address": "địa chỉ giao hàng",
        "delivery_date": "ngày nhận",
        "delivery_time": "giờ nhận",
    }
    missing = [field_labels[f] for f in required_fields if not draft_dict.get(f)]

    items_summary = ", ".join(
        f"**{it['flower_name']} (×{it['quantity']})**" for it in (draft_dict.get("items") or [])
    )

    if missing:
        prefix = f"{stock_msg}\n\n" if stock_msg else f"{fuzzy_note}Em đã ghi nhận mẫu {items_summary} rồi ạ 🌷\n"
        msg = (
            f"{prefix}Để lên đơn và tính phí giao hàng chính xác, anh/chị cho em xin thêm: "
            f"**{', '.join(missing)}** nhé!\n"
            "*(Ví dụ: Tên Lan, SĐT 0901234567, giao đến 123 Nguyễn Huệ Q1 lúc 17h ngày 15/12, giao hỏa tốc)*"
        )
        return {
            "checkout_stage": "COLLECTING",
            "order_draft": draft_dict,
            "pending_missing_fields": missing,
            "frontend_cards": [],
            "payment_qr": None,
            "ui_action": None,
            "messages": [AIMessage(content=msg)],
        }

    # 7. Đủ toàn bộ thông tin -> Chuyển sang REVIEWING
    review_text, quote = _build_review_message(draft_dict)

    if not quote.is_deliverable:
        draft_dict.pop("delivery_address", None)
        return {
            "checkout_stage": "COLLECTING",
            "order_draft": draft_dict,
            "pending_missing_fields": ["địa chỉ giao hàng"],
            "frontend_cards": [],
            "payment_qr": None,
            "ui_action": None,
            "messages": [AIMessage(content=f"{fuzzy_note}⚠️ {quote.reject_reason}")],
        }

    if quote.needs_address_clarification:
        return {
            "checkout_stage": "COLLECTING",
            "order_draft": draft_dict,
            "pending_missing_fields": ["địa chỉ giao hàng (bổ sung Phường/Quận)"],
            "frontend_cards": [],
            "payment_qr": None,
            "ui_action": None,
            "messages": [AIMessage(content=f"{fuzzy_note}📍 {quote.note}")],
        }

    return {
        "checkout_stage": "REVIEWING",
        "order_draft": draft_dict,
        "pending_missing_fields": [],
        "frontend_cards": [],
        "payment_qr": None,
        "ui_action": None,
        "messages": [AIMessage(content=f"{fuzzy_note}{review_text}")],
    }
