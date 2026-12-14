from __future__ import annotations

import re
import json
from backend.db.sqlite import db_session
from backend.db.vector import vector_store
from backend.domain.parsers_vi import format_vnd, normalize_text
from backend.domain.schemas import FlowerDetail, FlowerSummary, SearchFilters
from backend.services.inventory_service import get_bulk_available_qty, get_flower_available_qty


def _sanitize_fts_query(raw_query: str) -> str:
    tokens = re.findall(r"\w+", normalize_text(raw_query))
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens[:8])


def _build_sql_filters(filters: SearchFilters, strict_type: bool = True, strict_color: bool = True) -> tuple[str, list]:
    clauses = ["is_active = 1"]
    params: list = []

    if not filters.include_funeral:
        clauses.append("is_funeral = 0")

    if filters.min_price is not None or filters.max_price is not None:
        clauses.append("has_price = 1")
        if filters.min_price is not None:
            clauses.append("price >= ?")
            params.append(filters.min_price)
        if filters.max_price is not None:
            clauses.append("price <= ?")
            params.append(filters.max_price)

    if filters.arrangement_type:
        clauses.append("arrangement_type = ?")
        params.append(filters.arrangement_type)

    if strict_type and filters.flower_type:
        clauses.append("primary_flower_type = ?")
        params.append(filters.flower_type)

    if strict_color and filters.color:
        clauses.append("color = ?")
        params.append(filters.color)

    return " AND ".join(clauses), params


def _build_chroma_where(filters: SearchFilters, strict_type: bool = True, strict_color: bool = True) -> dict | None:
    conds: list[dict] = []
    if not filters.include_funeral:
        conds.append({"is_funeral": {"$eq": 0}})
    if filters.min_price is not None or filters.max_price is not None:
        conds.append({"has_price": {"$eq": 1}})
        if filters.min_price is not None:
            conds.append({"price": {"$gte": filters.min_price}})
        if filters.max_price is not None:
            conds.append({"price": {"$lte": filters.max_price}})
    if filters.arrangement_type:
        conds.append({"arrangement_type": {"$eq": filters.arrangement_type}})
    if strict_type and filters.flower_type:
        conds.append({"primary_flower_type": {"$eq": filters.flower_type}})
    if strict_color and filters.color:
        conds.append({"color": {"$eq": filters.color}})

    if len(conds) > 1:
        return {"$and": conds}
    return conds[0] if conds else None


def hybrid_search_flowers(filters: SearchFilters, limit: int = 5) -> tuple[list[FlowerSummary], bool]:
    """
    Kết hợp SQLite FTS5 + ChromaDB Semantic Search bằng RRF, có nới lỏng điều kiện tự động
    và đính kèm số lượng tồn kho hoa tươi thực tế.
    """
    relaxation_steps = [
        (True, True),
        (True, False),
        (False, False),
    ]

    rrf_scores: dict[str, float] = {}
    used_relaxed = False
    query_norm = normalize_text(filters.query)
    fts_expr = _sanitize_fts_query(filters.query)

    with db_session() as conn:
        for step_idx, (strict_type, strict_color) in enumerate(relaxation_steps):
            where_sql, params = _build_sql_filters(filters, strict_type, strict_color)

            # 1. SQLite FTS5 Keyword Rank
            if fts_expr:
                fts_rows = conn.execute(
                    f"""
                    SELECT f.id
                    FROM flowers_fts fts
                    JOIN flowers f ON f.id = fts.flower_id
                    WHERE flowers_fts MATCH ? AND {where_sql}
                    ORDER BY bm25(flowers_fts)
                    LIMIT 12
                    """,
                    [fts_expr, *params],
                ).fetchall()
                for rank, r in enumerate(fts_rows, start=1):
                    fid = str(r["id"])
                    rrf_scores[fid] = rrf_scores.get(fid, 0.0) + 1.0 / (60 + rank)

            # 2. ChromaDB Semantic Rank (CPU ONNX)
            chroma_where = _build_chroma_where(filters, strict_type, strict_color)
            vec_hits = vector_store.query(filters.query or "hoa tươi", where=chroma_where, n_results=12)
            for rank, hit in enumerate(vec_hits, start=1):
                fid = str(hit["id"])
                rrf_scores[fid] = rrf_scores.get(fid, 0.0) + 1.0 / (60 + rank)

            if len(rrf_scores) >= 2:
                used_relaxed = step_idx > 0
                break

        if not rrf_scores:
            return [], False

        candidate_ids = list(rrf_scores.keys())[:20]
        placeholders = ",".join("?" for _ in candidate_ids)
        rows = conn.execute(
            f"SELECT * FROM flowers WHERE id IN ({placeholders}) AND is_active = 1",
            candidate_ids,
        ).fetchall()

        stock_map = get_bulk_available_qty(conn, [str(r["id"]) for r in rows])

    results: list[FlowerSummary] = []
    for r in rows:
        fid = str(r["id"])
        score = rrf_scores.get(fid, 0.0)
        name_norm = normalize_text(r["name"])
        if query_norm and query_norm in name_norm:
            score += 0.05

        avail = stock_map.get(fid, 0)
        # Ưu tiên nhẹ mẫu còn hàng trong kho
        if avail > 0:
            score += 0.01

        results.append(
            FlowerSummary(
                id=fid,
                name=r["name"],
                price=int(r["price"]),
                old_price=int(r["old_price"]),
                price_display=format_vnd(r["price"]),
                image_url=r["image_url"],
                url=r["url"],
                description=r["description"],
                primary_flower_type=r["primary_flower_type"],
                arrangement_type=r["arrangement_type"],
                color=r["color"],
                style=r["style"],
                prep_minutes=int(r["prep_minutes"]),
                available_qty=avail,
                in_stock=avail > 0,
                score=round(score, 5),
            )
        )

    results.sort(key=lambda x: x.score, reverse=True)
    return results[:limit], used_relaxed


