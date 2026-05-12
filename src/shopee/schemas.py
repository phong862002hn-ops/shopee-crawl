"""Pydantic schemas cho data Shopee.

Shopee trả giá ở dạng integer nhân 100000 (vì có 5 chữ số thập phân).
Ví dụ: 19900000 = 199,000 VNĐ. Chuẩn hóa về VNĐ ngay tại đây.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, field_validator, ConfigDict


SHOPEE_PRICE_MULTIPLIER = 100_000


class ShopeeShop(BaseModel):
    """Info shop của đối thủ."""
    shop_id: int
    username: str
    name: str
    follower_count: int = 0
    rating_star: float = 0.0
    item_count: int = 0
    response_rate: float = 0.0
    shop_location: Optional[str] = None


class ShopeeProduct(BaseModel):
    """Một sản phẩm. Đây là dạng chuẩn hóa sau khi extract từ API."""
    model_config = ConfigDict(populate_by_name=True)

    item_id: int = Field(alias="itemid")
    shop_id: int = Field(alias="shopid")
    name: str
    
    # Giá đã chuẩn hóa về VNĐ
    price: int  # giá hiện tại
    price_min: int  # giá thấp nhất (với SP có nhiều variant)
    price_max: int
    price_before_discount: int = 0  # giá gốc trước giảm
    discount: Optional[str] = None  # ví dụ "-30%"
    
    # Stock + sales
    stock: int = 0
    historical_sold: int = 0  # tổng đã bán
    sold: int = 0  # đã bán gần đây
    
    # Rating
    rating_star: float = 0.0
    rating_count: list[int] = Field(default_factory=list)  # [tổng, 1*, 2*, 3*, 4*, 5*]
    
    # Meta
    image: str = ""  # hash ảnh chính
    images: list[str] = Field(default_factory=list)
    categories: list[dict] = Field(default_factory=list)
    
    captured_at: datetime = Field(default_factory=datetime.utcnow)

    @field_validator("price", "price_min", "price_max", "price_before_discount", mode="before")
    @classmethod
    def normalize_price(cls, v):
        """Shopee trả price * 100_000. Chia về VNĐ."""
        if v is None or v == 0:
            return 0
        return int(v) // SHOPEE_PRICE_MULTIPLIER

    @property
    def url(self) -> str:
        """URL chuẩn của sản phẩm."""
        return f"https://shopee.vn/product/{self.shop_id}/{self.item_id}"

    @property
    def image_url(self) -> str:
        """URL ảnh chính (Shopee CDN)."""
        if self.image:
            return f"https://cf.shopee.vn/file/{self.image}"
        return ""

    @property
    def discount_percent(self) -> int:
        """% giảm giá thực tế."""
        if self.price_before_discount > 0 and self.price < self.price_before_discount:
            return round((1 - self.price / self.price_before_discount) * 100)
        return 0


class ShopeePriceSnapshot(BaseModel):
    """Một điểm dữ liệu giá tại 1 thời điểm — lưu vào TimescaleDB."""
    item_id: int
    shop_id: int
    captured_at: datetime
    price: int
    price_before_discount: int
    discount_percent: int
    stock: int
    historical_sold: int
    rating_star: float
    rating_total: int
