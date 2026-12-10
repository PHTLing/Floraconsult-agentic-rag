from __future__ import annotations

import time
import uuid

from backend.db.sqlite import db_session
from backend.domain.parsers_vi import parse_date_vi, parse_phone_vi, parse_time_vi
from backend.domain.schemas import OrderDraft
from backend.services.crm_aftercare_service import (
    record_confirmed_order_crm,
    schedule_order_aftercare,
    upsert_customer,
)
from backend.services.inventory_service import (
    commit_inventory_deduction,
    default_hold_expiry,
    release_order_reservation,
    reserve_items_for_order,
)
from backend.services.shipping_payment_service import (
    calculate_shipping_quote,
    create_vietqr_payment,
)


def create_realtime_order(draft: OrderDraft, session_id: str = "") -> dict:
    """
    Quy trình tạo đơn nguyên tử (Atomic Transaction):
    1. Validate thông tin & ngày/giờ/SĐT
    2. Lấy giá chuẩn từ DB + tính phí ship hỏa tốc
    3. Khóa giữ chỗ nguyên liệu kho hoa tươi
    4. Cập nhật CRM khách hàng
    5. Tạo đơn + sinh mã thanh toán VietQR (hoặc xác nhận COD)
    """
    if not draft.items:
        return {"success": False, "error": "Đơn hàng chưa có mẫu hoa nào."}

    phone, phone_err = parse_phone_vi(draft.phone)
    if phone_err or not phone:
        return {"success": False, "error": phone_err}

    delivery_date, date_err = parse_date_vi(draft.delivery_date)
    if date_err or not delivery_date:
        return {"success": False, "error": date_err}

    delivery_time, time_err = parse_time_vi(draft.delivery_time)
    if time_err or not delivery_time:
        return {"success": False, "error": time_err}

    if not draft.customer_name or not draft.delivery_address:
        return {"success": False, "error": "Thiếu tên người nhận hoặc địa chỉ giao hàng."}

    order_id = f"FLORA-{int(time.time())}-{uuid.uuid4().hex[:4].upper()}"

    with db_session(immediate=True) as conn:
        # 1. Lấy giá thực tế từ catalog và tính subtotal
        subtotal = 0
        max_prep = 30
        resolved_items = []
        for item in draft.items:
            flower = conn.execute(
                "SELECT id, name, price, prep_minutes FROM flowers WHERE id = ? AND is_active = 1",
                (item.flower_id,),
            ).fetchone()
            if not flower:
                return {"success": False, "error": f"Mẫu hoa '{item.flower_name}' hiện ngừng kinh doanh."}

            unit_price = int(flower["price"])
            line_total = unit_price * item.quantity
            subtotal += line_total
            max_prep = max(max_prep, int(flower["prep_minutes"] or 45))
            resolved_items.append(
                {
                    "flower_id": str(flower["id"]),
                    "flower_name": flower["name"],
                    "unit_price": unit_price,
                    "quantity": item.quantity,
                    "line_total": line_total,
                }
            )

        # 2. Tính phí giao hàng
        shipping = calculate_shipping_quote(
            address=draft.delivery_address,
            delivery_type=draft.delivery_type,
            delivery_time=delivery_time,
            subtotal=subtotal,
            max_prep_minutes=max_prep,
        )
        total_amount = subtotal + shipping.final_fee

        # 3. Upsert khách hàng
        upsert_customer(conn, phone=phone, full_name=draft.customer_name.strip(), address=draft.delivery_address.strip())

        # 4. Giữ chỗ nguyên liệu hoa tươi trong kho
        reserved_ok, stock_err = reserve_items_for_order(conn, order_id, draft.items)
        if not reserved_ok:
            raise ValueError(stock_err or "Kho hoa tươi không đủ nguyên liệu.")

        is_cod = draft.payment_method == "COD"
        order_status = "CONFIRMED" if is_cod else "PENDING_PAYMENT"
        hold_expires = None if is_cod else default_hold_expiry()

        # 5. Lưu đơn hàng & chi tiết
        conn.execute(
            """
            INSERT INTO orders (
                order_id, session_id, phone, customer_name, delivery_address,
                shipping_zone, delivery_type, delivery_date, delivery_time, card_message,
                subtotal, shipping_fee, discount_amount, total_amount,
                payment_method, payment_status, order_status, hold_expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'UNPAID', ?, ?)
            """,
            (
                order_id,
                session_id,
                phone,
                draft.customer_name.strip(),
                draft.delivery_address.strip(),
                shipping.zone_code,
                draft.delivery_type,
                delivery_date,
                delivery_time,
                draft.card_message.strip(),
                subtotal,
                shipping.final_fee,
                shipping.discount,
                total_amount,
                draft.payment_method,
                order_status,
                hold_expires,
            ),
        )

        conn.executemany(
            """
            INSERT INTO order_items (order_id, flower_id, flower_name, unit_price, quantity, line_total)
            VALUES (:order_id, :flower_id, :flower_name, :unit_price, :quantity, :line_total)
            """,
            [{"order_id": order_id, **it} for it in resolved_items],
        )

        conn.execute(
            """
            INSERT INTO order_status_logs (order_id, from_status, to_status, note)
            VALUES (?, NULL, ?, ?)
            """,
            (order_id, order_status, "Tạo đơn qua FloraConsult AI"),
        )

        payment_info = None
        if is_cod:
            commit_inventory_deduction(conn, order_id)
            record_confirmed_order_crm(
                conn, phone, total_amount, [it["flower_name"] for it in resolved_items]
            )
            schedule_order_aftercare(
                conn, order_id, phone, draft.customer_name.strip(), delivery_date, delivery_time
            )
        else:
            payment_info = create_vietqr_payment(conn, order_id, total_amount, hold_expires or "")

    return {
        "success": True,
        "order_id": order_id,
        "order_status": order_status,
        "subtotal": subtotal,
        "shipping": shipping.model_dump(),
        "total_amount": total_amount,
        "items": resolved_items,
        "payment": payment_info.model_dump() if payment_info else None,
    }


