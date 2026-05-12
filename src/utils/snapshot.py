"""Lưu HTML snapshot vào MinIO khi extractor fail.

Folder convention: `failed_extracts/{platform}/{YYYY-MM-DD}/{external_id}_{ts}.html`
Mỗi snapshot kèm metadata (model, error) để debug sau.
"""
from __future__ import annotations

from datetime import datetime
from io import BytesIO

from loguru import logger
from minio import Minio

from config.settings import settings


_client = Minio(
    settings.minio_endpoint,
    access_key=settings.minio_access_key,
    secret_key=settings.minio_secret_key,
    secure=settings.minio_secure,
)


def save_failed_html(
    html: str,
    *,
    platform: str,
    external_id: str,
    error: str,
    bucket: str | None = None,
) -> str:
    """Upload HTML raw vào MinIO. Trả về object path."""
    bucket = bucket or settings.minio_bucket
    if not _client.bucket_exists(bucket):
        _client.make_bucket(bucket)

    now = datetime.utcnow()
    path = (
        f"failed_extracts/{platform}/"
        f"{now.strftime('%Y-%m-%d')}/"
        f"{external_id}_{now.strftime('%H%M%S')}.html"
    )

    data = html.encode("utf-8")
    metadata = {
        "x-amz-meta-error": error[:200],
        "x-amz-meta-platform": platform,
        "x-amz-meta-external-id": str(external_id),
        "x-amz-meta-timestamp": now.isoformat(),
    }
    _client.put_object(
        bucket, path, BytesIO(data),
        length=len(data),
        content_type="text/html; charset=utf-8",
        metadata=metadata,
    )
    logger.warning(f"Saved failed HTML snapshot: {bucket}/{path}")
    return path
