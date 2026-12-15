from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage
from pydantic import BaseModel, Field

from backend.agent.router import get_last_user_text
from backend.agent.state import AgentState
from backend.core.llm import invoke_structured
from backend.core.logging import logger
from backend.domain.flower_matcher import canon_vi

_CARE_GUIDE_PATH = Path(__file__).resolve().parents[3] / "data" / "care_guides.json"
_CARE_GUIDE_CACHE: dict[str, Any] | None = None


class LLMAdvisorOutput(BaseModel):
    reply: str = Field(
        description="Câu trả lời tư vấn hoa tự nhiên, ấm áp bằng tiếng Việt, bám sát dữ liệu kiến thức cung cấp."
    )


def _load_care_guides() -> dict[str, Any]:
    global _CARE_GUIDE_CACHE
    if _CARE_GUIDE_CACHE is not None:
        return _CARE_GUIDE_CACHE
    try:
        with open(_CARE_GUIDE_PATH, "r", encoding="utf-8") as f:
            _CARE_GUIDE_CACHE = json.load(f)
    except Exception as exc:
        logger.warning(f"[Advisor] Không đọc được {_CARE_GUIDE_PATH}: {exc}")
        _CARE_GUIDE_CACHE = {"flowers": [], "occasions": [], "general_care": []}
    return _CARE_GUIDE_CACHE


def _match_guides(user_text: str, state: AgentState) -> tuple[list[dict], list[dict], str]:
    guides = _load_care_guides()
    norm_user = canon_vi(user_text)

    # Bối cảnh hoa đang xem hoặc mẫu đang có trong đơn nháp (nếu khách hỏi "bó này chăm sao?", "hoa này để được mấy ngày?")
    ctx_parts: list[str] = []
    selected = state.get("selected_flower") or {}
    if selected.get("name"):
        ctx_parts.append(
            f"{selected.get('name', '')} {selected.get('primary_flower_type', '')} {selected.get('components_text', '')}"
        )
    draft_items = (state.get("order_draft") or {}).get("items") or []
    if draft_items:
        ctx_parts.append(" ".join(str(it.get("flower_name", "")) for it in draft_items))
    ctx_norm = canon_vi(" ".join(ctx_parts))

    matched_flowers: list[dict] = []
    for item in guides.get("flowers", []):
        aliases = [canon_vi(a) for a in item.get("aliases", [])]
        if any(a and a in norm_user for a in aliases):
            matched_flowers.append(item)

    # Nếu khách dùng đại từ ("bó này", "mẫu này", "hoa này") mà không nêu tên loài hoa -> tra theo ngữ cảnh phiên chat
    if not matched_flowers and ctx_norm:
        for item in guides.get("flowers", []):
            aliases = [canon_vi(a) for a in item.get("aliases", [])]
            if any(a and a in ctx_norm for a in aliases):
                matched_flowers.append(item)

    matched_occasions: list[dict] = []
    for occ in guides.get("occasions", []):
        aliases = [canon_vi(a) for a in occ.get("aliases", [])]
        if any(a and a in norm_user for a in aliases):
            matched_occasions.append(occ)

    context_flower_name = selected.get("name") or (draft_items[0].get("flower_name") if draft_items else "")
    return matched_flowers[:3], matched_occasions[:2], str(context_flower_name or "")


def _build_deterministic_reply(
    matched_flowers: list[dict],
    matched_occasions: list[dict],
    general_care: list[str],
    context_flower_name: str,
) -> str:
    sections: list[str] = []

    if matched_flowers:
        for fl in matched_flowers:
            steps = "\n".join(f"  - {s}" for s in fl.get("care_steps", []))
            sections.append(
                f"🌸 **{fl['key'].capitalize()}**\n"
                f"- **Độ bền:** {fl.get('shelf_life', '5–7 ngày')}\n"
                f"- **Ý nghĩa:** {fl.get('meaning', '')}\n"
                f"- **Cách giữ hoa tươi lâu:**\n{steps}"
            )
    elif matched_occasions:
        for occ in matched_occasions:
            sections.append(f"💐 **Gợi ý hoa dịp {occ['key']}:** {occ['recommendation']}")
    else:
        tips = "\n".join(f"- {tip}" for tip in general_care)
        header = (
            f"Mẹo giữ tươi cho **{context_flower_name}** và hoa tươi cắt cành tại nhà ạ 🌷"
            if context_flower_name
            else "Một số mẹo cơ bản giúp giữ hoa tươi bền đẹp lâu hơn tại nhà ạ 🌷"
        )
        sections.append(f"{header}\n{tips}")

    if matched_flowers and matched_occasions:
        occ_lines = "\n".join(
            f"- **Dịp {occ['key']}:** {occ['recommendation']}" for occ in matched_occasions
        )
        sections.append(f"💐 **Gợi ý chọn hoa theo dịp:**\n{occ_lines}")

    sections.append(
        "Anh/chị có muốn em gợi ý thêm các mẫu hoa phù hợp sẵn có tại tiệm để tham khảo không ạ?"
    )
    return "\n\n".join(sections)


def advisor_node(state: AgentState) -> dict:
    user_text = get_last_user_text(state)
    guides = _load_care_guides()
    matched_flowers, matched_occasions, context_flower_name = _match_guides(user_text, state)
    general_care = guides.get("general_care", [])

    knowledge_blocks: list[str] = []
    for fl in matched_flowers:
        knowledge_blocks.append(
            f"[Loài hoa: {fl['key']}]\n"
            f"- Độ bền: {fl.get('shelf_life')}\n"
            f"- Ý nghĩa: {fl.get('meaning')}\n"
            f"- Chăm sóc: {'; '.join(fl.get('care_steps', []))}"
        )
    for occ in matched_occasions:
        knowledge_blocks.append(f"[Dịp: {occ['key']}] {occ['recommendation']}")
    if not knowledge_blocks:
        knowledge_blocks.append("[Mẹo chung] " + " | ".join(general_care))

    checkout_stage = state.get("checkout_stage") or "IDLE"
    checkout_hint = (
        "\nLưu ý: Khách đang trong quá trình đặt đơn nháp, cuối câu trả lời hãy nhắc nhẹ rằng đơn nháp vẫn được giữ nguyên và khách có thể tiếp tục điền/xác nhận bất cứ lúc nào."
        if checkout_stage in {"COLLECTING", "REVIEWING"}
        else "\nCuối câu trả lời, gợi ý ngắn gọn xem khách có muốn tìm mẫu hoa tương ứng trong danh mục không."
    )

    prompt = (
        "Bạn là chuyên gia tư vấn hoa tươi của tiệm FloraConsult.\n"
        "Trả lời câu hỏi của khách hàng thật ngắn gọn, dễ đọc (dùng gạch đầu dòng nếu có nhiều ý), ấm áp và chính xác dựa trên kho kiến thức bên dưới.\n"
        "Tuyệt đối không bịa giá sản phẩm hay cam kết tồn kho.\n\n"
        f"Mẫu hoa khách đang xem/đặt: {context_flower_name or 'Chưa chọn cụ thể'}\n"
        f"Kho kiến thức:\n{chr(10).join(knowledge_blocks)}\n"
        f"{checkout_hint}\n\n"
        f'Câu hỏi của khách: "{user_text}"'
    )

    llm_out = invoke_structured(prompt, LLMAdvisorOutput)
    if llm_out and llm_out.reply.strip():
        reply = llm_out.reply.strip()
    else:
        reply = _build_deterministic_reply(
            matched_flowers, matched_occasions, general_care, context_flower_name
        )

    # Giữ nguyên checkout_stage và order_draft nếu khách hỏi xen ngang lúc đặt hàng
    return {
        "messages": [AIMessage(content=reply)],
        "frontend_cards": [],
        "payment_qr": None,
        "ui_action": None,
    }