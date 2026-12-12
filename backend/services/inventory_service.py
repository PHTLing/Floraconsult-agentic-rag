from __future__ import annotations

import sqlite3
from datetime import timedelta

from backend.core.logging import logger
from backend.db.sqlite import db_session
from backend.domain.parsers_vi import parse_delivery_date
from backend.domain.schemas import OrderItemInput, PreorderImportPlanItem


def get_flower_availability(conn: sqlite3.Connection, flower_id: str) -> tuple[bool, int, list[dict]]:
    flower = conn.execute(
        "SELECT id, is_active FROM flowers WHERE id = ?", (str(flower_id),)
    ).fetchone()
    if not flower or not flower["is_active"]:
        return False, 0, []

    rows = conn.execute(
        """
        SELECT pr.material_code, pr.qty_required,
               fm.material_name, fm.unit, fm.stock_qty, fm.reserved_qty
        FROM product_recipes pr
        JOIN flower_materials fm ON fm.material_code = pr.material_code
        WHERE pr.flower_id = ?
        """,
        (str(flower_id),),
    ).fetchall()

    if not rows:
        return True, 99, []

    max_units = 999999
    materials_info = []
    for r in rows:
        free_qty = max(0, int(r["stock_qty"]) - int(r["reserved_qty"]))
        needed = max(1, int(r["qty_required"]))
        possible = free_qty // needed
        max_units = min(max_units, possible)
        materials_info.append(
            {
                "material_code": r["material_code"],
                "material_name": r["material_name"],
                "unit": r["unit"],
                "qty_required": needed,
                "free_qty": free_qty,
            }
        )

    return max_units > 0, max_units, materials_info


def check_items_availability(items: list[OrderItemInput]) -> dict:
    with db_session(immediate=False) as conn:
        shortages = []
        for it in items:
            in_stock, avail_qty, mats = get_flower_availability(conn, it.flower_id)
            if not in_stock or avail_qty < it.quantity:
                missing_mats = [
                    m["material_name"]
                    for m in mats
                    if m["free_qty"] < m["qty_required"] * it.quantity
                ]
                shortages.append(
                    {
                        "flower_id": it.flower_id,
                        "flower_name": it.flower_name,
                        "requested_qty": it.quantity,
                        "available_qty": avail_qty,
                        "missing_materials": missing_mats,
                    }
                )
        return {"all_in_stock": len(shortages) == 0, "shortages": shortages}

def get_flower_available_qty(
    conn_or_id: sqlite3.Connection | str, flower_id: str | None = None
) -> int:
    if isinstance(conn_or_id, sqlite3.Connection):
        _, qty, _ = get_flower_availability(conn_or_id, str(flower_id))
        return qty
    with db_session(immediate=False) as conn:
        _, qty, _ = get_flower_availability(conn, str(conn_or_id))
        return qty


def get_bulk_available_qty(
    conn_or_ids: sqlite3.Connection | list[str], flower_ids: list[str] | None = None
) -> dict[str, int]:
    if isinstance(conn_or_ids, sqlite3.Connection):
        conn = conn_or_ids
        ids = [str(x) for x in (flower_ids or [])]
        return {fid: get_flower_availability(conn, fid)[1] for fid in ids}

    ids = [str(x) for x in conn_or_ids]
    with db_session(immediate=False) as conn:
        return {fid: get_flower_availability(conn, fid)[1] for fid in ids}
        
def _aggregate_materials_for_items(
    conn: sqlite3.Connection, items: list[OrderItemInput]
) -> dict[str, dict]:
    required_by_code: dict[str, dict] = {}
    for it in items:
        rows = conn.execute(
            """
            SELECT pr.material_code, pr.qty_required, fm.material_name, fm.stock_qty, fm.reserved_qty
            FROM product_recipes pr
            JOIN flower_materials fm ON fm.material_code = pr.material_code
            WHERE pr.flower_id = ?
            """,
            (str(it.flower_id),),
        ).fetchall()
        for r in rows:
            code = r["material_code"]
            need = int(r["qty_required"]) * int(it.quantity)
            if code not in required_by_code:
                required_by_code[code] = {
                    "name": r["material_name"],
                    "needed": 0,
                    "stock_qty": int(r["stock_qty"]),
                    "reserved_qty": int(r["reserved_qty"]),
                }
            required_by_code[code]["needed"] += need
    return required_by_code


