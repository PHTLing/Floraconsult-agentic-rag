from __future__ import annotations

import re
import sqlite3
from langchain_core.messages import AIMessage

from backend.agent.prompts import SEARCH_SELECTION_PROMPT
from backend.agent.router import get_last_user_text
from backend.agent.state import AgentState
from backend.core.config import settings
from backend.core.llm import invoke_structured
from backend.core.logging import logger
from backend.db.sqlite import db_session
from backend.domain.flower_matcher import canon_vi, unaccent_vi
from backend.domain.parsers_vi import format_vnd, normalize_text, parse_rule_search_filters
from backend.domain.schemas import LLMSearchSelectionOutput, SearchFilters
from backend.services.catalog_service import hybrid_search_flowers

_NEW_OCCASION_RE = re.compile(
    r"\b(?:sinh\s*nhật|khai\s*trương|tình\s*yêu|valentine|kỷ\s*niệm|tốt\s*nghiệp|chia\s*buồn|viếng|tang|cưới|8/3|20/10|20/11)\b",
    flags=re.IGNORECASE,
)

_CHEAPER_RE = re.compile(
    r"\b(?:rẻ\s*hơn|mềm\s*hơn|thấp\s*hơn|nhẹ\s*tiền\s*hơn|tiết\s*kiệm\s*hơn|bình\s*dân\s*hơn)\b",
    flags=re.IGNORECASE,
)

_PRICIER_RE = re.compile(
    r"\b(?:đắt\s*hơn|cao\s*hơn|cao\s*cấp\s*hơn|sang\s*hơn|hoành\s*tráng\s*hơn|lớn\s*hơn|to\s*hơn)\b",
    flags=re.IGNORECASE,
)

_COMPONENT_STOPWORDS = {
    "tim", "goi", "tu", "van", "mau", "hoa", "tuoi", "bo", "gio", "hop", "ke",
    "lang", "binh", "chau", "nao", "khac", "xem", "them", "co", "khong", "mix",
    "ket", "hop", "kem", "voi", "va", "tang", "sinh", "nhat", "khai", "truong",
    "duoi", "tren", "tam", "khoang", "gia", "re", "hon", "dep", "sang", "shop",
}


def _to_card_dict(item: dict) -> dict:
    return {
        "id": item["id"],
        "name": item["name"],
        "price": item["price"],
        "old_price": item.get("old_price", 0),
        "price_display": item["price_display"],
        "image": item.get("image_url", ""),
        "url": item.get("url", ""),
        "description": item.get("description", ""),
        "in_stock": item.get("in_stock", True),
        "available_qty": item.get("available_qty", 0),
        "prep_minutes": item.get("prep_minutes", 45),
    }


def _is_load_more_request(text: str) -> bool:
    norm = normalize_text(text)
    return bool(
        re.search(
            r"\b(?:mẫu\s*(?:nào\s*)?khác|xem\s*thêm|gợi\s*ý\s*thêm|còn\s*(?:mẫu|bó|giỏ|loại)\s*nào(?:\s*khác)?)\b",
            norm,
        )
    )


def _extract_component_keywords(user_text: str, filters: SearchFilters) -> list[str]:
    keywords: list[str] = []
    if filters.flower_type:
        ft = canon_vi(filters.flower_type).removeprefix("hoa ").strip()
        if ft:
            keywords.append(ft)

    # Bắt cụm nguyên liệu đi kèm ("mix baby", "kèm lá bạc", "có hướng dương", "cắm với đồng tiền")
    comp_m = re.findall(
        r"\b(?:mix|kèm|cắm\s+với|kết\s+hợp|phối|có\s+hoa|thêm)\s+([a-zA-ZÀ-ỹ\s]{2,25})",
        canon_vi(user_text),
    )
    for raw in comp_m:
        cleaned = re.split(
            r"\b(?:không|nhé|ạ|dưới|trên|tầm|khoảng|giá|để|tặng|cho)\b",
            raw.strip(),
            maxsplit=1,
        )[0].strip()
        cleaned = cleaned.removeprefix("hoa ").strip()
        if cleaned and len(unaccent_vi(cleaned)) >= 3 and unaccent_vi(cleaned) not in _COMPONENT_STOPWORDS:
            keywords.append(cleaned)

    # Deduplicate giữ thứ tự
    seen: set[str] = set()
    unique_kws: list[str] = []
    for kw in keywords:
        low = kw.lower()
        if low not in seen:
            seen.add(low)
            unique_kws.append(kw)
    return unique_kws


