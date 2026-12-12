from __future__ import annotations

import re
from langchain_core.messages import AIMessage

from backend.agent.prompts import SEARCH_SELECTION_PROMPT
from backend.agent.router import get_last_user_text
from backend.agent.state import AgentState
from backend.core.llm import invoke_structured
from backend.domain.parsers_vi import normalize_text, parse_rule_search_filters
from backend.domain.schemas import LLMSearchSelectionOutput, SearchFilters
from backend.services.catalog_service import hybrid_search_flowers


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


def search_node(state: AgentState) -> dict:
    user_text = get_last_user_text(state)
    parsed = parse_rule_search_filters(user_text)

    prev_filters = state.get("search_filters") or {}
    is_load_more = _is_load_more_request(user_text) and bool(prev_filters)
    is_refinement = (
        not is_load_more
        and len(user_text.split()) <= 6
        and not parsed.get("flower_type")
        and bool(prev_filters)
    )
    keep_prev = is_load_more or is_refinement

    effective_query = (
        prev_filters.get("query", "hoa tươi")
        if (is_load_more and len(user_text.split()) <= 7)
        else (f"{prev_filters.get('query', '')} {user_text}".strip() if is_load_more else (user_text or "hoa tươi"))
    )

    filters = SearchFilters(
        query=effective_query,
        flower_type=parsed.get("flower_type") or (prev_filters.get("flower_type") if keep_prev else None),
        arrangement_type=parsed.get("arrangement_type") or (prev_filters.get("arrangement_type") if keep_prev else None),
        color=parsed.get("color") or (prev_filters.get("color") if keep_prev else None),
        style=parsed.get("style") or (prev_filters.get("style") if keep_prev else None),
        min_price=parsed.get("min_price") if parsed.get("min_price") is not None else (prev_filters.get("min_price") if keep_prev else None),
        max_price=parsed.get("max_price") if parsed.get("max_price") is not None else (prev_filters.get("max_price") if keep_prev else None),
        include_funeral=bool(parsed.get("include_funeral") or (prev_filters.get("include_funeral") if keep_prev else False)),
    )

    prev_shown = set(
        prev_filters.get("_shown_ids")
        or [str(x["id"]) for x in (state.get("recommended_results") or [])]
    ) if is_load_more else set()

    results, used_relaxed = hybrid_search_flowers(filters, limit=15)
    result_dicts = [r.model_dump() for r in results]

    if not result_dicts:
        saved_filters = filters.model_dump()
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
            saved_filters["_shown_ids"] = list(prev_shown)
            return {
                "messages": [
                    AIMessage(
                        content="Dạ em đã gửi hết các mẫu khớp tiêu chí hiện tại rồi ạ 🌷 Anh/chị có thể nới khoảng giá hoặc đổi màu/loại hoa để em tìm thêm mẫu mới nhé!"
                    )
                ],
                "search_filters": saved_filters,
                "search_results": result_dicts,
                "recommended_results": state.get("recommended_results") or [],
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
        top_candidates = result_dicts[:5]
        candidates_text = "\n".join(
            f"- ID: {r['id']} | Tên: {r['name']} | Giá: {r['price_display']} | "
            f"Tồn kho: {'Còn ' + str(r['available_qty']) if r['in_stock'] else 'Hết hàng'} | "
            f"Mô tả: {r['description'][:140]}"
            for r in top_candidates
        )
        prompt = SEARCH_SELECTION_PROMPT.format(user_text=user_text, candidates_text=candidates_text)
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