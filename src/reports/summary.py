"""Rich summary tables in ra terminal sau crawl.

Dùng cho 2 mode:
- `crawl-shop`: bảng top SP của 1 shop (đã có inline trong cli.py)
- `crawl-keyword`: bảng tổng quan nhiều shop + bảng top SP cross-shop + flash sale alert
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from rich.console import Console
from rich.table import Table
from sqlalchemy import select, func, desc
from sqlalchemy.orm import Session

from src.db.models import ShopeeProduct, ShopeeShop, ShopeePriceHistory


FLASH_SALE_DISCOUNT_THRESHOLD = 30  # %


def render_shop_overview(console: Console, db: Session, shop_ids: Iterable[int]) -> None:
    """Bảng tổng quan: mỗi shop 1 dòng — tổng SP đã crawl, giá min/max, avg, % SP đang sale."""
    shop_ids = list(shop_ids)
    if not shop_ids:
        return

    table = Table(title="Tổng quan theo shop", show_header=True, header_style="bold cyan")
    table.add_column("Shop")
    table.add_column("Username")
    table.add_column("SP crawled", justify="right")
    table.add_column("Giá min", justify="right")
    table.add_column("Giá max", justify="right")
    table.add_column("Giá TB", justify="right")
    table.add_column("Đang sale", justify="right")
    table.add_column("Followers", justify="right")

    for sid in shop_ids:
        shop = db.execute(select(ShopeeShop).where(ShopeeShop.shop_id == sid)).scalar_one_or_none()
        if not shop:
            continue

        # Latest snapshot per item của shop này
        # Subquery: max captured_at per item_id
        sub = (
            select(
                ShopeePriceHistory.item_id,
                func.max(ShopeePriceHistory.captured_at).label("max_t"),
            )
            .where(ShopeePriceHistory.shop_id == sid)
            .group_by(ShopeePriceHistory.item_id)
            .subquery()
        )
        latest_rows = db.execute(
            select(ShopeePriceHistory).join(
                sub,
                (ShopeePriceHistory.item_id == sub.c.item_id)
                & (ShopeePriceHistory.captured_at == sub.c.max_t)
                & (ShopeePriceHistory.shop_id == sid),
            )
        ).scalars().all()

        if not latest_rows:
            continue

        prices = [r.price for r in latest_rows if r.price > 0]
        sale_count = sum(1 for r in latest_rows if r.discount_percent >= 1)

        table.add_row(
            (shop.name or "—")[:30],
            f"@{shop.username}",
            str(len(latest_rows)),
            f"{min(prices):,}₫" if prices else "—",
            f"{max(prices):,}₫" if prices else "—",
            f"{(sum(prices)//len(prices)):,}₫" if prices else "—",
            f"{sale_count}/{len(latest_rows)}",
            f"{shop.follower_count:,}" if shop.follower_count else "—",
        )

    console.print(table)


def render_top_products(
    console: Console,
    db: Session,
    shop_ids: Iterable[int],
    *,
    top_n: int = 15,
    sort_by: str = "sold",
) -> None:
    """Top N SP across nhiều shop, sort theo `sold` (default) hoặc `discount`."""
    shop_ids = list(shop_ids)
    if not shop_ids:
        return

    # Lấy latest snapshot per item, từ các shop chỉ định
    sub = (
        select(
            ShopeePriceHistory.item_id, ShopeePriceHistory.shop_id,
            func.max(ShopeePriceHistory.captured_at).label("max_t"),
        )
        .where(ShopeePriceHistory.shop_id.in_(shop_ids))
        .group_by(ShopeePriceHistory.item_id, ShopeePriceHistory.shop_id)
        .subquery()
    )
    rows = db.execute(
        select(ShopeePriceHistory, ShopeeProduct, ShopeeShop)
        .join(sub, (ShopeePriceHistory.item_id == sub.c.item_id) &
                   (ShopeePriceHistory.shop_id == sub.c.shop_id) &
                   (ShopeePriceHistory.captured_at == sub.c.max_t))
        .join(ShopeeProduct, (ShopeeProduct.item_id == ShopeePriceHistory.item_id) &
                             (ShopeeProduct.shop_id == ShopeePriceHistory.shop_id))
        .join(ShopeeShop, ShopeeShop.shop_id == ShopeePriceHistory.shop_id)
    ).all()

    if not rows:
        return

    if sort_by == "discount":
        rows.sort(key=lambda r: r[0].discount_percent, reverse=True)
        title = f"Top {top_n} SP đang giảm giá nhiều nhất"
    else:
        rows.sort(key=lambda r: r[0].historical_sold, reverse=True)
        title = f"Top {top_n} SP bán chạy nhất (theo lifetime sold)"

    table = Table(title=title, show_header=True, header_style="bold magenta")
    table.add_column("#", justify="right")
    table.add_column("Shop")
    table.add_column("Tên SP")
    table.add_column("Giá", justify="right")
    table.add_column("Giảm", justify="right")
    table.add_column("Giá gốc", justify="right")
    table.add_column("Đã bán", justify="right")
    table.add_column("Stock")

    for i, (h, p, s) in enumerate(rows[:top_n], 1):
        disc_str = f"[red]-{h.discount_percent}%[/red]" if h.discount_percent >= 20 else (
            f"-{h.discount_percent}%" if h.discount_percent else "—"
        )
        original = f"{h.price_before_discount:,}₫" if h.price_before_discount else "—"
        stock_str = "[green]CÒN[/green]" if h.stock > 0 else "[red]HẾT[/red]"
        table.add_row(
            str(i),
            f"@{s.username}"[:20],
            (p.name or "")[:50] + ("…" if len(p.name or "") > 50 else ""),
            f"{h.price:,}₫",
            disc_str,
            original,
            f"{h.historical_sold:,}",
            stock_str,
        )

    console.print(table)


def render_flash_sales(
    console: Console,
    db: Session,
    shop_ids: Iterable[int],
    *,
    threshold_pct: int = FLASH_SALE_DISCOUNT_THRESHOLD,
    recent_hours: int = 48,
) -> None:
    """Flash sale alert: SP đang giảm >= threshold% trong recent_hours qua.

    Heuristic: SP có discount >= 30% (flash) HOẶC giá giảm > 10% so với snapshot gần
    nhất trong 48h qua. Cái đầu = sale đang chạy; cái sau = mới hạ giá.
    """
    shop_ids = list(shop_ids)
    if not shop_ids:
        return

    since = datetime.utcnow() - timedelta(hours=recent_hours)

    # SP có discount cao trong latest snapshot
    sub = (
        select(
            ShopeePriceHistory.item_id, ShopeePriceHistory.shop_id,
            func.max(ShopeePriceHistory.captured_at).label("max_t"),
        )
        .where(ShopeePriceHistory.shop_id.in_(shop_ids))
        .group_by(ShopeePriceHistory.item_id, ShopeePriceHistory.shop_id)
        .subquery()
    )
    rows = db.execute(
        select(ShopeePriceHistory, ShopeeProduct, ShopeeShop)
        .join(sub, (ShopeePriceHistory.item_id == sub.c.item_id) &
                   (ShopeePriceHistory.shop_id == sub.c.shop_id) &
                   (ShopeePriceHistory.captured_at == sub.c.max_t))
        .join(ShopeeProduct, (ShopeeProduct.item_id == ShopeePriceHistory.item_id) &
                             (ShopeeProduct.shop_id == ShopeePriceHistory.shop_id))
        .join(ShopeeShop, ShopeeShop.shop_id == ShopeePriceHistory.shop_id)
        .where(ShopeePriceHistory.discount_percent >= threshold_pct)
        .order_by(desc(ShopeePriceHistory.discount_percent))
        .limit(20)
    ).all()

    if not rows:
        console.print(f"[dim]Không có SP nào giảm >= {threshold_pct}%.[/dim]")
        return

    table = Table(
        title=f"🔥 Flash sale (giảm >= {threshold_pct}%)",
        show_header=True, header_style="bold red",
    )
    table.add_column("Shop")
    table.add_column("Tên SP")
    table.add_column("Giá", justify="right")
    table.add_column("Giá gốc", justify="right")
    table.add_column("% giảm", justify="right")
    table.add_column("Đã bán", justify="right")

    for h, p, s in rows:
        savings = (h.price_before_discount - h.price) if h.price_before_discount else 0
        savings_str = f"{savings:,}₫" if savings else "—"
        original = f"{h.price_before_discount:,}₫" if h.price_before_discount else savings_str
        table.add_row(
            f"@{s.username}"[:20],
            (p.name or "")[:50] + ("…" if len(p.name or "") > 50 else ""),
            f"{h.price:,}₫",
            original,
            f"[red]-{h.discount_percent}%[/red]",
            f"{h.historical_sold:,}",
        )

    console.print(table)


def render_recent_price_drops(
    console: Console,
    db: Session,
    shop_ids: Iterable[int],
    *,
    top_n: int = 10,
    min_drop_pct: int = 5,
) -> None:
    """SP có giá giảm giữa 2 snapshot gần nhất.

    Yêu cầu: SP đã được crawl ≥ 2 lần. Lần đầu crawl thì bảng này rỗng (bình thường).
    """
    shop_ids = list(shop_ids)
    if not shop_ids:
        return

    # Lấy 2 snapshot gần nhất per item
    # Đơn giản: query python-side để code dễ đọc, dataset nhỏ (<1000 rows)
    all_snaps = db.execute(
        select(ShopeePriceHistory, ShopeeProduct, ShopeeShop)
        .join(ShopeeProduct, (ShopeeProduct.item_id == ShopeePriceHistory.item_id) &
                             (ShopeeProduct.shop_id == ShopeePriceHistory.shop_id))
        .join(ShopeeShop, ShopeeShop.shop_id == ShopeePriceHistory.shop_id)
        .where(ShopeePriceHistory.shop_id.in_(shop_ids))
        .order_by(ShopeePriceHistory.item_id, desc(ShopeePriceHistory.captured_at))
    ).all()

    # Group: chỉ giữ 2 snapshot mới nhất per item
    drops: list[tuple] = []
    by_item: dict[int, list] = {}
    for h, p, s in all_snaps:
        by_item.setdefault(h.item_id, []).append((h, p, s))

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
        drops.append((drop_pct, new_h, old_h, p, s))

    drops.sort(reverse=True, key=lambda x: x[0])

    if not drops:
        console.print(f"[dim]Chưa phát hiện SP nào giảm giá gần đây "
                      f"(cần crawl ≥ 2 lần để so sánh).[/dim]")
        return

    table = Table(
        title="📉 Giá giảm gần nhất (so với snapshot trước)",
        show_header=True, header_style="bold yellow",
    )
    table.add_column("Shop")
    table.add_column("Tên SP")
    table.add_column("Giá cũ", justify="right")
    table.add_column("Giá mới", justify="right")
    table.add_column("Giảm", justify="right")
    table.add_column("Khi nào")

    for drop_pct, new_h, old_h, p, s in drops[:top_n]:
        ago = datetime.utcnow() - new_h.captured_at
        ago_str = f"{int(ago.total_seconds() // 3600)}h" if ago.total_seconds() > 3600 else f"{int(ago.total_seconds() // 60)}m"
        table.add_row(
            f"@{s.username}"[:20],
            (p.name or "")[:50] + ("…" if len(p.name or "") > 50 else ""),
            f"{old_h.price:,}₫",
            f"{new_h.price:,}₫",
            f"[red]-{drop_pct}%[/red]",
            ago_str,
        )

    console.print(table)
