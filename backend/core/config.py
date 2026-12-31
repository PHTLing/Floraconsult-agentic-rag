from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

# Tự động xác định thư mục gốc dự án bất kể chạy script từ đâu
ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server
    app_env: str = "development"
    space_demo: bool = False
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: str = "http://localhost:3000,http://localhost:5173"

    # Paths
    raw_catalog_path: Path = ROOT_DIR / "data" / "raw" / "database_hoa_v2.json"
    storage_dir: Path = ROOT_DIR / "data" / "storage"
    sqlite_db_path: Path = ROOT_DIR / "data" / "storage" / "flora.db"
    checkpoint_db_path: Path = ROOT_DIR / "data" / "storage" / "checkpoints.db"
    chroma_dir: Path = ROOT_DIR / "data" / "storage" / "chroma_db"
    chroma_collection: str = "flower_catalog_v2"

    # LLM
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:4b"
    ollama_num_ctx: int = 4096
    ollama_temperature: float = 0.1

    # CPU Embedding
    embed_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    
    # Payment (VietQR)
    vietqr_mock_mode: bool = True  # True: sinh ảnh QR ảo SVG nội bộ | False: dùng Quick Link VietQR thật
    vietqr_bank_id: str = "DEMO"
    vietqr_account_no: str = ""
    vietqr_account_name: str = "FloraConsult Demo"
    vietqr_template: str = "compact2"
    payment_webhook_secret: str = ""

    # Shipping & Map API (Goong Maps -> OpenStreetMap Fallback -> Offline Zone)
    goong_api_key: str = ""
    shop_address: str = "Quận 3, TP.HCM"
    shop_lat: float = 10.769300
    shop_lng: float = 106.683650
    shop_city: str = "TP. Hồ Chí Minh"
    max_delivery_km: float = 25.0
    shipping_cache_ttl_days: int = 30
    map_api_timeout_sec: float = 4.0

    # Operations
    order_hold_minutes: int = 30
    shop_hotline: str = "Demo"

    preorder_min_days: int = 3
    staff_api_key: str = ""
    admin_api_key: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def ensure_directories(self) -> None:
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoint_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.chroma_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
if settings.space_demo:
    settings.vietqr_mock_mode = True
    settings.vietqr_bank_id = "DEMO"
    settings.vietqr_account_name = "FloraConsult Demo"