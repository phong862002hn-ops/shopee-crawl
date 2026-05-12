"""FastAPI health + stats endpoint.

Chạy: `uvicorn src.api:app --host 0.0.0.0 --port 8000`
Khi triển khai production: chạy sau firewall, không expose ra ngoài.
"""
from datetime import datetime, timedelta
from typing import Optional

from fastapi import FastAPI, HTTPException
from minio import Minio
from minio.error import S3Error
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker

from config.settings import settings
from src.db.models import (
    Competitor, ShopeeShop, ShopeeProduct,
    ShopeePriceHistory, CrawlJob,
)


app = FastAPI(
    title="Shopee Scraper Health API",
    description="Health check + stats nội bộ. KHÔNG expose ra public internet.",
    version="0.1.0",
)


_engine = create_engine(settings.db_url, pool_pre_ping=True)
_SessionLocal = sessionmaker(bind=_engine)
_minio = Minio(
    settings.minio_endpoint,
    access_key=settings.minio_access_key,
    secret_key=settings.minio_secret_key,
    secure=settings.minio_secure,
)


def _check_db() -> tuple[bool, Optional[str]]:
    try:
        db = _SessionLocal()
        db.execute(select(1))
        db.close()
        return True, None
    except Exception as e:
        return False, str(e)[:200]


def _check_minio() -> tuple[bool, Optional[str]]:
    try:
        _minio.bucket_exists(settings.minio_bucket)
        return True, None
    except Exception as e:
        return False, str(e)[:200]


@app.get("/health")
def health():
    """Liveness + dependency check. 200 nếu OK, 503 nếu DB/MinIO down."""
    db_ok, db_err = _check_db()
    minio_ok, minio_err = _check_minio()

    payload = {
        "status": "ok" if (db_ok and minio_ok) else "degraded",
        "db": {"ok": db_ok, "error": db_err},
        "minio": {"ok": minio_ok, "error": minio_err},
        "time_utc": datetime.utcnow().isoformat(),
    }
    if not (db_ok and minio_ok):
        raise HTTPException(status_code=503, detail=payload)
    return payload


@app.get("/stats")
def stats():
    """Số liệu tổng — giống `cli stats` nhưng JSON."""
    db = _SessionLocal()
    try:
        n_competitors = db.execute(select(func.count(Competitor.id))).scalar() or 0
        n_shops = db.execute(select(func.count(ShopeeShop.id))).scalar() or 0
        n_products = db.execute(
            select(func.count(ShopeeProduct.id)).where(ShopeeProduct.is_active == True)
        ).scalar() or 0
        n_snapshots = db.execute(select(func.count(ShopeePriceHistory.captured_at))).scalar() or 0

        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        n_changes_today = db.execute(
            select(func.count(ShopeePriceHistory.captured_at))
            .where(ShopeePriceHistory.captured_at >= today_start)
        ).scalar() or 0

        latest_snap = db.execute(
            select(func.max(ShopeePriceHistory.captured_at))
        ).scalar()
        latest_iso = latest_snap.isoformat() if latest_snap else None
        minutes_since_last = (
            (datetime.utcnow() - latest_snap).total_seconds() / 60
            if latest_snap else None
        )

        return {
            "competitors": n_competitors,
            "shops": n_shops,
            "active_products": n_products,
            "snapshots_total": n_snapshots,
            "changes_today": n_changes_today,
            "latest_snapshot_utc": latest_iso,
            "minutes_since_last_snapshot": minutes_since_last,
        }
    finally:
        db.close()


@app.get("/jobs/recent")
def jobs_recent(limit: int = 20):
    """N crawl jobs gần nhất."""
    if limit > 200:
        limit = 200
    db = _SessionLocal()
    try:
        rows = db.execute(
            select(CrawlJob).order_by(CrawlJob.started_at.desc()).limit(limit)
        ).scalars().all()
        return [
            {
                "id": j.id,
                "platform": j.platform,
                "username": j.username,
                "status": j.status,
                "started_at": j.started_at.isoformat() if j.started_at else None,
                "duration_seconds": j.duration_seconds,
                "products_seen": j.products_seen,
                "prices_changed": j.prices_changed,
                "new_products": j.new_products,
                "errors": j.errors,
                "error_message": j.error_message,
            }
            for j in rows
        ]
    finally:
        db.close()
