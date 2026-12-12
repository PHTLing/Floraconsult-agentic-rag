from __future__ import annotations

import inspect
import sqlite3
import uuid
from datetime import datetime, timedelta

from backend.core.config import settings
from backend.db.sqlite import db_session
from backend.domain.parsers_vi import get_days_until_delivery, parse_phone_vi
from backend.domain.schemas import OrderDraft
from backend.services.crm_aftercare_service import (
    schedule_aftercare_tasks,
    update_customer_stats_on_paid,
    upsert_customer,
)
from backend.services.inventory_service import (
    cancel_preorder_procurement,
    check_items_availability,
    commit_order_materials,
    register_preorder_procurement,
    release_order_materials,
    reserve_order_materials,
)
from backend.services.shipping_payment_service import (
    calculate_shipping_quote,
    create_vietqr_payment,
)


def _generate_payment_payload(
    conn: sqlite3.Connection, order_id: str, total_amount: int, hold_expires: str
) -> dict:
    sig = inspect.signature(create_vietqr_payment)
    kwargs = {}
    for pname in sig.parameters:
        if pname == "conn":
            kwargs["conn"] = conn
        elif pname == "order_id":
            kwargs["order_id"] = order_id
        elif pname == "amount":
            kwargs["amount"] = total_amount
        elif pname == "expires_at":
            kwargs["expires_at"] = hold_expires

    raw = create_vietqr_payment(**kwargs)
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    elif not isinstance(raw, dict):
        raw = {}

    existing = conn.execute(
        """
        SELECT payment_id, order_id, amount, transfer_content, qr_url, status, expires_at
        FROM payments WHERE order_id = ?
        """,
        (order_id,),
    ).fetchone()

    if existing:
        if not existing["expires_at"]:
            conn.execute(
                "UPDATE payments SET expires_at = ? WHERE order_id = ?",
                (hold_expires, order_id),
            )
        row_dict = dict(existing)
        row_dict["expires_at"] = row_dict.get("expires_at") or hold_expires
        return row_dict

    payload = {
        "payment_id": raw.get("payment_id") or f"PAY-{uuid.uuid4().hex[:8].upper()}",
        "order_id": order_id,
        "amount": int(raw.get("amount", total_amount)),
        "transfer_content": raw.get("transfer_content") or raw.get("description") or f"THANHTOAN {order_id}",
        "qr_url": raw.get("qr_url", ""),
        "status": raw.get("status", "PENDING"),
        "expires_at": raw.get("expires_at") or hold_expires,
    }
    conn.execute(
        """
        INSERT INTO payments (payment_id, order_id, provider, amount, transfer_content, qr_url, status, expires_at)
        VALUES (?, ?, 'VIETQR', ?, ?, ?, 'PENDING', ?)
        """,
        (
            payload["payment_id"],
            order_id,
            total_amount,
            payload["transfer_content"],
            payload["qr_url"],
            hold_expires,
        ),
    )
    return payload