def _search_by_components(
    user_text: str, filters: SearchFilters, limit: int = 15
) -> list[dict]:
    """Mở rộng tìm kiếm trên components_text của bảng flowers và bảng flower_materials."""
    if not settings.sqlite_db_path.exists():
        return []

    comp_keywords = _extract_component_keywords(user_text, filters)
    if not comp_keywords:
        return []

    try:
        with db_session(immediate=False) as conn:
            where_clauses = ["f.is_active = 1"]
            params: list = []

            if not filters.include_funeral:
                where_clauses.append("f.is_funeral = 0")
            if filters.arrangement_type:
                where_clauses.append("f.arrangement_type = ?")
                params.append(filters.arrangement_type)
            if filters.color:
                where_clauses.append("f.color = ?")
                params.append(filters.color)
            if filters.min_price is not None:
                where_clauses.append("f.price >= ?")
                params.append(int(filters.min_price))
            if filters.max_price is not None:
                where_clauses.append("f.price <= ?")
                params.append(int(filters.max_price))

            like_groups: list[str] = []
            for kw in comp_keywords:
                like_groups.append(
                    "(LOWER(COALESCE(f.components_text, '')) LIKE ? OR EXISTS ("
                    "SELECT 1 FROM product_recipes pr JOIN flower_materials fm USING(material_code) "
                    "WHERE pr.flower_id = f.id AND LOWER(fm.material_name) LIKE ?"
                    "))"
                )
                pattern = f"%{kw.lower()}%"
                params.extend([pattern, pattern])

            where_clauses.append("(" + " OR ".join(like_groups) + ")")
            sql = f"""
                SELECT f.*, COALESCE((
                    SELECT MIN(MAX(0, fm.stock_qty - fm.reserved_qty) / MAX(1, pr.qty_required))
                    FROM product_recipes pr JOIN flower_materials fm USING(material_code)
                    WHERE pr.flower_id = f.id
                ), 0) AS available_qty
                FROM flowers f
                WHERE {' AND '.join(where_clauses)}
                ORDER BY available_qty DESC, f.id DESC
                LIMIT ?
            """
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()

            results: list[dict] = []
            for r in rows:
                keys = set(r.keys())
                price = int(r["price"] or 0) if "price" in keys else 0
                old_price = int(r["old_price"] or 0) if "old_price" in keys else 0
                avail = int(r["available_qty"] or 0) if "available_qty" in keys else 0
                in_stock = bool(r["in_stock"]) if "in_stock" in keys else (avail > 0)
                results.append(
                    {
                        "id": str(r["id"]),
                        "name": str(r["name"] or ""),
                        "price": price,
                        "old_price": old_price,
                        "price_display": (
                            str(r["price_display"])
                            if ("price_display" in keys and r["price_display"])
                            else format_vnd(price)
                        ),
                        "image_url": str(r["image_url"] or "") if "image_url" in keys else "",
                        "url": str(r["url"] or "") if "url" in keys else "",
                        "description": str(r["description"] or "") if "description" in keys else "",
                        "components_text": str(r["components_text"] or "") if "components_text" in keys else "",
                        "in_stock": in_stock,
                        "available_qty": avail,
                        "prep_minutes": int(r["prep_minutes"] or 45) if "prep_minutes" in keys else 45,
                        "is_funeral": bool(r["is_funeral"]) if "is_funeral" in keys else False,
                    }
                )
            return results
    except sqlite3.Error as exc:
        logger.warning(f"[Search] Component search fallback error: {exc}")
        return []


def _enrich_components_text(items: list[dict]) -> list[dict]:
    """Bổ sung components_text từ SQLite cho các item từ hybrid_search_flowers nếu chưa có."""
    missing_ids = [str(it["id"]) for it in items if not it.get("components_text")]
    if not missing_ids or not settings.sqlite_db_path.exists():
        return items

    try:
        with db_session(immediate=False) as conn:
            placeholders = ",".join("?" for _ in missing_ids)
            rows = conn.execute(
                f"SELECT id, components_text FROM flowers WHERE id IN ({placeholders})",
                missing_ids,
            ).fetchall()
            comp_map = {str(r["id"]): str(r["components_text"] or "") for r in rows}
            for it in items:
                if not it.get("components_text"):
                    it["components_text"] = comp_map.get(str(it["id"]), "")
    except Exception:
        pass
    return items


