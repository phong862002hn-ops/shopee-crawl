"""SQLAlchemy models cho competitor intelligence database.

Schema gồm 4 bảng chính cho Shopee:
- competitors: danh sách đối thủ
- shopee_shops: 1 đối thủ có thể có nhiều shop (multi-platform)  
- shopee_products: catalog sản phẩm
- shopee_price_history: TimescaleDB hypertable, lưu price snapshots theo time

Sau setup database, chạy:
    SELECT create_hypertable('shopee_price_history', 'captured_at');
để chuyển price_history thành hypertable.
"""
from datetime import datetime
from sqlalchemy import (
    Column, Integer, BigInteger, String, Float, Boolean,
    DateTime, ForeignKey, Text, Index, UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.dialects.postgresql import JSONB

Base = declarative_base()


class Competitor(Base):
    """Một đối thủ kinh doanh — có thể bán trên nhiều platform."""
    __tablename__ = "competitors"
    
    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    notes = Column(Text)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    
    shopee_shops = relationship("ShopeeShop", back_populates="competitor")


class ShopeeShop(Base):
    """Một shop trên Shopee của đối thủ."""
    __tablename__ = "shopee_shops"
    
    id = Column(Integer, primary_key=True)
    competitor_id = Column(Integer, ForeignKey("competitors.id"), nullable=False)
    shop_id = Column(BigInteger, unique=True, nullable=False, index=True)
    username = Column(String(200), unique=True, nullable=False, index=True)
    name = Column(String(500))
    follower_count = Column(Integer, default=0)
    rating_star = Column(Float, default=0.0)
    item_count = Column(Integer, default=0)
    response_rate = Column(Float, default=0.0)
    shop_location = Column(String(200))
    
    last_crawled_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    competitor = relationship("Competitor", back_populates="shopee_shops")
    products = relationship("ShopeeProduct", back_populates="shop")


class ShopeeProduct(Base):
    """Một sản phẩm. Bảng này lưu thông tin CHẬM ĐỔI (tên, mô tả, ảnh).
    
    Thông tin NHANH ĐỔI (giá, stock, sold) lưu ở price_history.
    """
    __tablename__ = "shopee_products"
    
    id = Column(Integer, primary_key=True)
    shop_db_id = Column(Integer, ForeignKey("shopee_shops.id"), nullable=False)
    item_id = Column(BigInteger, nullable=False, index=True)
    shop_id = Column(BigInteger, nullable=False, index=True)
    
    name = Column(String(1000), nullable=False)
    image_hash = Column(String(200))  # hash trên Shopee CDN
    image_url = Column(String(500))  # full URL sau khi resolve
    minio_image_path = Column(String(500))  # path trong MinIO
    
    categories = Column(JSONB, default=list)
    
    first_seen_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_seen_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)  # False = đã xóa hoặc hết hàng vĩnh viễn
    
    shop = relationship("ShopeeShop", back_populates="products")
    
    __table_args__ = (
        UniqueConstraint("shop_id", "item_id", name="uq_shopee_product"),
        Index("ix_shopee_products_active", "is_active", "last_seen_at"),
    )


class CrawlJob(Base):
    """Log mỗi lần crawl 1 shop. Dùng cho monitoring + debug + alert "scraper down"."""
    __tablename__ = "crawl_jobs"

    id = Column(Integer, primary_key=True)
    platform = Column(String(30), nullable=False, default="shopee", index=True)
    shop_db_id = Column(Integer, ForeignKey("shopee_shops.id"))  # nullable cho job tổng (crawl-all)
    username = Column(String(200), index=True)

    started_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    finished_at = Column(DateTime)
    duration_seconds = Column(Float)

    # running | success | partial | failed
    status = Column(String(20), nullable=False, default="running", index=True)

    products_seen = Column(Integer, default=0)
    prices_changed = Column(Integer, default=0)
    new_products = Column(Integer, default=0)
    errors = Column(Integer, default=0)

    error_message = Column(Text)  # exception message nếu failed

    __table_args__ = (
        Index("ix_crawl_jobs_started", "started_at"),
        Index("ix_crawl_jobs_status_started", "status", "started_at"),
    )


class ExtractorLog(Base):
    """Log mỗi lần gọi LLM Extractor — track cost + debug.

    Dùng để: (1) tính daily spend, (2) alert khi vượt budget, (3) debug lỗi extract.
    """
    __tablename__ = "extractor_logs"

    id = Column(Integer, primary_key=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    platform = Column(String(30), nullable=False, default="shopee", index=True)
    # Loại entity được extract (product / shop / post...)
    target = Column(String(50), nullable=False)
    external_id = Column(String(200), index=True)  # vd item_id của Shopee
    model = Column(String(50), nullable=False)

    # Token usage breakdown để hiểu cache hit rate
    input_tokens = Column(Integer, default=0)
    cached_input_tokens = Column(Integer, default=0)
    cache_creation_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)

    cost_usd = Column(Float, nullable=False, default=0.0)
    success = Column(Boolean, nullable=False, default=False, index=True)
    error_message = Column(Text)
    duration_ms = Column(Integer)

    __table_args__ = (
        Index("ix_extractor_logs_day", "timestamp", "success"),
    )


class ShopeePriceHistory(Base):
    """Time-series price snapshots — convert thành hypertable sau khi tạo.
    
    Mỗi lần crawl mà phát hiện thay đổi (giá, stock, sold count) sẽ insert 1 row.
    Để tiết kiệm disk: nếu KHÔNG đổi gì so với snapshot gần nhất, SKIP insert.
    """
    __tablename__ = "shopee_price_history"
    
    # Composite key cho TimescaleDB
    captured_at = Column(DateTime, default=datetime.utcnow, nullable=False, primary_key=True)
    item_id = Column(BigInteger, nullable=False, primary_key=True)
    shop_id = Column(BigInteger, nullable=False, primary_key=True)
    
    price = Column(Integer, nullable=False)  # VNĐ
    price_before_discount = Column(Integer, default=0)
    discount_percent = Column(Integer, default=0)
    
    stock = Column(Integer, default=0)
    historical_sold = Column(Integer, default=0)
    
    rating_star = Column(Float, default=0.0)
    rating_total = Column(Integer, default=0)
    
    __table_args__ = (
        Index("ix_price_history_item", "item_id", "captured_at"),
        Index("ix_price_history_shop", "shop_id", "captured_at"),
    )


# SQL chạy thêm sau create_all() để enable TimescaleDB.
# TimescaleDB 2.18+ đổi API: `compress` → `columnstore`. Dùng API mới.
TIMESCALE_SETUP_SQL = """
-- Chỉ chạy 1 lần sau khi Base.metadata.create_all()
CREATE EXTENSION IF NOT EXISTS timescaledb;

SELECT create_hypertable(
    'shopee_price_history',
    'captured_at',
    if_not_exists => TRUE,
    migrate_data => TRUE
);

-- Bật columnstore (compression engine mới) — segmentby theo item_id để query 1 SP nhanh
ALTER TABLE shopee_price_history SET (
    timescaledb.enable_columnstore = true,
    timescaledb.segmentby = 'item_id'
);

-- Policy: nén chunk cũ hơn 7 ngày (TimescaleDB 2.18+ là PROCEDURE, không phải function)
CALL add_columnstore_policy(
    'shopee_price_history',
    after => INTERVAL '7 days',
    if_not_exists => TRUE
);
"""
