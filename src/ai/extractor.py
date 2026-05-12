"""LLMExtractor — fallback dùng Claude khi parser HTML thông thường gãy.

Flow:
1. `clean_html()` strip script/style để giảm token.
2. Gọi `client.messages.parse()` với Pydantic schema (structured outputs).
3. Log usage + cost vào `extractor_logs`.
4. Trả về Pydantic instance.

Caller có trách nhiệm gọi `budget.check_budget(db)` trước. Extractor sẽ raise
nếu API fail — caller xử lý fallback (vd: lưu HTML snapshot để debug sau).
"""
from __future__ import annotations

import re
import time
from typing import TypeVar

import anthropic
from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from config.settings import settings
from src.ai.budget import check_budget
from src.ai.claude_client import get_async_client
from src.ai.pricing import estimate_cost
from src.db.models import ExtractorLog


T = TypeVar("T", bound=BaseModel)


# Strip <script>, <style>, HTML comments, và whitespace dư để giảm token count.
_SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL)
_STYLE_RE = re.compile(r"<style\b[^>]*>.*?</style>", re.IGNORECASE | re.DOTALL)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_WHITESPACE_RE = re.compile(r"\s{3,}")


def clean_html(html: str, *, max_chars: int = 60_000) -> str:
    """Bỏ noise khỏi HTML trước khi gửi cho LLM. Truncate nếu quá dài."""
    cleaned = _SCRIPT_RE.sub("", html)
    cleaned = _STYLE_RE.sub("", cleaned)
    cleaned = _COMMENT_RE.sub("", cleaned)
    cleaned = _WHITESPACE_RE.sub("\n\n", cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + f"\n\n... (truncated, original was {len(html)} chars)"
    return cleaned


class ExtractorResult(BaseModel):
    """Kết quả wrapper — Pydantic instance + cost/token info."""
    model_config = {"arbitrary_types_allowed": True}

    data: BaseModel
    cost_usd: float
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0
    cache_creation_tokens: int = 0
    duration_ms: int


class LLMExtractor:
    """Extract structured data từ HTML/text bằng Claude."""

    def __init__(self, model: str | None = None, max_tokens: int | None = None):
        self.model = model or settings.extractor_model
        self.max_tokens = max_tokens or settings.extractor_max_tokens

    async def extract(
        self,
        *,
        html: str,
        schema: type[T],
        target: str,           # vd "shopee_product"
        external_id: str | None = None,
        db: Session,
        platform: str = "shopee",
    ) -> T:
        """Extract dữ liệu từ html → schema. Log cost vào DB.

        Raises:
            BudgetExceededError nếu hôm nay đã vượt budget.
            anthropic.APIError nếu Claude fail.
            pydantic.ValidationError nếu Claude trả không khớp schema.
        """
        check_budget(db)  # raise sớm nếu vượt budget

        cleaned = clean_html(html)
        client = get_async_client()
        t0 = time.monotonic()

        prompt = (
            "Bạn là extractor. Đọc HTML dưới đây và trích xuất dữ liệu sản phẩm "
            "theo schema được cung cấp. Chỉ trả về JSON khớp schema, không kèm "
            "giải thích. Nếu trường không tìm thấy, dùng giá trị mặc định hợp lý "
            "(string rỗng, 0 cho number, [] cho list).\n\n"
            f"HTML:\n```html\n{cleaned}\n```"
        )

        log = ExtractorLog(
            platform=platform,
            target=target,
            external_id=external_id,
            model=self.model,
            success=False,
        )
        try:
            resp = await client.messages.parse(
                model=self.model,
                max_tokens=self.max_tokens,
                messages=[{"role": "user", "content": prompt}],
                output_format=schema,
            )
            duration_ms = int((time.monotonic() - t0) * 1000)

            data = resp.parsed_output
            usage = resp.usage
            input_t = usage.input_tokens
            output_t = usage.output_tokens
            cached_t = getattr(usage, "cache_read_input_tokens", 0) or 0
            cache_create_t = getattr(usage, "cache_creation_input_tokens", 0) or 0
            cost = estimate_cost(self.model, input_t, output_t, cached_t, cache_create_t)

            log.input_tokens = input_t
            log.output_tokens = output_t
            log.cached_input_tokens = cached_t
            log.cache_creation_tokens = cache_create_t
            log.cost_usd = cost
            log.success = True
            log.duration_ms = duration_ms
            db.add(log)
            db.commit()

            logger.info(
                f"LLM extract OK: {target}/{external_id} | "
                f"{input_t}→{output_t} tokens | ${cost:.4f} | {duration_ms}ms"
            )
            return data

        except anthropic.APIError as e:
            log.error_message = f"{type(e).__name__}: {e}"[:1000]
            log.duration_ms = int((time.monotonic() - t0) * 1000)
            db.add(log)
            db.commit()
            raise
        except Exception as e:
            # Parse fail (validation, JSON decode...) — vẫn log để biết model nào hay fail
            log.error_message = f"{type(e).__name__}: {e}"[:1000]
            log.duration_ms = int((time.monotonic() - t0) * 1000)
            db.add(log)
            db.commit()
            raise
