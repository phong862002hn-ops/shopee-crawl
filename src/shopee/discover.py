"""Discover top shops cho 1 keyword qua search page DOM.

Flow:
1. Navigate `shopee.vn/search?keyword=...` (sort by Shopee default = relevance + popularity).
2. Scroll N lần → render càng nhiều SP càng tốt.
3. Extract (shop_id, item_id) từ URL của từng product card.
4. Group by shop_id, đếm số SP / shop → rank shop theo số SP trong top results.
5. Resolve shop_id → username (qua API `get_shop_detail` lấy ngược, vẫn work).
6. Trả top N shop kèm metadata.

Heuristic ranking: shop có càng nhiều SP trong top kết quả search = shop càng "active"
& match keyword tốt = top bán chạy cho keyword đó. Có thể tinh chỉnh thêm dựa trên
text "đã bán" nếu trích được, nhưng cấp độ shop đủ chính xác.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from loguru import logger

from src.shopee.auth import fetch_api, shopee_browser_session
from src.shopee.parsers import parse_product_url


SEARCH_URL = "https://shopee.vn/search"
MAX_SEARCH_SCROLL = 8     # mỗi scroll load thêm ~10 cards, 8 scroll ~80-100 SP
SCROLL_DELAY_MS = 2500


@dataclass
class DiscoveredShop:
    shop_id: int
    username: str
    name: str
    item_count_in_results: int  # số SP shop này xuất hiện trong top search results
    follower_count: int = 0
    item_count: int = 0  # tổng SP toàn shop (từ get_shop_detail)


async def _resolve_username(page: Any, shop_id: int) -> tuple[str, dict] | None:
    """Lấy username + metadata shop từ shop_id. Dùng `get_shop_detail?shopid=...`
    (endpoint duy nhất bypass anti-bot khi gọi fetch trực tiếp).
    """
    try:
        d = await fetch_api(page, "/api/v4/shop/get_shop_detail", {"shopid": shop_id})
        data = d.get("data") or {}
        username = (data.get("account") or {}).get("username")
        if not username:
            return None
        return username, data
    except Exception as e:
        logger.warning(f"resolve shop_id={shop_id} fail: {e}")
        return None


async def discover_top_shops_by_keyword(
    keyword: str,
    *,
    top_n: int = 5,
    max_scroll: int = MAX_SEARCH_SCROLL,
) -> list[DiscoveredShop]:
    """Tìm top N shop bán keyword này (rank theo số SP trong top search results)."""
    keyword_q = quote(keyword)
    url = f"{SEARCH_URL}?keyword={keyword_q}"

    async with shopee_browser_session(headless=True, warmup=True) as page:
        logger.info(f"Search: {url}")
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(5000)

        # Scroll để render thêm cards
        js_get_links = """() => {
            const re = /-i\\.\\d+\\.\\d+/;
            return Array.from(document.querySelectorAll('a[href]'))
                .map(a => a.href)
                .filter(h => re.test(h));
        }"""

        all_urls: set[str] = set()
        stale = 0
        last = 0
        for i in range(max_scroll):
            urls = await page.evaluate(js_get_links)
            for u in urls:
                all_urls.add(u)
            if len(all_urls) == last:
                stale += 1
                if stale >= 3:
                    break
            else:
                stale = 0
                last = len(all_urls)
            await page.mouse.wheel(0, 3500)
            await page.wait_for_timeout(SCROLL_DELAY_MS)

        logger.info(f"Captured {len(all_urls)} unique product URLs from search")

        # Group by shop_id, keep ORDER of first appearance (early = more relevant)
        shop_appearances: dict[int, int] = {}
        shop_first_url: dict[int, str] = {}
        for u in all_urls:
            parsed = parse_product_url(u)
            if not parsed:
                continue
            shop_id, _ = parsed
            shop_appearances[shop_id] = shop_appearances.get(shop_id, 0) + 1
            shop_first_url.setdefault(shop_id, u)

        # Top N shops by appearance count
        top_shops = Counter(shop_appearances).most_common(top_n)
        logger.info(f"Top {len(top_shops)} shops by appearance count")

        # Resolve username cho top shops
        results: list[DiscoveredShop] = []
        for shop_id, count in top_shops:
            await asyncio.sleep(1.0)  # nhẹ tay với API
            r = await _resolve_username(page, shop_id)
            if not r:
                continue
            username, data = r
            results.append(DiscoveredShop(
                shop_id=shop_id,
                username=username,
                name=data.get("name", ""),
                item_count_in_results=count,
                follower_count=data.get("follower_count", 0),
                item_count=data.get("item_count", 0),
            ))

        return results