def search_node(state: AgentState) -> dict:
    user_text = get_last_user_text(state)
    norm_text = canon_vi(normalize_text(user_text))
    parsed = parse_rule_search_filters(user_text)

    prev_filters = state.get("search_filters") or {}
    prev_recommended = state.get("recommended_results") or []
    is_load_more = _is_load_more_request(user_text) and bool(prev_filters)

    is_cheaper = bool(_CHEAPER_RE.search(norm_text))
    is_pricier = bool(_PRICIER_RE.search(norm_text))
    has_new_occasion = bool(_NEW_OCCASION_RE.search(norm_text))

    # Nhận diện câu lọc tiếp nối (vd: "dưới 600k", "màu hồng", "rẻ hơn chút", "hoa tulip thì sao")
    # Giữ nguyên ý định gốc (_base_query) miễn là khách không chuyển sang dịp tặng hoàn toàn mới
    is_refinement = (
        not is_load_more
        and bool(prev_filters)
        and not has_new_occasion
        and (
            len(user_text.split()) <= 8
            or is_cheaper
            or is_pricier
            or bool(
                parsed.get("min_price")
                or parsed.get("max_price")
                or parsed.get("color")
                or parsed.get("arrangement_type")
                or parsed.get("style")
            )
        )
    )
    keep_prev = is_load_more or is_refinement

    base_intent_query = (
        prev_filters.get("_base_query") or prev_filters.get("query") or "hoa tươi"
        if keep_prev
        else (user_text or "hoa tươi")
    )

    if is_load_more:
        effective_query = (
            base_intent_query
            if len(user_text.split()) <= 7
            else f"{base_intent_query} {user_text}".strip()
        )
    elif is_refinement:
        effective_query = f"{base_intent_query} {user_text}".strip()
    else:
        effective_query = user_text or "hoa tươi"

    min_price = (
        parsed.get("min_price")
        if parsed.get("min_price") is not None
        else (prev_filters.get("min_price") if keep_prev else None)
    )
    max_price = (
        parsed.get("max_price")
        if parsed.get("max_price") is not None
        else (prev_filters.get("max_price") if keep_prev else None)
    )

    # Điều chỉnh dải giá tương đối dựa trên các mẫu đang hiển thị ("rẻ hơn" / "cao cấp hơn")
    if prev_recommended and parsed.get("min_price") is None and parsed.get("max_price") is None:
        shown_prices = sorted(int(x["price"]) for x in prev_recommended if int(x.get("price", 0)) > 0)
        if shown_prices:
            median_price = shown_prices[len(shown_prices) // 2]
            if is_cheaper:
                max_price = max(150_000, int(median_price * 0.85))
                if min_price is not None and min_price >= max_price:
                    min_price = None
            elif is_pricier:
                min_price = int(median_price * 1.15)
                if max_price is not None and max_price <= min_price:
                    max_price = None

    filters = SearchFilters(
        query=effective_query,
        flower_type=parsed.get("flower_type") or (prev_filters.get("flower_type") if keep_prev else None),
        arrangement_type=parsed.get("arrangement_type") or (prev_filters.get("arrangement_type") if keep_prev else None),
        color=parsed.get("color") or (prev_filters.get("color") if keep_prev else None),
        style=parsed.get("style") or (prev_filters.get("style") if keep_prev else None),
        min_price=min_price,
        max_price=max_price,
        include_funeral=bool(
            parsed.get("include_funeral") or (prev_filters.get("include_funeral") if keep_prev else False)
        ),
    )

    prev_shown = (
        set(prev_filters.get("_shown_ids") or [str(x["id"]) for x in prev_recommended])
        if (is_load_more or is_cheaper or is_pricier)
        else set()
    )

    results, used_relaxed = hybrid_search_flowers(filters, limit=15)
    result_dicts = [r.model_dump() for r in results]

    # Mở rộng & ưu tiên các mẫu khớp thành phần hoa trong components_text
    comp_matches = _search_by_components(user_text, filters, limit=15)
    if comp_matches:
        existing_ids = {str(r["id"]) for r in result_dicts}
        extra_comp = [c for c in comp_matches if str(c["id"]) not in existing_ids]
        comp_id_set = {str(c["id"]) for c in comp_matches}

        # Đưa mẫu có thành phần hoa khớp lên đầu nếu khách nhắc rõ thành phần/loại hoa
        boosted = [r for r in result_dicts if str(r["id"]) in comp_id_set]
        others = [r for r in result_dicts if str(r["id"]) not in comp_id_set]
        result_dicts = (boosted + extra_comp + others)[:15]
        if extra_comp and not boosted:
            used_relaxed = False

    result_dicts = _enrich_components_text(result_dicts)

    if not result_dicts:
        saved_filters = filters.model_dump()
        saved_filters["_base_query"] = base_intent_query
        saved_filters["_shown_ids"] = list(prev_shown)
        return {
            "messages": [
                AIMessage(
                    content=(
                        "Dạ hiện tiệm chưa tìm thấy mẫu hoa khớp hoàn toàn với tiêu chí này ạ 🌷\n"
                        "Anh/chị có thể nới khoảng giá hoặc thử màu hoa khác để em gợi ý thêm nhé!"
                    )
                )
            ],
            "search_filters": saved_filters,
            "search_results": [],
            "recommended_results": [],
            "selected_flower": None,
            "frontend_cards": [],
            "payment_qr": None,
        }

    # Nhánh xin xem thêm mẫu khác -> loại bỏ ID đã gợi ý và trả nhanh 3 mẫu mới (0-LLM)
    if is_load_more:
        unseen = [r for r in result_dicts if str(r["id"]) not in prev_shown]
        if not unseen:
            saved_filters = filters.model_dump()
            saved_filters["_base_query"] = base_intent_query
            saved_filters["_shown_ids"] = list(prev_shown)
            return {
                "messages": [
                    AIMessage(
                        content="Dạ em đã gửi hết các mẫu khớp tiêu chí hiện tại rồi ạ 🌷 Anh/chị có thể nới khoảng giá hoặc đổi màu/loại hoa để em tìm thêm mẫu mới nhé!"
                    )
                ],
                "search_filters": saved_filters,
                "search_results": result_dicts,
                "recommended_results": prev_recommended,
                "frontend_cards": [],
                "payment_qr": None,
            }

        recommended = unseen[:3]
        lines = [
            f"- **{r['name']}** — {r['price_display']} ({'Còn hàng' if r['in_stock'] else 'Đặt trước >= 3 ngày'})"
            for r in recommended
        ]
        reply = "Em gửi thêm một số mẫu hoa phù hợp khác cho anh/chị tham khảo ạ:\n" + "\n".join(lines)
    elif len(result_dicts) == 1:
        only = result_dicts[0]
        stock_note = f"còn sẵn {only['available_qty']} mẫu" if only["in_stock"] else "tạm hết nguyên liệu"
        reply = (
            f"Em tìm thấy mẫu **{only['name']}** ({only['price_display']} — {stock_note}) "
            f"rất hợp với yêu cầu của anh/chị ạ 🌷\n"
            "Anh/chị có thể bấm **Xem chi tiết** hoặc **Đặt mẫu này** ngay bên dưới nhé!"
        )
        recommended = [only]
    else:
        pool = [r for r in result_dicts if str(r["id"]) not in prev_shown] or result_dicts
        top_candidates = pool[:5]
        candidates_text = "\n".join(
            f"- ID: {r['id']} | Tên: {r['name']} | Giá: {r['price_display']} | "
            f"Tồn kho: {'Còn ' + str(r['available_qty']) if r['in_stock'] else 'Hết hàng'} | "
            f"Thành phần: {r.get('components_text') or 'Theo mô tả'} | "
            f"Mô tả: {r['description'][:120]}"
            for r in top_candidates
        )
        prompt = SEARCH_SELECTION_PROMPT.format(user_text=effective_query, candidates_text=candidates_text)
        llm_sel = invoke_structured(prompt, LLMSearchSelectionOutput)

        if llm_sel and llm_sel.selected_ids:
            chosen_ids = {str(x) for x in llm_sel.selected_ids}
            recommended = [r for r in top_candidates if str(r["id"]) in chosen_ids] or top_candidates[:3]
            reply = llm_sel.reply
        else:
            recommended = top_candidates[:3]
            prefix = (
                "Chưa có mẫu khớp 100%, em gợi ý các mẫu gần nhất ạ:\n"
                if used_relaxed
                else "Em gửi anh/chị một số mẫu hoa phù hợp ạ:\n"
            )
            lines = [
                f"- **{r['name']}** — {r['price_display']} ({'Còn hàng' if r['in_stock'] else 'Tạm hết'})"
                for r in recommended
            ]
            reply = prefix + "\n".join(lines)

    selected = recommended[0] if len(recommended) == 1 else None
    saved_filters = filters.model_dump()
    saved_filters["_base_query"] = base_intent_query
    saved_filters["_shown_ids"] = list(prev_shown | {str(r["id"]) for r in recommended})

    return {
        "messages": [AIMessage(content=reply)],
        "search_filters": saved_filters,
        "search_results": result_dicts,
        "recommended_results": recommended,
        "selected_flower": selected,
        "frontend_cards": [_to_card_dict(r) for r in recommended],
        "payment_qr": None,
    }