"""Tải ảnh sản phẩm từ CDN của sàn, resize, upload MinIO.

Dedup theo SHA256 hash của bytes gốc — ảnh giống nhau chỉ lưu 1 lần. Path trong
MinIO: `images/{platform}/{hash[:2]}/{hash}.jpg`. Lý do shard `[:2]` là để folder
không quá vài chục nghìn file.
"""
from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from typing import Optional

import httpx
from loguru import logger
from minio import Minio
from minio.error import S3Error
from PIL import Image

from config.settings import settings


# Resize ảnh dài nhất 800px — chuẩn cho lưu trữ + đủ để preview/AI extract.
MAX_DIM = 800
JPEG_QUALITY = 82
DEFAULT_BUCKET = settings.minio_bucket


@dataclass
class ImageResult:
    """Kết quả xử lý 1 ảnh."""
    minio_path: str
    sha256: str
    size_bytes: int
    width: int
    height: int
    was_cached: bool  # True nếu ảnh đã có sẵn trong MinIO (skip upload)


class MinIOImageStore:
    """Wrapper Minio client + helper ensure bucket / dedup."""

    def __init__(self, bucket: str = DEFAULT_BUCKET):
        self.bucket = bucket
        self.client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )
        self._ensure_bucket()

    def _ensure_bucket(self) -> None:
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)
            logger.info(f"Tạo bucket MinIO: {self.bucket}")

    def object_exists(self, path: str) -> bool:
        try:
            self.client.stat_object(self.bucket, path)
            return True
        except S3Error as e:
            if e.code == "NoSuchKey":
                return False
            raise

    def put_jpeg(self, path: str, data: bytes) -> None:
        self.client.put_object(
            self.bucket,
            path,
            io.BytesIO(data),
            length=len(data),
            content_type="image/jpeg",
        )


def _resize_jpeg(raw: bytes, max_dim: int = MAX_DIM) -> tuple[bytes, int, int]:
    """Decode bytes → resize giữ tỉ lệ → encode JPEG. Trả (bytes, w, h)."""
    img = Image.open(io.BytesIO(raw))
    # convert mọi mode (RGBA, P...) về RGB để encode JPEG
    if img.mode != "RGB":
        img = img.convert("RGB")

    w, h = img.size
    longest = max(w, h)
    if longest > max_dim:
        scale = max_dim / longest
        new_size = (int(w * scale), int(h * scale))
        img = img.resize(new_size, Image.Resampling.LANCZOS)

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue(), img.size[0], img.size[1]


def _hash_path(sha256: str, platform: str) -> str:
    """Tạo path shard theo 2 ký tự đầu của hash."""
    return f"images/{platform}/{sha256[:2]}/{sha256}.jpg"


async def download_and_store(
    url: str,
    platform: str,
    store: MinIOImageStore,
    http_client: Optional[httpx.AsyncClient] = None,
) -> Optional[ImageResult]:
    """Tải ảnh từ URL, resize, upload MinIO (skip nếu đã có).

    Trả None nếu fail (log warning, không raise — không muốn pipeline crawl gãy
    chỉ vì 1 ảnh hỏng).
    """
    own_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=20.0,
        http2=True,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"},
    )
    try:
        try:
            resp = await client.get(url)
            resp.raise_for_status()
        except httpx.HTTPError as e:
            logger.warning(f"Image download fail {url}: {e}")
            return None

        raw = resp.content
        # Resize → bytes này mới là payload thực tế lưu trữ
        try:
            jpeg_bytes, w, h = _resize_jpeg(raw)
        except Exception as e:
            logger.warning(f"Image decode/resize fail {url}: {e}")
            return None

        # Hash trên bytes ĐÃ RESIZE (không phải bytes gốc) — vì cùng URL có thể
        # trả file gốc khác kích thước, nhưng sau resize sẽ giống nhau, dedup tốt hơn.
        sha256 = hashlib.sha256(jpeg_bytes).hexdigest()
        path = _hash_path(sha256, platform)

        if store.object_exists(path):
            return ImageResult(
                minio_path=path, sha256=sha256, size_bytes=len(jpeg_bytes),
                width=w, height=h, was_cached=True,
            )

        store.put_jpeg(path, jpeg_bytes)
        logger.debug(f"Uploaded image {path} ({len(jpeg_bytes)} bytes, {w}x{h})")
        return ImageResult(
            minio_path=path, sha256=sha256, size_bytes=len(jpeg_bytes),
            width=w, height=h, was_cached=False,
        )
    finally:
        if own_client:
            await client.aclose()
