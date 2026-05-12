"""CLI để chạy scraper từ terminal.

Examples:
    # Init database lần đầu
    python -m src.cli init-db

    # Thêm competitor mới
    python -m src.cli add-competitor "Shop ABC" shop.abc

    # Crawl 1 shop
    python -m src.cli crawl shop.abc

    # Crawl tất cả competitors active  
    python -m src.cli crawl-all

    # Xem stats
    python -m src.cli stats
"""
import asyncio
import sys
from datetime import datetime, timedelta

import typer
from loguru import logger
from rich.console import Console
from rich.table import Table
from sqlalchemy import select, func

from config.settings import settings
from src.orchestrator import ShopeeOrchestrator
from src.db.models import (
    Competitor, ShopeeShop, ShopeeProduct, ShopeePriceHistory, CrawlJob,
)


app = typer.Typer(help="Shopee competitor scraper CLI")
console = Console()


def setup_logging():
    logger.remove()
    logger.add(
        sys.stderr,
        level="INFO",
        format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | {message}",
    )
    logger.add(
        "logs/scraper_{time:YYYY-MM-DD}.log",
        rotation="00:00",
        retention="14 days",
        level="DEBUG",
    )


@app.command()
def init_db():
    """Tạo schema database lần đầu."""
    setup_logging()
    orch = ShopeeOrchestrator()
    orch.init_db()


@app.command()
def add_competitor(name: str, username: str, notes: str = ""):
    """Thêm 1 đối thủ + Shopee username của họ vào DB."""
    setup_logging()
    orch = ShopeeOrchestrator()
    
    async def _run():
        db = orch.SessionLocal()
        try:
            # Tạo competitor
            comp = Competitor(name=name, notes=notes)
            db.add(comp)
            db.flush()
            
            # Lấy info shop từ Shopee và lưu
            shop_data = await orch.client.get_shop_by_username(username)
            
            from src.db.repository import ShopeeRepository
            repo = ShopeeRepository(db)
            repo.upsert_shop(comp.id, shop_data)
            
            db.commit()
            console.print(
                f"[green]✓[/green] Added: {name} → @{username} "
                f"({shop_data.item_count} sản phẩm, {shop_data.follower_count} followers)"
            )
        except Exception as e:
            db.rollback()
            console.print(f"[red]✗[/red] Failed: {e}")
        finally:
            db.close()
    
    asyncio.run(_run())


