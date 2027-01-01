from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta


def normalize_text(text: str | None) -> str:
    if not text:
        return ""
    s = unicodedata.normalize("NFC", str(text)).strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


def remove_diacritics(text: str | None) -> str:
    if not text:
        return ""
    nfd = unicodedata.normalize("NFD", str(text))
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").replace("đ", "d").replace("Đ", "D")


def format_vnd(amount: int | float) -> str:
    return f"{int(round(amount)):,}".replace(",", ".") + " VNĐ"


def parse_phone_vi(raw: str | None) -> tuple[str | None, str | None]:
    if not raw:
        return None, "Thiếu số điện thoại"
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("84") and len(digits) == 11:
        digits = "0" + digits[2:]
    if len(digits) == 10 and digits.startswith("0"):
        return digits, None
    return None, "Số điện thoại Việt Nam cần đủ 10 chữ số bắt đầu bằng 0"


def parse_delivery_date(date_str: str | None) -> date | None:
    if not date_str:
        return None
    s = date_str.strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def get_days_until_delivery(date_str: str | None) -> int | None:
    target = parse_delivery_date(date_str)
    if not target:
        return None
    return (target - date.today()).days


def format_date_plus_days(days: int) -> str:
    return (date.today() + timedelta(days=days)).strftime("%d/%m/%Y")


def extract_date_time_from_sentence(text: str) -> tuple[str | None, str | None]:
    norm = normalize_text(text)
    today = date.today()
    date_val: str | None = None
    time_val: str | None = None

    # 1. Ngày tương đối
    if "hôm nay" in norm:
        date_val = today.strftime("%d/%m/%Y")
    elif "ngày mai" in norm or re.search(r"\bmai\b", norm):
        date_val = (today + timedelta(days=1)).strftime("%d/%m/%Y")
    elif "ngày kia" in norm or "ngày mốt" in norm or re.search(r"\bmốt\b", norm):
        date_val = (today + timedelta(days=2)).strftime("%d/%m/%Y")
    elif "tuần sau" in norm:
        date_val = (today + timedelta(days=7)).strftime("%d/%m/%Y")
    else:
        rel_days = re.search(r"(?:sau\s+)?(\d{1,2})\s*ngày\s*(?:nữa|tới|sau)?", norm)
        if rel_days:
            offset = int(rel_days.group(1))
            date_val = (today + timedelta(days=offset)).strftime("%d/%m/%Y")

    # 2. Ngày cụ thể DD/MM(/YYYY)
    if not date_val:
        dm = re.search(r"\b(\d{1,2})[/\-](\d{1,2})(?:[/\-](\d{2,4}))?\b", norm)
        if dm:
            day = int(dm.group(1))
            month = int(dm.group(2))
            year_raw = dm.group(3)
            if year_raw:
                year = int(year_raw) if len(year_raw) == 4 else 2000 + int(year_raw)
            else:
                year = today.year
                try:
                    candidate = date(year, month, day)
                    if candidate < today:
                        year += 1
                except ValueError:
                    pass
            try:
                date_val = date(year, month, day).strftime("%d/%m/%Y")
            except ValueError:
                date_val = None

    # 3. Giờ nhận (17h, 17h30, 17:00, 5 giờ chiều)
    tm = re.search(r"\b(\d{1,2})\s*(?:h|:|giờ)\s*(\d{1,2})?\s*(sáng|trưa|chiều|tối)?\b", norm)
    if tm:
        hour = int(tm.group(1))
        minute = int(tm.group(2) or 0)
        period = tm.group(3) or ""
        if period in {"chiều", "tối"} and hour < 12:
            hour += 12
        elif period == "trưa" and hour < 11:
            hour += 12
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            time_val = f"{hour:02d}:{minute:02d}"

    return date_val, time_val


