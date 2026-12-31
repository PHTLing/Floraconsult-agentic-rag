from __future__ import annotations

import uuid
import time
from collections import deque
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from langchain_core.messages import BaseMessage, HumanMessage
from pydantic import BaseModel, Field

from backend.agent.graph import agent_graph
from backend.core.config import settings
from backend.domain.schemas import SearchFilters
from backend.services.catalog_service import get_flower_detail, hybrid_search_flowers
from backend.services.crm_aftercare_service import get_customer_profile, save_customer_occasion
from backend.services.inventory_service import (
    get_low_stock_alerts,
    get_preorder_import_plan,
    mark_preorder_imported,
    restock_material,
)
from backend.services.order_service import (
    cancel_order,
    confirm_payment_webhook,
    get_order_tracking,
)
from backend.services.handoff_service import (
    add_ticket_message,
    get_active_ticket_for_session,
    get_ticket_detail,
    list_support_tickets,
    update_ticket_status,
)
from backend.services.shipping_payment_service import calculate_shipping_quote

router = APIRouter(prefix="/api", tags=["FloraConsult API"])


# ==============================================================================
# PYDANTIC REQUEST / RESPONSE SCHEMAS
# ==============================================================================
class UIActionPayload(BaseModel):
    action: Literal["view_detail", "order_flower"]
    flower_id: str = Field(max_length=80)
    quantity: int = Field(default=1, ge=1, le=50)


class ChatRequest(BaseModel):
    session_id: str = Field(default="", max_length=100, description="ID phiên chat (để trống sẽ tự sinh mới)")
    message: str = Field(default="", max_length=1200, description="Tin nhắn người dùng")
    ui_action: UIActionPayload | None = Field(
        default=None, description="Hành động bấm nút trực tiếp trên card sản phẩm"
    )


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    intent: str
    checkout_stage: str
    selected_flower: dict[str, Any] | None = None
    order_draft: dict[str, Any] = Field(default_factory=dict)
    frontend_cards: list[dict[str, Any]] = Field(default_factory=list)
    payment_qr: dict[str, Any] | None = None
    last_order: dict[str, Any] | None = None
    handoff_active: bool = False
    handoff_ticket: dict[str, Any] | None = None


class ShippingQuoteRequest(BaseModel):
    address: str
    delivery_type: Literal["STANDARD", "EXPRESS"] = "STANDARD"
    delivery_time: str = "10:00"
    subtotal: int = Field(default=0, ge=0)
    max_prep_minutes: int = Field(default=45, ge=15)


class PaymentWebhookRequest(BaseModel):
    transfer_content: str
    amount: int = Field(gt=0)
    gateway_tx_id: str = ""


class CancelOrderRequest(BaseModel):
    reason: str = "Khách yêu cầu hủy đơn"


class RestockRequest(BaseModel):
    material_code: str
    qty_add: int
    note: str = "Nhập kho từ trang quản trị"


class PreorderImportRequest(BaseModel):
    import_by_date: str = Field(description="Định dạng YYYY-MM-DD")
    material_code: str | None = None
    restock_to_warehouse: bool = True


class SaveOccasionRequest(BaseModel):
    occasion_name: str
    occasion_date: str = Field(description="Định dạng MM-DD, ví dụ 10-20")
    recipient_name: str = ""

class TicketReplyRequest(BaseModel):
    content: str = Field(min_length=1)
    staff_name: str = Field(default="Nhân viên FloraConsult")


class TicketStatusRequest(BaseModel):
    status: str = Field(description="OPEN | IN_PROGRESS | RESOLVED | CLOSED")
    assigned_staff: str | None = None
    note: str = ""



# ==============================================================================
# AUTH HELPERS CHO NHÂN VIÊN & WEBHOOK
# ==============================================================================
def verify_staff_key(x_staff_key: str = Header(default="")) -> None:
    if not x_staff_key or x_staff_key not in {settings.staff_api_key, settings.admin_api_key}:
        raise HTTPException(status_code=401, detail="Sai hoặc thiếu X-Staff-Key.")


def verify_webhook_secret(x_webhook_secret: str = Header(default="")) -> None:
    if not x_webhook_secret or x_webhook_secret != settings.payment_webhook_secret:
        raise HTTPException(status_code=401, detail="Sai X-Webhook-Secret.")


def _extract_last_ai_reply(messages: list[Any]) -> str:
    for msg in reversed(messages or []):
        if isinstance(msg, BaseMessage) and getattr(msg, "type", "") == "ai":
            return str(msg.content or "")
        if isinstance(msg, dict) and msg.get("role") in {"ai", "assistant"}:
            return str(msg.get("content") or "")
    return ""


# ==============================================================================
# 1. CHAT AGENT ENDPOINTS (LANGGRAPH)
# ==============================================================================
# One Uvicorn worker on CPU Basic. Check before dispatching to the thread pool.
_demo_requests: deque[float] = deque()


def check_demo_budget() -> None:
    now = time.monotonic()
    while _demo_requests and now - _demo_requests[0] >= 60:
        _demo_requests.popleft()
    if len(_demo_requests) >= 12:
        raise HTTPException(status_code=429, detail="Demo đang bận. Vui lòng thử lại sau một phút.")
    _demo_requests.append(now)


@router.post("/chat", response_model=ChatResponse)
async def chat_with_agent(payload: ChatRequest) -> ChatResponse:
    if settings.space_demo:
        check_demo_budget()
    session_id = payload.session_id.strip() or f"sess-{uuid.uuid4().hex}"
    text = payload.message.strip()

    if not text and payload.ui_action:
        if payload.ui_action.action == "view_detail":
            text = f"Xem chi tiết mã {payload.ui_action.flower_id}"
        else:
            text = f"Đặt {payload.ui_action.quantity} mẫu mã {payload.ui_action.flower_id}"

    if not text:
        raise HTTPException(status_code=400, detail="Tin nhắn không được để trống.")

    config = {"configurable": {"thread_id": session_id}}
    input_state: dict[str, Any] = {
        "messages": [HumanMessage(content=text)],
        "session_id": session_id,
        "ui_action": payload.ui_action.model_dump() if payload.ui_action else None,
    }

    result_state = await run_in_threadpool(agent_graph.invoke, input_state, config)

    reply = _extract_last_ai_reply(result_state.get("messages") or [])
    return ChatResponse(
        session_id=session_id,
        reply=reply,
        intent=result_state.get("current_intent") or "unknown",
        checkout_stage=result_state.get("checkout_stage") or "IDLE",
        selected_flower=result_state.get("selected_flower"),
        order_draft=result_state.get("order_draft") or {},
        frontend_cards=result_state.get("frontend_cards") or [],
        payment_qr=result_state.get("payment_qr"),
        last_order=result_state.get("last_order"),
        handoff_active= bool(result_state.get("handoff_active", False)),
        handoff_ticket= result_state.get("handoff_ticket"),
        
    )


@router.get("/chat/history/{session_id}")
async def get_chat_history(session_id: str) -> dict[str, Any]:
    config = {"configurable": {"thread_id": session_id}}
    snapshot = await run_in_threadpool(agent_graph.get_state, config)
    values = getattr(snapshot, "values", None) or {}
    raw_msgs = values.get("messages") or []

    history = []
    for m in raw_msgs:
        if isinstance(m, BaseMessage):
            role = "user" if m.type == "human" else "assistant"
            history.append({"role": role, "content": str(m.content or "")})
        elif isinstance(m, dict):
            history.append({"role": m.get("role", "user"), "content": str(m.get("content") or "")})

    active_ticket = await run_in_threadpool(get_active_ticket_for_session, session_id)

    return {
        "session_id": session_id,
        "messages": history,
        "checkout_stage": values.get("checkout_stage") or "IDLE",
        "order_draft": values.get("order_draft") or {},
        "selected_flower": values.get("selected_flower"),
        "payment_qr": values.get("payment_qr"),
        "handoff_active": bool(active_ticket),
        "handoff_ticket": active_ticket,
    }