@app.command()
def crawl_shop(
    username: str,
    max_products: int = typer.Option(30, help="Số SP tối đa cần crawl (default 30)"),
):
    """Crawl DOM của 1 shop Shopee. Cần login trước (`login` command).

    Flow: shop page → list SP → mở từng SP page → extract giá/sold/stock/rating → DB.
    Tốc độ ~5-8s/SP do delay rate-limit. 30 SP ≈ 3-4 phút.
    """
    setup_logging()
    from src.shopee.dom_scraper import crawl_shop_dom
    from src.shopee.auth import shopee_browser_session, fetch_api
    from src.shopee.schemas import ShopeeShop as ShopeeShopSchema
    from src.db.repository import ShopeeRepository
    from datetime import datetime

    async def _run():
        orch = ShopeeOrchestrator()
        db = orch.SessionLocal()
        repo = ShopeeRepository(db)

        # 1. Đảm bảo shop có trong DB. Nếu không, auto-add bằng API get_shop_detail (work với auth)
        stmt = select(ShopeeShop).where(ShopeeShop.username == username)
        shop_row = db.execute(stmt).scalar_one_or_none()
        competitor_id = None
        if shop_row:
            competitor_id = shop_row.competitor_id
            console.print(f"[dim]Shop @{username} đã có trong DB (competitor_id={competitor_id}).[/dim]")
        else:
            console.print(f"[cyan]Auto-add shop @{username}...[/cyan]")
            try:
                async with shopee_browser_session(headless=True, warmup=True) as page:
                    d = await fetch_api(page, "/api/v4/shop/get_shop_detail", {"username": username})
                shop_data_raw = d.get("data", {})
                if not shop_data_raw:
                    console.print(f"[red]Shop @{username} không tồn tại.[/red]")
                    return
                shop_data = ShopeeShopSchema(
                    shop_id=shop_data_raw["shopid"], username=username,
                    name=shop_data_raw.get("name", ""),
                    follower_count=shop_data_raw.get("follower_count", 0),
                    rating_star=shop_data_raw.get("rating_star", 0.0),
                    item_count=shop_data_raw.get("item_count", 0),
                    response_rate=shop_data_raw.get("response_rate", 0.0),
                    shop_location=shop_data_raw.get("shop_location"),
                )
                comp = Competitor(name=shop_data.name or username, notes=f"auto-added via crawl-shop {username}")
                db.add(comp); db.flush()
                competitor_id = comp.id
                repo.upsert_shop(competitor_id, shop_data)
                db.commit()
                console.print(
                    f"[green]✓ Added: {shop_data.name} ({shop_data.item_count} SP, "
                    f"{shop_data.follower_count} followers)[/green]"
                )
            except Exception as e:
                console.print(f"[red]✗ Auto-add fail: {e}[/red]")
                db.close()
                return

        # 2. Log CrawlJob (status=running)
        job = CrawlJob(
            platform="shopee", username=username,
            started_at=datetime.utcnow(), status="running",
        )
        db.add(job); db.commit()

        # 3. Crawl DOM
        console.print(f"\n[cyan]→ Crawl DOM, target {max_products} SP...[/cyan]")
        try:
            products = await crawl_shop_dom(username, max_products=max_products)
        except Exception as e:
            console.print(f"[red]✗ Crawl fail: {e}[/red]")
            job.status = "failed"; job.error_message = str(e)[:1000]
            job.finished_at = datetime.utcnow()
            job.duration_seconds = (job.finished_at - job.started_at).total_seconds()
            db.commit(); db.close()
            return

        # 4. Upsert products + record price snapshots
        shop_db_id = db.execute(
            select(ShopeeShop).where(ShopeeShop.username == username)
        ).scalar_one().id

        prices_changed = 0
        new_products = 0
        seen_ids: set[int] = set()
        for p in products:
            seen_ids.add(p.item_id)
            existing = repo.get_latest_price(p.shop_id, p.item_id)
            is_new = existing is None
            repo.upsert_product(shop_db_id, p)
            if repo.record_price_if_changed(p):
                prices_changed += 1
            if is_new:
                new_products += 1
        db.commit()

        # 5. Finalize CrawlJob
        job.status = "success" if len(products) > 0 else "failed"
        job.products_seen = len(products)
        job.prices_changed = prices_changed
        job.new_products = new_products
        job.finished_at = datetime.utcnow()
        job.duration_seconds = (job.finished_at - job.started_at).total_seconds()
        db.commit()
        db.close()

        # 6. Summary table
        console.print(f"\n[bold green]✓ Done — {len(products)} SP crawled in {job.duration_seconds:.1f}s[/bold green]")
        console.print(f"  New products: {new_products}")
        console.print(f"  Prices changed: {prices_changed}")

        if products:
            tbl = Table(show_header=True, header_style="bold")
            tbl.add_column("ItemID", justify="right")
            tbl.add_column("Tên")
            tbl.add_column("Giá", justify="right")
            tbl.add_column("Giảm", justify="right")
            tbl.add_column("Đã bán", justify="right")
            tbl.add_column("Rating", justify="right")
            tbl.add_column("Stock")
            for p in products[:20]:
                stock_str = "[green]CÒN[/green]" if p.in_stock else "[red]HẾT[/red]"
                disc_str = f"{p.discount_percent}%" if p.discount_percent else "—"
                rating_str = f"{p.rating_star:.2f}" if p.rating_star else "—"
                tbl.add_row(
                    str(p.item_id),
                    p.name[:60] + ("…" if len(p.name) > 60 else ""),
                    f"{p.price:,}₫",
                    disc_str,
                    f"{p.historical_sold:,}",
                    rating_str,
                    stock_str,
                )
            console.print(tbl)
            if len(products) > 20:
                console.print(f"[dim]... + {len(products)-20} SP khác (xem full trong DB)[/dim]")

    asyncio.run(_run())