def confirm_payment_webhook(order_id: str, paid_amount: int, transaction_ref: str = "") -> dict:
    """Webhook nhận thông báo chuyển khoản thành công -> chốt đơn, trừ kho thật & đặt lịch hậu mãi."""
    with db_session(immediate=True) as conn:
        order = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not order:
            return {"success": False, "error": "Không tìm thấy đơn hàng."}

        if order["payment_status"] == "PAID":
            return {"success": True, "message": "Đơn hàng đã được thanh toán trước đó."}

        if paid_amount < int(order["total_amount"]):
            return {"success": False, "error": "Số tiền chuyển khoản chưa đủ giá trị đơn hàng."}

        if order["order_status"] == "CANCELLED":
            return {"success": False, "error": "Đơn hàng đã bị hủy do quá hạn giữ chỗ."}

        conn.execute(
            """
            UPDATE payments
            SET status = 'PAID', transaction_ref = ?, paid_at = datetime('now', 'localtime')
            WHERE order_id = ?
            """,
            (transaction_ref, order_id),
        )
        conn.execute(
            """
            UPDATE orders
            SET payment_status = 'PAID', order_status = 'CONFIRMED',
                hold_expires_at = NULL, updated_at = datetime('now', 'localtime')
            WHERE order_id = ?
            """,
            (order_id,),
        )
        conn.execute(
            """
            INSERT INTO order_status_logs (order_id, from_status, to_status, note)
            VALUES (?, 'PENDING_PAYMENT', 'CONFIRMED', ?)
            """,
            (order_id, f"Thanh toán VietQR thành công ({transaction_ref})"),
        )

        commit_inventory_deduction(conn, order_id)

        items = conn.execute(
            "SELECT flower_name FROM order_items WHERE order_id = ?",
            (order_id,),
        ).fetchall()
        record_confirmed_order_crm(
            conn,
            order["phone"],
            int(order["total_amount"]),
            [r["flower_name"] for r in items],
        )
        schedule_order_aftercare(
            conn,
            order_id,
            order["phone"],
            order["customer_name"],
            order["delivery_date"],
            order["delivery_time"],
        )

    return {"success": True, "order_id": order_id, "order_status": "CONFIRMED"}


def get_order_tracking(order_id: str | None = None, phone: str | None = None) -> list[dict]:
    with db_session() as conn:
        if order_id:
            rows = conn.execute(
                "SELECT * FROM orders WHERE UPPER(order_id) = UPPER(?)",
                (order_id.strip(),),
            ).fetchall()
        elif phone:
            clean_phone, _ = parse_phone_vi(phone)
            rows = conn.execute(
                "SELECT * FROM orders WHERE phone = ? ORDER BY created_at DESC LIMIT 5",
                (clean_phone or phone,),
            ).fetchall()
        else:
            return []

        results = []
        for r in rows:
            data = dict(r)
            items = conn.execute(
                "SELECT flower_id, flower_name, unit_price, quantity, line_total FROM order_items WHERE order_id = ?",
                (r["order_id"],),
            ).fetchall()
            payment = conn.execute(
                "SELECT status, qr_url, transfer_content FROM payments WHERE order_id = ?",
                (r["order_id"],),
            ).fetchone()
            data["items"] = [dict(i) for i in items]
            data["payment"] = dict(payment) if payment else None
            results.append(data)
        return results


def cancel_order(order_id: str, reason: str = "Khách yêu cầu hủy đơn") -> dict:
    with db_session(immediate=True) as conn:
        order = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not order:
            return {"success": False, "error": "Không tìm thấy đơn hàng."}
        if order["order_status"] in {"SHIPPING", "DELIVERED", "CANCELLED"}:
            return {"success": False, "error": f"Không thể hủy đơn ở trạng thái {order['order_status']}."}

        if order["order_status"] == "PENDING_PAYMENT":
            release_order_reservation(conn, order_id, reason=reason)

        conn.execute(
            """
            UPDATE orders
            SET order_status = 'CANCELLED', updated_at = datetime('now', 'localtime')
            WHERE order_id = ?
            """,
            (order_id,),
        )
        conn.execute(
            "UPDATE aftercare_tasks SET status = 'CANCELLED' WHERE order_id = ? AND status = 'PENDING'",
            (order_id,),
        )
        conn.execute(
            """
            INSERT INTO order_status_logs (order_id, from_status, to_status, note)
            VALUES (?, ?, 'CANCELLED', ?)
            """,
            (order_id, order["order_status"], reason),
        )
    return {"success": True, "order_id": order_id, "order_status": "CANCELLED"}