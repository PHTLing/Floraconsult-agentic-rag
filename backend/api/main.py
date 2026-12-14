from __future__ import annotations

from contextlib import asynccontextmanager

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.routes import router
from backend.core.config import settings
from backend.core.logging import logger
from backend.db.sqlite import init_db
from backend.services.crm_aftercare_service import process_due_aftercare_tasks
from backend.services.inventory_service import release_expired_reservations


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_directories()
    init_db()
    logger.info(
        f"FloraConsult API started | env={settings.app_env} | "
        f"vietqr_mock_mode={settings.vietqr_mock_mode}"
    )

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
    return {
        "status": "ok",
        "env": settings.app_env,
        "vietqr_mock_mode": settings.vietqr_mock_mode,
        "llm_model": settings.ollama_model,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.app_env == "development",
    )