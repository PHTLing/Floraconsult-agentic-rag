"""Export a clean Space source tree. Never upload the checkout or Git history."""
import json
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLES = ("flowers", "flower_materials", "product_recipes")


def prepare(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=False)
    for pattern in (
        "Dockerfile", ".dockerignore", "requirements.railway.txt",
        "backend/**/*.py", "frontend/src/**/*.js", "frontend/src/**/*.jsx",
        "frontend/index.html", "frontend/vite.config.js", "frontend/package*.json",
        "data/care_guides.json", "deploy/build_catalog.py",
    ):
        for path in ROOT.glob(pattern):
            out = target / path.relative_to(ROOT)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, out)
    shutil.copyfile(ROOT / "deploy/SPACE.md", target / "README.md")

    source = ROOT / "data/storage/flora.db"
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        catalog = {name: [dict(r) for r in db.execute(f"SELECT * FROM {name}")]
                   for name in TABLES}
    if not all(catalog.values()):
        raise ValueError("Missing demo data")
    for row in catalog["flower_materials"]:
        row.update(reserved_qty=0, stock_qty=100)
    (target / "data/catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False), encoding="utf-8"
    )
    print({name: len(rows) for name, rows in catalog.items()})


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