def classify_confirmation_action(text: str) -> str:
    norm = normalize_text(text)
    if not norm:
        return "UNKNOWN"

    if any(kw in norm for kw in ["hủy đơn", "không đặt nữa", "thôi không đặt", "bỏ đơn", "cancel"]):
        return "CANCEL"
    if any(kw in norm for kw in ["lấy thêm", "đặt thêm", "thêm 1", "thêm 2", "mua thêm"]):
        return "ADD_MORE"
    if any(kw in norm for kw in ["đợi chút", "chờ chút", "khoan đã", "để suy nghĩ"]):
        return "WAIT"
    if any(
        kw in norm
        for kw in ["xác nhận", "chốt đơn", "đồng ý", "ok đặt", "đặt đi", "lên đơn", "chuẩn rồi", "chính xác"]
    ):
        return "CONFIRM"
    return "UNKNOWN"


def parse_rule_search_filters(text: str) -> dict:
    norm = normalize_text(text)
    filters: dict = {"include_funeral": False}

    if any(kw in norm for kw in ["chia buồn", "tang lễ", "viếng", "đám tang", "kính viếng"]):
        filters["include_funeral"] = True

    flower_types = {
        "hồng": "hoa hồng",
        "hướng dương": "hoa hướng dương",
        "tulip": "tulip",
        "lan": "hoa lan",
        "cẩm tú cầu": "cẩm tú cầu",
        "baby": "hoa baby",
        "ly": "hoa ly",
        "cúc": "hoa cúc",
        "sen": "hoa sen",
        "mẫu đơn": "mẫu đơn",
        "cát tường": "hoa cát tường",
    }
    for kw, label in flower_types.items():
        if kw in norm:
            filters["flower_type"] = label
            break

    arrangements = {
        "bó": "bouquet",
        "giỏ": "basket",
        "hộp": "box",
        "kệ": "stand",
        "lẵng": "basket",
        "bình": "vase",
        "chậu": "pot",
    }
    for kw, code in arrangements.items():
        if re.search(rf"\b{kw}\b", norm):
            filters["arrangement_type"] = code
            break

    colors = ["đỏ", "hồng", "trắng", "vàng", "tím", "xanh", "cam", "pastel"]
    for c in colors:
        if re.search(rf"\b{c}\b", norm):
            filters["color"] = c
            break

    def _to_vnd(num_str: str, unit: str) -> int:
        val = float(num_str.replace(",", "."))
        if unit in {"tr", "triệu", "m"}:
            return int(val * 1_000_000)
        return int(val * 1_000)

    range_m = re.search(
        r"(?:từ|khoảng)\s*(\d+(?:[.,]\d+)?)\s*(k|ngàn|nghìn|tr|triệu|m)?\s*(?:đến|tới|\-)\s*(\d+(?:[.,]\d+)?)\s*(k|ngàn|nghìn|tr|triệu|m)",
        norm,
    )
    if range_m:
        u2 = range_m.group(4)
        u1 = range_m.group(2) or u2
        filters["min_price"] = _to_vnd(range_m.group(1), u1)
        filters["max_price"] = _to_vnd(range_m.group(3), u2)
    else:
        under_m = re.search(r"(?:dưới|tối đa|không quá|<=|<)\s*(\d+(?:[.,]\d+)?)\s*(k|ngàn|nghìn|tr|triệu|m)", norm)
        if under_m:
            filters["max_price"] = _to_vnd(under_m.group(1), under_m.group(2))

        over_m = re.search(r"(?:trên|từ|tối thiểu|>=|>)\s*(\d+(?:[.,]\d+)?)\s*(k|ngàn|nghìn|tr|triệu|m)", norm)
        if over_m:
            filters["min_price"] = _to_vnd(over_m.group(1), over_m.group(2))

        around_m = re.search(r"(?:tầm|khoảng)\s*(\d+(?:[.,]\d+)?)\s*(k|ngàn|nghìn|tr|triệu|m)", norm)
        if around_m and "max_price" not in filters:
            center = _to_vnd(around_m.group(1), around_m.group(2))
            filters["min_price"] = int(center * 0.75)
            filters["max_price"] = int(center * 1.25)

    return filters