def create_realtime_order(draft: OrderDraft, session_id: str = "") -> dict:
    clean_phone, phone_err = parse_phone_vi(draft.phone)
    if phone_err or not clean_phone:
        return {"success": False, "error": phone_err or "Số điện thoại không hợp lệ"}

    if not draft.items:
        return {"success": False, "error": "Giỏ hàng đang trống."}

    avail = check_items_availability(draft.items)
    is_preorder = bool(draft.is_preorder)
    payment_method = draft.payment_method

    if not avail["all_in_stock"]:
        days_ahead = get_days_until_delivery(draft.delivery_date)
        if days_ahead is None or days_ahead < settings.preorder_min_days:
            first_short = avail["shortages"][0]
            return {
                "success": False,
                "error": (
                    f"Mẫu '{first_short['flower_name']}' hiện chỉ còn {first_short['available_qty']} "
                    f"sản phẩm trong kho (cần {first_short['requested_qty']}). "
                    f"Đơn đặt trước nhập hoa mới yêu cầu ngày giao cách hôm nay ít nhất {settings.preorder_min_days} ngày."
                ),
            }
        is_preorder = True
        payment_method = "VIETQR"

    order_id = f"FLORA-{datetime.now().strftime('%y%m%d')}-{uuid.uuid4().hex[:5].upper()}"
    hold_expires = (datetime.now() + timedelta(minutes=settings.order_hold_minutes)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    with db_session(immediate=True) as conn:
        subtotal = 0
        max_prep = 30
        resolved_items = []

        for item in draft.items:
            row = conn.execute(
                "SELECT id, name, price, prep_minutes, is_active FROM flowers WHERE id = ?",
                (str(item.flower_id),),
            ).fetchone()
            if not row or not row["is_active"]:
                raise ValueError(f"Sản phẩm '{item.flower_name}' hiện không khả dụng.")

            unit_price = int(row["price"])
            line_total = unit_price * int(item.quantity)
            subtotal += line_total
            max_prep = max(max_prep, int(row["prep_minutes"]))
            resolved_items.append(
                {
                    "flower_id": str(row["id"]),
                    "flower_name": row["name"],
                    "quantity": int(item.quantity),
                    "unit_price": unit_price,
                    "line_total": line_total,
                }
            )

        quote = calculate_shipping_quote(
            address=draft.delivery_address,
            delivery_type=draft.delivery_type,
            delivery_time=draft.delivery_time,
            subtotal=subtotal,
            max_prep_minutes=max_prep,
        )
        if not quote.is_deliverable:
            return {
                "success": False,
                "error": quote.reject_reason or "Địa chỉ giao hàng nằm ngoài khu vực phục vụ của tiệm.",
            }

        total_amount = subtotal + quote.final_fee

        upsert_customer(
            conn=conn,
            phone=clean_phone,
            full_name=draft.customer_name,
            address=draft.delivery_address,
        )

        if is_preorder:
            register_preorder_procurement(conn, order_id, draft.items, draft.delivery_date)
        else:
            reserve_order_materials(conn, order_id, draft.items)

        is_cod = payment_method == "COD"
        order_status = "CONFIRMED" if is_cod else "PENDING_PAYMENT"
        payment_status = "COD_UNPAID" if is_cod else "UNPAID"

        conn.execute(
            """
            INSERT INTO orders (
                order_id, session_id, phone, customer_name, delivery_address,
                shipping_zone, delivery_type, delivery_date, delivery_time,
                card_message, subtotal, shipping_fee, total_amount,
                payment_method, payment_status, order_status, is_preorder, hold_expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                session_id,
                clean_phone,
                draft.customer_name,
                draft.delivery_address,
                quote.zone_label,
                quote.delivery_type,
                draft.delivery_date,
                draft.delivery_time,
                draft.card_message,
                subtotal,
                quote.final_fee,
                total_amount,
                payment_method,
                payment_status,
                order_status,
                1 if is_preorder else 0,
                None if is_cod else hold_expires,
            ),
        )

        conn.execute(
            """
            INSERT INTO order_status_logs (order_id, from_status, to_status, note)
            VALUES (?, NULL, ?, ?)
            """,
            (
                order_id,
                order_status,
                "Khởi tạo đơn đặt trước (>= 3 ngày)" if is_preorder else "Khởi tạo đơn hàng mới",
            ),
        )

        for it in resolved_items:
            conn.execute(
                """
                INSERT INTO order_items (order_id, flower_id, flower_name, unit_price, quantity, line_total)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    it["flower_id"],
                    it["flower_name"],
                    it["unit_price"],
                    it["quantity"],
                    it["line_total"],
                ),
            )

        payment_payload = None
        if is_cod:
            commit_order_materials(conn, order_id)
            schedule_aftercare_tasks(
                conn=conn,
                order_id=order_id,
                phone=clean_phone,
                customer_name=draft.customer_name,
                delivery_date=draft.delivery_date,
                delivery_time=draft.delivery_time,
            )
        else:
            payment_payload = _generate_payment_payload(
                conn=conn,
                order_id=order_id,
                total_amount=total_amount,
                hold_expires=hold_expires,
            )

    return {
        "success": True,
        "order_id": order_id,
        "order_status": order_status,
        "payment_method": payment_method,
        "is_preorder": is_preorder,
        "subtotal": subtotal,
        "shipping_fee": quote.final_fee,
        "shipping_note": quote.note,
        "distance_km": quote.distance_km,
        "formatted_address": quote.formatted_address,
        "eta_minutes": quote.eta_minutes,
        "total_amount": total_amount,
        "payment": payment_payload,
    }


