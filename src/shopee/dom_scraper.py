"""DOM-based scraper cho Shopee — không dùng API ẩn.

Flow:
1. Navigate `shopee.vn/{username}` (cần auth) → scroll để render product cards.
2. Extract URL của từng SP (URL có slug đầy đủ, KHÔNG dùng shortlink `/i.X.Y`).
3. Với mỗi URL, navigate → đọc full info từ DOM (tên, giá, % giảm, sold, rating, stock).
4. Trả về list `ShopeeProductDOM`. Caller lo lưu DB.

Lý do KHÔNG dùng API: tất cả endpoint product (search_items, item/get) bị anti-bot
chặn dù đã login. Shop page + product page lại render đầy đủ trong HTML khi login.
"""
from __future__ import annotations

import asyncio
import random
import re
from datetime import datetime
from typing import Any, Optional

from loguru import logger
from pydantic import BaseModel, Field

from src.shopee.auth import shopee_browser_session
from src.shopee.parsers import (
    parse_discount, parse_price, parse_price_range, parse_product_url,
    parse_rating, parse_sold_count, parse_stock_status,
)


# Delay giữa các product page navigation (rate limit chính mình để không bị flag)
PRODUCT_NAV_DELAY_MIN_S = 3.0
PRODUCT_NAV_DELAY_MAX_S = 8.0
# Delay giữa các scroll trên shop page
SCROLL_DELAY_S = 2.5
MAX_SCROLL_ATTEMPTS = 30  # safety cap, 30 scroll ~ 150-200 SP


class ShopeeProductDOM(BaseModel):
    """SP extract từ DOM. Giá đã ở dạng VNĐ (không cần normalize).

    Chú ý: KHÔNG kế thừa `ShopeeProduct` cũ vì cũ có validator chia 100_000
    (legacy từ API ẩn). Có cùng field names để dùng với `ShopeeRepository`.
    """
    item_id: int
    shop_id: int
    name: str

    # VNĐ, đã parse từ "99.000₫" → 99000
    price: int = 0
    price_min: int = 0
    price_max: int = 0
    price_before_discount: int = 0  # giá gốc trước giảm

    stock: int = 0  # 999 nếu CÒN HÀNG, 0 nếu HẾT HÀNG (proxy, Shopee không hiện số chính xác)
    historical_sold: int = 0
    sold: int = 0  # = historical_sold cho DOM scrape
    in_stock: bool = True

    rating_star: float = 0.0
    rating_count: list[int] = Field(default_factory=list)

    image: str = ""       # hash phần cuối URL CDN
    image_url: str = ""   # full URL ảnh chính
    images: list[str] = Field(default_factory=list)
    categories: list[dict] = Field(default_factory=list)

    captured_at: datetime = Field(default_factory=datetime.utcnow)

    @property
    def discount_percent(self) -> int:
        if self.price_before_discount > 0 and self.price < self.price_before_discount:
            return round((1 - self.price / self.price_before_discount) * 100)
        return 0


