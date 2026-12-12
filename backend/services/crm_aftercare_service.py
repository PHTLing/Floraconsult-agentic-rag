from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from backend.core.logging import logger
from backend.db.sqlite import db_session
from backend.domain.parsers_vi import parse_phone_vi


def _compute_tier(total_spent: int) -> str:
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
    address: str = "",
) -> None:
    row = conn.execute(
        "SELECT phone, full_name, default_address, saved_addresses_json FROM customers WHERE phone = ?",
        (phone,),
    ).fetchone()

    clean_addr = (address or "").strip()
    clean_name = (full_name or "").strip() or "Khách hàng"

    if not row:
        saved_list = [clean_addr] if clean_addr else []
        conn.execute(
            """
            INSERT INTO customers (phone, full_name, default_address, saved_addresses_json)
            VALUES (?, ?, ?, ?)
            """,
            (phone, clean_name, clean_addr, json.dumps(saved_list, ensure_ascii=False)),
        )
        return

    try:
        saved_list = json.loads(row["saved_addresses_json"] or "[]")
    except (TypeError, json.JSONDecodeError):
        saved_list = []

    if clean_addr and clean_addr not in saved_list:
        saved_list.append(clean_addr)

    new_name = clean_name if full_name and full_name.strip() else row["full_name"]
    new_addr = clean_addr if clean_addr else row["default_address"]

    conn.execute(
        """
        UPDATE customers
        SET full_name = ?,
            default_address = ?,
            saved_addresses_json = ?,
            updated_at = datetime('now', 'localtime')
        WHERE phone = ?
        """,
        (new_name, new_addr, json.dumps(saved_list, ensure_ascii=False), phone),
    )


def update_customer_stats_on_paid(
    conn: sqlite3.Connection,
    phone: str,
    paid_amount: int,
) -> None:
    row = conn.execute(
        "SELECT total_orders, total_spent FROM customers WHERE phone = ?",
        (phone,),
    ).fetchone()
    if not row:
        return

    new_orders = int(row["total_orders"] or 0) + 1
    new_spent = int(row["total_spent"] or 0) + max(0, int(paid_amount))
    new_tier = _compute_tier(new_spent)

    conn.execute(
        """
        UPDATE customers
        SET total_orders = ?,
            total_spent = ?,
            tier = ?,
            updated_at = datetime('now', 'localtime')
        WHERE phone = ?
        """,
        (new_orders, new_spent, new_tier, phone),
    )


def schedule_aftercare_tasks(
    conn: sqlite3.Connection,
    order_id: str,
    phone: str,
    customer_name: str,
    delivery_date: str,
    delivery_time: str,
) -> None:
    try:
        delivery_dt = datetime.strptime(f"{delivery_date.strip()} {delivery_time.strip()}", "%d/%m/%Y %H:%M")
    except ValueError:
        delivery_dt = datetime.now()

    care_at = (delivery_dt + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    review_at = (delivery_dt + timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")

    care_msg = (
        f"Chào {customer_name}, FloraConsult gửi bạn mẹo giữ hoa tươi lâu cho đơn {order_id}: "
        "thay nước sạch mỗi ngày, cắt chéo gốc 1-2cm và tránh ánh nắng trực tiếp nhé!"
    )
    review_msg = (
        f"Chào {customer_name}, hoa từ đơn {order_id} của FloraConsult có làm bạn hài lòng không ạ? "
        "Chia sẻ cảm nhận để tiệm phục vụ bạn tốt hơn nhé!"
    )

    conn.executemany(
        """
        INSERT INTO aftercare_tasks (order_id, phone, task_type, scheduled_at, status, message_payload)
        VALUES (?, ?, ?, ?, 'PENDING', ?)
        """,
        [
            (order_id, phone, "CARE_GUIDE_24H", care_at, care_msg),
            (order_id, phone, "REVIEW_3D", review_at, review_msg),
        ],
    )


def get_customer_profile(phone: str) -> dict | None:
    clean_p, _ = parse_phone_vi(phone)
    target = clean_p or phone.strip()
    if not target:
        return None

    with db_session(immediate=False) as conn:
        row = conn.execute("SELECT * FROM customers WHERE phone = ?", (target,)).fetchone()
        if not row:
            return None

        occ_rows = conn.execute(
            """
            SELECT id, occasion_name, occasion_date, recipient_name, last_reminded_year
            FROM customer_occasions
            WHERE phone = ?
            ORDER BY occasion_date ASC
            """,
            (target,),
        ).fetchall()

        profile = dict(row)
        profile["occasions"] = [dict(o) for o in occ_rows]
        return profile


def save_customer_occasion(
    phone: str,
    occasion_name: str,
    occasion_date: str,
    recipient_name: str = "",
) -> dict:
    clean_p, err = parse_phone_vi(phone)
    if err or not clean_p:
        raise ValueError(err or "Số điện thoại không hợp lệ")

    with db_session(immediate=True) as conn:
        exists = conn.execute("SELECT 1 FROM customers WHERE phone = ?", (clean_p,)).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO customers (phone, full_name) VALUES (?, ?)",
                (clean_p, "Khách hàng"),
            )

        dup = conn.execute(
            """
            SELECT id FROM customer_occasions
            WHERE phone = ? AND LOWER(occasion_name) = LOWER(?) AND occasion_date = ?
            """,
            (clean_p, occasion_name.strip(), occasion_date.strip()),
        ).fetchone()

        if not dup:
            conn.execute(
                """
                INSERT INTO customer_occasions (phone, occasion_name, occasion_date, recipient_name)
                VALUES (?, ?, ?, ?)
                """,
                (clean_p, occasion_name.strip(), occasion_date.strip(), recipient_name.strip()),
            )

    return {"phone": clean_p, "occasion_name": occasion_name.strip(), "occasion_date": occasion_date.strip()}


def process_due_aftercare_tasks() -> int:
    processed = 0
    with db_session(immediate=True) as conn:
        due_rows = conn.execute(
            """
            SELECT id, order_id, phone, task_type, message_payload
            FROM aftercare_tasks
            WHERE status = 'PENDING'
              AND scheduled_at <= datetime('now', 'localtime')
            ORDER BY scheduled_at ASC
            LIMIT 50
            """
        ).fetchall()

        for r in due_rows:
            logger.info(f"[Aftercare] Sending {r['task_type']} to {r['phone']} (order={r['order_id']})")
            conn.execute(
                """
                UPDATE aftercare_tasks
                SET status = 'SENT', sent_at = datetime('now', 'localtime')
                WHERE id = ?
                """,
                (r["id"],),
            )
            processed += 1

    return processed