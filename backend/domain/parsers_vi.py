from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Literal

from backend.domain.constants import (
    ARRANGEMENT_ALIASES,
    COLOR_ALIASES,
    FLOWER_TYPE_ALIASES,
    FUNERAL_KEYWORDS,
    STYLE_ALIASES,
)


def normalize_text(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text).lower().strip())


def format_vnd(amount: int | float | None) -> str:
    try:
        val = int(amount or 0)
    except (TypeError, ValueError):
        return "Giá liên hệ"
    return f"{val:,} VNĐ".replace(",", ".") if val > 0 else "Giá liên hệ"


def find_canonical_alias(text: str, alias_map: dict[str, list[str]]) -> str | None:
    norm = normalize_text(text)
    if not norm:
        return None
    for canonical, aliases in alias_map.items():
        if any(alias in norm for alias in aliases):
            return canonical
    return None


def _parse_single_vn_amount(num_str: str, unit: str | None) -> int:
    clean_num = num_str.replace(",", ".").strip()
    # Xử lý dạng "1.200.000" (nhiều dấu chấm phân tách hàng nghìn)
    if clean_num.count(".") > 1 or (
        "." in clean_num and len(clean_num.split(".")[-1]) == 3 and not unit
    ):
        val = float(clean_num.replace(".", ""))
    else:
        val = float(clean_num)

    u = (unit or "").lower().strip()
    if u in {"triệu", "tr", "m"}:
        val *= 1_000_000
    elif u in {"ngàn", "nghìn", "k", "n"}:
        val *= 1_000
    elif 0 < val < 2000:
        # Người Việt hay viết tắt "giá 500", "dưới 800" -> 500.000đ
        val *= 1_000
    return int(round(val))


def parse_price_constraints(text: str) -> tuple[int | None, int | None]:
    norm = normalize_text(text)
    if not norm:
        return None, None

    # 1. Khoảng "từ X đến Y" hoặc "X - Y"
    range_match = re.search(
        r"(?:từ\s+)?(\d+(?:[.,]\d+)*)\s*(triệu|tr|m|ngàn|nghìn|k|n)?\s*(?:đến|tới|\-|~)\s*(\d+(?:[.,]\d+)*)\s*(triệu|tr|m|ngàn|nghìn|k|n|đ|vnđ)?",
        norm,
    )
    if range_match:
        p1 = _parse_single_vn_amount(range_match.group(1), range_match.group(2) or range_match.group(4))
        p2 = _parse_single_vn_amount(range_match.group(3), range_match.group(4))
        return min(p1, p2), max(p1, p2)

    # 2. Giá đơn kèm từ khóa chỉ hướng
    token_pattern = r"(\d+(?:[.,]\d+)*)\s*(triệu|tr|m|ngàn|nghìn|k|n|đ|vnđ)?\b"
    matches = list(re.finditer(token_pattern, norm))
    if not matches:
        return None, None

    m = matches[0]
    # Bỏ qua nếu là mã ID (vd: "mẫu 14395")
    prefix_window = norm[max(0, m.start() - 18) : m.start()]
    if re.search(r"\b(?:id|mã|số|mẫu|thứ)\s*$", prefix_window):
        return None, None

    amount = _parse_single_vn_amount(m.group(1), m.group(2))
    if amount < 50_000:
        return None, None

    if any(k in prefix_window for k in ["trên", "từ", "hơn", "tối thiểu", "ít nhất"]):
        return amount, None
    if any(k in prefix_window for k in ["khoảng", "tầm", "quanh", "cỡ"]):
        return int(amount * 0.8), int(amount * 1.2)
    # Mặc định ("dưới 500k", "giá 700k", "500k") -> max_price
    return None, amount


def parse_rule_search_filters(text: str) -> dict:
    norm = normalize_text(text)
    min_price, max_price = parse_price_constraints(norm)
    return {
        "flower_type": find_canonical_alias(norm, FLOWER_TYPE_ALIASES),
        "arrangement_type": find_canonical_alias(norm, ARRANGEMENT_ALIASES),
        "color": find_canonical_alias(norm, COLOR_ALIASES),
        "style": find_canonical_alias(norm, STYLE_ALIASES),
        "min_price": min_price,
        "max_price": max_price,
        "include_funeral": any(kw in norm for kw in FUNERAL_KEYWORDS),
    }


def parse_phone_vi(raw: str | None) -> tuple[str | None, str | None]:
    if not raw:
        return None, "Vui lòng nhập số điện thoại nhận hàng."
    digits = re.sub(r"\D", "", str(raw))
    if digits.startswith("84") and len(digits) == 11:
        digits = "0" + digits[2:]
    if not re.match(r"^0[35789]\d{8}$", digits):
        return None, "Số điện thoại chưa đúng định dạng Việt Nam (10 số, bắt đầu bằng 03/05/07/08/09)."
    return digits, None