# ==============================================================================
# 2. CATALOG & SHIPPING ENDPOINTS
# ==============================================================================
@router.get("/flowers/search")
async def api_search_flowers(
    q: str = Query(default="hoa tươi", max_length=200),
    flower_type: str | None = None,
    arrangement_type: str | None = None,
    color: str | None = None,
    min_price: int | None = None,
    max_price: int | None = None,
    include_funeral: bool = False,
    limit: int = Query(default=10, ge=1, le=30),
) -> dict[str, Any]:
    filters = SearchFilters(
        query=q,
        flower_type=flower_type,
        arrangement_type=arrangement_type,
        color=color,
        min_price=min_price,
        max_price=max_price,
        include_funeral=include_funeral,
    )
    items, used_relaxed = await run_in_threadpool(hybrid_search_flowers, filters, limit)
    return {
        "total": len(items),
        "used_relaxed": used_relaxed,
        "items": [it.model_dump() for it in items],
    }


@router.get("/flowers/{flower_id}")
async def api_flower_detail(flower_id: str) -> dict[str, Any]:
    detail = await run_in_threadpool(get_flower_detail, flower_id, None)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy mẫu hoa mã {flower_id}")
    return detail.model_dump()


@router.post("/shipping/quote")
async def api_shipping_quote(payload: ShippingQuoteRequest) -> dict[str, Any]:
    quote = await run_in_threadpool(
        calculate_shipping_quote,
        payload.address,
        payload.delivery_type,
        payload.delivery_time,
        payload.subtotal,
        payload.max_prep_minutes,
    )
    return quote.model_dump()


# ==============================================================================
# 3. ORDERS & PAYMENT (BAO GỒM GIẢ LẬP THANH TOÁN QR DEMO)
# ==============================================================================
@router.get("/orders/track")
async def api_track_orders(
    order_id: str | None = None,
    phone: str | None = None,
) -> dict[str, Any]:
    if not order_id and not phone:
        raise HTTPException(status_code=400, detail="Cần truyền order_id hoặc phone.")
    orders = await run_in_threadpool(get_order_tracking, order_id, phone)
    return {"total": len(orders), "orders": orders}


@router.post("/orders/{order_id}/cancel")
async def api_cancel_order(order_id: str, payload: CancelOrderRequest) -> dict[str, Any]:
    res = await run_in_threadpool(cancel_order, order_id, payload.reason)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error", "Không thể hủy đơn."))
    return res


@router.post("/payments/webhook", dependencies=[Depends(verify_webhook_secret)])
async def api_payment_webhook(payload: PaymentWebhookRequest) -> dict[str, Any]:
    """Webhook chuẩn nhận thông báo biến động số dư từ cổng thanh toán."""
    res = await run_in_threadpool(
        confirm_payment_webhook,
        payload.transfer_content,
        payload.amount,
        payload.gateway_tx_id,
    )
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error", "Xác nhận thanh toán thất bại."))
    return res


@router.post("/payments/mock-confirm/{order_id}")
async def api_mock_confirm_qr_payment(order_id: str, x_demo_session: str = Header(default="")) -> dict[str, Any]:
    """Endpoint tiện ích cho Frontend bấm nút 'Giả lập đã quét QR thanh toán' khi demo."""
    if not settings.vietqr_mock_mode and settings.app_env == "production":
        raise HTTPException(status_code=403, detail="Chức năng giả lập bị tắt ở môi trường production.")

    orders = await run_in_threadpool(get_order_tracking, order_id, None)
    if not orders:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy đơn hàng {order_id}.")

    order = orders[0]
    if settings.space_demo and (not x_demo_session or order.get("session_id") != x_demo_session):
        raise HTTPException(status_code=403, detail="Đơn này thuộc phiên demo khác.")
    pay = order.get("payment")
    if not pay:
        raise HTTPException(status_code=400, detail="Đơn hàng này không dùng thanh toán VietQR.")

    res = await run_in_threadpool(
        confirm_payment_webhook,
        pay["transfer_content"],
        int(pay["amount"]),
        f"MOCK-TX-{uuid.uuid4().hex[:8].upper()}",
    )
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error", "Lỗi xác nhận thanh toán ảo."))
    return res