@app.command()
def crawl_keyword(
    keyword: str,
    top_shops: int = typer.Option(5, help="Số shop tốp để crawl"),
    products_per_shop: int = typer.Option(20, help="Số SP/shop để crawl"),
):
    """Market research theo keyword: tìm top N shop bán chạy → crawl → tóm tắt.

    Tốn ~1-2 phút discover + (3-4 phút × N shop) crawl.
    Vd: `crawl-keyword "áo thun nam" --top-shops 3 --products-per-shop 10` ≈ 12-15 phút.
    """
    setup_logging()
    from src.shopee.discover import discover_top_shops_by_keyword
    from src.shopee.dom_scraper import crawl_shop_dom
    from src.shopee.schemas import ShopeeShop as ShopeeShopSchema
    from src.db.repository import ShopeeRepository
    from src.reports.summary import (
        render_shop_overview, render_top_products,
        render_flash_sales, render_recent_price_drops,
    )
    from datetime import datetime

    async def _run():
        orch = ShopeeOrchestrator()
        db = orch.SessionLocal()
        repo = ShopeeRepository(db)

        # Stage 1: Discover top shops
        console.print(f"\n[bold cyan]🔍 Discover top {top_shops} shops cho '{keyword}'...[/bold cyan]")
        try:
            shops = await discover_top_shops_by_keyword(keyword, top_n=top_shops)
        except Exception as e:
            console.print(f"[red]✗ Discover fail: {e}[/red]")
            db.close()
            return

        if not shops:
            console.print(f"[red]Không tìm thấy shop nào cho '{keyword}'.[/red]")
            db.close()
            return

        tbl = Table(title=f"Top {len(shops)} shops bán '{keyword}'", show_header=True, header_style="bold cyan")
        tbl.add_column("#", justify="right")
        tbl.add_column("Shop")
        tbl.add_column("@Username")
        tbl.add_column("SP trong top results", justify="right")
        tbl.add_column("Total SP", justify="right")
        tbl.add_column("Followers", justify="right")
        for i, s in enumerate(shops, 1):
            tbl.add_row(
                str(i), s.name[:35], f"@{s.username}",
                str(s.item_count_in_results),
                f"{s.item_count:,}", f"{s.follower_count:,}",
            )
        console.print(tbl)

        # Stage 2: Crawl từng shop (auto-add nếu chưa có)
        shop_ids_crawled: list[int] = []
        for idx, ds in enumerate(shops, 1):
            console.print(
                f"\n[bold]({idx}/{len(shops)}) Crawl @{ds.username}[/bold] "
                f"(target {products_per_shop} SP)..."
            )

            # Auto-add shop nếu chưa có
            existing = db.execute(
                select(ShopeeShop).where(ShopeeShop.shop_id == ds.shop_id)
            ).scalar_one_or_none()
            if not existing:
                comp = Competitor(name=ds.name or ds.username,
                                  notes=f"auto-added via crawl-keyword '{keyword}'")
                db.add(comp); db.flush()
                shop_schema = ShopeeShopSchema(
                    shop_id=ds.shop_id, username=ds.username, name=ds.name,
                    follower_count=ds.follower_count, item_count=ds.item_count,
                )
                repo.upsert_shop(comp.id, shop_schema)
                db.commit()
                console.print(f"  [dim]Auto-added shop @{ds.username}[/dim]")

            # Log CrawlJob
            job = CrawlJob(
                platform="shopee", username=ds.username,
                started_at=datetime.utcnow(), status="running",
            )
            db.add(job); db.commit()

            try:
                products = await crawl_shop_dom(ds.username, max_products=products_per_shop)
            except Exception as e:
                console.print(f"  [red]✗ Crawl fail: {e}[/red]")
                job.status = "failed"; job.error_message = str(e)[:1000]
                job.finished_at = datetime.utcnow()
                job.duration_seconds = (job.finished_at - job.started_at).total_seconds()
                db.commit()
                continue

            shop_db_id = db.execute(
                select(ShopeeShop).where(ShopeeShop.shop_id == ds.shop_id)
            ).scalar_one().id

            pc = nc = 0
            for p in products:
                existing_price = repo.get_latest_price(p.shop_id, p.item_id)
                repo.upsert_product(shop_db_id, p)
                if repo.record_price_if_changed(p):
                    pc += 1
                if existing_price is None:
                    nc += 1
            db.commit()
            shop_ids_crawled.append(ds.shop_id)

            job.status = "success" if products else "failed"
            job.products_seen = len(products)
            job.prices_changed = pc
            job.new_products = nc
            job.finished_at = datetime.utcnow()
            job.duration_seconds = (job.finished_at - job.started_at).total_seconds()
            db.commit()

            console.print(
                f"  [green]✓ {len(products)} SP — {nc} new, {pc} price changes "
                f"({job.duration_seconds:.0f}s)[/green]"
            )

        # Stage 3: Summary
        console.print("\n")
        console.print("[bold]═══ SUMMARY ═══[/bold]\n")
        render_shop_overview(console, db, shop_ids_crawled)
        console.print("")
        render_top_products(console, db, shop_ids_crawled, top_n=15, sort_by="sold")
        console.print("")
        render_flash_sales(console, db, shop_ids_crawled, threshold_pct=20)
        console.print("")
        render_recent_price_drops(console, db, shop_ids_crawled)

        db.close()

    asyncio.run(_run())


