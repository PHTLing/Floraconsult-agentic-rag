from __future__ import annotations

import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.routes import router
from backend.core.config import settings
from backend.core.llm import get_active_llm_info
from backend.core.logging import logger
from backend.db.sqlite import init_db
from backend.services.crm_aftercare_service import process_due_aftercare_tasks
from backend.services.inventory_service import release_expired_reservations

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
STORAGE_DIR = PROJECT_ROOT / "data" / "storage"
SEED_STORAGE_DIR = Path(os.getenv("SEED_STORAGE_DIR", "/app/seed_storage"))


def _seed_storage_volume_if_needed() -> None:
    """Chép flora.db khởi tạo vào Volume (/app/data/storage) ở lần chạy đầu tiên."""
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    if not SEED_STORAGE_DIR.exists() or SEED_STORAGE_DIR.resolve() == STORAGE_DIR.resolve():
        return

    for src in SEED_STORAGE_DIR.rglob("*"):
        if src.name.endswith("-wal") or src.name.endswith("-shm"):
            continue
        rel = src.relative_to(SEED_STORAGE_DIR)
        dst = STORAGE_DIR / rel
        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            continue
        if dst.exists():
            continue
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            logger.info(f"[Volume Seed] Copied initial file: {rel}")
        except Exception as exc:
            logger.warning(f"[Volume Seed] Failed copying {rel}: {exc}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    _seed_storage_volume_if_needed()
    settings.ensure_directories()
    init_db()
    llm_info = get_active_llm_info()
    logger.info(
        f"FloraConsult API started | env={settings.app_env} | "
        f"llm={llm_info['provider']}:{llm_info['model']} | "
        f"vietqr_mock_mode={settings.vietqr_mock_mode}"
    )

    if settings.space_demo:
        yield
        return

    scheduler = BackgroundScheduler()
    # Quét đơn giữ chỗ quá hạn thanh toán mỗi 1 phút để hoàn nguyên liệu về kho
    scheduler.add_job(release_expired_reservations, "interval", minutes=1, id="release_expired")
    # Gửi tin chăm sóc hoa & xin đánh giá định kỳ mỗi 5 phút
    scheduler.add_job(process_due_aftercare_tasks, "interval", minutes=5, id="aftercare_tasks")
    scheduler.start()

    try:
        yield
    finally:
        scheduler.shutdown(wait=False)
        logger.info("FloraConsult API stopped.")


app = FastAPI(
    title="FloraConsult API",
    version="2.0.0",
    description="Hybrid Agentic RAG Flower E-Commerce Backend",
    lifespan=lifespan,
    openapi_url=None if settings.space_demo else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


@app.get("/health", tags=["System"])
def health_check() -> dict:
    llm_info = get_active_llm_info()
    return {
        "status": "ok",
        "env": settings.app_env,
        "vietqr_mock_mode": settings.vietqr_mock_mode,
        "llm_provider": llm_info["provider"],
        "llm_model": llm_info["model"],
    }


# Phục vụ giao diện React đã build (khi deploy Railway hoặc chạy production)
if FRONTEND_DIST_DIR.exists():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_frontend(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="API endpoint not found")
        candidate = (FRONTEND_DIST_DIR / full_path).resolve()
        if full_path and candidate.is_relative_to(FRONTEND_DIST_DIR) and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST_DIR / "index.html"))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.api.main:app",
        host=settings.api_host,
        port=int(os.getenv("PORT", str(settings.api_port))),
        reload=settings.app_env == "development",
    )