"""Shopee API client.

Dùng httpx (async + HTTP/2) gọi các endpoint /api/v4/ của Shopee.
Cookies + headers lấy từ ShopeeSessionManager.
"""
import asyncio
import random
from typing import Optional, AsyncIterator

import httpx
from loguru import logger
from tenacity import (
    retry, stop_after_attempt, wait_exponential,
    retry_if_exception_type, before_sleep_log,
)
import logging

from config.settings import settings
from .session import ShopeeSessionManager, ShopeeSession
from .schemas import ShopeeShop, ShopeeProduct


class ShopeeRateLimitError(Exception):
    """Shopee trả 429 hoặc error code chống bot."""
    pass


class ShopeeAPIError(Exception):
    """Lỗi chung từ API."""
    pass


class ShopeeClient:
    """Client gọi Shopee API ẩn."""

    BASE_URL = "https://shopee.vn"
    
    def __init__(self, session_mgr: ShopeeSessionManager):
        self.session_mgr = session_mgr

    def _build_headers(self, session: ShopeeSession, referer: str) -> dict:
        """Header chuẩn cho mọi API call. Thiếu là Shopee trả 403."""
        return {
            "User-Agent": session.user_agent,
            "Accept": "application/json",
            "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
            "Referer": referer,
            "X-Requested-With": "XMLHttpRequest",
            "X-Shopee-Language": "vi",
            "X-API-SOURCE": "pc",
            "Cookie": session.cookie_header,
        }

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=2, min=4, max=30),
        retry=retry_if_exception_type((httpx.HTTPError, ShopeeRateLimitError)),
        reraise=True,
    )
    async def _request(self, url: str, params: Optional[dict] = None, referer: str = "https://shopee.vn/") -> dict:
        """GET request với retry. Tự lấy session mới nếu cần."""
        session = await self.session_mgr.get_session()
        headers = self._build_headers(session, referer)
        
        # Random delay giữa các request
        delay = random.uniform(settings.request_delay_min, settings.request_delay_max)
        await asyncio.sleep(delay)
        
        async with httpx.AsyncClient(http2=True, timeout=30.0) as client:
            response = await client.get(url, headers=headers, params=params)
            
            # Shopee dùng nhiều cơ chế chống bot
            if response.status_code == 429:
                logger.warning(f"Rate limited tại {url}")
                self.session_mgr.invalidate(session)
                raise ShopeeRateLimitError("Got 429")
            
            if response.status_code == 403:
                logger.warning(f"Forbidden tại {url} — session có thể bị block")
                self.session_mgr.invalidate(session)
                raise ShopeeRateLimitError("Got 403")
            
            response.raise_for_status()
            data = response.json()
            
            # Shopee thường trả error code trong body dù status 200
            if isinstance(data, dict) and data.get("error"):
                error_msg = data.get("error_msg", "unknown")
                logger.error(f"Shopee API error: {error_msg}")
                raise ShopeeAPIError(error_msg)
            
            return data

    # ============================================================
    # Public API methods
    # ============================================================

    async def get_shop_by_username(self, username: str) -> ShopeeShop:
        """Lấy info shop từ username (không phải shop_id).
        
        Args:
            username: phần sau shopee.vn/ ví dụ "shop.thoitrang"
        """
        url = f"{self.BASE_URL}/api/v4/shop/get_shop_detail"
        data = await self._request(url, params={"username": username}, referer=f"{self.BASE_URL}/{username}")
        
        shop_data = data.get("data", {})
        if not shop_data:
            raise ShopeeAPIError(f"Shop {username} không tồn tại")
        
        return ShopeeShop(
            shop_id=shop_data["shopid"],
            username=username,
            name=shop_data.get("name", ""),
            follower_count=shop_data.get("follower_count", 0),
            rating_star=shop_data.get("rating_star", 0.0),
            item_count=shop_data.get("item_count", 0),
            response_rate=shop_data.get("response_rate", 0.0),
            shop_location=shop_data.get("shop_location"),
        )

    async def iter_shop_items(
        self,
        shop_id: int,
        username: str,
        max_pages: Optional[int] = None,
    ) -> AsyncIterator[ShopeeProduct]:
        """Iterator yield từng sản phẩm của shop, tự phân trang.
        
        Args:
            shop_id: numeric shop ID lấy từ get_shop_by_username
            username: dùng cho Referer header
            max_pages: giới hạn số trang, None = lấy hết
        """
        url = f"{self.BASE_URL}/api/v4/shop/search_items"
        offset = 0
        page = 0
        
        while True:
            if max_pages is not None and page >= max_pages:
                break
            
            params = {
                "by": "pop",  # sắp xếp theo phổ biến nhất
                "limit": settings.items_per_page,
                "match_id": shop_id,
                "newest": offset,
                "order": "desc",
                "page_type": "shop",
                "version": "2",
            }
            
            try:
                data = await self._request(url, params=params, referer=f"{self.BASE_URL}/{username}")
            except ShopeeAPIError as e:
                logger.error(f"Dừng iter ở page {page}: {e}")
                break
            
            items = data.get("items", [])
            if not items:
                logger.info(f"Hết sản phẩm tại offset {offset}")
                break
            
            for item in items:
                # API search_items trả gọn, không có hết field
                # Vẫn dùng được cho price tracking
                item_basic = item.get("item_basic", {})
                if not item_basic:
                    continue
                
                try:
                    product = ShopeeProduct.model_validate(item_basic)
                    yield product
                except Exception as e:
                    logger.warning(f"Parse fail item {item_basic.get('itemid')}: {e}")
                    continue
            
            offset += settings.items_per_page
            page += 1
            
            # Nếu trả ít hơn limit thì hết rồi
            if len(items) < settings.items_per_page:
                break

    async def get_item_detail(self, shop_id: int, item_id: int) -> ShopeeProduct:
        """Lấy chi tiết đầy đủ của 1 sản phẩm (nhiều field hơn search_items).
        
        Dùng khi cần data đầy đủ: variants, mô tả, ảnh chi tiết...
        """
        url = f"{self.BASE_URL}/api/v4/item/get"
        params = {"itemid": item_id, "shopid": shop_id}
        referer = f"{self.BASE_URL}/product/{shop_id}/{item_id}"
        
        data = await self._request(url, params=params, referer=referer)
        item_data = data.get("data")
        
        if not item_data:
            raise ShopeeAPIError(f"Item {item_id} không tồn tại")
        
        return ShopeeProduct.model_validate(item_data)