# Legacy alias — giữ tên `crawl` cho ai đã quen
@app.command(name="crawl")
def crawl_legacy(
    username: str,
    max_pages: int = typer.Option(None, help="DEPRECATED: dùng `crawl-shop --max-products`"),
):
    """[DEPRECATED] Crawl 1 shop bằng API ẩn (hiện không work, anti-bot chặn).

    Hãy dùng `crawl-shop <username>` thay vì cái này.
    """
    console.print(
        "[yellow]⚠ Lệnh `crawl` dùng API ẩn — Shopee chặn anti-bot.[/yellow]\n"
        f"[green]→ Dùng `crawl-shop {username}` (DOM-based, work với auth login).[/green]"
    )


@app.command()
def crawl_all():
    """Crawl tất cả đối thủ active song song."""
    setup_logging()
    orch = ShopeeOrchestrator()
    
    async def _run():
        results = await orch.crawl_all_active_competitors()
        
        console.print(f"\n[bold]Crawled {len(results)} shops[/bold]\n")
        
        table = Table(show_header=True, header_style="bold")
        table.add_column("Username")
        table.add_column("Seen", justify="right")
        table.add_column("Changed", justify="right")
        table.add_column("New", justify="right")
        table.add_column("Errors", justify="right")
        
        for r in results:
            table.add_row(
                r["username"],
                str(r["products_seen"]),
                str(r["prices_changed"]),
                str(r["new_products"]),
                f"[red]{r['errors']}[/red]" if r["errors"] else "0",
            )
        
        console.print(table)
    
    asyncio.run(_run())


@app.command()
def stats():
    """Hiển thị stats hệ thống."""
    setup_logging()
    orch = ShopeeOrchestrator()
    db = orch.SessionLocal()
    
    try:
        n_competitors = db.execute(select(func.count(Competitor.id))).scalar()
        n_shops = db.execute(select(func.count(ShopeeShop.id))).scalar()
        n_products = db.execute(
            select(func.count(ShopeeProduct.id)).where(ShopeeProduct.is_active == True)
        ).scalar()
        n_snapshots = db.execute(select(func.count(ShopeePriceHistory.captured_at))).scalar()
        
        # Price changes hôm nay
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        n_changes_today = db.execute(
            select(func.count(ShopeePriceHistory.captured_at))
            .where(ShopeePriceHistory.captured_at >= today_start)
        ).scalar()
        
        table = Table(title="Shopee Scraper Stats", show_header=False)
        table.add_column("Metric", style="bold")
        table.add_column("Value", justify="right")
        
        table.add_row("Competitors", str(n_competitors))
        table.add_row("Shops", str(n_shops))
        table.add_row("Active products", f"{n_products:,}")
        table.add_row("Price snapshots total", f"{n_snapshots:,}")
        table.add_row("Changes today", str(n_changes_today))
        
        console.print(table)
    finally:
        db.close()


@app.command()
def login():
    """Mở CloakBrowser headed để login Shopee bằng tay. Profile lưu persistent."""
    setup_logging()
    from src.shopee.auth import login_interactive

    async def _run():
        ok = await login_interactive(timeout_seconds=300)
        if ok:
            console.print("[green]✓ Login OK. Profile saved → browser_profile/shopee/[/green]")
        else:
            console.print("[red]✗ Login timeout hoặc fail. Thử lại.[/red]")
            sys.exit(1)

    asyncio.run(_run())


