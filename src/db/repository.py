"""Repository layer cho Shopee data.

Tách logic DB ra khỏi scraper. Đặc biệt quan trọng: change detection — chỉ ghi
price_history khi có thay đổi thực sự, tiết kiệm 80-90% disk.
"""
from datetime import datetime
from typing import Optional

from loguru import logger
from sqlalchemy.orm import Session
from sqlalchemy import select, desc

from src.db.models import (
    Competitor, ShopeeShop as ShopeeShopModel,
    ShopeeProduct as ShopeeProductModel,
    ShopeePriceHistory,
)
from src.shopee.schemas import ShopeeShop, ShopeeProduct


class ShopeeRepository:
    """CRUD operations cho Shopee data."""

    def __init__(self, db: Session):
        self.db = db

    # ============================================================
    # Shop operations
    # ============================================================

    def upsert_shop(self, competitor_id: int, shop_data: ShopeeShop) -> ShopeeShopModel:
        """Insert hoặc update info shop."""
        stmt = select(ShopeeShopModel).where(ShopeeShopModel.shop_id == shop_data.shop_id)
        shop = self.db.execute(stmt).scalar_one_or_none()
        
        if shop:
            shop.name = shop_data.name
            shop.follower_count = shop_data.follower_count
            shop.rating_star = shop_data.rating_star
            shop.item_count = shop_data.item_count
            shop.response_rate = shop_data.response_rate
            shop.shop_location = shop_data.shop_location
            shop.last_crawled_at = datetime.utcnow()
        else:
            shop = ShopeeShopModel(
                competitor_id=competitor_id,
                shop_id=shop_data.shop_id,
                username=shop_data.username,
                name=shop_data.name,
                follower_count=shop_data.follower_count,
                rating_star=shop_data.rating_star,
                item_count=shop_data.item_count,
                response_rate=shop_data.response_rate,
                shop_location=shop_data.shop_location,
                last_crawled_at=datetime.utcnow(),
            )
            self.db.add(shop)
        
        self.db.flush()
        return shop

    # ============================================================
    # Product operations
    # ============================================================

    def upsert_product(self, shop_db_id: int, product: ShopeeProduct) -> ShopeeProductModel:
        """Insert hoặc update sản phẩm. Cập nhật last_seen_at."""
        stmt = select(ShopeeProductModel).where(
            ShopeeProductModel.shop_id == product.shop_id,
            ShopeeProductModel.item_id == product.item_id,
        )
        existing = self.db.execute(stmt).scalar_one_or_none()
        
        now = datetime.utcnow()
        
        if existing:
            existing.name = product.name
            existing.image_hash = product.image
            existing.image_url = product.image_url
            existing.categories = product.categories
            existing.last_seen_at = now
            existing.is_active = True
            return existing
        else:
            new_product = ShopeeProductModel(
                shop_db_id=shop_db_id,
                item_id=product.item_id,
                shop_id=product.shop_id,
                name=product.name,
                image_hash=product.image,
                image_url=product.image_url,
                categories=product.categories,
                first_seen_at=now,
                last_seen_at=now,
                is_active=True,
            )
            self.db.add(new_product)
            self.db.flush()
            logger.info(f"NEW product: {product.name[:60]}... (item {product.item_id})")
            return new_product

    # ============================================================
    # Price history với change detection
    # ============================================================

    def get_latest_price(self, shop_id: int, item_id: int) -> Optional[ShopeePriceHistory]:
        """Lấy snapshot giá gần nhất để so sánh."""
        stmt = (
            select(ShopeePriceHistory)
            .where(
                ShopeePriceHistory.shop_id == shop_id,
                ShopeePriceHistory.item_id == item_id,
            )
            .order_by(desc(ShopeePriceHistory.captured_at))
            .limit(1)
        )
        return self.db.execute(stmt).scalar_one_or_none()

    def record_price_if_changed(self, product: ShopeeProduct) -> bool:
        """Ghi snapshot vào price_history NẾU có thay đổi.
        
        Trả về True nếu đã ghi, False nếu skip (không đổi gì).
        
        Tracking các field: price, discount, stock, historical_sold, rating.
        """
        latest = self.get_latest_price(product.shop_id, product.item_id)
        
        rating_total = product.rating_count[0] if product.rating_count else 0
        
        if latest:
            # Check tất cả field quan trọng
            unchanged = (
                latest.price == product.price
                and latest.price_before_discount == product.price_before_discount
                and latest.discount_percent == product.discount_percent
                and latest.stock == product.stock
                and latest.historical_sold == product.historical_sold
                and abs(latest.rating_star - product.rating_star) < 0.01
                and latest.rating_total == rating_total
            )
            if unchanged:
                return False
            
            # Log change đáng chú ý
            if latest.price != product.price:
                pct = (product.price - latest.price) / latest.price * 100 if latest.price else 0
                logger.info(
                    f"PRICE CHANGE item {product.item_id}: "
                    f"{latest.price:,} → {product.price:,} VNĐ ({pct:+.1f}%)"
                )
        
        snapshot = ShopeePriceHistory(
            captured_at=product.captured_at,
            item_id=product.item_id,
            shop_id=product.shop_id,
            price=product.price,
            price_before_discount=product.price_before_discount,
            discount_percent=product.discount_percent,
            stock=product.stock,
            historical_sold=product.historical_sold,
            rating_star=product.rating_star,
            rating_total=rating_total,
        )
        self.db.add(snapshot)
        return True

    # ============================================================
    # Cleanup
    # ============================================================

    def mark_inactive_products(self, shop_id: int, seen_item_ids: set[int]):
        """Đánh dấu sản phẩm cũ KHÔNG xuất hiện trong crawl gần nhất.
        
        Gọi sau khi đã crawl xong toàn bộ shop. Sản phẩm bị remove khỏi Shopee
        sẽ bị mark is_active=False (không xóa để giữ lịch sử).
        """
        stmt = select(ShopeeProductModel).where(
            ShopeeProductModel.shop_id == shop_id,
            ShopeeProductModel.is_active == True,
        )
        all_products = self.db.execute(stmt).scalars().all()
        
        marked = 0
        for p in all_products:
            if p.item_id not in seen_item_ids:
                p.is_active = False
                marked += 1
        
        if marked > 0:
            logger.info(f"Đánh dấu {marked} sản phẩm REMOVED khỏi shop {shop_id}")