def confirm_payment_webhook(
    transfer_content: str, amount: int, gateway_tx_id: str = ""
) -> dict:
    clean_content = transfer_content.strip().upper()
    with db_session(immediate=True) as conn:
        pay = conn.execute(
            """
            SELECT p.*, o.phone, o.customer_name, o.delivery_date, o.delivery_time,
                   o.order_status, o.is_preorder
            FROM payments p
            JOIN orders o ON o.order_id = p.order_id
            WHERE UPPER(p.transfer_content) = ?
            """,
            (clean_content,),
        ).fetchone()

        if not pay:
            return {"success": False, "error": "Không tìm thấy giao dịch khớp nội dung chuyển khoản."}

        if pay["status"] == "PAID":
            return {"success": True, "order_id": pay["order_id"], "message": "Giao dịch đã được ghi nhận trước đó."}

        if int(amount) < int(pay["amount"]):
            return {"success": False, "error": f"Số tiền chuyển ({amount}) nhỏ hơn giá trị đơn ({pay['amount']})."}

        oid = pay["order_id"]
        prev_status = pay["order_status"]
        if not pay["is_preorder"]:
            commit_order_materials(conn, oid)

        conn.execute(
            """
            UPDATE payments
            SET status = 'PAID', paid_at = datetime('now', 'localtime'), transaction_ref = ?
            WHERE payment_id = ?
            """,
            (gateway_tx_id, pay["payment_id"]),
        )
        conn.execute(
            """
            UPDATE orders
            SET payment_status = 'PAID',
                order_status = 'CONFIRMED',
                updated_at = datetime('now', 'localtime')
            WHERE order_id = ?
            """,
            (oid,),
        )
        conn.execute(
            """
            INSERT INTO order_status_logs (order_id, from_status, to_status, note)
            VALUES (?, ?, 'CONFIRMED', ?)
            """,
            (oid, prev_status, f"Xác nhận thanh toán VietQR (TX: {gateway_tx_id or 'N/A'})"),
        )
        update_customer_stats_on_paid(conn, pay["phone"], int(pay["amount"]))
        schedule_aftercare_tasks(
            conn=conn,
            order_id=oid,
            phone=pay["phone"],
            customer_name=pay["customer_name"],
            delivery_date=pay["delivery_date"],
            delivery_time=pay["delivery_time"],
        )

    return {"success": True, "order_id": oid, "status": "CONFIRMED"}


def cancel_order(order_id: str, reason: str = "Khách yêu cầu hủy đơn") -> dict:
    oid = order_id.strip().upper()
    with db_session(immediate=True) as conn:
        order = conn.execute(
            "SELECT order_id, order_status, is_preorder FROM orders WHERE order_id = ?", (oid,)
        ).fetchone()
        if not order:
            return {"success": False, "error": f"Không tìm thấy đơn hàng {oid}."}

        prev_status = order["order_status"]
        if prev_status in {"DELIVERING", "COMPLETED", "CANCELLED"}:
            return {
                "success": False,
                "error": f"Đơn {oid} đang ở trạng thái '{prev_status}', không thể tự hủy.",
            }

        if order["is_preorder"]:
            cancel_preorder_procurement(conn, oid, reason)
        else:
            release_order_materials(conn, oid, reason)

        conn.execute(
            """
            UPDATE orders
            SET order_status = 'CANCELLED',
                updated_at = datetime('now', 'localtime')
            WHERE order_id = ?
            """,
            (oid,),
        )
        conn.execute(
            """
            INSERT INTO order_status_logs (order_id, from_status, to_status, note)
            VALUES (?, ?, 'CANCELLED', ?)
            """,
            (oid, prev_status, reason),
        )
        conn.execute(
            "UPDATE payments SET status = 'CANCELLED' WHERE order_id = ? AND status = 'PENDING'",
            (oid,),
        )

    return {"success": True, "order_id": oid, "status": "CANCELLED"}


def get_order_tracking(order_id: str | None = None, phone: str | None = None) -> list[dict]:
    with db_session(immediate=False) as conn:
        if order_id:
            rows = conn.execute(
                "SELECT * FROM orders WHERE UPPER(order_id) = ? ORDER BY created_at DESC",
                (order_id.strip().upper(),),
            ).fetchall()
        elif phone:
            clean_p, _ = parse_phone_vi(phone)
            rows = conn.execute(
                "SELECT * FROM orders WHERE phone = ? ORDER BY created_at DESC LIMIT 5",
                (clean_p or phone.strip(),),
            ).fetchall()
        else:
            return []

        results = []
        for r in rows:
            item_rows = conn.execute(
                "SELECT flower_name, quantity, unit_price, line_total FROM order_items WHERE order_id = ?",
                (r["order_id"],),
            ).fetchall()
            pay_row = conn.execute(
                "SELECT payment_id, amount, transfer_content, qr_url, status, expires_at FROM payments WHERE order_id = ?",
                (r["order_id"],),
            ).fetchone()
            d = dict(r)
            d["items"] = [dict(x) for x in item_rows]
            d["payment"] = dict(pay_row) if pay_row else None
            results.append(d)
        return results