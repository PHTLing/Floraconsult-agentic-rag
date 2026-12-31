"""Build fresh SQLite / FTS5 and Chroma indexes inside the Docker image."""
import json
from pathlib import Path

from backend.db.sqlite import db_session, init_db
from backend.db.vector import vector_store


def document(row):
    return (
        "Sản phẩm: {name}. Quy cách: {arrangement_type}. "
        "Loại hoa chính: {primary_flower_type}. Thành phần: {components_text}. "
        "Dịp tặng và đặc điểm: {tags_text}. Màu sắc: {color}. "
        "Phong cách: {style}. Mô tả: {description}"
    ).format_map(row)


def build():
    data = json.loads(Path("data/catalog.json").read_text(encoding="utf-8"))
    init_db()
    with db_session() as db:
        for table in ("flowers", "flower_materials", "product_recipes"):
            columns = [r["name"] for r in db.execute(f"PRAGMA table_info({table})")]
            fields = ", ".join(columns)
            params = ", ".join(":" + c for c in columns)
            db.executemany(f"INSERT INTO {table} ({fields}) VALUES ({params})", data[table])
        flowers = data["flowers"]
        if db.execute("SELECT count(*) FROM flowers_fts").fetchone()[0] != len(flowers):
            raise RuntimeError("Incomplete FTS index")

    collection = vector_store.get_collection(reset=True)
    keys = ("id", "name", "price", "has_price", "primary_flower_type",
            "arrangement_type", "color", "style", "is_funeral")
    for i in range(0, len(flowers), 32):
        batch = flowers[i:i+32]
        docs = [document(row) for row in batch]
        collection.add(ids=[row["id"] for row in batch], documents=docs,
                       embeddings=vector_store.emb_fn(docs),
                       metadatas=[{k: row[k] for k in keys} for row in batch])
    if collection.count() != len(flowers) or not vector_store.query("hoa hồng"):
        raise RuntimeError("Invalid Chroma index")
    print(f"Indexed {len(flowers)} products")


if __name__ == "__main__":
    build()
