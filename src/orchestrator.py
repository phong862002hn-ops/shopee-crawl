"""Orchestrator: kết nối session manager, API client, và database.

Đây là entry point dùng từ CLI hoặc scheduler.
"""
import asyncio
from datetime import datetime
from typing import Optional

from loguru import logger
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from config.settings import settings
from src.db.models import Base, Competitor, CrawlJob
from src.db.repository import ShopeeRepository
from src.shopee.session import ShopeeSessionManager
from src.shopee.client import ShopeeClient, ShopeeAPIError


class ShopeeOrchestrator:
    """Điều phối quá trình crawl 1 đối thủ."""

    def __init__(self):
        self.session_mgr = ShopeeSessionManager(pool_size=3)
        self.client = ShopeeClient(self.session_mgr)
        
        self.engine = create_engine(settings.db_url, pool_pre_ping=True)
        # expire_on_commit=False: instance vẫn dùng được sau commit, không cần re-fetch.
        # Trade-off: stale read nếu process khác sửa cùng row — chấp nhận cho on-demand crawl.
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False)

    async def crawl_competitor_shop(
        self,
        competitor_id: int,
        username: str,
        max_pages: Optional[int] = None,
        fetch_details: bool = False,
    ) -> dict:
        """Crawl 1 shop của 1 đối thủ.
        
        Args:
            competitor_id: ID đối thủ trong DB
            username: Shopee username (vd "shop.thoitrang")
            max_pages: limit số trang, None = lấy hết
            fetch_details: True = gọi thêm item/get cho từng SP (chậm hơn, đầy đủ hơn)
        
        Returns:
            Stats dict: products_seen, prices_changed, new_products, errors
        """
        stats = {
            "username": username,
            "products_seen": 0,
            "prices_changed": 0,
            "new_products": 0,
            "errors": 0,
        }

        db = self.SessionLocal()
        repo = ShopeeRepository(db)

        # Log job ngay khi bắt đầu — status=running, sẽ update khi xong
        job = CrawlJob(
            platform="shopee",
            username=username,
            started_at=datetime.utcnow(),
            status="running",
        )
        db.add(job)
        db.commit()

        try:
            # Step 1: lấy info shop
            logger.info(f"[{username}] Đang lấy info shop...")
            shop_data = await self.client.get_shop_by_username(username)
            shop_db = repo.upsert_shop(competitor_id, shop_data)
            db.commit()
            
            logger.success(
                f"[{username}] Shop: {shop_data.name} | "
                f"{shop_data.item_count} sản phẩm | "
                f"{shop_data.follower_count} followers"
            )
            
            # Step 2: iter qua sản phẩm
            seen_items: set[int] = set()
            
            async for product in self.client.iter_shop_items(
                shop_id=shop_data.shop_id,
                username=username,
                max_pages=max_pages,
            ):
                try:
                    # Optional: gọi item/get để lấy data đầy đủ
                    if fetch_details:
                        try:
                            product = await self.client.get_item_detail(
                                shop_id=product.shop_id,
                                item_id=product.item_id,
                            )
                        except ShopeeAPIError:
                            pass  # dùng data từ search_items cũng OK
                    
                    # Save product
                    existing_before = repo.get_latest_price(product.shop_id, product.item_id)
                    is_new = existing_before is None
                    
                    repo.upsert_product(shop_db.id, product)
                    
                    # Check + ghi price history
                    if repo.record_price_if_changed(product):
                        stats["prices_changed"] += 1
                    
                    if is_new:
                        stats["new_products"] += 1
                    
                    seen_items.add(product.item_id)
                    stats["products_seen"] += 1
                    
                    # Commit theo batch để tránh transaction quá dài
                    if stats["products_seen"] % 20 == 0:
                        db.commit()
                        logger.info(f"[{username}] Đã crawl {stats['products_seen']} sản phẩm...")
                    
                except Exception as e:
                    logger.error(f"[{username}] Error xử lý item {product.item_id}: {e}")
                    stats["errors"] += 1
            
            # Step 3: đánh dấu SP đã biến mất
            if seen_items and max_pages is None:
                # Chỉ mark inactive khi crawl FULL (không giới hạn pages)
                repo.mark_inactive_products(shop_data.shop_id, seen_items)
            
            db.commit()
            logger.success(f"[{username}] DONE: {stats}")

            job.status = "success" if stats["errors"] == 0 else "partial"
            job.shop_db_id = shop_db.id

        except Exception as e:
            logger.exception(f"[{username}] Crawl FAILED: {e}")
            db.rollback()
            stats["errors"] += 1
            job.status = "failed"
            job.error_message = str(e)[:1000]
        finally:
            # Finalize job row dù success hay fail
            job.finished_at = datetime.utcnow()
            job.duration_seconds = (job.finished_at - job.started_at).total_seconds()
            job.products_seen = stats["products_seen"]
            job.prices_changed = stats["prices_changed"]
            job.new_products = stats["new_products"]
            job.errors = stats["errors"]
            try:
                db.add(job)
                db.commit()
            except Exception:
                db.rollback()
            db.close()

        return stats

    async def crawl_all_active_competitors(self) -> list[dict]:
        """Crawl song song tất cả đối thủ active."""
        db = self.SessionLocal()
        try:
            from sqlalchemy import select
            stmt = (
                select(Competitor)
                .where(Competitor.is_active == True)
                .join(Competitor.shopee_shops)
            )
            competitors = db.execute(stmt).scalars().unique().all()
            
            # Tạo task list (mỗi shop = 1 task)
            tasks = []
            for comp in competitors:
                for shop in comp.shopee_shops:
                    tasks.append((comp.id, shop.username))
        finally:
            db.close()
        
        if not tasks:
            logger.warning("Không có đối thủ nào active")
            return []
        
        logger.info(f"Bắt đầu crawl {len(tasks)} shops song song...")
        
        # Giới hạn concurrency
        semaphore = asyncio.Semaphore(settings.max_concurrent_shops)
        
        async def _crawl_with_semaphore(competitor_id, username):
            async with semaphore:
                return await self.crawl_competitor_shop(competitor_id, username)
        
        results = await asyncio.gather(
            *[_crawl_with_semaphore(cid, uname) for cid, uname in tasks],
            return_exceptions=True,
        )
        
        # Lọc kết quả lỗi
        return [r for r in results if isinstance(r, dict)]

    def init_db(self):
        """Tạo schema lần đầu. Chỉ chạy 1 lần."""
        Base.metadata.create_all(self.engine)
        logger.success("Database schema created")
        
        # Setup TimescaleDB
        from src.db.models import TIMESCALE_SETUP_SQL
        with self.engine.connect() as conn:
            from sqlalchemy import text
            for stmt in TIMESCALE_SETUP_SQL.split(";"):
                stmt = stmt.strip()
                if stmt and not stmt.startswith("--"):
                    try:
                        conn.execute(text(stmt))
                        conn.commit()
                    except Exception as e:
                        logger.warning(f"TimescaleDB setup: {e}")
        logger.success("TimescaleDB setup done")
