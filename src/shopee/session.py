"""Quản lý session Shopee.

Shopee yêu cầu cookie hợp lệ (SPC_F, SPC_EC, SPC_U...) mới cho gọi API.
Cookie chỉ "hợp lệ" khi được sinh ra từ một browser thật đã visit shopee.vn.
Module này dùng CloakBrowser để lấy cookie, sau đó cache lại để dùng cho httpx.

Cookie có thời gian sống ~1-2 giờ trước khi cần refresh.
"""
import asyncio
import random
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Optional

from loguru import logger
from cloakbrowser import launch_async

from config.settings import settings


@dataclass
class ShopeeSession:
    """Một session = cookies + user-agent + thời gian tạo."""
    cookies: dict[str, str] = field(default_factory=dict)
    user_agent: str = ""
    created_at: datetime = field(default_factory=datetime.utcnow)
    proxy: Optional[str] = None

    def is_expired(self, max_age_minutes: int = 60) -> bool:
        return datetime.utcnow() - self.created_at > timedelta(minutes=max_age_minutes)

    @property
    def cookie_header(self) -> str:
        """Format thành Cookie header cho httpx."""
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items())


class ShopeeSessionManager:
    """Pool quản lý nhiều session để xoay vòng tránh bị rate-limit."""

    # Các cookie BẮT BUỘC để API Shopee chấp nhận request
    REQUIRED_COOKIES = {"SPC_F", "SPC_EC", "SPC_U", "REC_T_ID"}

    def __init__(self, pool_size: int = 3):
        self.pool_size = pool_size
        self._sessions: list[ShopeeSession] = []
        self._lock = asyncio.Lock()
        self._round_robin = 0

    async def get_session(self) -> ShopeeSession:
        """Lấy 1 session khả dụng. Tự refresh nếu cần."""
        async with self._lock:
            # Loại bỏ session hết hạn
            self._sessions = [s for s in self._sessions if not s.is_expired()]
            
            # Fill pool nếu thiếu
            while len(self._sessions) < self.pool_size:
                session = await self._create_session()
                if session:
                    self._sessions.append(session)
                else:
                    break  # tránh infinite loop nếu CloakBrowser fail
            
            if not self._sessions:
                raise RuntimeError("Không tạo được session Shopee nào")
            
            # Round-robin để phân phối tải
            session = self._sessions[self._round_robin % len(self._sessions)]
            self._round_robin += 1
            return session

    async def _create_session(self) -> Optional[ShopeeSession]:
        """Mở CloakBrowser, visit shopee.vn để trigger cookie."""
        logger.info("Đang tạo session Shopee mới qua CloakBrowser...")

        # CloakBrowser tự random fingerprint mỗi launch (stealth_args default).
        # Chỉ cần set locale/timezone để khớp IP VN.
        launch_kwargs = {
            "headless": settings.cloakbrowser_headless,
            "locale": "vi-VN",
            "timezone": "Asia/Ho_Chi_Minh",
            "humanize": True,
        }
        if settings.proxy_url:
            launch_kwargs["proxy"] = settings.proxy_url

        browser = None
        try:
            browser = await launch_async(**launch_kwargs)
            page = await browser.new_page()

            # Visit trang chủ shopee.vn để trigger cookie generation
            await page.goto("https://shopee.vn/", wait_until="domcontentloaded", timeout=30000)

            # Đợi để các script chạy xong và set cookie
            await page.wait_for_timeout(random.randint(3000, 5000))

            # Scroll nhẹ để giả người dùng thật
            await page.mouse.wheel(0, random.randint(200, 500))
            await page.wait_for_timeout(random.randint(1000, 2000))

            # Lấy cookies và user-agent
            raw_cookies = await browser.contexts[0].cookies()
            cookies = {c["name"]: c["value"] for c in raw_cookies if c.get("domain", "").endswith("shopee.vn")}

            user_agent = await page.evaluate("() => navigator.userAgent")

            # Validate
            missing = self.REQUIRED_COOKIES - set(cookies.keys())
            if missing:
                logger.warning(f"Session thiếu cookies: {missing}. Có thể bị Shopee detect.")
                # Vẫn return vì đôi khi chỉ cần SPC_F là đủ

            logger.success(f"Tạo session OK với {len(cookies)} cookies")
            return ShopeeSession(
                cookies=cookies,
                user_agent=user_agent,
                proxy=settings.proxy_url,
            )

        except Exception as e:
            logger.error(f"Tạo session thất bại: {e}")
            return None
        finally:
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass

    def invalidate(self, session: ShopeeSession):
        """Đánh dấu session bị block, xóa khỏi pool."""
        if session in self._sessions:
            self._sessions.remove(session)
            logger.warning("Session bị invalidate (có thể đã bị block)")