def reserve_order_materials(
    conn: sqlite3.Connection, order_id: str, items: list[OrderItemInput]
) -> None:
    required_by_code = _aggregate_materials_for_items(conn, items)

    for code, info in required_by_code.items():
        free_qty = info["stock_qty"] - info["reserved_qty"]
        if free_qty < info["needed"]:
            raise ValueError(
                f"Rất tiếc, nguyên liệu '{info['name']}' chỉ còn đủ cho {max(0, free_qty)} đơn vị (đơn cần {info['needed']})."
            )

    for code, info in required_by_code.items():
        conn.execute(
            "UPDATE flower_materials SET reserved_qty = reserved_qty + ? WHERE material_code = ?",
            (info["needed"], code),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (material_code, order_id, movement_type, qty_change, note)
            VALUES (?, ?, 'RESERVE', ?, 'Giữ chỗ nguyên liệu cho đơn hàng')
            """,
            (code, order_id, info["needed"]),
        )


def register_preorder_procurement(
    conn: sqlite3.Connection,
    order_id: str,
    items: list[OrderItemInput],
    delivery_date_str: str,
) -> list[dict]:
    parsed_date = parse_delivery_date(delivery_date_str)
    if not parsed_date:
        raise ValueError(f"Ngày giao hàng không hợp lệ cho đơn đặt trước: {delivery_date_str}")

    delivery_iso = parsed_date.strftime("%Y-%m-%d")
    import_by_iso = (parsed_date - timedelta(days=1)).strftime("%Y-%m-%d")

    required_by_code = _aggregate_materials_for_items(conn, items)
    created_records = []

    for code, info in required_by_code.items():
        conn.execute(
            """
            INSERT INTO preorder_import_requests (
                order_id, material_code, qty_needed, delivery_date, import_by_date, status, note
            )
            VALUES (?, ?, ?, ?, ?, 'PENDING_IMPORT', ?)
            """,
            (
                order_id,
                code,
                info["needed"],
                delivery_iso,
                import_by_iso,
                f"Đặt trước cho đơn {order_id} (giao {delivery_date_str})",
            ),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (material_code, order_id, movement_type, qty_change, note)
            VALUES (?, ?, 'PREORDER', 0, ?)
            """,
            (
                code,
                order_id,
                f"PREORDER: Cần nhập mới {info['needed']} đơn vị trước ngày {import_by_iso}",
            ),
        )
        created_records.append(
            {
                "material_code": code,
                "material_name": info["name"],
                "qty_needed": info["needed"],
                "import_by_date": import_by_iso,
            }
        )

    return created_records


def cancel_preorder_procurement(
    conn: sqlite3.Connection, order_id: str, reason: str = ""
) -> int:
    cur = conn.execute(
        """
        UPDATE preorder_import_requests
        SET status = 'CANCELLED',
            note = CASE WHEN ? != '' THEN ? ELSE note END,
            updated_at = datetime('now', 'localtime')
        WHERE order_id = ? AND status = 'PENDING_IMPORT'
        """,
        (reason, reason, order_id),
    )
    return cur.rowcount


