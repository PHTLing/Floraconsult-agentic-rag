from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from backend.db.sqlite import db_session
from backend.services.catalog_service import get_flower_detail

# Ngưỡng độ tương đồng (0.0 -> 1.0)
CONTEXT_AUTO_THRESHOLD = 0.72
CONTEXT_SUGGEST_THRESHOLD = 0.58
CATALOG_AUTO_THRESHOLD = 0.82
CATALOG_SUGGEST_THRESHOLD = 0.68

_ORDINAL_MAP = {
    "đầu tiên": 0, "mẫu đầu": 0, "thứ nhất": 0, "thứ 1": 0, "số 1": 0,
    "thứ hai": 1, "thứ 2": 1, "số 2": 1,
    "thứ ba": 2, "thứ 3": 2, "số 3": 2,
    "thứ tư": 3, "thứ 4": 3, "số 4": 3,
    "thứ năm": 4, "thứ 5": 4, "số 5": 4,
}

_FUNERAL_QUERY_RE = re.compile(
    r"\b(?:chia\s*buồn|viếng|kính\s*viếng|tang\s*lễ|đám\s*tang|hoa\s*tang|phúng|thành\s*kính|vòng\s*hoa\s*tang)\b",
    flags=re.IGNORECASE,
)

_NOISE_PATTERNS = [
    r"\b(?:tôi|mình|em|anh|chị|khách|shop|tiệm|cửa\s+hàng)\s+(?:muốn|cần|đang\s+tìm|định|có)\b",
    r"\b(?:cho|giúp)\s+(?:tôi|mình|em|anh|chị)\b",
    r"\b(?:tư\s+vấn|gợi\s+ý|tìm\s+kiếm|tìm|kiếm|xem|hỏi|chọn)\b",
    r"\b(?:xem\s+chi\s+tiết|chi\s+tiết|thành\s+phần|mô\s+tả)\b",
    r"\b(?:gồm\s+những\s+hoa\s+gì|gồm\s+hoa\s+gì|có\s+những\s+hoa\s+gì)\b",
    r"\b(?:có\s+còn\s+hàng\s+không|còn\s+hàng\s+không|còn\s+không|hết\s+hàng\s+chưa)\b",
    r"\b(?:thì\s+sao|như\s+thế\s+nào|thế\s+nào|ra\s+sao|giá\s+bao\s+nhiêu|bao\s+nhiêu\s+tiền)\b",
    r"\b(?:đổi|thay|chuyển|sửa)\s+(?:lại\s+)?(?:sang|qua|thành|bằng)?\b",
    r"\b\d{1,2}\s*(?:bó|giỏ|hộp|kệ|lẵng|bình|chậu|mẫu|cái)\b",
    r"\b(?:dưới|trên|tầm|khoảng|từ)\s*\d+(?:[.,]\d+)?\s*(?:k|ngàn|nghìn|tr|triệu|m)?\b",
    r"\b(?:dịp|tặng|sinh\s+nhật|khai\s+trương|kỷ\s+niệm|tốt\s+nghiệp|chúc\s+mừng|tình\s+yêu|valentine)\b",
    r"\b(?:đặt|lấy|mua|chốt|order)\b",
    r"\b(?:nào|gì|đâu|sao|không|chưa|đẹp|xinh|sang|rẻ|mắc|đắt|tốt|nhất|hơn|khác|thêm|mới)\b",
    r"\b(?:còn|có|về|của|là|này|đó|kia|nha|nhé|nhỉ|vậy|thế|ạ|á|à|đi|với|thử|luôn|ngay|shop|tiệm)\b",
]

# Các từ chung chung không phải tên riêng của sản phẩm -> tránh fuzzy-match nhầm vào catalog
_GENERIC_ONLY_TOKENS = {
    "hoa", "tuoi", "mau", "bo", "gio", "hop", "ke", "lang", "binh", "chau",
    "cai", "chiec", "loai", "kieu", "tong", "dep", "xinh", "sang", "re",
    "nao", "gi", "khac", "them", "moi", "me", "ban", "gai", "vo", "chong", "sep",
}

_LEADING_UNIT_RE = re.compile(
    r"^(?:mẫu|bó|giỏ|hộp|kệ|lẵng|bình|chậu)\s+",
    flags=re.IGNORECASE,
)


@dataclass
class FlowerMatchResult:
    flower: dict | None = None       # detail.model_dump()
    detail_obj: Any = None           # FlowerDetail object gốc
    quantity: int = 1
    match_type: str = "none"         # "exact" | "fuzzy" | "suggest" | "fallback" | "none"
    score: float = 0.0
    query_term: str = ""


def canon_vi(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "").lower()).strip()


def unaccent_vi(text: str) -> str:
    nfc = unicodedata.normalize("NFC", text or "").lower().replace("đ", "d")
    nfd = unicodedata.normalize("NFD", nfc)
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", stripped).strip()


def _extract_quantity(norm_nfc: str) -> int:
    qty_m = re.search(r"\b(\d{1,2})\s*(?:bó|giỏ|hộp|kệ|lẵng|bình|chậu|mẫu|cái)\b", norm_nfc)
    return max(1, int(qty_m.group(1))) if qty_m else 1


def _contains_whole_phrase(haystack: str, needle: str) -> bool:
    if not haystack or not needle:
        return False
    return bool(re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack))


def _is_meaningful_product_query(cleaned_nfc: str) -> bool:
    ascii_tokens = [t for t in unaccent_vi(cleaned_nfc).split() if len(t) >= 2]
    if not ascii_tokens:
        return False
    # Phải có ít nhất 1 token không nằm trong nhóm từ chung chung/nghi vấn
    non_generic = [t for t in ascii_tokens if t not in _GENERIC_ONLY_TOKENS]
    return len(non_generic) > 0