@app.command()
def verify_auth(headed: bool = typer.Option(False, help="Mở browser hiện cửa sổ để debug")):
    """Diagnostic: navigate vào shop page, capture TẤT CẢ API call + extract DOM.

    In ra:
    - List endpoint /api/v4/... được gọi
    - Số product link tìm thấy trong DOM
    - Save HTML rendered → /tmp/shopee_diag.html để inspect
    """
    setup_logging()
    from urllib.parse import urlparse
    from src.shopee.auth import shopee_browser_session, fetch_api

    async def _run():
        async with shopee_browser_session(headless=not headed, warmup=True) as page:
            # 1. Smoke test cookie
            try:
                d = await fetch_api(page, "/api/v4/shop/get_shop_detail", {"username": "ver.dan"})
                console.print(f"[green]✓ Cookie OK[/green] — shop name={d['data']['name']}")
            except Exception as e:
                console.print(f"[red]✗ Cookie FAIL: {e}. Chạy lại `login`.[/red]")
                sys.exit(1)

            # 2. Capture all API calls + body samples
            api_paths: dict[str, list] = {}
            interesting_bodies: dict[str, dict] = {}

            async def on_response(resp):
                u = resp.url
                if "/api/" not in u: return
                ct = resp.headers.get("content-type", "")
                if "json" not in ct: return
                path = urlparse(u).path
                api_paths.setdefault(path, []).append(resp.status)
                # Lưu body nếu là endpoint có thể chứa products
                if path not in interesting_bodies and resp.status == 200:
                    if any(k in path for k in ("search_items", "items", "products", "recommend", "shop")):
                        try:
                            interesting_bodies[path] = await resp.json()
                        except Exception:
                            pass

            page.on("response", on_response)
            console.print("[cyan]→ Navigate https://shopee.vn/ver.dan + scroll 6 lần...[/cyan]")
            await page.goto("https://shopee.vn/ver.dan", wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(6000)
            for _ in range(6):
                await page.mouse.wheel(0, 3500)
                await page.wait_for_timeout(2500)
            await page.wait_for_timeout(2000)

            # 3. List API endpoints
            console.print("\n[bold]API endpoints page đã gọi:[/bold]")
            for p, statuses in sorted(api_paths.items()):
                count = len(statuses)
                ok = sum(1 for s in statuses if s == 200)
                marker = "🎯" if any(k in p for k in ("search_items", "items", "products", "recommend")) else " "
                console.print(f"  {marker} {ok}/{count} OK  {p}")

            # 4. Check bodies for products
            console.print("\n[bold]Body sample của endpoint có-thể-chứa-products:[/bold]")
            any_items = False
            for path, body in interesting_bodies.items():
                items = body.get("items") if isinstance(body, dict) else None
                if isinstance(items, list) and items:
                    any_items = True
                    console.print(f"  [green]✓ {path}[/green] — {len(items)} items")
                    b = items[0].get("item_basic") or items[0]
                    if isinstance(b, dict):
                        console.print(f"    sample: itemid={b.get('itemid')} price={b.get('price')} | {(b.get('name','') or '')[:60]}")

            # 5. Extract from DOM
            console.print("\n[bold]Extract product links từ DOM rendered:[/bold]")
            links = await page.evaluate("""() => {
                const re = /-i\\.([0-9]+)\\.([0-9]+)/;
                return Array.from(document.querySelectorAll('a[href]'))
                    .map(a => a.href)
                    .filter(h => re.test(h))
                    .slice(0, 100);
            }""")
            unique = list(dict.fromkeys(links))
            console.print(f"  {len(unique)} product links unique tìm thấy")
            if unique[:3]:
                for u in unique[:3]:
                    console.print(f"    {u[:100]}")

            # 6. Save HTML để inspect manual
            html = await page.content()
            with open("/tmp/shopee_diag.html", "w") as f:
                f.write(html)
            console.print(f"\n[dim]HTML rendered ({len(html)} bytes) saved → /tmp/shopee_diag.html[/dim]")

            # 7. Verdict
            console.print("")
            if any_items:
                console.print("[bold green]✓ Stage A PASSED — có API trả items, có thể extract.[/bold green]")
            elif unique:
                console.print("[bold yellow]△ Một phần OK — products có trong DOM (SSR), nhưng KHÔNG có XHR `items`.[/bold yellow]")
                console.print("[yellow]→ Hướng: extract trực tiếp từ DOM thay vì intercept API[/yellow]")
            else:
                console.print("[bold red]✗ Page load nhưng KHÔNG có products. Có thể bị anti-bot UI.[/bold red]")
                console.print(f"[yellow]Title: {await page.title()}[/yellow]")

    asyncio.run(_run())


@app.command()
def test_extract():
    """Test LLMExtractor với HTML mẫu — cần ANTHROPIC_API_KEY trong .env."""
    setup_logging()

    from pydantic import BaseModel, Field
    from src.ai.extractor import LLMExtractor
    from src.utils.snapshot import save_failed_html

    class TestProduct(BaseModel):
        """Schema test cho extractor."""
        name: str = Field(description="Tên sản phẩm")
        price: int = Field(description="Giá hiện tại, VNĐ (số nguyên, không format)")
        discount_percent: int = Field(default=0, description="% giảm giá, 0 nếu không có")
        in_stock: bool = Field(default=True, description="Còn hàng không")

    sample_html = """
    <html><head><title>Áo thun nam</title>
    <script>tracking({user:'abc'})</script>
    <style>.price{color:red}</style></head>
    <body>
    <div class="product-page">
        <h1 class="product-title">Áo thun nam cotton premium form rộng</h1>
        <div class="price-block">
            <span class="original-price">299,000₫</span>
            <span class="current-price">199,000₫</span>
            <span class="discount-badge">-33%</span>
        </div>
        <div class="stock-info">Còn 142 sản phẩm</div>
    </div>
    </body></html>
    """

    orch = ShopeeOrchestrator()
    db = orch.SessionLocal()
    extractor = LLMExtractor()

    async def _run():
        try:
            result = await extractor.extract(
                html=sample_html,
                schema=TestProduct,
                target="test_product",
                external_id="cli-test",
                db=db,
                platform="test",
            )
            console.print("\n[green]✓ Extract OK[/green]")
            console.print(f"  name: {result.name}")
            console.print(f"  price: {result.price:,} VNĐ")
            console.print(f"  discount: {result.discount_percent}%")
            console.print(f"  in_stock: {result.in_stock}")
        except Exception as e:
            console.print(f"[red]✗ Extract failed: {type(e).__name__}: {e}[/red]")
            try:
                path = save_failed_html(
                    sample_html, platform="test", external_id="cli-test",
                    error=str(e),
                )
                console.print(f"  HTML snapshot saved → {path}")
            except Exception:
                pass
        finally:
            db.close()

    asyncio.run(_run())


@app.command()
def dashboard(
    port: int = typer.Option(8501, help="Port (default 8501)"),
    host: str = typer.Option("127.0.0.1", help="Bind host (default 127.0.0.1 — local only)"),
):
    """Mở local dashboard Streamlit. Trình duyệt tự mở tab mới."""
    import subprocess
    from pathlib import Path
    app_path = Path(__file__).resolve().parent / "dashboard" / "app.py"
    console.print(f"[green]→ Mở dashboard tại http://{host}:{port}[/green]")
    console.print("[dim]Ctrl+C để dừng.[/dim]")
    subprocess.run([
        sys.executable, "-m", "streamlit", "run", str(app_path),
        "--server.port", str(port),
        "--server.address", host,
        "--browser.gatherUsageStats", "false",
    ])


@app.command()
def health_check():
    """Chạy 1 lần liveness check (DB + MinIO + snapshot freshness). Exit code 1 nếu có alert."""
    setup_logging()
    from src.monitor import run_check
    alerts = asyncio.run(run_check())
    if alerts:
        console.print(f"\n[red]{len(alerts)} alert(s) raised.[/red]")
        sys.exit(1)
    console.print("[green]✓ Health check OK.[/green]")


@app.command()
def jobs(limit: int = typer.Option(20, help="Số job gần nhất hiển thị")):
    """List N crawl jobs gần nhất (mới nhất trên)."""
    setup_logging()
    orch = ShopeeOrchestrator()
    db = orch.SessionLocal()
    try:
        stmt = select(CrawlJob).order_by(CrawlJob.started_at.desc()).limit(limit)
        rows = db.execute(stmt).scalars().all()

        if not rows:
            console.print("[yellow]Chưa có crawl job nào.[/yellow]")
            return

        status_color = {
            "success": "green", "partial": "yellow",
            "failed": "red", "running": "cyan",
        }

        table = Table(show_header=True, header_style="bold")
        table.add_column("ID", justify="right")
        table.add_column("Started")
        table.add_column("Duration", justify="right")
        table.add_column("Username")
        table.add_column("Status")
        table.add_column("Seen", justify="right")
        table.add_column("Changed", justify="right")
        table.add_column("New", justify="right")
        table.add_column("Errors", justify="right")

        for j in rows:
            color = status_color.get(j.status, "white")
            dur = f"{j.duration_seconds:.1f}s" if j.duration_seconds else "—"
            table.add_row(
                str(j.id),
                j.started_at.strftime("%m-%d %H:%M:%S") if j.started_at else "—",
                dur,
                j.username or "—",
                f"[{color}]{j.status}[/{color}]",
                str(j.products_seen or 0),
                str(j.prices_changed or 0),
                str(j.new_products or 0),
                f"[red]{j.errors}[/red]" if j.errors else "0",
            )
        console.print(table)
    finally:
        db.close()


if __name__ == "__main__":
    app()