def get_preorder_import_plan(
    from_date: str | None = None,
    to_date: str | None = None,
    only_paid: bool = False,
) -> list[PreorderImportPlanItem]:
    conditions = ["pir.status = 'PENDING_IMPORT'", "o.order_status NOT IN ('CANCELLED', 'EXPIRED')"]
    params: list = []

    if from_date:
        conditions.append("pir.import_by_date >= ?")
        params.append(from_date)
    if to_date:
        conditions.append("pir.import_by_date <= ?")
        params.append(to_date)
    if only_paid:
        conditions.append("o.payment_status = 'PAID'")

    where_sql = " AND ".join(conditions)

    with db_session(immediate=False) as conn:
        rows = conn.execute(
            f"""
            SELECT
                pir.import_by_date,
                pir.delivery_date,
                pir.material_code,
                fm.material_name,
                fm.unit,
                MAX(0, fm.stock_qty - fm.reserved_qty) AS current_free_stock,
                SUM(pir.qty_needed) AS total_qty_needed,
                SUM(CASE WHEN o.payment_status = 'PAID' THEN pir.qty_needed ELSE 0 END) AS confirmed_paid_qty,
                SUM(CASE WHEN o.payment_status != 'PAID' THEN pir.qty_needed ELSE 0 END) AS pending_payment_qty,
                GROUP_CONCAT(DISTINCT pir.order_id) AS order_ids_csv
            FROM preorder_import_requests pir
            JOIN flower_materials fm ON fm.material_code = pir.material_code
            JOIN orders o ON o.order_id = pir.order_id
            WHERE {where_sql}
            GROUP BY pir.import_by_date, pir.delivery_date, pir.material_code
            ORDER BY pir.import_by_date ASC, total_qty_needed DESC
            """,
            params,
        ).fetchall()

        plan: list[PreorderImportPlanItem] = []
        for r in rows:
            total_need = int(r["total_qty_needed"] or 0)
            free_stock = int(r["current_free_stock"] or 0)
            order_ids = [x for x in (r["order_ids_csv"] or "").split(",") if x]
            plan.append(
                PreorderImportPlanItem(
                    import_by_date=r["import_by_date"],
                    delivery_date=r["delivery_date"],
                    material_code=r["material_code"],
                    material_name=r["material_name"],
                    unit=r["unit"],
                    total_qty_needed=total_need,
                    confirmed_paid_qty=int(r["confirmed_paid_qty"] or 0),
                    pending_payment_qty=int(r["pending_payment_qty"] or 0),
                    current_free_stock=free_stock,
                    net_qty_to_import=max(0, total_need - free_stock),
                    order_ids=order_ids,
                )
            )
        return plan


def mark_preorder_imported(
    import_by_date: str,
    material_code: str | None = None,
    restock_to_warehouse: bool = True,
) -> dict:
    with db_session(immediate=True) as conn:
        conds = ["status = 'PENDING_IMPORT'", "import_by_date = ?"]
        params: list = [import_by_date]
        if material_code:
            conds.append("material_code = ?")
            params.append(material_code)

        where_sql = " AND ".join(conds)
        rows = conn.execute(
            f"SELECT id, order_id, material_code, qty_needed FROM preorder_import_requests WHERE {where_sql}",
            params,
        ).fetchall()

        if not rows:
            return {"updated_rows": 0, "restocked": {}}

        totals_by_code: dict[str, int] = {}
        for r in rows:
            code = r["material_code"]
            totals_by_code[code] = totals_by_code.get(code, 0) + int(r["qty_needed"])

        conn.execute(
            f"""
            UPDATE preorder_import_requests
            SET status = 'IMPORTED', updated_at = datetime('now', 'localtime')
            WHERE {where_sql}
            """,
            params,
        )

        if restock_to_warehouse:
            for code, qty in totals_by_code.items():
                conn.execute(
                    """
                    UPDATE flower_materials
                    SET stock_qty = stock_qty + ?,
                        last_restocked_at = datetime('now', 'localtime')
                    WHERE material_code = ?
                    """,
                    (qty, code),
                )
                conn.execute(
                    """
                    INSERT INTO inventory_movements (material_code, movement_type, qty_change, note)
                    VALUES (?, 'RESTOCK', ?, ?)
                    """,
                    (code, qty, f"Nhập hàng đợt Pre-order ngày {import_by_date}"),
                )

        return {"updated_rows": len(rows), "restocked": totals_by_code}


def commit_order_materials(conn: sqlite3.Connection, order_id: str) -> None:
    reserves = conn.execute(
        """
        SELECT material_code, SUM(qty_change) AS total_reserved
        FROM inventory_movements
        WHERE order_id = ? AND movement_type = 'RESERVE'
        GROUP BY material_code
        """,
        (order_id,),
    ).fetchall()

    for r in reserves:
        qty = int(r["total_reserved"])
        conn.execute(
            """
            UPDATE flower_materials
            SET stock_qty = MAX(0, stock_qty - ?),
                reserved_qty = MAX(0, reserved_qty - ?)
            WHERE material_code = ?
            """,
            (qty, qty, r["material_code"]),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (material_code, order_id, movement_type, qty_change, note)
            VALUES (?, ?, 'DEDUCT', ?, 'Xuất kho cắm hoa cho đơn đã xác nhận')
            """,
            (r["material_code"], order_id, -qty),
        )


def release_order_materials(conn: sqlite3.Connection, order_id: str, reason: str = "") -> None:
    already_done = conn.execute(
        """
        SELECT 1 FROM inventory_movements
        WHERE order_id = ? AND movement_type IN ('RELEASE', 'DEDUCT')
        LIMIT 1
        """,
        (order_id,),
    ).fetchone()
    if already_done:
        return

    reserves = conn.execute(
        """
        SELECT material_code, SUM(qty_change) AS total_reserved
        FROM inventory_movements
        WHERE order_id = ? AND movement_type = 'RESERVE'
        GROUP BY material_code
        """,
        (order_id,),
    ).fetchall()

    for r in reserves:
        qty = int(r["total_reserved"])
        conn.execute(
            """
            UPDATE flower_materials
            SET reserved_qty = MAX(0, reserved_qty - ?)
            WHERE material_code = ?
            """,
            (qty, r["material_code"]),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (material_code, order_id, movement_type, qty_change, note)
            VALUES (?, ?, 'RELEASE', ?, ?)
            """,
            (r["material_code"], order_id, -qty, reason or "Nhả giữ chỗ nguyên liệu"),
        )


def release_expired_reservations() -> int:
    released_count = 0
    with db_session(immediate=True) as conn:
        expired_orders = conn.execute(
            """
            SELECT order_id, is_preorder FROM orders
            WHERE order_status = 'PENDING_PAYMENT'
              AND hold_expires_at IS NOT NULL
              AND hold_expires_at < datetime('now', 'localtime')
            """
        ).fetchall()

        for row in expired_orders:
            oid = row["order_id"]
            if row["is_preorder"]:
                cancel_preorder_procurement(conn, oid, "Hết hạn giữ lịch đặt trước do quá thời gian thanh toán")
            else:
                release_order_materials(conn, oid, "Tự động nhả kho do quá hạn thanh toán")

            conn.execute(
                """
                UPDATE orders
                SET order_status = 'EXPIRED',
                    payment_status = 'EXPIRED',
                    updated_at = datetime('now', 'localtime')
                WHERE order_id = ?
                """,
                (oid,),
            )
            conn.execute(
                """
                INSERT INTO order_status_logs (order_id, from_status, to_status, note)
                VALUES (?, 'PENDING_PAYMENT', 'EXPIRED', 'Quá thời hạn thanh toán giữ đơn')
                """,
                (oid,),
            )
            conn.execute(
                "UPDATE payments SET status = 'EXPIRED' WHERE order_id = ? AND status = 'PENDING'",
                (oid,),
            )
            released_count += 1

    if released_count:
        logger.info(f"Released {released_count} expired reservations.")
    return released_count


def restock_material(material_code: str, qty_add: int, note: str = "Nhập kho thủ công") -> dict:
    with db_session(immediate=True) as conn:
        row = conn.execute(
            "SELECT material_code, material_name, stock_qty FROM flower_materials WHERE material_code = ?",
            (material_code,),
        ).fetchone()
        if not row:
            raise ValueError(f"Không tìm thấy nguyên liệu mã {material_code}")

        new_stock = max(0, int(row["stock_qty"]) + int(qty_add))
        conn.execute(
            """
            UPDATE flower_materials
            SET stock_qty = ?, last_restocked_at = datetime('now', 'localtime')
            WHERE material_code = ?
            """,
            (new_stock, material_code),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (material_code, movement_type, qty_change, note)
            VALUES (?, 'RESTOCK', ?, ?)
            """,
            (material_code, qty_add, note),
        )
        return {
            "material_code": material_code,
            "material_name": row["material_name"],
            "new_stock_qty": new_stock,
        }


def get_low_stock_alerts() -> list[dict]:
    with db_session(immediate=False) as conn:
        rows = conn.execute(
            """
            SELECT material_code, material_name, unit, stock_qty, reserved_qty,
                   (stock_qty - reserved_qty) AS free_qty, min_threshold
            FROM flower_materials
            WHERE (stock_qty - reserved_qty) <= min_threshold
            ORDER BY free_qty ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]