# ==============================================================================
# 4. CRM & STAFF INVENTORY ENDPOINTS
# ==============================================================================
@router.get("/customers/{phone}")
async def api_customer_profile(phone: str) -> dict[str, Any]:
    profile = await run_in_threadpool(get_customer_profile, phone)
    if not profile:
        raise HTTPException(status_code=404, detail="Chưa tìm thấy hồ sơ khách hàng.")
    return profile


@router.post("/customers/{phone}/occasions")
async def api_save_customer_occasion(phone: str, payload: SaveOccasionRequest) -> dict[str, Any]:
    try:
        return await run_in_threadpool(
            save_customer_occasion,
            phone,
            payload.occasion_name,
            payload.occasion_date,
            payload.recipient_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/inventory/low-stock", dependencies=[Depends(verify_staff_key)])
async def api_low_stock_alerts() -> dict[str, Any]:
    alerts = await run_in_threadpool(get_low_stock_alerts)
    return {"total": len(alerts), "alerts": alerts}


@router.post("/inventory/restock", dependencies=[Depends(verify_staff_key)])
async def api_restock_material(payload: RestockRequest) -> dict[str, Any]:
    try:
        return await run_in_threadpool(
            restock_material, payload.material_code, payload.qty_add, payload.note
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/inventory/preorders", dependencies=[Depends(verify_staff_key)])
async def api_preorder_import_plan(
    from_date: str | None = None,
    to_date: str | None = None,
    only_paid: bool = False,
) -> dict[str, Any]:
    plan = await run_in_threadpool(get_preorder_import_plan, from_date, to_date, only_paid)
    return {"total": len(plan), "items": [p.model_dump() for p in plan]}


@router.post("/inventory/preorders/import", dependencies=[Depends(verify_staff_key)])
async def api_mark_preorder_imported(payload: PreorderImportRequest) -> dict[str, Any]:
    return await run_in_threadpool(
        mark_preorder_imported,
        payload.import_by_date,
        payload.material_code,
        payload.restock_to_warehouse,
    )

@router.get("/tickets/session/{session_id}")
async def api_session_active_ticket(session_id: str) -> dict[str, Any]:
    """Frontend polling để hiển thị tin nhắn phản hồi mới nhất từ nhân viên cho khách hàng."""
    ticket = await run_in_threadpool(get_active_ticket_for_session, session_id)
    return {"active": bool(ticket), "ticket": ticket}


@router.get("/staff/tickets", dependencies=[Depends(verify_staff_key)])
async def api_staff_list_tickets(status: str | None = None, limit: int = 50) -> dict[str, Any]:
    items = await run_in_threadpool(list_support_tickets, status, limit)
    return {"tickets": items, "count": len(items)}


@router.get("/staff/tickets/{ticket_id}", dependencies=[Depends(verify_staff_key)])
async def api_staff_ticket_detail(ticket_id: str) -> dict[str, Any]:
    ticket = await run_in_threadpool(get_ticket_detail, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Không tìm thấy ticket.")
    return ticket


@router.post("/staff/tickets/{ticket_id}/reply", dependencies=[Depends(verify_staff_key)])
async def api_staff_reply_ticket(ticket_id: str, payload: TicketReplyRequest) -> dict[str, Any]:
    try:
        updated = await run_in_threadpool(
            add_ticket_message,
            ticket_id=ticket_id,
            sender_role="STAFF",
            sender_name=payload.staff_name,
            content=payload.content,
        )
        return {"success": True, "ticket": updated}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/staff/tickets/{ticket_id}/status", dependencies=[Depends(verify_staff_key)])
async def api_staff_update_ticket_status(
    ticket_id: str, payload: TicketStatusRequest
) -> dict[str, Any]:
    try:
        updated = await run_in_threadpool(
            update_ticket_status,
            ticket_id=ticket_id,
            status=payload.status,
            assigned_staff=payload.assigned_staff,
            note=payload.note,
        )
        return {"success": True, "ticket": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

# Only expose these handlers on the public demo, regardless of staff credentials.
if settings.space_demo:
    public_handlers = {
        chat_with_agent, get_chat_history, api_search_flowers,
        api_flower_detail, api_mock_confirm_qr_payment,
    }
    router.routes[:] = [route for route in router.routes if route.endpoint in public_handlers]