async def extract_product_urls_from_shop(
    page: Any,
    username: str,
    *,
    target_count: int,
) -> list[str]:
    """Mở shop page, scroll cho đến khi đủ target_count URL, hoặc hết SP.

    Returns: list URL đầy đủ (có slug), unique, theo thứ tự xuất hiện trên shop page
    (Shopee default sort = popular → top bán chạy ở đầu).
    """
    shop_url = f"https://shopee.vn/{username}"
    logger.info(f"[{username}] Navigate {shop_url}")
    await page.goto(shop_url, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(5000)

    js_get_links = """() => {
        const re = /-i\\.\\d+\\.\\d+/;
        const links = Array.from(document.querySelectorAll('a[href]'))
            .map(a => a.href)
            .filter(h => re.test(h));
        return Array.from(new Set(links));
    }"""

    seen: set[str] = set()
    ordered: list[str] = []
    stale_rounds = 0  # số scroll liên tiếp KHÔNG tăng URL → có thể hết SP
    last_count = 0

    for i in range(MAX_SCROLL_ATTEMPTS):
        urls = await page.evaluate(js_get_links)
        for u in urls:
            if u not in seen:
                seen.add(u)
                ordered.append(u)

        if len(ordered) >= target_count:
            logger.info(f"[{username}] đủ {len(ordered)} URLs sau {i+1} scroll")
            break

        if len(ordered) == last_count:
            stale_rounds += 1
            if stale_rounds >= 3:
                logger.info(
                    f"[{username}] 3 scroll liên tiếp không tăng URL — hết SP "
                    f"hoặc bị throttle. Stop ở {len(ordered)}/{target_count}."
                )
                break
        else:
            stale_rounds = 0
            last_count = len(ordered)

        await page.mouse.wheel(0, 3500)
        await page.wait_for_timeout(int(SCROLL_DELAY_S * 1000))

    return ordered[:target_count]


async def extract_product_detail(
    page: Any,
    url: str,
) -> Optional[ShopeeProductDOM]:
    """Navigate vào 1 product page → đọc full info từ DOM."""
    parsed = parse_product_url(url)
    if not parsed:
        logger.warning(f"URL không khớp pattern: {url[:100]}")
        return None
    shop_id, item_id = parsed

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:
        logger.warning(f"Navigate fail {url[:80]}: {e}")
        return None

    await page.wait_for_timeout(5000)

    # Detect anti-bot: title generic = page bị chặn
    title = await page.title()
    if "Shopee Việt Nam | Mua và Bán" in title and len(title) < 80:
        logger.warning(f"Product page bị chặn (title generic): {url[:80]}")
        return None

    info = await page.evaluate("""() => {
        const get = (sel) => {
            const e = document.querySelector(sel);
            return e ? (e.textContent || '').trim() : null;
        };
        const allText = (sels) => sels.map(s => Array.from(document.querySelectorAll(s)))
            .flat().map(e => (e.textContent || '').trim()).filter(Boolean);

        // Tên SP: thường ở h1
        const name = get('h1') || get('[class*="product-name"]') || '';

        // Giá: tìm element có ₫
        const priceTexts = Array.from(document.querySelectorAll('div, span'))
            .map(e => (e.textContent || '').trim())
            .filter(t => /₫/.test(t) && t.length < 200);

        // Lấy text có giá đầu tiên + dài để parse range + discount
        // Sample: "99.000₫ - 139.000₫118.000₫ - 198.000₫-16%"
        let priceBlob = priceTexts.find(t => /-\\s*\\d+\\s*%/.test(t)) || priceTexts[0] || '';

        // Rating: "4.82" + "Đánh giá"
        const ratingArea = priceTexts.concat(allText(['div', 'span']))
            .find(t => /^\\s*[0-5][.,]\\d/.test(t) && /đánh giá|đánh-giá|ratings?/i.test(t));

        // Sold count
        const soldText = allText(['div', 'span']).find(t => /(đã bán|sold)/i.test(t) && t.length < 60) || '';

        // Stock
        const stockText = allText(['div', 'span']).find(t =>
            /(CÒN HÀNG|HẾT HÀNG|sold out|còn hàng|hết hàng)/i.test(t) && t.length < 80) || '';

        // Image: og:image meta tag là chính
        const img = document.querySelector('meta[property="og:image"]');
        const imageUrl = img ? img.content : '';

        return {
            name, priceBlob, allPriceTexts: priceTexts.slice(0, 10),
            ratingArea, soldText, stockText, imageUrl,
            title: document.title,
        };
    }""")

    name = (info.get("name") or "").strip()
    if not name:
        logger.warning(f"Không tìm thấy tên SP: {url[:80]}")
        return None

    # Parse price blob — thường có dạng:
    # - Không sale: "99.000₫" hoặc "99.000₫ - 139.000₫" (range)
    # - Có sale: "99.000₫ - 139.000₫118.000₫ - 198.000₫-16%" (current range + original range + %)
    # - DOM có thể chèn voucher / installment / Shopee Pay refund với số tiền NHỎ
    #   hơn giá thực (vd "Hoàn xu 9,100₫"). Bug fix: BỎ tất cả giá < current price
    #   vì giá gốc/range phải >= current.
    blob = info.get("priceBlob") or ""
    all_prices_in_blob = [p for p in (parse_price(x) for x in re.split(r"(?<=₫)", blob)) if p]

    price_min = price_max = price = 0
    price_before = 0
    if all_prices_in_blob:
        price = all_prices_in_blob[0]
        price_min = price_max = price

        # Filter remaining: chỉ giữ giá >= current (loại voucher/installment/refund)
        bigger_or_equal = [p for p in all_prices_in_blob[1:] if p >= price]
        bigger_or_equal.sort()

        if bigger_or_equal:
            # Giá kế tiếp gần current → range upper bound (within 2.5x)
            if bigger_or_equal[0] <= price * 2.5:
                price_max = bigger_or_equal[0]
                # Tìm giá gốc trong các giá lớn hơn price_max
                for p in bigger_or_equal[1:]:
                    if p > price_max:
                        price_before = p
                        break
            else:
                # Giá kế tiếp đã quá lớn → đó là giá gốc, không phải range
                price_before = bigger_or_equal[0]

    discount = parse_discount(blob)
    if discount > 0 and price_before == 0 and price > 0:
        # Reverse calc nếu có discount % mà không lấy được giá gốc
        price_before = round(price / (1 - discount / 100))
    # Sanity check: nếu price_before <= price (do parsing nhầm), bỏ
    if price_before <= price:
        price_before = 0

    rating = parse_rating(info.get("ratingArea") or "")
    sold = parse_sold_count(info.get("soldText") or "")
    in_stock, stock = parse_stock_status(info.get("stockText") or "")

    # Extract image hash từ URL CDN: https://cf.shopee.vn/file/{hash}
    image_url = info.get("imageUrl") or ""
    image_hash = ""
    if image_url:
        m = re.search(r"/file/([a-f0-9]+)", image_url)
        if m:
            image_hash = m.group(1)

    return ShopeeProductDOM(
        item_id=item_id, shop_id=shop_id, name=name,
        price=price, price_min=price_min, price_max=price_max,
        price_before_discount=price_before,
        stock=stock, in_stock=in_stock,
        historical_sold=sold, sold=sold,
        rating_star=rating,
        image=image_hash, image_url=image_url,
    )


async def crawl_shop_dom(
    username: str,
    *,
    max_products: int = 30,
) -> list[ShopeeProductDOM]:
    """Main entrypoint: crawl 1 shop, trả list ShopeeProductDOM.

    Caller (CLI hoặc orchestrator) tự lo lưu DB + log job.
    """
    products: list[ShopeeProductDOM] = []

    async with shopee_browser_session(headless=True, warmup=False) as page:
        urls = await extract_product_urls_from_shop(page, username, target_count=max_products)
        logger.info(f"[{username}] Sẽ extract chi tiết {len(urls)} SP")

        for idx, url in enumerate(urls, 1):
            logger.info(f"[{username}] ({idx}/{len(urls)}) {url[:90]}")
            p = await extract_product_detail(page, url)
            if p:
                products.append(p)
                logger.success(
                    f"[{username}]   → {p.name[:50]}... "
                    f"₫{p.price:,} ({p.discount_percent}% off) "
                    f"sold={p.historical_sold} stock={'IN' if p.in_stock else 'OUT'}"
                )
            else:
                logger.warning(f"[{username}]   → SKIP")

            # Rate limit: random delay giữa các SP
            if idx < len(urls):
                delay = random.uniform(PRODUCT_NAV_DELAY_MIN_S, PRODUCT_NAV_DELAY_MAX_S)
                await asyncio.sleep(delay)

    return products
