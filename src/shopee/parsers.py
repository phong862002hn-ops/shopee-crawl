"""Parser utilities cho text DOM render của Shopee.

Shopee hiển thị dạng:
- Giá: "99.000₫" (dấu chấm phân tách nghìn, ₫ cuối)
- Giá range: "99.000₫ - 139.000₫"
- Sold: "Đã bán 1k+" / "Đã bán 4.81k" / "Đã bán 999"
- Discount: "-16%"
- Rating: "4.82" (số float đầu tiên)
- Stock: "CÒN HÀNG" hoặc "HẾT HÀNG"
"""
from __future__ import annotations

import re
from typing import Optional


_PRICE_RE = re.compile(r"(\d{1,3}(?:[.,]\d{3})+|\d+)\s*₫")
_DISCOUNT_RE = re.compile(r"-?\s*(\d+)\s*%")
_SOLD_RE = re.compile(r"(?:đã\s*bán|sold)\s*([\d.,]+)\s*(k\+?|tr|m|\+)?", re.IGNORECASE)
# Rating dạng decimal: "4.82" trong "4.8210đánh giá" — lấy đúng 1-2 chữ số sau
# dấu chấm bằng greedy \d{1,2}, KHÔNG đặt lookahead non-digit để không backtrack
# về integer khi có chữ số nhiều phía sau (vd 4.8210).
_RATING_DECIMAL_RE = re.compile(r"(?<!\d)([0-5])[.,](\d{1,2})")
# Fallback: integer 0-5 standalone — KHÔNG phải phần của số dài hơn (vd "14.5" thì
# "5" sau "." không phải rating). Block digit, ., , ở cả 2 phía.
_RATING_INT_RE = re.compile(r"(?<![\d.,])([0-5])(?![\d.,])")


def parse_price(text: str) -> Optional[int]:
    """'99.000₫' → 99000. 'foo 1.299.000₫ bar' → 1299000. Return None nếu không có."""
    if not text:
        return None
    m = _PRICE_RE.search(text)
    if not m:
        return None
    digits = re.sub(r"[^\d]", "", m.group(1))
    return int(digits) if digits else None


def parse_price_range(text: str) -> tuple[Optional[int], Optional[int]]:
    """'99.000₫ - 139.000₫' → (99000, 139000). Một giá → (price, price)."""
    if not text:
        return None, None
    matches = _PRICE_RE.findall(text)
    if not matches:
        return None, None
    prices = [int(re.sub(r"[^\d]", "", m)) for m in matches]
    if len(prices) == 1:
        return prices[0], prices[0]
    return min(prices), max(prices)


def parse_discount(text: str) -> int:
    """'-16%' → 16. Không có → 0."""
    if not text:
        return 0
    m = _DISCOUNT_RE.search(text)
    return int(m.group(1)) if m else 0


def parse_sold_count(text: str) -> int:
    """'Đã bán 1k+' → 1000, '4.81k' → 4810, '999' → 999, '1.2tr' → 1200000.

    Note: 'k' = nghìn, 'tr' = triệu. '+' không thay đổi giá trị (Shopee dùng cho
    số tròn nghìn/triệu — ta lấy floor).
    """
    if not text:
        return 0
    m = _SOLD_RE.search(text)
    if not m:
        return 0
    num_str = m.group(1).replace(",", ".")
    suffix = (m.group(2) or "").lower()

    try:
        num = float(num_str)
    except ValueError:
        return 0

    if suffix.startswith("k"):
        return int(num * 1000)
    if suffix in ("tr", "m"):
        return int(num * 1_000_000)
    return int(num)


def parse_rating(text: str) -> float:
    """'4.8210đánh giá' → 4.82. '5/5' → 5.0. Không có rating → 0.0.

    Ưu tiên match dạng decimal `X.YZ`, fallback sang integer 0-5 standalone.
    """
    if not text:
        return 0.0
    # Ưu tiên decimal
    m = _RATING_DECIMAL_RE.search(text)
    if m:
        try:
            v = float(f"{m.group(1)}.{m.group(2)}")
            if 0.0 <= v <= 5.0:
                return v
        except ValueError:
            pass
    # Fallback: integer 0-5 standalone
    m = _RATING_INT_RE.search(text)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    return 0.0


def parse_stock_status(text: str) -> tuple[bool, int]:
    """Detect còn hàng / hết hàng.

    Returns: (in_stock, stock_count_approx).
    - 'HẾT HÀNG' → (False, 0)
    - 'CÒN HÀNG' → (True, 999)  # placeholder; Shopee không hiện số chính xác
    - Không có gì rõ → assume in_stock (True, 999)
    """
    if not text:
        return True, 999
    upper = text.upper()
    if "HẾT HÀNG" in upper or "SOLD OUT" in upper:
        return False, 0
    return True, 999


_PRODUCT_URL_RE = re.compile(r"^https?://shopee\.vn/.+-i\.(\d+)\.(\d+)(?:\?|$)")


def parse_product_url(url: str) -> Optional[tuple[int, int]]:
    """Extract (shop_id, item_id) từ URL Shopee.

    URL pattern: https://shopee.vn/{slug}-i.{shop_id}.{item_id}?...
    """
    if not url:
        return None
    m = _PRODUCT_URL_RE.match(url)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))
