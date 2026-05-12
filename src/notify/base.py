"""Notifier interface.

Module này được dùng chung cho alert (Phase 2.4 monitoring) và digest (Phase 7).
Hiện tại chỉ có ConsoleNotifier (in ra log). Khi làm Phase 7 sẽ thêm TelegramNotifier
implement cùng interface — không cần đổi caller.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass
class Alert:
    title: str
    message: str
    severity: Severity = Severity.WARNING


class Notifier(ABC):
    @abstractmethod
    async def send(self, alert: Alert) -> None: ...
