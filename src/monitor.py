"""Health monitor — kiểm tra "scraper còn sống không".

Chạy định kỳ (cron mỗi giờ). Nếu phát hiện anomaly → gửi alert qua Notifier.

Rules hiện tại:
- Latest snapshot quá cũ (>STALE_HOURS) trong khi có shop active → CRITICAL
- Latest job có status=failed liên tiếp N lần gần đây → WARNING
- DB/MinIO không phản hồi → CRITICAL

Caller có thể swap Notifier (ConsoleNotifier ↔ TelegramNotifier ở Phase 7).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Optional

from loguru import logger
from minio import Minio
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker

from config.settings import settings
from src.db.models import ShopeeShop, ShopeePriceHistory, CrawlJob
from src.notify.base import Alert, Notifier, Severity
from src.notify.console import ConsoleNotifier


STALE_SNAPSHOT_HOURS = 8
RECENT_FAIL_THRESHOLD = 3  # n job failed liên tiếp gần đây → cảnh báo


_engine = create_engine(settings.db_url, pool_pre_ping=True)
_SessionLocal = sessionmaker(bind=_engine)


def _check_storage() -> Optional[Alert]:
    try:
        c = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )
        c.bucket_exists(settings.minio_bucket)
        return None
    except Exception as e:
        return Alert(
            title="MinIO down",
            message=f"MinIO không phản hồi: {e}",
            severity=Severity.CRITICAL,
        )


def _check_db_and_freshness() -> list[Alert]:
    alerts: list[Alert] = []
    try:
        db = _SessionLocal()
    except Exception as e:
        return [Alert("DB down", f"Không kết nối được Postgres: {e}", Severity.CRITICAL)]

    try:
        # Có shop active không?
        n_shops = db.execute(select(func.count(ShopeeShop.id))).scalar() or 0
        if n_shops == 0:
            # Chưa add shop nào — không alert
            return []

        # Latest snapshot
        latest = db.execute(select(func.max(ShopeePriceHistory.captured_at))).scalar()
        now = datetime.utcnow()

        if latest is None:
            alerts.append(Alert(
                title="No snapshots yet",
                message=f"Có {n_shops} shop active nhưng chưa có price snapshot nào.",
                severity=Severity.WARNING,
            ))
        else:
            age_h = (now - latest).total_seconds() / 3600
            if age_h > STALE_SNAPSHOT_HOURS:
                alerts.append(Alert(
                    title=f"Scraper stale ({age_h:.1f}h)",
                    message=(
                        f"Latest snapshot lúc {latest.isoformat()} "
                        f"= {age_h:.1f}h trước (threshold {STALE_SNAPSHOT_HOURS}h). "
                        "Scraper có thể đã chết hoặc bị block."
                    ),
                    severity=Severity.CRITICAL,
                ))

        # N job failed gần nhất liên tiếp
        recent = db.execute(
            select(CrawlJob.status)
            .order_by(CrawlJob.started_at.desc())
            .limit(RECENT_FAIL_THRESHOLD)
        ).scalars().all()
        if len(recent) == RECENT_FAIL_THRESHOLD and all(s == "failed" for s in recent):
            alerts.append(Alert(
                title=f"{RECENT_FAIL_THRESHOLD} crawl jobs failed liên tiếp",
                message=(
                    f"{RECENT_FAIL_THRESHOLD} job gần nhất đều status=failed. "
                    "Khả năng cao Shopee đổi API hoặc session bị block."
                ),
                severity=Severity.WARNING,
            ))
    finally:
        db.close()

    return alerts


async def run_check(notifier: Optional[Notifier] = None) -> list[Alert]:
    """Chạy toàn bộ check. Trả về list alert đã được gửi (rỗng nếu OK)."""
    if notifier is None:
        notifier = ConsoleNotifier()

    alerts: list[Alert] = []
    storage = _check_storage()
    if storage:
        alerts.append(storage)
    alerts.extend(_check_db_and_freshness())

    for a in alerts:
        await notifier.send(a)

    if not alerts:
        logger.info("Health check OK (no alerts).")
    return alerts


if __name__ == "__main__":
    asyncio.run(run_check())