def _extract_flower_query(text: str) -> str:
    # Cắt bỏ phần thông tin giao hàng nếu khách viết chung trong 1 câu
    head = re.split(
        r"[,;\n]|\b(?:tên\s+người\s+nhận|người\s+nhận|sđt|số\s+điện\s+thoại|giao\s+(?:tới|đến|qua|về)|địa\s+chỉ|lúc|ngày)\b",
        text.strip(),
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]

    cleaned = canon_vi(head)
    for pat in _NOISE_PATTERNS:
        cleaned = re.sub(pat, " ", cleaned, flags=re.IGNORECASE)

    cleaned = re.sub(r"[^\w\sÀ-ỹ]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    # Loại bỏ từ "mẫu" đứng đầu vì không có tên hoa nào bắt đầu bằng "mẫu"
    cleaned = re.sub(r"^mẫu\s+", "", cleaned).strip()
    if not _is_meaningful_product_query(cleaned):
        return ""
    return cleaned


def _similarity_score(query_nfc: str, cand_name: str) -> float:
    cand_nfc = canon_vi(cand_name)
    cand_base_nfc = re.sub(r"\s*\([^)]*\)", "", cand_nfc).strip()

    q_variants_nfc = [query_nfc]
    stripped_unit = _LEADING_UNIT_RE.sub("", query_nfc).strip()
    if stripped_unit and stripped_unit != query_nfc and _is_meaningful_product_query(stripped_unit):
        q_variants_nfc.append(stripped_unit)

    best = 0.0
    for q_nfc in q_variants_nfc:
        q_ascii = unaccent_vi(q_nfc)
        if len(q_ascii) < 3:
            continue

        for target_nfc in {cand_nfc, cand_base_nfc}:
            target_ascii = unaccent_vi(target_nfc)
            if len(target_ascii) < 4:
                continue

            # 1. So sánh trực tiếp toàn cụm
            ascii_ratio = SequenceMatcher(None, q_ascii, target_ascii).ratio()
            nfc_ratio = SequenceMatcher(None, q_nfc, target_nfc).ratio()
            score = min(1.0, ascii_ratio + 0.02 * nfc_ratio)
            if score > best:
                best = score

            # 2. Cửa sổ trượt theo số từ nếu cụm truy vấn dài hơn tên hoa
            q_tokens = q_ascii.split()
            t_tokens = target_ascii.split()
            win_size = len(t_tokens)
            if len(q_tokens) > win_size >= 1:
                for i in range(len(q_tokens) - win_size + 1):
                    window = " ".join(q_tokens[i : i + win_size])
                    if len(window) < 4 or not _is_meaningful_product_query(window):
                        continue
                    w_ratio = SequenceMatcher(None, window, target_ascii).ratio()
                    if w_ratio > best:
                        best = w_ratio

    return round(best, 4)


def _best_fuzzy_candidate(
    query_nfc: str, candidates: list[tuple[str, str]]
) -> tuple[str | None, float, float]:
    """Trả về (best_id, best_score, second_best_score)."""
    if not query_nfc or len(unaccent_vi(query_nfc)) < 3:
        return None, 0.0, 0.0

    scored: list[tuple[float, str]] = []
    for fid, name in candidates:
        s = _similarity_score(query_nfc, name)
        if s >= 0.50:
            scored.append((s, fid))

    if not scored:
        return None, 0.0, 0.0

    scored.sort(key=lambda x: x[0], reverse=True)
    best_score, best_id = scored[0]
    second_score = scored[1][0] if len(scored) > 1 else 0.0
    return best_id, best_score, second_score


def _load_match(
    flower_id: str,
    quantity: int,
    match_type: str,
    score: float,
    query_term: str = "",
) -> FlowerMatchResult:
    detail = get_flower_detail(flower_id=str(flower_id))
    if not detail:
        return FlowerMatchResult(quantity=quantity, match_type="none", query_term=query_term)
    return FlowerMatchResult(
        flower=detail.model_dump(),
        detail_obj=detail,
        quantity=quantity,
        match_type=match_type,
        score=score,
        query_term=query_term,
    )


def resolve_flower_reference(
    text: str,
    state: dict[str, Any],
    *,
    expected_ui_action: str | None = None,
    allow_fallback: bool = False,
) -> FlowerMatchResult:
    # 0. Nút bấm trực tiếp từ giao diện Frontend
    ui_action = state.get("ui_action") or {}
    if expected_ui_action and ui_action.get("action") == expected_ui_action and ui_action.get("flower_id"):
        qty = max(1, int(ui_action.get("quantity", 1)))
        return _load_match(str(ui_action["flower_id"]), qty, "exact", 1.0)

    norm_nfc = canon_vi(text)
    norm_ascii = unaccent_vi(text)
    qty = _extract_quantity(norm_nfc)

    include_funeral = bool(
        _FUNERAL_QUERY_RE.search(norm_nfc)
        or (state.get("search_filters") or {}).get("include_funeral")
    )

    visible_results = state.get("recommended_results") or state.get("search_results") or []
    all_search_results = state.get("search_results") or []
    selected_flower = state.get("selected_flower")

    # 1. Chọn theo số thứ tự ("mẫu đầu tiên", "mẫu thứ 2")
    for kw, idx in _ORDINAL_MAP.items():
        if kw in norm_nfc and 0 <= idx < len(visible_results):
            return _load_match(str(visible_results[idx]["id"]), qty, "exact", 1.0)

    # 2. Chọn theo mã số cụ thể ("mã 15676", "ID 3163")
    code_m = re.search(r"\b(?:mã|mã số|id)\s*[:\-]?\s*(\d{3,7})\b", norm_nfc)
    if code_m:
        res = _load_match(code_m.group(1), qty, "exact", 1.0)
        if res.flower:
            return res

    # Gom danh sách mẫu trong ngữ cảnh phiên chat (ưu tiên mẫu đang hiển thị, lọc hoa tang nếu không yêu cầu)
    context_candidates: list[tuple[str, str]] = []
    seen_ctx: set[str] = set()
    raw_ctx = list(visible_results) + list(all_search_results)
    if selected_flower and selected_flower.get("id"):
        raw_ctx.append(selected_flower)

    for item in raw_ctx:
        if not include_funeral and item.get("is_funeral"):
            continue
        fid = str(item.get("id") or "")
        name = str(item.get("name") or "").strip()
        if fid and name and fid not in seen_ctx:
            seen_ctx.add(fid)
            context_candidates.append((fid, name))

    # 3. Tầng 1A — Khớp chính xác theo tên trong ngữ cảnh hiện tại
    for fid, name in context_candidates:
        fn_nfc = canon_vi(name)
        fn_ascii = unaccent_vi(name)
        if _contains_whole_phrase(norm_nfc, fn_nfc) or (
            len(fn_ascii) >= 3 and _contains_whole_phrase(norm_ascii, fn_ascii)
        ):
            return _load_match(fid, qty, "exact", 1.0)

    # Tải danh sách hoa đang bán từ SQLite 1 lần cho Tầng 1B và Tầng 3 (loại trừ hoa tang mặc định)
    sql_catalog = (
        "SELECT id, name FROM flowers WHERE is_active = 1"
        if include_funeral
        else "SELECT id, name FROM flowers WHERE is_active = 1 AND is_funeral = 0"
    )
    with db_session(immediate=False) as conn:
        all_rows = conn.execute(sql_catalog).fetchall()
    catalog_candidates = [(str(r["id"]), str(r["name"])) for r in all_rows if r["name"]]

    # 4. Tầng 1B — Khớp chính xác theo tên trong toàn bộ danh mục (ưu tiên tên dài hơn)
    exact_catalog: list[tuple[int, str]] = []
    for fid, name in catalog_candidates:
        fn_nfc = canon_vi(name)
        fn_ascii = unaccent_vi(name)
        if _contains_whole_phrase(norm_nfc, fn_nfc) or (
            len(fn_ascii) >= 4 and _contains_whole_phrase(norm_ascii, fn_ascii)
        ):
            exact_catalog.append((len(fn_nfc), fid))

    if exact_catalog:
        exact_catalog.sort(key=lambda x: x[0], reverse=True)
        return _load_match(exact_catalog[0][1], qty, "exact", 1.0)

    # 5. Tầng 2 — Fuzzy Match ưu tiên trong các mẫu đã hiển thị ở phiên chat
    query_term = _extract_flower_query(text)
    if query_term and context_candidates:
        ctx_id, ctx_score, ctx_second = _best_fuzzy_candidate(query_term, context_candidates)
        if ctx_id and ctx_score >= CONTEXT_AUTO_THRESHOLD and (
            ctx_score >= 0.84 or (ctx_score - ctx_second) >= 0.05
        ):
            return _load_match(ctx_id, qty, "fuzzy", ctx_score, query_term=query_term)
        if ctx_id and ctx_score >= CONTEXT_SUGGEST_THRESHOLD:
            return _load_match(ctx_id, qty, "suggest", ctx_score, query_term=query_term)

    # 6. Tầng 3 — Fuzzy Match toàn bộ bảng flowers (ngưỡng chặt hơn để tránh khớp nhầm)
    if query_term and catalog_candidates:
        cat_id, cat_score, cat_second = _best_fuzzy_candidate(query_term, catalog_candidates)
        if cat_id and cat_score >= CATALOG_AUTO_THRESHOLD and (
            cat_score >= 0.90 or (cat_score - cat_second) >= 0.05
        ):
            return _load_match(cat_id, qty, "fuzzy", cat_score, query_term=query_term)
        if cat_id and cat_score >= CATALOG_SUGGEST_THRESHOLD:
            return _load_match(cat_id, qty, "suggest", cat_score, query_term=query_term)

    # 7. Fallback về mẫu đang xem / mẫu đầu tiên nếu ngữ cảnh cho phép (vd: "đặt cho mình 1 bó")
    if allow_fallback:
        if selected_flower and selected_flower.get("id"):
            if include_funeral or not selected_flower.get("is_funeral"):
                return _load_match(str(selected_flower["id"]), qty, "fallback", 0.0)
        for cand in visible_results:
            if cand.get("id") and (include_funeral or not cand.get("is_funeral")):
                return _load_match(str(cand["id"]), qty, "fallback", 0.0)

    return FlowerMatchResult(quantity=qty, match_type="none", query_term=query_term)