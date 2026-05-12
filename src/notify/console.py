"""Notifier in ra log/console. Dùng cho dev + làm fallback khi Telegram chưa sẵn sàng."""
from loguru import logger

from .base import Alert, Notifier, Severity


_LEVEL_MAP = {
    Severity.INFO: "INFO",
    Severity.WARNING: "WARNING",
    Severity.CRITICAL: "ERROR",
}


class ConsoleNotifier(Notifier):
    async def send(self, alert: Alert) -> None:
        level = _LEVEL_MAP[alert.severity]
        logger.log(level, f"[ALERT][{alert.severity.value}] {alert.title}\n{alert.message}")
