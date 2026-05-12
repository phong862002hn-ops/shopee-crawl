"""DB helpers cho dashboard. Query → pandas DataFrame (Streamlit render đẹp)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd
import streamlit as st
from sqlalchemy import create_engine, select, func, desc
from sqlalchemy.orm import sessionmaker

from config.settings import settings
from src.db.models import (
    Competitor, ShopeeShop, ShopeeProduct,
    ShopeePriceHistory, CrawlJob,
)


@st.cache_resource
def get_engine():
    return create_engine(settings.db_url, pool_pre_ping=True)


def session():
    """Yield 1 session. Caller tự đóng."""
    Session = sessionmaker(bind=get_engine(), expire_on_commit=False)
    return Session()


# ============================================================
# Overview stats
# ============================================================

def get_overview_stats() -> dict:
    """Stats cho home page."""
    db = session()
    try:
        return {
            "n_competitors": db.execute(select(func.count(Competitor.id))).scalar() or 0,
            "n_shops": db.execute(select(func.count(ShopeeShop.id))).scalar() or 0,
            "n_products": db.execute(
                select(func.count(ShopeeProduct.id)).where(ShopeeProduct.is_active == True)
            ).scalar() or 0,
            "n_snapshots": db.execute(select(func.count()).select_from(ShopeePriceHistory)).scalar() or 0,
            "n_jobs": db.execute(select(func.count(CrawlJob.id))).scalar() or 0,
            "n_jobs_success": db.execute(
                select(func.count(CrawlJob.id)).where(CrawlJob.status == "success")
            ).scalar() or 0,
        }
    finally:
        db.close()


# ============================================================
# Jobs
# ============================================================

def get_recent_jobs(limit: int = 50) -> pd.DataFrame:
    db = session()
    try:
        rows = db.execute(
            select(CrawlJob).order_by(desc(CrawlJob.started_at)).limit(limit)
        ).scalars().all()
        return pd.DataFrame([{
            "ID": j.id,
            "Platform": j.platform,
            "Username": j.username or "—",
            "Status": j.status,
            "Started": j.started_at,
            "Duration (s)": round(j.duration_seconds, 1) if j.duration_seconds else None,
            "Products": j.products_seen,
            "New": j.new_products,
            "Changed": j.prices_changed,
            "Errors": j.errors,
            "Error msg": (j.error_message or "")[:80],
        } for j in rows])
    finally:
        db.close()


def get_job(job_id: int) -> CrawlJob | None:
    db = session()
    try:
        return db.execute(select(CrawlJob).where(CrawlJob.id == job_id)).scalar_one_or_none()
    finally:
        db.close()


# ============================================================
# Shops & products
# ============================================================

def get_all_shops() -> pd.DataFrame:
    """List tất cả shop với count SP đã crawl."""
    db = session()
    try:
        rows = db.execute(
            select(
                ShopeeShop, func.count(ShopeeProduct.id).label("product_count")
            )
            .outerjoin(ShopeeProduct, ShopeeProduct.shop_db_id == ShopeeShop.id)
            .group_by(ShopeeShop.id)
            .order_by(desc("product_count"))
        ).all()
        return pd.DataFrame([{
            "Shop ID": s.shop_id,
            "Username": s.username,
            "Name": s.name,
            "Followers": s.follower_count,
            "Total items (Shopee)": s.item_count,
            "Crawled products": cnt,
            "Last crawled": s.last_crawled_at,
        } for s, cnt in rows])
    finally:
        db.close()


def _latest_snapshots(db, shop_ids: list[int] | None = None):
    """Query trả latest snapshot per item (kèm join product + shop)."""
    base = (
        select(
            ShopeePriceHistory.item_id, ShopeePriceHistory.shop_id,
            func.max(ShopeePriceHistory.captured_at).label("max_t"),
        )
        .group_by(ShopeePriceHistory.item_id, ShopeePriceHistory.shop_id)
    )
    if shop_ids:
        base = base.where(ShopeePriceHistory.shop_id.in_(shop_ids))
    sub = base.subquery()
    return db.execute(
        select(ShopeePriceHistory, ShopeeProduct, ShopeeShop)
        .join(sub, (ShopeePriceHistory.item_id == sub.c.item_id) &
                   (ShopeePriceHistory.shop_id == sub.c.shop_id) &
                   (ShopeePriceHistory.captured_at == sub.c.max_t))
        .join(ShopeeProduct, (ShopeeProduct.item_id == ShopeePriceHistory.item_id) &
                             (ShopeeProduct.shop_id == ShopeePriceHistory.shop_id))
        .join(ShopeeShop, ShopeeShop.shop_id == ShopeePriceHistory.shop_id)
    ).all()


def get_top_products(
    shop_ids: list[int] | None = None,
    sort_by: str = "sold",
    limit: int = 50,
) -> pd.DataFrame:
    """Latest snapshot per item, sort theo sold/discount/price."""
    db = session()
    try:
        rows = _latest_snapshots(db, shop_ids)
        records = []
        for h, p, s in rows:
            records.append({
                "Shop": f"@{s.username}",
                "Tên SP": p.name,
                "Giá": h.price,
                "Giá gốc": h.price_before_discount or None,
                "% giảm": h.discount_percent,
                "Đã bán": h.historical_sold,
                "Rating": h.rating_star,
                "Còn hàng": h.stock > 0,
                "Item ID": h.item_id,
                "Captured": h.captured_at,
                "Image": p.image_url,
            })
        df = pd.DataFrame(records)
        if df.empty:
            return df
        if sort_by == "sold":
            df = df.sort_values("Đã bán", ascending=False)
        elif sort_by == "discount":
            df = df.sort_values("% giảm", ascending=False)
        elif sort_by == "price_low":
            df = df.sort_values("Giá", ascending=True)
        elif sort_by == "price_high":
            df = df.sort_values("Giá", ascending=False)
        return df.head(limit).reset_index(drop=True)
    finally:
        db.close()


def get_flash_sales(threshold: int = 20, limit: int = 50) -> pd.DataFrame:
    """SP đang giảm >= threshold%."""
    db = session()
    try:
        rows = _latest_snapshots(db)
        records = []
        for h, p, s in rows:
            if h.discount_percent < threshold:
                continue
            records.append({
                "Shop": f"@{s.username}",
                "Tên SP": p.name,
                "Giá": h.price,
                "Giá gốc": h.price_before_discount or 0,
                "% giảm": h.discount_percent,
                "Đã bán": h.historical_sold,
                "Rating": h.rating_star,
                "Image": p.image_url,
                "Item ID": h.item_id,
            })
        df = pd.DataFrame(records)
        if not df.empty:
            df = df.sort_values("% giảm", ascending=False).head(limit).reset_index(drop=True)
        return df
    finally:
        db.close()


def get_recent_price_drops(min_drop_pct: int = 5, limit: int = 50) -> pd.DataFrame:
    """SP có giá giảm giữa 2 snapshot gần nhất."""
    db = session()
    try:
        all_snaps = db.execute(
            select(ShopeePriceHistory, ShopeeProduct, ShopeeShop)
            .join(ShopeeProduct, (ShopeeProduct.item_id == ShopeePriceHistory.item_id) &
                                 (ShopeeProduct.shop_id == ShopeePriceHistory.shop_id))
            .join(ShopeeShop, ShopeeShop.shop_id == ShopeePriceHistory.shop_id)
            .order_by(ShopeePriceHistory.item_id, desc(ShopeePriceHistory.captured_at))
        ).all()

        by_item: dict[int, list] = {}
        for h, p, s in all_snaps:
            by_item.setdefault(h.item_id, []).append((h, p, s))

        records = []
        for item_id, snaps in by_item.items():
            if len(snaps) < 2:
                continue
            new_h, p, s = snaps[0]
            old_h, _, _ = snaps[1]
            if old_h.price <= 0 or new_h.price >= old_h.price:
                continue
            drop_pct = round((1 - new_h.price / old_h.price) * 100)
            if drop_pct < min_drop_pct:
                continue
            records.append({
                "Shop": f"@{s.username}",
                "Tên SP": p.name,
                "Giá cũ": old_h.price,
                "Giá mới": new_h.price,
                "% giảm": drop_pct,
                "Khi nào": new_h.captured_at,
                "Item ID": item_id,
            })
        df = pd.DataFrame(records)
        if not df.empty:
            df = df.sort_values("% giảm", ascending=False).head(limit).reset_index(drop=True)
        return df
    finally:
        db.close()


def get_price_history(shop_id: int, item_id: int) -> pd.DataFrame:
    """Time-series giá của 1 SP để vẽ chart."""
    db = session()
    try:
        rows = db.execute(
            select(ShopeePriceHistory)
            .where(
                ShopeePriceHistory.shop_id == shop_id,
                ShopeePriceHistory.item_id == item_id,
            )
            .order_by(ShopeePriceHistory.captured_at)
        ).scalars().all()
        return pd.DataFrame([{
            "Time": r.captured_at,
            "Giá": r.price,
            "Giá gốc": r.price_before_discount,
            "% giảm": r.discount_percent,
            "Đã bán": r.historical_sold,
            "Stock": r.stock,
        } for r in rows])
    finally:
        db.close()
