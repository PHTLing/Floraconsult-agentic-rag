from __future__ import annotations

from backend.core.config import settings
from backend.core.logging import logger
from backend.db.sqlite import db_session, init_db
from backend.db.vector import vector_store
from pipelines.clean_catalog import clean_catalog_file


def build_all_indexes(batch_size: int = 128) -> None:
    if not settings.raw_catalog_path.exists():
        raise FileNotFoundError(
            f"Raw catalog not found at: {settings.raw_catalog_path}\n"
            "Please place database_hoa_v2.json inside data/raw/."
        )

    settings.ensure_directories()
    logger.info(f"Cleaning catalog from {settings.raw_catalog_path}...")
    flowers, materials = clean_catalog_file(settings.raw_catalog_path)
    logger.info(f"Normalized {len(flowers)} flowers and {len(materials)} fresh materials.")

    init_db()
    with db_session(immediate=True) as conn:
        conn.execute("DELETE FROM product_recipes;")
        conn.execute("DELETE FROM flowers;")
        conn.execute("DELETE FROM flower_materials;")

        conn.executemany(
            """
            INSERT INTO flower_materials (material_code, material_name, stock_qty, reserved_qty)
            VALUES (:material_code, :material_name, :initial_stock, 0)
            """,
            list(materials.values()),
        )

        conn.executemany(
            """
            INSERT INTO flowers (
                id, name, old_price, price, has_price, url, image_url, description,
                components_text, tags_text, primary_flower_type, arrangement_type,
                color, style, is_funeral, prep_minutes
            ) VALUES (
                :id, :name, :old_price, :price, :has_price, :url, :image_url, :description,
                :components_text, :tags_text, :primary_flower_type, :arrangement_type,
                :color, :style, :is_funeral, :prep_minutes
            )
            """,
            flowers,
        )

        recipe_rows = [
            {
                "flower_id": f["id"],
                "material_code": r["material_code"],
                "qty_required": r["qty_required"],
            }
            for f in flowers
            for r in f["recipes"]
        ]
        conn.executemany(
            """
            INSERT INTO product_recipes (flower_id, material_code, qty_required)
            VALUES (:flower_id, :material_code, :qty_required)
            """,
            recipe_rows,
        )

    collection = vector_store.get_collection(reset=True)
    for start in range(0, len(flowers), batch_size):
        chunk = flowers[start : start + batch_size]
        collection.add(
            ids=[item["id"] for item in chunk],
            documents=[item["search_document"] for item in chunk],
            metadatas=[
                {
                    "id": item["id"],
                    "name": item["name"],
                    "price": item["price"],
                    "has_price": item["has_price"],
                    "primary_flower_type": item["primary_flower_type"],
                    "arrangement_type": item["arrangement_type"],
                    "color": item["color"],
                    "style": item["style"],
                    "is_funeral": item["is_funeral"],
                }
                for item in chunk
            ],
        )
        logger.info(f"Vector indexed: {min(start + batch_size, len(flowers))}/{len(flowers)}")

    logger.info("Completed building SQLite, Inventory, and VectorDB!")


if __name__ == "__main__":
    build_all_indexes()