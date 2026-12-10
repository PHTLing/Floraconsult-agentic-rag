from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from backend.core.logging import logger
from backend.db.sqlite import db_session


def compute_customer_tier(total_spent: int) -> str:
    if total_spent >= 10_000_000:
        return "VIP"
    if total_spent >= 5_000_000:
        return "GOLD"
    if total_spent >= 2_000_000:
        return "SILVER"
    return "STANDARD"


def upsert_customer(
    conn: sqlite3.Connection,
    phone: str,
    full_name: str,
    address: str,
) -> None:
    existing = conn.execute(
        "SELECT saved_addresses_json FROM customers WHERE phone = ?",
        (phone,),
    ).fetchone()

    if not existing:
        addresses = [address] if address else []
        conn.execute(
            """
            INSERT INTO customers (phone, full_name, default_address, saved_addresses_json)
            VALUES (?, ?, ?, ?)
            """,
            (phone, full_name, address, json.dumps(addresses, ensure_ascii=False)),
        )
        return

    saved_addresses = json.loads(existing["saved_addresses_json"] or "[]")
    if address and address not in saved_addresses:
        saved_addresses.append(address)

    conn.execute(
        """
        UPDATE customers
        SET full_name = ?,
            default_address = ?,
            saved_addresses_json = ?,
            updated_at = datetime('now', 'localtime')
        WHERE phone = ?
        """,
        (full_name, address, json.dumps(saved_addresses[-5:], ensure_ascii=False), phone),
    )


def record_confirmed_order_crm(
    conn: sqlite3.Connection,
    phone: str,
    order_total: int,
    flower_names: list[str],
) -> None:
    row = conn.execute(
        "SELECT total_orders, total_spent, favorite_flowers_json FROM customers WHERE phone = ?",
        (phone,),
    ).fetchone()
    if not row:
        return

    new_orders = int(row["total_orders"]) + 1
    new_spent = int(row["total_spent"]) + order_total
    new_tier = compute_customer_tier(new_spent)

    favorites = json.loads(row["favorite_flowers_json"] or "[]")
    for name in flower_names:
        if name and name not in favorites:
            favorites.append(name)

    conn.execute(
        """
        UPDATE customers
        SET total_orders = ?,
            total_spent = ?,
            tier = ?,
            favorite_flowers_json = ?,
            updated_at = datetime('now', 'localtime')
        WHERE phone = ?
        """,
        (new_orders, new_spent, new_tier, json.dumps(favorites[-10:], ensure_ascii=False), phone),
    )


def schedule_order_aftercare(
    conn: sqlite3.Connection,
    order_id: str,
    phone: str,
    customer_name: str,
    delivery_date: str,
    delivery_time: str,
) -> None:
    """Lên lịch 2 mốc hậu mãi tự động: hướng dẫn dưỡng hoa (+24h) và xin đánh giá (+72h)."""
    try:
        delivery_dt = datetime.strptime(f"{delivery_date} {delivery_time}", "%d/%m/%Y %H:%M")
    except ValueError:
        delivery_dt = datetime.now()

    care_at = (delivery_dt + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    review_at = (delivery_dt + timedelta(hours=72)).strftime("%Y-%m-%d %H:%M:%S")

    care_msg = (
        f"Chào {customer_name}, FloraConsult gửi mẹo nhỏ giữ hoa đơn {order_id} tươi lâu: "
        "thay nước sạch mỗi ngày, cắt vát gốc 45 độ 1-2cm và tránh ánh nắng trực tiếp ạ!"
    )
    review_msg = (
        f"Chào {customer_name}, cảm ơn anh/chị đã tin chọn FloraConsult cho đơn {order_id}. "
        "Anh/chị có hài lòng với mẫu hoa lần này không ạ? Tiệm tặng voucher 10% cho lần đặt tới nhé!"
    )

    conn.executemany(
        """
        INSERT INTO aftercare_tasks (order_id, phone, task_type, scheduled_at, message_payload)
        VALUES (?, ?, ?, ?, ?)
        """,
        [
            (order_id, phone, "CARE_GUIDE_24H", care_at, care_msg),
            (order_id, phone, "REVIEW_3D", review_at, review_msg),
        ],
    )


def get_customer_profile(phone: str) -> dict | None:
    with db_session() as conn:
        cust = conn.execute("SELECT * FROM customers WHERE phone = ?", (phone,)).fetchone()
        if not cust:
            return None

        recent_orders = conn.execute(
            """
            SELECT order_id, delivery_date, delivery_time, total_amount, order_status, payment_status
            FROM orders WHERE phone = ? ORDER BY created_at DESC LIMIT 5
            """,
            (phone,),
        ).fetchall()

        occasions = conn.execute(
            "SELECT id, occasion_name, occasion_date, recipient_name FROM customer_occasions WHERE phone = ?",
            (phone,),
        ).fetchall()

        profile = dict(cust)
        profile["saved_addresses"] = json.loads(profile.pop("saved_addresses_json", "[]"))
        profile["favorite_flowers"] = json.loads(profile.pop("favorite_flowers_json", "[]"))
        profile["recent_orders"] = [dict(o) for o in recent_orders]
        profile["occasions"] = [dict(occ) for occ in occasions]
        return profile


def save_customer_occasion(
    phone: str,
    occasion_name: str,
    occasion_date: str,
    recipient_name: str = "",
) -> None:
    with db_session(immediate=True) as conn:
        conn.execute(
            """
            INSERT INTO customer_occasions (phone, occasion_name, occasion_date, recipient_name)
            VALUES (?, ?, ?, ?)
            """,
            (phone, occasion_name, occasion_date, recipient_name),
        )


def process_due_aftercare_tasks() -> list[dict]:
    """Background job: lấy các tác vụ hậu mãi đến hạn và đánh dấu đã gửi."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    dispatched: list[dict] = []
    with db_session(immediate=True) as conn:
        due = conn.execute(
            """
            SELECT id, order_id, phone, task_type, message_payload
            FROM aftercare_tasks
            WHERE status = 'PENDING' AND scheduled_at <= ?
            LIMIT 50
            """,
            (now_str,),
        ).fetchall()

        for task in due:
            conn.execute(
                """
                UPDATE aftercare_tasks
                SET status = 'SENT', sent_at = datetime('now', 'localtime')
                WHERE id = ?
                """,
                (task["id"],),
            )
            dispatched.append(dict(task))
            logger.info(f"[Aftercare] Dispatched {task['task_type']} to {task['phone']} (Order {task['order_id']})")

    return dispatched