def _extract_tags_from_row(row: sqlite3.Row) -> list[str]:
    """Đọc và chuẩn hóa các cột nhãn (tags / occasions) từ bảng flowers."""
    keys = set(row.keys())
    raw_items: list[str] = []

    for col in ("tags", "occasions", "occasion", "style_tags"):
        if col not in keys or not row[col]:
            continue
        val = str(row[col]).strip()
        if val.startswith("["):
            try:
                parsed = json.loads(val)
                if isinstance(parsed, list):
                    raw_items.extend(str(x).strip() for x in parsed if str(x).strip())
                    continue
            except json.JSONDecodeError:
                pass
        for part in val.replace("|", ",").split(","):
            cleaned = part.strip()
            if cleaned:
                raw_items.append(cleaned)

    seen: set[str] = set()
    result: list[str] = []
    for item in raw_items:
        low = item.lower()
        if low not in seen and low != "khác":
            seen.add(low)
            result.append(item)
    return result

def get_flower_detail(flower_id: str | None = None, flower_name: str | None = None) -> FlowerDetail | None:
    with db_session() as conn:
        row = None
        if flower_id:
            row = conn.execute(
                "SELECT * FROM flowers WHERE id = ? AND is_active = 1",
                (str(flower_id).strip(),),
            ).fetchone()

        if not row and flower_name:
            clean_name = flower_name.strip()
            row = conn.execute(
                "SELECT * FROM flowers WHERE LOWER(name) = LOWER(?) AND is_active = 1 LIMIT 1",
                (clean_name,),
            ).fetchone()

            if not row:
                fts_expr = _sanitize_fts_query(clean_name)
                if fts_expr:
                    row = conn.execute(
                        """
                        SELECT f.*
                        FROM flowers_fts fts
                        JOIN flowers f ON f.id = fts.flower_id
                        WHERE flowers_fts MATCH ? AND f.is_active = 1
                        ORDER BY bm25(flowers_fts)
                        LIMIT 1
                        """,
                        (fts_expr,),
                    ).fetchone()

        if not row:
            return None

        fid = str(row["id"])
        avail = get_flower_available_qty(conn, fid)
        materials_rows = conn.execute(
            """
            SELECT fm.material_name, pr.qty_required,
                   MAX(0, fm.stock_qty - fm.reserved_qty) AS free_qty
            FROM product_recipes pr
            JOIN flower_materials fm ON fm.material_code = pr.material_code
            WHERE pr.flower_id = ?
            """,
            (fid,),
        ).fetchall()

        row_keys = set(row.keys())
        description = ""
        for desc_col in ("description", "detail_description", "short_description"):
            if desc_col in row_keys and row[desc_col]:
                description = str(row[desc_col]).strip()
                break

        tags = _extract_tags_from_row(row)

        return FlowerDetail(
            id=fid,
            name=row["name"],
            price=int(row["price"]),
            old_price=int(row["old_price"] or 0),
            price_display=format_vnd(row["price"]),
            image_url=row["image_url"] or "",
            url=row["url"] or "",
            description=description,
            components_text=row["components_text"] or "",
            tags_text=row["tags_text"] or "",
            tags=tags,
            primary_flower_type=row["primary_flower_type"] or "",
            arrangement_type=row["arrangement_type"] or "",
            color=row["color"] or "",
            style=row["style"] or "",
            prep_minutes=int(row["prep_minutes"] or 30),
            available_qty=avail,
            in_stock=avail > 0,
            materials=[dict(m) for m in materials_rows],
        )