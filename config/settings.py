"""Cấu hình ứng dụng — đọc từ env file."""
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Tất cả config tập trung ở đây. Đừng hardcode credentials trong code."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Database ---
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "competitor_intel"
    db_user: str = "postgres"
    db_password: str = "changeme"

    @property
    def db_url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    # --- MinIO ---
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket: str = "competitor-data"
    minio_secure: bool = False

    # --- CloakBrowser ---
    cloakbrowser_headless: bool = True
    # Proxy format: http://user:pass@host:port — để None nếu chưa có proxy
    proxy_url: str | None = None

    # --- Scrape behavior ---
    request_delay_min: float = 2.0  # giây giữa các request
    request_delay_max: float = 5.0
    max_concurrent_shops: int = 3  # số shop crawl song song
    items_per_page: int = 30  # Shopee tối đa 100, nhưng 30 an toàn hơn

    # --- Storage ---
    snapshot_dir: Path = Path("./snapshots")  # backup HTML raw khi cần debug

    # --- AI Extractor (Phase 4) ---
    anthropic_api_key: str | None = None
    # Haiku 4.5: $1/$5 per 1M tokens — extraction là task đơn giản nên default Haiku.
    # Override sang sonnet/opus khi cần extraction phức tạp hơn.
    extractor_model: str = "claude-haiku-4-5"
    extractor_max_tokens: int = 4096
    # Hard budget cap mỗi ngày (USD). Khi vượt → từ chối call thêm, alert.
    extractor_daily_budget_usd: float = 10.0


settings = Settings()
