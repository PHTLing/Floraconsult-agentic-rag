from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from backend.db.sqlite import db_session

VALID_TICKET_STATUSES = {"OPEN", "IN_PROGRESS", "RESOLVED", "CLOSED"}


def get_active_ticket_for_session(session_id: str) -> dict[str, Any] | None:
    if not session_id:
        return None
    with db_session(immediate=False) as conn:
        row = conn.execute(
            """
            SELECT * FROM support_tickets
            WHERE session_id = ? AND status IN ('OPEN', 'IN_PROGRESS')
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
        if not row:
            return None
        ticket = dict(row)
        msgs = conn.execute(
            """
            SELECT id, sender_role, sender_name, content, created_at
            FROM support_messages
            WHERE ticket_id = ?
            ORDER BY id ASC
            """,
            (ticket["ticket_id"],),
        ).fetchall()
        ticket["messages"] = [dict(m) for m in msgs]
        return ticket


def create_support_ticket(
    *,
    session_id: str,
    summary: str,
    category: str = "HUMAN_AGENT",
    priority: str = "NORMAL",
    phone: str = "",
    customer_name: str = "",
    order_id: str = "",
    initial_message: str = "",
) -> dict[str, Any]:
    ticket_id = f"TKT-{datetime.now().strftime('%y%m%d')}-{uuid.uuid4().hex[:5].upper()}"
    with db_session(immediate=True) as conn:
        conn.execute(
            """
            INSERT INTO support_tickets (
                ticket_id, session_id, phone, customer_name, category, priority, order_id, summary, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN')
            """,
            (
                ticket_id,
                session_id or "anonymous",
                phone or "",
                customer_name or "",
                category,
                priority,
                order_id or "",
                summary[:500],
            ),
        )
        if initial_message:
            conn.execute(
                """
                INSERT INTO support_messages (ticket_id, sender_role, sender_name, content)
                VALUES (?, 'CUSTOMER', ?, ?)
                """,
                (ticket_id, customer_name or "Khách hàng", initial_message),
            )

        row = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id = ?", (ticket_id,)
        ).fetchone()
        msgs = conn.execute(
            "SELECT id, sender_role, sender_name, content, created_at FROM support_messages WHERE ticket_id = ? ORDER BY id ASC",
            (ticket_id,),
        ).fetchall()
        result = dict(row)
        result["messages"] = [dict(m) for m in msgs]
        return result


def add_ticket_message(
    *,
    ticket_id: str,
    sender_role: str,
    content: str,
    sender_name: str = "",
) -> dict[str, Any]:
    tid = ticket_id.strip().upper()
    with db_session(immediate=True) as conn:
        ticket = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        if not ticket:
            raise ValueError(f"Không tìm thấy ticket {tid}.")

        conn.execute(
            """
            INSERT INTO support_messages (ticket_id, sender_role, sender_name, content)
            VALUES (?, ?, ?, ?)
            """,
            (tid, sender_role, sender_name or sender_role, content.strip()),
        )

        # Nhân viên phản hồi lần đầu -> tự động chuyển OPEN sang IN_PROGRESS
        if sender_role == "STAFF" and ticket["status"] == "OPEN":
            conn.execute(
                """
                UPDATE support_tickets
                SET status = 'IN_PROGRESS',
                    assigned_staff = CASE WHEN assigned_staff = '' THEN ? ELSE assigned_staff END,
                    updated_at = datetime('now', 'localtime')
                WHERE ticket_id = ?
                """,
                (sender_name or "Nhân viên FloraConsult", tid),
            )
        else:
            conn.execute(
                "UPDATE support_tickets SET updated_at = datetime('now', 'localtime') WHERE ticket_id = ?",
                (tid,),
            )

        updated = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        msgs = conn.execute(
            "SELECT id, sender_role, sender_name, content, created_at FROM support_messages WHERE ticket_id = ? ORDER BY id ASC",
            (tid,),
        ).fetchall()
        res = dict(updated)
        res["messages"] = [dict(m) for m in msgs]
        return res


def list_support_tickets(status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    with db_session(immediate=False) as conn:
        if status and status.upper() in VALID_TICKET_STATUSES:
            rows = conn.execute(
                """
                SELECT * FROM support_tickets
                WHERE status = ?
                ORDER BY CASE priority WHEN 'HIGH' THEN 0 ELSE 1 END, updated_at DESC
                LIMIT ?
                """,
                (status.upper(), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM support_tickets
                ORDER BY
                    CASE status WHEN 'OPEN' THEN 0 WHEN 'IN_PROGRESS' THEN 1 ELSE 2 END,
                    CASE priority WHEN 'HIGH' THEN 0 ELSE 1 END,
                    updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        results: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            last_msg = conn.execute(
                """
                SELECT sender_role, content, created_at FROM support_messages
                WHERE ticket_id = ? ORDER BY id DESC LIMIT 1
                """,
                (item["ticket_id"],),
            ).fetchone()
            item["last_message"] = dict(last_msg) if last_msg else None
            results.append(item)
        return results


def get_ticket_detail(ticket_id: str) -> dict[str, Any] | None:
    tid = ticket_id.strip().upper()
    with db_session(immediate=False) as conn:
        row = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        if not row:
            return None
        msgs = conn.execute(
            """
            SELECT id, sender_role, sender_name, content, created_at
            FROM support_messages
            WHERE ticket_id = ?
            ORDER BY id ASC
            """,
            (tid,),
        ).fetchall()
        data = dict(row)
        data["messages"] = [dict(m) for m in msgs]
        return data


def update_ticket_status(
    ticket_id: str,
    status: str,
    assigned_staff: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    tid = ticket_id.strip().upper()
    next_status = status.strip().upper()
    if next_status not in VALID_TICKET_STATUSES:
        raise ValueError(f"Trạng thái không hợp lệ: {status}. Chỉ hỗ trợ {sorted(VALID_TICKET_STATUSES)}")

    with db_session(immediate=True) as conn:
        row = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        if not row:
            raise ValueError(f"Không tìm thấy ticket {tid}.")

        resolved_sql = "datetime('now', 'localtime')" if next_status in {"RESOLVED", "CLOSED"} else "NULL"
        conn.execute(
            f"""
            UPDATE support_tickets
            SET status = ?,
                assigned_staff = COALESCE(?, assigned_staff),
                resolved_at = {resolved_sql},
                updated_at = datetime('now', 'localtime')
            WHERE ticket_id = ?
            """,
            (next_status, assigned_staff, tid),
        )
        if note.strip():
            conn.execute(
                """
                INSERT INTO support_messages (ticket_id, sender_role, sender_name, content)
                VALUES (?, 'SYSTEM', 'Hệ thống', ?)
                """,
                (tid, note.strip()),
            )

        updated = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id = ?", (tid,)
        ).fetchone()
        msgs = conn.execute(
            "SELECT id, sender_role, sender_name, content, created_at FROM support_messages WHERE ticket_id = ? ORDER BY id ASC",
            (tid,),
        ).fetchall()
        res = dict(updated)
        res["messages"] = [dict(m) for m in msgs]
        return res