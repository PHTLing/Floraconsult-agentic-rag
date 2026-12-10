from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from backend.core.config import settings
from backend.core.logging import logger
from backend.db.sqlite import db_session
from backend.domain.schemas import OrderItemInput


def get_flower_available_qty(conn: sqlite3.Connection, flower_id: str) -> int:
    """Tính số lượng bó/giỏ tối đa có thể làm được dựa trên nguyên liệu tồn kho thấp nhất."""
    rows = conn.execute(
        """
        SELECT pr.qty_required, fm.stock_qty, fm.reserved_qty
        FROM product_recipes pr
        JOIN flower_materials fm ON fm.material_code = pr.material_code
        WHERE pr.flower_id = ?
        """,
        (flower_id,),
    ).fetchall()

    if not rows:
        return 0

    possible_counts = []
    for row in rows:
        free_qty = max(0, int(row["stock_qty"]) - int(row["reserved_qty"]))
        req = max(1, int(row["qty_required"]))
        possible_counts.append(free_qty // req)
    return min(possible_counts)


def get_bulk_available_qty(conn: sqlite3.Connection, flower_ids: list[str]) -> dict[str, int]:
    if not flower_ids:
        return {}
    placeholders = ",".join("?" for _ in flower_ids)
    rows = conn.execute(
        f"""
        SELECT pr.flower_id,
               MIN(MAX(0, fm.stock_qty - fm.reserved_qty) / MAX(1, pr.qty_required)) AS max_qty
        FROM product_recipes pr
        JOIN flower_materials fm ON fm.material_code = pr.material_code
        WHERE pr.flower_id IN ({placeholders})
        GROUP BY pr.flower_id
        """,
        flower_ids,
    ).fetchall()
    return {str(r["flower_id"]): int(r["max_qty"] or 0) for r in rows}


def reserve_items_for_order(
    conn: sqlite3.Connection,
    order_id: str,
    items: list[OrderItemInput],
) -> tuple[bool, str | None]:
    """
    Cộng dồn toàn bộ nguyên liệu của tất cả sản phẩm trong đơn và khóa giữ chỗ nguyên tử.
    Trả về (True, None) hoặc (False, lý_do_thiếu_hàng).
    """
    required_by_material: dict[str, int] = {}

    for item in items:
        recipe_rows = conn.execute(
            "SELECT material_code, qty_required FROM product_recipes WHERE flower_id = ?",
            (item.flower_id,),
        ).fetchall()
        if not recipe_rows:
            return False, f"Mẫu hoa '{item.flower_name}' chưa có định mức nguyên liệu trong kho."

        for r in recipe_rows:
            code = r["material_code"]
            required_by_material[code] = required_by_material.get(code, 0) + (
                int(r["qty_required"]) * item.quantity
            )

    for code, total_needed in required_by_material.items():
        mat = conn.execute(
            "SELECT material_name, stock_qty, reserved_qty FROM flower_materials WHERE material_code = ?",
            (code,),
        ).fetchone()
        if not mat:
            return False, f"Không tìm thấy nguyên liệu {code} trong kho."

        free_qty = int(mat["stock_qty"]) - int(mat["reserved_qty"])
        if free_qty < total_needed:
            return (
                False,
                f"Rất tiếc, nguyên liệu '{mat['material_name']}' chỉ còn đủ cho {free_qty} đơn vị (đơn cần {total_needed}).",
            )

    for code, total_needed in required_by_material.items():
        conn.execute(
            "UPDATE flower_materials SET reserved_qty = reserved_qty + ? WHERE material_code = ?",
            (total_needed, code),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (material_code, order_id, movement_type, qty_change, note)
            VALUES (?, ?, 'RESERVE', ?, 'Giữ chỗ nguyên liệu cho đơn mới')
            """,
            (code, order_id, total_needed),
        )

    return True, None


def commit_inventory_deduction(conn: sqlite3.Connection, order_id: str) -> None:
    """Trừ kho thực tế khi đơn đã thanh toán hoặc xác nhận COD."""
    movements = conn.execute(
        """
        SELECT material_code, SUM(qty_change) AS reserved_total
        FROM inventory_movements
        WHERE order_id = ? AND movement_type = 'RESERVE'
        GROUP BY material_code
        """,
        (order_id,),
    ).fetchall()

    for m in movements:
        qty = int(m["reserved_total"])
        conn.execute(
            """
            UPDATE flower_materials
            SET stock_qty = MAX(0, stock_qty - ?),
                reserved_qty = MAX(0, reserved_qty - ?)
            WHERE material_code = ?
            """,
            (qty, qty, m["material_code"]),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (material_code, order_id, movement_type, qty_change, note)
            VALUES (?, ?, 'DEDUCT', ?, 'Xuất kho cắm hoa cho đơn đã xác nhận')
            """,
            (m["material_code"], order_id, -qty),
        )


def release_order_reservation(conn: sqlite3.Connection, order_id: str, reason: str = "Hủy/Hết hạn đơn") -> None:
    movements = conn.execute(
        """
        SELECT material_code, SUM(qty_change) AS reserved_total
        FROM inventory_movements
        WHERE order_id = ? AND movement_type = 'RESERVE'
        GROUP BY material_code
        """,
        (order_id,),
    ).fetchall()

    for m in movements:
        qty = int(m["reserved_total"])
        conn.execute(
            "UPDATE flower_materials SET reserved_qty = MAX(0, reserved_qty - ?) WHERE material_code = ?",
            (qty, m["material_code"]),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (material_code, order_id, movement_type, qty_change, note)
            VALUES (?, ?, 'RELEASE', ?, ?)
            """,
            (m["material_code"], order_id, qty, reason),
        )


def release_expired_holds() -> int:
    """Background job: tự động nhả tồn kho của các đơn quá hạn giữ chỗ 15 phút."""
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    released_count = 0
    with db_session(immediate=True) as conn:
        expired_orders = conn.execute(
            """
            SELECT order_id FROM orders
            WHERE order_status = 'PENDING_PAYMENT'
              AND payment_status = 'UNPAID'
              AND hold_expires_at IS NOT NULL
              AND hold_expires_at < ?
            """,
            (now_iso,),
        ).fetchall()

        for row in expired_orders:
            oid = row["order_id"]
            release_order_reservation(conn, oid, reason="Tự động nhả kho do quá hạn thanh toán")
            conn.execute(
                """
                UPDATE orders
                SET order_status = 'CANCELLED', updated_at = datetime('now', 'localtime')
                WHERE order_id = ?
                """,
                (oid,),
            )
            conn.execute(
                "UPDATE payments SET status = 'EXPIRED' WHERE order_id = ? AND status = 'PENDING'",
                (oid,),
            )
            conn.execute(
                """
                INSERT INTO order_status_logs (order_id, from_status, to_status, note)
                VALUES (?, 'PENDING_PAYMENT', 'CANCELLED', 'Quá hạn giữ chỗ thanh toán')
                """,
                (oid,),
            )
            released_count += 1

    if released_count:
        logger.info(f"Released inventory holds for {released_count} expired orders.")
    return released_count


def restock_material(material_code: str, add_qty: int, note: str = "Nhập hoa tươi mới") -> dict:
    with db_session(immediate=True) as conn:
        conn.execute(
            """
            UPDATE flower_materials
            SET stock_qty = stock_qty + ?, last_restocked_at = datetime('now', 'localtime')
            WHERE material_code = ?
            """,
            (add_qty, material_code),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (material_code, movement_type, qty_change, note)
            VALUES (?, 'RESTOCK', ?, ?)
            """,
            (material_code, add_qty, note),
        )
        row = conn.execute(
            "SELECT * FROM flower_materials WHERE material_code = ?",
            (material_code,),
        ).fetchone()
        return dict(row) if row else {}


def get_low_stock_alerts() -> list[dict]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT material_code, material_name, stock_qty, reserved_qty,
                   (stock_qty - reserved_qty) AS available_qty, min_threshold
            FROM flower_materials
            WHERE (stock_qty - reserved_qty) <= min_threshold
            ORDER BY available_qty ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def default_hold_expiry() -> str:
    return (datetime.now() + timedelta(minutes=settings.order_hold_minutes)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )