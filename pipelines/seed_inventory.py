from __future__ import annotations

import random
from backend.core.logging import logger
from backend.db.sqlite import db_session


def seed_realistic_inventory(seed: int = 42) -> None:
    rng = random.Random(seed)

    with db_session(immediate=True) as conn:
        materials = conn.execute(
            "SELECT material_code, material_name FROM flower_materials ORDER BY material_code"
        ).fetchall()

        if not materials:
            logger.warning("Bảng flower_materials trống.")
            return

        conn.execute("DELETE FROM inventory_movements;")

        codes = [m["material_code"] for m in materials]
        rng.shuffle(codes)

        n = len(codes)
        out_of_stock_set = set(codes[: max(1, int(n * 0.05))])
        low_stock_set = set(codes[len(out_of_stock_set) : len(out_of_stock_set) + max(2, int(n * 0.12))])
        reserved_set = set(
            codes[
                len(out_of_stock_set) + len(low_stock_set) : len(out_of_stock_set)
                + len(low_stock_set)
                + max(1, int(n * 0.08))
            ]
        )

        movements = []
        for code in codes:
            if code in out_of_stock_set:
                stock_qty, reserved_qty, threshold = 0, 0, 10
                note = "Seed test: Hết hàng hoàn toàn"
            elif code in low_stock_set:
                stock_qty, reserved_qty, threshold = rng.randint(4, 8), 0, 10
                note = "Seed test: Sắp hết hàng (dưới ngưỡng cảnh báo)"
            elif code in reserved_set:
                stock_qty, reserved_qty, threshold = 10, 7, 5
                note = "Seed test: Đang giữ chỗ 7 đơn vị cho đơn chờ thanh toán"
            else:
                stock_qty, reserved_qty, threshold = rng.randint(50, 120), 0, 15
                note = "Seed test: Nhập kho đầu kỳ"

            conn.execute(
                """
                UPDATE flower_materials
                SET stock_qty = ?,
                    reserved_qty = ?,
                    min_threshold = ?,
                    last_restocked_at = datetime('now', 'localtime')
                WHERE material_code = ?
                """,
                (stock_qty, reserved_qty, threshold, code),
            )
            if stock_qty > 0:
                movements.append((code, "RESTOCK", stock_qty, note))

        conn.executemany(
            """
            INSERT INTO inventory_movements (material_code, movement_type, qty_change, note)
            VALUES (?, ?, ?, ?)
            """,
            movements,
        )

        def find_affected_flowers(target_codes: set[str], limit: int = 3) -> list[str]:
            if not target_codes:
                return []
            placeholders = ",".join("?" for _ in target_codes)
            rows = conn.execute(
                f"""
                SELECT DISTINCT f.id, f.name
                FROM flowers f
                JOIN product_recipes pr ON pr.flower_id = f.id
                WHERE pr.material_code IN ({placeholders})
                LIMIT ?
                """,
                [*target_codes, limit],
            ).fetchall()
            return [f"{r['name']} (ID: {r['id']})" for r in rows]

        oos_flowers = find_affected_flowers(out_of_stock_set)
        low_flowers = find_affected_flowers(low_stock_set)

    logger.info(
        f"Đã seed kho cho {n} nguyên liệu | Hết hàng: {len(out_of_stock_set)} | "
        f"Sắp hết: {len(low_stock_set)} | Đang giữ chỗ: {len(reserved_set)}"
    )
    print("\n--- DỮ LIỆU MẪU ĐỂ TEST NHANH ---")
    print("1. Mẫu hoa ĐANG HẾT HÀNG:", ", ".join(oos_flowers) or "Không có")
    print("2. Mẫu hoa SẮP HẾT HÀNG (chỉ đủ 1-2 bó):", ", ".join(low_flowers) or "Không có")


if __name__ == "__main__":
    seed_realistic_inventory()