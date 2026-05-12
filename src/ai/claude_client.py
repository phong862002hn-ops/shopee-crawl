"""Singleton Claude client.

SDK tự handle retry (exponential backoff cho 429/5xx) — không cần wrap thêm.
"""
from __future__ import annotations

from functools import lru_cache

import anthropic

from config.settings import settings


@lru_cache(maxsize=1)
def get_async_client() -> anthropic.AsyncAnthropic:
    if not settings.anthropic_api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY chưa set. Tạo key tại https://console.anthropic.com → "
            "thêm vào .env trước khi dùng LLM Extractor."
        )
    return anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
