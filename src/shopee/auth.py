"""Authenticated Shopee session qua CloakBrowser persistent context.

Mô hình:
1. `login_interactive()` — mở headed browser, user login bằng tay, profile lưu vào disk.
2. `ShopeeBrowserSession` — async context manager, mở persistent context (headless),
   navigate vào shopee.vn để cookie hot, expose `page` để caller dùng.
3. Caller gọi API qua `page.evaluate("fetch(...)")` — request đi từ context đã auth,
   JS SDK của Shopee tự inject `x-sap-sec` signature → bypass anti-bot.

Profile path: `./browser_profile/shopee/` — gitignore'd.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from cloakbrowser import launch_persistent_context_async
from loguru import logger

from config.settings import settings


PROFILE_ROOT = Path(__file__).resolve().parents[2] / "browser_profile"
SHOPEE_PROFILE = PROFILE_ROOT / "shopee"
LOGIN_URL = "https://shopee.vn/buyer/login"
HOME_URL = "https://shopee.vn/"


async def login_interactive(timeout_seconds: int = 300) -> bool:
    """Mở headed browser, đợi user login. Trả về True nếu phát hiện đã login.

    Phát hiện login = có cookie `SPC_U` (Shopee user session ID). User có tối đa
    `timeout_seconds` để complete login + OTP.
    """
    SHOPEE_PROFILE.mkdir(parents=True, exist_ok=True)
    logger.info(f"Mở CloakBrowser headed. Profile: {SHOPEE_PROFILE}")

    launch_kwargs: dict[str, Any] = {
        "user_data_dir": str(SHOPEE_PROFILE),
        "headless": False,           # cần thấy UI để login
        "locale": "vi-VN",
        "timezone": "Asia/Ho_Chi_Minh",
        "humanize": True,
    }
    if settings.proxy_url:
        launch_kwargs["proxy"] = settings.proxy_url

    context = await launch_persistent_context_async(**launch_kwargs)
    try:
        page = await context.new_page()
        await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        logger.info(
            "✋ Login bằng tay trong cửa sổ vừa mở. Có {} giây.",
            timeout_seconds,
        )
        logger.info(
            "Sau khi login xong, KHÔNG cần làm gì thêm — script tự phát hiện cookie SPC_U."
        )

        # Poll mỗi 3s xem đã có cookie SPC_U chưa
        deadline = timeout_seconds
        while deadline > 0:
            await asyncio.sleep(3)
            deadline -= 3
            cookies = await context.cookies("https://shopee.vn")
            names = {c["name"] for c in cookies}
            if "SPC_U" in names and "SPC_EC" in names:
                logger.success(
                    f"✓ Đã phát hiện login thành công ({len(cookies)} cookies, "
                    f"có SPC_U + SPC_EC). Đóng browser..."
                )
                await asyncio.sleep(2)  # nán lại 1 nhịp cho cookie ghi xong
                return True
            if deadline % 30 == 0 and deadline < timeout_seconds:
                logger.info(f"  ...still waiting ({deadline}s left)")

        logger.warning("Timeout — không phát hiện cookie SPC_U. Login chưa xong?")
        return False
    finally:
        try:
            await context.close()
        except Exception:
            pass


@asynccontextmanager
async def shopee_browser_session(
    *,
    headless: bool = True,
    warmup: bool = True,
) -> AsyncIterator[Any]:
    """Async context manager yield 1 `page` đã navigate tới shopee.vn.

    Profile persistent — yêu cầu đã `login_interactive()` trước đó.
    """
    if not SHOPEE_PROFILE.exists():
        raise RuntimeError(
            f"Chưa có profile {SHOPEE_PROFILE}. Chạy `python -m src.cli login` trước."
        )

    launch_kwargs: dict[str, Any] = {
        "user_data_dir": str(SHOPEE_PROFILE),
        "headless": headless,
        "locale": "vi-VN",
        "timezone": "Asia/Ho_Chi_Minh",
        "humanize": True,
    }
    if settings.proxy_url:
        launch_kwargs["proxy"] = settings.proxy_url

    context = await launch_persistent_context_async(**launch_kwargs)
    try:
        page = await context.new_page()
        if warmup:
            await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(3000)
        yield page
    finally:
        try:
            await context.close()
        except Exception:
            pass


async def intercept_search_items(
    page: Any,
    shop_username: str,
    *,
    max_pages_scroll: int = 6,
    scroll_wait_ms: int = 2500,
) -> list[dict]:
    """Navigate vào shop page (auth required) → scroll → intercept search_items responses.

    Đây là cách CHẮC ĂN duy nhất: page tự gọi API qua Shopee SDK (có signature),
    ta hứng response. Không cần generate `x-sap-sec` thủ công.

    Returns: list raw item dicts (mỗi item là `item_basic` từ search_items).
    """
    collected: list[dict] = []
    seen_offsets: set[int] = set()

    async def on_response(resp):
        try:
            if "/api/v4/shop/search_items" not in resp.url:
                return
            if resp.status != 200:
                return
            # Tránh duplicate (nhiều khi page fire request giống nhau)
            url = resp.url
            if url in seen_offsets:
                return
            seen_offsets.add(url)
            j = await resp.json()
            items = j.get("items") or []
            for it in items:
                b = it.get("item_basic") or {}
                if b.get("itemid"):
                    collected.append(b)
            logger.debug(f"  intercepted {len(items)} items from {url[:100]}")
        except Exception as e:
            logger.debug(f"  intercept skip: {e}")

    page.on("response", on_response)
    shop_url = f"https://shopee.vn/{shop_username}"
    logger.info(f"Navigate {shop_url}")
    await page.goto(shop_url, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(5000)

    # Scroll để trigger lazy-load thêm
    for i in range(max_pages_scroll):
        await page.mouse.wheel(0, 3500)
        await page.wait_for_timeout(scroll_wait_ms)

    # Đợi thêm 1 nhịp cho response cuối tới
    await page.wait_for_timeout(2500)
    page.remove_listener("response", on_response)
    return collected


async def fetch_api(page: Any, path: str, params: dict[str, Any] | None = None) -> dict:
    """Gọi 1 endpoint /api/v4/... của Shopee qua browser context.

    Trả về JSON body (dict). Raise RuntimeError nếu status != 200 hoặc có error code.
    """
    qs = ""
    if params:
        parts = []
        for k, v in params.items():
            parts.append(f"{k}={v}")
        qs = "?" + "&".join(parts)
    # Đảm bảo absolute URL — page có thể đang ở about:blank
    if path.startswith("/"):
        url = f"https://shopee.vn{path}{qs}"
    else:
        url = path + qs

    js = """
    async (url) => {
        const r = await fetch(url, {
            headers: {
                'Accept': 'application/json',
                'X-Requested-With': 'XMLHttpRequest',
                'X-API-SOURCE': 'pc',
                'X-Shopee-Language': 'vi'
            },
            credentials: 'include'
        });
        const text = await r.text();
        return {status: r.status, body: text};
    }
    """
    result = await page.evaluate(js, url)
    if result["status"] != 200:
        raise RuntimeError(f"API {path} status={result['status']}")
    body = json.loads(result["body"])
    if isinstance(body, dict) and body.get("error"):
        err_code = body.get("error")
        # 90309999 = anti-bot block; 7 = không tìm thấy
        raise RuntimeError(f"API {path} error code: {err_code}")
    return body
