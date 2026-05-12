"""Daily budget cap cho LLM Extractor.

Trước mỗi call: gọi `check_budget()` → raise `BudgetExceededError` nếu hôm nay đã
vượt threshold. Số tổng đọc từ bảng `extractor_logs`.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from loguru import logger
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from config.settings import settings
from src.db.models import ExtractorLog


class BudgetExceededError(RuntimeError):
    """LLM extractor đã tiêu hết budget hôm nay."""


def today_spend_usd(db: Session) -> float:
    """Tổng cost USD đã gọi LLM trong 24h gần nhất."""
    since = datetime.utcnow() - timedelta(hours=24)
    return float(
        db.execute(
            select(func.coalesce(func.sum(ExtractorLog.cost_usd), 0.0))
            .where(ExtractorLog.timestamp >= since)
        ).scalar() or 0.0
    )


def check_budget(db: Session, *, cap_usd: float | None = None) -> float:
    """Raise BudgetExceededError nếu spend 24h gần nhất >= cap."""
    cap = cap_usd if cap_usd is not None else settings.extractor_daily_budget_usd
    spent = today_spend_usd(db)
    if spent >= cap:
        logger.warning(f"LLM budget exceeded: ${spent:.2f} >= ${cap:.2f}")
        raise BudgetExceededError(
            f"Daily LLM budget exceeded: ${spent:.4f} / ${cap:.2f}. "
            "Tăng EXTRACTOR_DAILY_BUDGET_USD trong .env nếu cần."
        )
    return spent