def parse_time_vi(raw_time: str | None) -> tuple[str | None, str | None]:
    text = re.sub(r"\s+", "", normalize_text(raw_time))
    if not text:
        return None, "Vui lòng nhập giờ nhận hoa."

    # 17:30 hoặc 17h30
    m = re.match(r"^(\d{1,2})[h:](\d{2})$", text)
    if m:
        h, minute = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= minute <= 59:
            return f"{h:02d}:{minute:02d}", None
        return None, f"Giờ {h}:{minute:02d} không hợp lệ."

    # 5 giờ chiều / 8h sáng / 17h
    m = re.match(r"^(\d{1,2})(?:h|giờ)?(sáng|chiều|tối|đêm|am|pm)?$", text)
    if m:
        h = int(m.group(1))
        period = m.group(2) or ""
        if period in {"chiều", "tối", "pm"} and h < 12:
            h += 12
        elif period in {"sáng", "am"} and h == 12:
            h = 0
        elif period == "đêm" and h >= 6:
            h += 12
        if 0 <= h <= 23:
            return f"{h:02d}:00", None
    return None, f"Giờ nhận '{raw_time}' chưa hợp lệ (ví dụ: 17:00, 16h30 hoặc 5 giờ chiều)."


def parse_date_vi(raw_date: str | None) -> tuple[str | None, str | None]:
    text = normalize_text(raw_date)
    today = datetime.now().date()
    if not text:
        return None, "Vui lòng nhập ngày nhận hoa."

    if "hôm nay" in text or "bữa nay" in text:
        return today.strftime("%d/%m/%Y"), None
    if "ngày mai" in text or text == "mai":
        return (today + timedelta(days=1)).strftime("%d/%m/%Y"), None
    if "ngày mốt" in text or "mốt" in text:
        return (today + timedelta(days=2)).strftime("%d/%m/%Y"), None

    cleaned = re.sub(r"\s+", "", text.replace(".", "/").replace("-", "/"))
    m = re.match(r"^(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$", cleaned)
    if m:
        day, month = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else today.year
        if year < 100:
            year += 2000
        try:
            parsed = datetime(year, month, day).date()
        except ValueError:
            return None, f"Ngày {day}/{month}/{year} không tồn tại."
        if parsed < today:
            return None, f"Ngày nhận {parsed.strftime('%d/%m/%Y')} đã qua. Vui lòng chọn từ hôm nay trở đi."
        return parsed.strftime("%d/%m/%Y"), None

    return None, "Ngày nhận không hợp lệ (ví dụ: hôm nay, ngày mai, hoặc 25/12)."


def extract_date_time_from_sentence(text: str) -> tuple[str | None, str | None]:
    norm = normalize_text(text)
    date_val: str | None = None
    time_val: str | None = None

    for kw in ["hôm nay", "ngày mai", "ngày mốt"]:
        if kw in norm:
            date_val, _ = parse_date_vi(kw)
            break
    if not date_val:
        dm = re.search(r"\b(\d{1,2}[/\-.]\d{1,2}(?:[/\-.]\d{2,4})?)\b", norm)
        if dm:
            date_val, _ = parse_date_vi(dm.group(1))

    tm = re.search(
        r"(?:lúc|vào)?\s*\b(\d{1,2}(?:[h:]\d{2}|\s*(?:h|giờ)\s*(?:sáng|chiều|tối|đêm)?|\s*(?:am|pm)))\b",
        norm,
    )
    if tm:
        time_val, _ = parse_time_vi(tm.group(1))

    return date_val, time_val


ConfirmationAction = Literal["CANCEL", "WAIT", "CORRECT", "CONFIRM", "ADD_MORE", "UNKNOWN"]


def classify_confirmation_action(text: str) -> ConfirmationAction:
    norm = normalize_text(text)
    if not norm:
        return "UNKNOWN"

    # 1. Ưu tiên cao nhất: Hủy đơn
    if re.search(r"\b(hủy đơn|hủy bỏ|không đặt nữa|thôi không đặt|dừng đặt)\b", norm) or norm in {"hủy", "thôi"}:
        return "CANCEL"

    # 2. Chờ / chưa xác nhận
    if re.search(r"\b(chưa|khoan|đợi|xem lại|từ từ|chưa đúng|không đúng|chưa ổn|không ổn)\b", norm):
        return "WAIT"

    # 3. Thêm món vào đơn
    if re.search(r"\b(lấy thêm|đặt thêm|mua thêm|thêm \d+|cho thêm)\b", norm):
        return "ADD_MORE"

    # 4. Sửa thông tin đơn
    if re.search(r"\b(sửa|đổi|cập nhật|thay|chỉnh|nhầm|sai|bỏ bớt)\b", norm):
        return "CORRECT"

    # 5. Xác nhận chốt đơn (chặn từ phủ định đứng trước)
    if not re.search(r"\b(không|chưa|đừng)\b", norm):
        if re.search(
            r"\b(xác nhận|chốt|đồng ý|đúng rồi|đúng ạ|chính xác|ok|oke|okay|được|chuẩn|yes)\b",
            norm,
        ):
            return "CONFIRM"

    return "UNKNOWN"