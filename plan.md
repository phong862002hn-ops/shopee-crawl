# Plan triển khai — Competitor Intelligence System

> **Mục tiêu cuối**: Hệ thống tự động crawl 5-20 đối thủ trên Shopee/TikTok Shop/Facebook, thu thập giá, sản phẩm mới, content marketing, đánh giá — sinh báo cáo hàng ngày bằng AI.
>
> **Thứ tự ưu tiên nền tảng**: Shopee → TikTok Shop → Facebook. (Lazada và Tiki đã loại khỏi scope.)

> **Tổng thời gian dự kiến**: 6-8 tuần (làm part-time ~2-3h/ngày)
>
> **Tổng chi phí ước tính/tháng**: $125-245

---

## 📊 Tiến độ tổng

- [~] **Phase 0** — Chuẩn bị & nghiên cứu (3-5 ngày) — 0.4 đã verify
- [x] **Phase 1** — Hạ tầng & Shopee scraper (1-2 tuần) — 1.1 + 1.2 + 1.3 ✅ DONE qua DOM-based on-demand mode
- [x] **Phase 2** — Lưu trữ ảnh & monitoring (3-5 ngày) — code xong, chờ integrate khi Phase 1.3 unblock
- [ ] **Phase 3** — TikTok Shop scraper (1-2 tuần) — chờ Phase 1.3 unblock
- [x] **Phase 4** — AI Extractor fallback (3-5 ngày) — code xong, chờ API key + HTML thật để test live
- [ ] **Phase 3** — TikTok Shop scraper (1-2 tuần)
- [ ] **Phase 4** — AI Extractor fallback (3-5 ngày)
- [ ] **Phase 5** — Facebook content scraper (1-2 tuần)
- [x] **Phase 6** — Dashboard Streamlit (subset: dashboard xong, daily AI report skip vì on-demand mode)
- [ ] **Phase 7** — Alert & Tự động hóa (3-5 ngày)
- [ ] **Phase 8** — Production hardening (1 tuần)

---

## Phase 0 — Chuẩn bị & nghiên cứu

**Thời gian**: 3-5 ngày
**Mục tiêu**: Có đủ tools, account, và kiến thức để bắt đầu code

### 0.1 Tools & accounts

- [ ] Setup máy dev (khuyến nghị Ubuntu/macOS, Windows dùng WSL2)
- [ ] Cài Docker Desktop + Docker Compose
- [ ] Cài Python 3.11+ và Node.js 20+
- [ ] Tạo account Anthropic Console → lấy API key (Claude Haiku + Sonnet)
- [ ] Tạo Telegram bot (qua @BotFather) → lưu bot token
- [ ] Tạo Telegram channel/group nhận alert → lấy chat_id

### 0.2 Proxy & infrastructure

- [ ] Chọn nhà cung cấp proxy VN (gợi ý: ProxyEmpire, IPRoyal, Bright Data)
- [ ] Mua thử 1-2 proxy residential VN để test ($10-30)
- [ ] (Tùy chọn) Thuê VPS test ($5-10): Hetzner, DigitalOcean, Vultr — chọn datacenter gần VN (Singapore)

### 0.3 Nghiên cứu đối thủ thật

- [ ] **List 5-10 đối thủ thực tế** của bạn (ghi vào file `competitors.md`)
- [ ] Với mỗi đối thủ, liệt kê:
  - [ ] Tên brand
  - [ ] Username Shopee (nếu có)
  - [ ] TikTok Shop ID / handle
  - [ ] Page Facebook
  - [ ] Website riêng
- [ ] Xác định **5-10 sản phẩm chính** bạn muốn theo dõi sát của mỗi đối thủ

### 0.4 Verify API Shopee còn hoạt động — ⚠️ Cập nhật 2026-05-12

- [x] Mở Chrome DevTools → Network tab → XHR — đã làm gián tiếp qua CloakBrowser
- [x] `/api/v4/shop/get_shop_detail` → ✅ vẫn public (test với `ver.dan` ok)
- [x] `/api/v4/shop/search_items` → ❌ **403 anti-bot**, cần SPC_U + SPC_EC + signature `x-sap-sec`
- [x] Shop UI page → **redirect "cần đăng nhập"** — Shopee đã gate by login
- [x] Lưu samples vào `samples/shopee_shop.json` (TODO sau khi crawl được thật)

> ⚠️ **Kết luận**: Plan ban đầu giả định API web public — không còn đúng. Phải dùng account login.

### 0.5 Tài liệu pháp lý

- [ ] Đọc ToS của Shopee, TikTok, Facebook (phần về scraping/crawling)
- [ ] Ghi chú giới hạn pháp lý vào `LEGAL_NOTES.md`
- [ ] **Quyết định**: chỉ dùng nội bộ hay có ý định bán SaaS? (nếu SaaS → cần luật sư)

**✅ Checkpoint Phase 0**: Có proxy, có API key Anthropic, có danh sách đối thủ thực tế, đã verify Shopee API còn hoạt động.

---

## Phase 1 — Hạ tầng & Shopee scraper

**Thời gian**: 1-2 tuần
**Mục tiêu**: Crawl được data của 5 đối thủ Shopee, lưu vào database, chạy tự động mỗi 6h

> 🎯 **Status**: Code khởi đầu đã có trong `shopee_scraper.zip`. Phase này là tích hợp + test + fix.

### 1.1 Setup project & môi trường

- [x] ~~Unzip `shopee_scraper.zip` vào working directory~~ (N/A — folder đã có sẵn)
- [x] Tạo virtualenv với Python 3.12: `python3.12 -m venv .venv`
- [x] Cài dependencies: `pip install -r requirements.txt` (đã fix `cloakbrowser>=0.3.27`)
- [x] Cài CloakBrowser binary: `python -m cloakbrowser install` (140MB, Chromium 145)
- [x] Copy `.env.example` → `.env`, generate password ngẫu nhiên + refactor `docker-compose.yml` đọc từ `.env`
- [x] Test import: `python -c "from src.shopee.client import ShopeeClient"` → OK
- [x] Fix `session.py` dùng `launch_async` thay vì sync `launch` (tránh block event loop)

### 1.2 Khởi động database stack

- [x] Chạy `docker compose up -d` (postgres + minio + redis lên hết)
- [x] Verify Postgres ready: `docker exec competitor_postgres pg_isready` → OK
- [x] Verify MinIO ready: `curl localhost:9000/minio/health/live` → 200
- [x] Chạy `python -m src.cli init-db` → 4 bảng + hypertable `shopee_price_history` created
- [x] Verify TimescaleDB extension active → version 2.26.4
- [x] Fix `models.py`: TimescaleDB 2.18+ đổi `add_compression_policy` (FUNCTION) → `add_columnstore_policy` (PROCEDURE). Áp dụng policy: nén chunk >7 ngày, segmentby `item_id`.

### 1.3 Crawl shop — ✅ UNBLOCKED qua DOM-based scraping

> 🎯 **Đổi hướng kiến trúc 2026-05-12**: Thay vì crawl cron tự động → **on-demand mode**, user trigger bằng lệnh.

- [x] Debug Shopee 2026 anti-bot: tất cả API endpoint product (`search_items`, `item/get`) trả 90309999 dù đã login
- [x] Tìm path khả thi: **DOM extraction từ shop page + product detail page** (cả 2 đều render đầy đủ khi login)
- [x] `src/shopee/auth.py`: `login_interactive()` (CloakBrowser headed, login manual) + `shopee_browser_session()` (persistent context async ctx manager)
- [x] `src/shopee/parsers.py`: parse `99.000₫` → int, `"Đã bán 1k+"` → 1000, `"CÒN HÀNG/HẾT HÀNG"` → bool, `-16%` → 16
- [x] `src/shopee/dom_scraper.py`: navigate shop → scroll → URL list → mở từng product page → extract full info
- [x] `src/shopee/discover.py`: keyword search → group URL by shop_id → top N shop
- [x] `src/reports/summary.py`: 4 Rich tables (shop overview, top SP, flash sale, recent drops)
- [x] CLI mới: `login`, `verify-auth`, `crawl-shop <username> --max-products N`, `crawl-keyword "<query>" --top-shops M --products-per-shop N`
- [x] Fix `expire_on_commit=False` cho SessionLocal (tránh DetachedInstanceError sau commit)
- [x] **Test live**: `crawl-shop ver.dan --max-products 2` → 2 SP, 23s, đầy đủ price/discount/sold/rating/stock
- [x] **Test live**: `crawl-keyword "ao thun nam" --top-shops 2 --products-per-shop 5` → 10 SP, 4 bảng summary, phát hiện 1 flash sale -21%

### 1.4 Edge cases & fix

- [ ] Test với shop có **>1000 sản phẩm** — verify pagination hoạt động đúng
- [ ] Test với shop có **sản phẩm hết hàng** — verify `stock=0` được lưu
- [ ] Test với shop có **nhiều variants** — verify `price_min` và `price_max`
- [ ] Test với shop có **flash sale** — verify `discount_percent` đúng
- [ ] Chạy lại lần 2 → verify change detection skip không ghi duplicate

### 1.5 Tích hợp proxy thật

- [ ] Cấu hình `PROXY_URL` trong `.env` với proxy VN đã mua
- [ ] Test crawl lại với proxy → verify request đi qua proxy (check IP)
- [ ] (Optional) Implement proxy rotation: nhiều proxy, mỗi shop dùng 1 proxy

### 1.6 Thêm các đối thủ thật

- [ ] Thêm 5-10 competitors đã list ở Phase 0.3
- [ ] Chạy `crawl-all` lần đầu → verify thành công cho từng shop
- [ ] Note shop nào fail → debug riêng

### 1.7 Tự động hóa lịch crawl

- [ ] Tạo cron hoặc systemd timer cho `crawl-all` mỗi 6h (chi tiết trong README)
- [ ] Setup log rotation (loguru đã handle, verify `logs/` có file)
- [ ] Tạo script backup database hàng ngày:
  ```bash
  #!/bin/bash
  docker exec competitor_postgres pg_dump -U postgres competitor_intel | \
    gzip > backups/db_$(date +%Y%m%d).sql.gz
  ```
- [ ] Thêm vào cron: backup 3AM mỗi ngày

### 1.8 Validation

- [ ] Để hệ thống chạy **1 tuần liên tục**
- [ ] Sau 1 tuần, check `python -m src.cli stats`:
  - [ ] Số snapshots > 0 → crawl OK
  - [ ] `changes_today` > 0 → change detection hoạt động
- [ ] Query thủ công xem có bao nhiêu sản phẩm có biến động giá:
  ```sql
  SELECT shop_id, COUNT(DISTINCT item_id) as products_with_changes
  FROM shopee_price_history
  WHERE captured_at > NOW() - INTERVAL '7 days'
  GROUP BY shop_id;
  ```

**✅ Checkpoint Phase 1**: 5-10 shop Shopee crawl tự động mỗi 6h, có data 1 tuần liên tục trong DB.

---

## Phase 2 — Lưu trữ ảnh & monitoring

**Thời gian**: 3-5 ngày
**Mục tiêu**: Tải ảnh sản phẩm về MinIO, có dashboard sức khỏe hệ thống

### 2.1 Image downloader

- [x] Tạo `src/utils/image_downloader.py`:
  - [x] `download_and_store(url, platform, store)` — fetch + resize + upload, trả `ImageResult`
  - [x] `MinIOImageStore` wrapper (tự `_ensure_bucket`)
  - [x] Resize Pillow LANCZOS về max 800px (longest side), encode JPEG q82
  - [x] Dedup: SHA256 trên bytes ĐÃ RESIZE → path `images/{platform}/{hash[:2]}/{hash}.jpg`, `was_cached=True` nếu tồn tại
  - [x] `follow_redirects=True` + UA mặc định để qua CDN public
- [ ] Tích hợp vào orchestrator: sau khi `upsert_product`, queue tải ảnh ← **chờ Phase 1.3 unblock mới làm**
- [ ] Async queue (asyncio.Queue) để không block crawl chính ← **chờ Phase 1.3**
- [x] Test: tải 2 ảnh picsum.photos → verify upload MinIO + dedup OK (lần 3 = CACHED, không re-upload)

### 2.2 Bảng tracking jobs

- [x] Thêm model `CrawlJob` (`src/db/models.py`):
  - [x] `id, platform, shop_db_id, username, started_at, finished_at, duration_seconds, status, products_seen, prices_changed, new_products, errors, error_message`
  - [x] Index: `started_at`, composite `(status, started_at)`
- [x] `orchestrator.crawl_competitor_shop` ghi job (status=running) ngay khi bắt đầu, finalize trong `finally` (success/partial/failed + duration)
- [x] CLI mới: `python -m src.cli jobs` → bảng Rich (ID, started, duration, username, status màu, counters)

### 2.3 Health check endpoint

- [x] Tạo `src/api.py` FastAPI:
  - [x] `GET /health` → check DB + MinIO, trả 200 hoặc 503 nếu degraded
  - [x] `GET /stats` → competitors, shops, active_products, snapshots_total, changes_today, latest_snapshot_utc, minutes_since_last
  - [x] `GET /jobs/recent?limit=N` → list jobs JSON (cap 200)
- [x] Chạy: `uvicorn src.api:app --host 127.0.0.1 --port 8765` (test local)
- [x] Verify 3 endpoint OK (curl test). **Production lưu ý**: chạy sau firewall, không expose public

### 2.4 Monitoring cơ bản

- [x] `src/monitor.py` với rules:
  - [x] Latest snapshot > 8h trong khi có shop active → **CRITICAL**
  - [x] 3 crawl job failed liên tiếp → **WARNING** (likely Shopee đổi API hoặc session block)
  - [x] DB/MinIO down → **CRITICAL**
  - [x] Có shop nhưng chưa có snapshot nào → **WARNING**
- [x] Pluggable `Notifier` interface (`src/notify/base.py`) — hiện dùng `ConsoleNotifier`, Phase 7 swap sang `TelegramNotifier` không đổi caller
- [x] CLI `python -m src.cli health-check` → exit 1 nếu có alert (cron-friendly)
- [ ] Thêm vào cron chạy mỗi giờ ← **để sau khi deploy VPS, không setup cron trên máy nhà**

**✅ Checkpoint Phase 2**: Code đầy đủ. Ảnh upload MinIO + dedup OK; jobs tracking; health/stats API; liveness monitor pluggable Notifier. **Pending integration** với orchestrator: image queue + Telegram notifier — chờ Phase 1.3 unblock.

---

## Phase 3 — TikTok Shop scraper

**Thời gian**: 1-2 tuần
**Mục tiêu**: Crawl được sản phẩm + video content của đối thủ trên TikTok Shop, lưu cùng schema/style với Shopee.

> 🎯 **Ưu tiên**: Đây là nền tảng số 2 sau Shopee. TikTok Shop đang là kênh tăng trưởng nhanh nhất cho ngành bán lẻ VN.

### 3.1 Nghiên cứu endpoint TikTok Shop

- [ ] Mở DevTools → vào `tiktok.com/@{user}/shop` của 1 đối thủ
- [ ] Xác định endpoint trả sản phẩm shop (thường là `/api/shop/...` hoặc GraphQL)
- [ ] Lưu 1 response mẫu vào `samples/tiktok_shop.json`
- [ ] Xác định endpoint trả video content của shop (views, likes, shares)
- [ ] Kiểm tra header bắt buộc: `msToken`, `X-Bogus`, `_signature` — note lại

### 3.2 TikTok scraper module

- [ ] Tạo `src/tiktok/` với cùng cấu trúc Shopee:
  - [ ] `schemas.py` — Pydantic models cho Shop / Product / Video
  - [ ] `session.py` — dùng CloakBrowser lấy cookie + sinh token động
  - [ ] `client.py` — gọi API TikTok với header đầy đủ
  - [ ] `browser_scraper.py` — fallback render full page khi API đổi
- [ ] DB models: `TikTokShop`, `TikTokProduct`, `TikTokPriceHistory`, `TikTokVideo`
- [ ] Video chỉ lưu **metadata** (views, likes, shares, caption, hashtag) — KHÔNG lưu video bytes

### 3.3 CLI & orchestrator

- [ ] CLI: `python -m src.cli tiktok add-competitor "Name" <shop_handle>`
- [ ] CLI: `python -m src.cli tiktok crawl <handle>`
- [ ] Tích hợp `crawl-all` để crawl Shopee + TikTok cùng lúc
- [ ] Test với 1-2 shop TikTok thật

### 3.4 Unified competitor model

- [ ] Refactor `Competitor` model: 1 competitor có thể link tới nhiều shop ở nhiều platform
- [ ] Thêm bảng `CompetitorPlatformLink`:
  - [ ] `competitor_id, platform, external_id, url`
- [ ] CLI: `python -m src.cli competitor link <name> --shopee <user> --tiktok <handle>`

### 3.5 Rate limit & anti-detect

- [ ] TikTok phát hiện bot nhanh hơn Shopee → min 5-10s giữa request
- [ ] Max 2 shop song song (không tăng cao)
- [ ] Cookie TikTok refresh ngắn hơn (~30 phút) — `session.py` cần handle
- [ ] Random "human pattern": scroll, dừng đọc → CloakBrowser hỗ trợ

**✅ Checkpoint Phase 3**: Crawl được ≥3 shop TikTok mỗi 6h, có cả product + video metadata trong DB.

---

## Phase 4 — AI Extractor fallback

**Thời gian**: 3-5 ngày
**Mục tiêu**: Khi sàn đổi API/HTML, dùng Claude Haiku tự extract data

### 4.1 Setup Claude API client

- [x] Cài `anthropic>=0.70.0` SDK (0.101.0 installed)
- [x] Thêm `ANTHROPIC_API_KEY`, `EXTRACTOR_MODEL`, `EXTRACTOR_MAX_TOKENS`, `EXTRACTOR_DAILY_BUDGET_USD` vào `.env.example` + `settings.py`
- [x] `src/ai/claude_client.py` — singleton `AsyncAnthropic` qua `lru_cache`. SDK tự retry 429/5xx (không tự wrap).
- [x] Default model: `claude-haiku-4-5` ($1/$5 per 1M) cho extraction (cheap task)

### 4.2 Extractor framework

- [x] `src/ai/extractor.py` — `LLMExtractor.extract(html, schema, target, external_id, db, platform)`
  - [x] Dùng `client.messages.parse()` với Pydantic schema (structured outputs — SDK validate sẵn)
  - [x] `clean_html()` strip `<script>`, `<style>`, HTML comments, whitespace dư; truncate 60k chars
  - [x] Prompt tiếng Việt, yêu cầu JSON khớp schema + default value khi field missing
  - [x] Trả `parsed_output` Pydantic + log usage (input/cached/cache_creation/output tokens)
- [x] `src/ai/pricing.py` — bảng pricing 4 model + `estimate_cost()` (cache read 0.1×, cache write 1.25×)

### 4.3 Tích hợp fallback

- [ ] Trong Shopee/TikTok client: khi parse fail → trigger LLM extractor ← **chờ Phase 1.3 unblock**
- [x] Bảng `ExtractorLog`: `id, timestamp, platform, target, external_id, model, input_tokens, cached_input_tokens, cache_creation_tokens, output_tokens, cost_usd, success, error_message, duration_ms` + index `(timestamp, success)`
- [x] `src/ai/budget.py` — `check_budget()` query 24h spend từ DB, raise `BudgetExceededError` nếu vượt cap. Caller gọi trước mỗi LLM call.
- [x] Mỗi LLM call (success/fail) đều ghi `ExtractorLog` row → debug + cost dashboard sau này

### 4.4 HTML snapshot khi extract fail

- [x] `src/utils/snapshot.py` — `save_failed_html()` upload MinIO path `failed_extracts/{platform}/{YYYY-MM-DD}/{external_id}_{HHMMSS}.html`
- [x] Metadata tag: `x-amz-meta-error`, `platform`, `external-id`, `timestamp` → search & debug bằng metadata
- [x] Test: snapshot upload thành công

### 4.5 Test với HTML thật

- [x] CLI command `python -m src.cli test-extract` — chạy extract sample HTML "Áo thun nam" với schema `TestProduct`
- [x] Verify error guard: khi `ANTHROPIC_API_KEY` chưa set → raise RuntimeError với hint rõ ràng
- [ ] **Pending**: chạy live test khi user có API key → verify accuracy + log cost vào `extractor_logs`
- [ ] Lấy 5 HTML mẫu Shopee/TikTok thật → test ≥95% accuracy ← **chờ Phase 1.3 unblock để có HTML thật**

**✅ Checkpoint Phase 4**: AI Extractor sẵn sàng. Cần (a) `ANTHROPIC_API_KEY`, (b) HTML thật từ Phase 1.3 để test accuracy end-to-end.

---

## Phase 5 — Facebook content scraper

**Thời gian**: 1-2 tuần
**Mục tiêu**: Crawl được bài post và content marketing của đối thủ trên Facebook page.

> ⚠️ **Cảnh báo**: Phase này rủi ro pháp lý / TOS cao nhất. Cân nhắc kỹ trước khi làm. Chỉ làm sau khi Shopee + TikTok đã chạy ổn định.

### 5.1 Tài khoản & cookie profile

- [ ] Tạo tài khoản FB **phụ chuyên dụng** (không dùng tài khoản chính)
- [ ] Warm-up account 1-2 tuần (like, follow một vài page bình thường) trước khi crawl
- [ ] Cài thêm cookie profile FB vào CloakBrowser

### 5.2 Facebook page posts

- [ ] Tạo `src/facebook/`:
  - [ ] `browser_scraper.py` — visit `facebook.com/{page}` qua CloakBrowser
  - [ ] Parse post: text, engagement (likes/shares/comments count), thời gian, ảnh/video URL
  - [ ] **KHÔNG lưu comment users** — chỉ count
- [ ] DB models: `FacebookPage`, `FacebookPost`
- [ ] Test crawl 1-2 page đối thủ

### 5.3 Content analysis với LLM

- [ ] Sau khi crawl post, gọi Claude Haiku phân loại:
  - [ ] `content_type`: product_launch / promotion / brand / engagement / other
  - [ ] `mentioned_products`: list tên SP nhắc tới (cross-reference với Shopee/TikTok DB)
  - [ ] `sentiment_tone`: professional / casual / urgent
  - [ ] `has_discount_keywords`: bool
- [ ] Lưu vào bảng `PostAnalysis`

### 5.4 Rate limit cực chặt

- [ ] FB phát hiện bot rất nhanh
- [ ] Min 30s giữa các request
- [ ] Max 1 task song song (không parallel)
- [ ] Tần suất rất thấp: 2-3 lần/ngày, max 5 page/lần
- [ ] Random "human pattern": scroll, dừng đọc, click → CloakBrowser hỗ trợ

**✅ Checkpoint Phase 5**: Crawl được content của ≥5 đối thủ trên Facebook, có phân loại AI, không bị checkpoint account.

---

## Phase 6 — Báo cáo AI & Dashboard

**Thời gian**: 1 tuần
**Mục tiêu**: Có dashboard xem data và báo cáo tự động hàng ngày

### 6.1 Daily report generator

- [ ] Tạo `src/reports/daily_report.py`:
  - [ ] Query data 24h: price changes, new products, removed products, biggest discounts
  - [ ] Aggregate theo competitor
  - [ ] Format prompt cho Claude Sonnet:
    ```
    "Đây là biến động của 5 đối thủ trong 24h qua: {data}. 
    Hãy phân tích:
    1. Đối thủ nào có động thái pricing đáng chú ý?
    2. Có pattern gì về sản phẩm mới?
    3. Khuyến nghị hành động cho team kinh doanh."
    ```
  - [ ] Save report vào `daily_reports` table + file Markdown trong MinIO
- [ ] CLI: `python -m src.cli report generate` → sinh report ngay
- [ ] Cron: 7AM mỗi ngày tự sinh report của 24h trước

### 6.2 Weekly summary

- [ ] Tương tự daily, nhưng aggregate 7 ngày
- [ ] Thêm phần trend: giá trung bình theo tuần, top products có biến động lớn nhất
- [ ] Chạy Sunday 8AM

### 6.3 Dashboard MVP với Streamlit — ✅ DONE 2026-05-12

- [x] Cài: `streamlit>=1.40.0`, `plotly>=5.24.0`, `pandas>=2.2.0`
- [x] `src/dashboard/` với 4 pages + db_helpers:
  - [x] **Home** (`app.py`): 4 metric cards (đối thủ/shop/SP/snapshot) + bảng 10 jobs gần nhất + hướng dẫn
  - [x] **🔍 Research**: Form 2 tab (keyword / username), spawn subprocess CLI, auto-refresh status mỗi 3s qua `st.rerun()`, hiển thị 3 bảng báo cáo (top SP / flash sale / price drops) khi xong
  - [x] **📋 History**: Bảng crawl jobs (filter status) + bảng shops đã add
  - [x] **🏆 Top Products**: Filter theo shop, sort theo sold/discount/price, 2 chart Plotly (histogram giá + scatter sold-vs-discount), drill-down chart price-history per SP
  - [x] **🔥 Flash Sales**: 2 tab (đang giảm theo threshold, vừa giảm so với snapshot trước)
- [x] CLI `python -m src.cli dashboard --port 8501` → mở local, bind 127.0.0.1 (không expose public)
- [x] Pre-create `~/.streamlit/credentials.toml` để skip email prompt lần đầu
- [x] Test HTTP 200 cho Home + Research pages

### 6.4 Q&A chatbot (optional, advanced)

- [ ] Tích hợp Claude với MCP server kết nối database
- [ ] User chat: "Đối thủ nào giảm giá mạnh nhất tuần này?"
- [ ] Claude tự query SQL và trả lời
- [ ] Build sau khi dashboard ổn

**✅ Checkpoint Phase 6**: Có dashboard truy cập được, daily report tự gửi 7AM mỗi ngày.

---

## Phase 7 — Alert & Tự động hóa

**Thời gian**: 3-5 ngày
**Mục tiêu**: Nhận thông báo real-time khi có sự kiện quan trọng

### 7.1 Telegram bot integration

- [ ] Cài `python-telegram-bot`
- [ ] Tạo `src/notify/telegram.py`:
  - [ ] `send_message(text)`
  - [ ] `send_photo(image_path, caption)`
  - [ ] Format message Markdown

### 7.2 Alert rules engine

- [ ] Tạo `src/alerts/rules.py` với các rule:
  - [ ] **Big price drop**: SP giảm >20% trong 24h
  - [ ] **New product**: đối thủ ra SP mới
  - [ ] **Stock out**: SP popular của đối thủ hết hàng
  - [ ] **Flash sale detected**: nhiều SP cùng giảm sâu cùng lúc
  - [ ] **Scraper down**: không có snapshot mới >8h
- [ ] User-configurable thresholds trong `.env` hoặc DB

### 7.3 Daily digest

- [ ] 7AM mỗi ngày: gửi summary qua Telegram
- [ ] Format ngắn gọn: top 5 changes, link tới dashboard

### 7.4 Email backup (optional)

- [ ] Cài SendGrid hoặc Resend
- [ ] Daily report HTML version → email
- [ ] Phòng khi Telegram fail

**✅ Checkpoint Phase 7**: Nhận alert Telegram khi có sự kiện, daily digest 7AM hàng ngày.

---

## Phase 8 — Production hardening

**Thời gian**: 1 tuần
**Mục tiêu**: Hệ thống đáng tin cậy, chạy 24/7 không sập

### 8.1 Deploy lên VPS

- [ ] Thuê VPS chính thức (Hetzner CX31: 4 vCPU, 8GB, $13/tháng hoặc tương đương)
- [ ] Setup Ubuntu 22.04 + Docker
- [ ] Copy code lên VPS qua git
- [ ] Cấu hình firewall: chỉ mở port 22 (SSH), 8000 (API), 8501 (Streamlit)
- [ ] Setup HTTPS với Caddy: dashboard.yourdomain.com

### 8.2 Database backup tự động

- [ ] Backup hàng ngày 3AM (đã có)
- [ ] Upload backup lên S3/Backblaze B2 (offsite)
- [ ] Test restore: thử restore vào DB test → verify data nguyên vẹn
- [ ] Retention: giữ 30 daily + 12 weekly + 6 monthly

### 8.3 Logging & error tracking

- [ ] Tích hợp Sentry (free tier 5k events/month) hoặc Logflare
- [ ] Mọi exception → Sentry
- [ ] Setup alert Sentry: 5+ errors trong 10 phút → Telegram

### 8.4 Performance optimization

- [ ] Index DB queries chậm:
  ```sql
  -- Tìm query chậm
  SELECT query, mean_exec_time, calls FROM pg_stat_statements
  ORDER BY mean_exec_time DESC LIMIT 10;
  ```
- [ ] Thêm index nếu cần
- [ ] Verify TimescaleDB compression active (sau 7 ngày):
  ```sql
  SELECT * FROM timescaledb_information.compression_settings;
  ```
- [ ] Vacuum & analyze hàng tuần

### 8.5 Resilience

- [ ] Test crash recovery: kill container Postgres → verify auto restart
- [ ] Test network failure: tắt internet 5 phút → scraper có retry không
- [ ] Implement circuit breaker: nếu shop fail 3 lần liên tiếp → skip 24h

### 8.6 Documentation

- [ ] Cập nhật README cho production
- [ ] Tạo `RUNBOOK.md`: hướng dẫn xử lý các tình huống thường gặp
- [ ] Tạo `ARCHITECTURE.md`: vẽ sơ đồ tổng thể
- [ ] Document tất cả env vars

### 8.7 Cost tracking

- [ ] Setup dashboard chi phí Anthropic API (qua console)
- [ ] Setup budget alert: $50/tháng → cảnh báo
- [ ] Tính cost/sản phẩm và cost/report → optimize prompt nếu quá đắt

**✅ Checkpoint Phase 8**: Hệ thống chạy 24/7 trên VPS, có backup tự động, có monitoring đầy đủ.

---

## 🎯 Definition of Done

Hệ thống được coi là **HOÀN THÀNH** khi:

- [ ] Crawl tự động ≥5 đối thủ trên ≥3 platforms mỗi 6h
- [ ] Database có ≥30 ngày data liên tục
- [ ] Daily report tự sinh và gửi Telegram lúc 7AM
- [ ] Alert hoạt động cho ≥3 loại sự kiện
- [ ] Dashboard truy cập được, có chart giá theo thời gian
- [ ] Chi phí vận hành ≤$200/tháng
- [ ] Có backup offsite + đã test restore

---

## 📚 Tài nguyên hữu ích

### Documentation
- CloakBrowser: https://github.com/CloakHQ/CloakBrowser
- Playwright Python: https://playwright.dev/python/
- TimescaleDB: https://docs.timescale.com/
- Anthropic API: https://docs.anthropic.com/

### Community
- r/webscraping (Reddit) — kinh nghiệm tránh detect
- Awesome-playwright: https://github.com/CloakHQ/awesome-playwright

### Khi gặp bug
1. Check log: `logs/scraper_*.log`
2. Check snapshot HTML trong MinIO `failed_extracts/`
3. Verify API endpoint còn hoạt động (DevTools)
4. Search issue: github.com/CloakHQ/CloakBrowser/issues
5. Test với `--max-pages 1` để isolate

---

## 🚦 Quy tắc khi triển khai

1. **Đừng skip phase**: Mỗi phase build trên phase trước. Skip Phase 2 → Phase 6 không có ảnh để hiển thị.
2. **Test trước khi automate**: Mỗi feature mới chạy manual 3-5 lần trước khi cho vào cron.
3. **Commit thường xuyên**: Mỗi task xong → git commit. Đừng để 1 commit khổng lồ.
4. **Đừng tăng tần suất crawl**: 4 lần/ngày là đủ. Crawl nhiều hơn = nguy cơ bị ban tăng vọt.
5. **Theo dõi chi phí Claude API**: Set budget alert ngay từ đầu.
6. **Backup trước khi sửa schema**: Mọi migration DB phải có backup trước đó.

---

## 📝 Changelog

- **2026-05-12**: Khởi tạo plan
- **2026-05-12**: Bỏ Lazada và Tiki khỏi scope. Đảo Phase 3 → TikTok Shop, Phase 5 → Facebook. Thứ tự ưu tiên: Shopee → TikTok → Facebook.
- **2026-05-12**: ✅ Phase 1.1 + 1.2 DONE. Setup venv Python 3.12, CloakBrowser binary 140MB, Postgres+MinIO+Redis Docker stack, TimescaleDB 2.26.4 hypertable + columnstore policy. Fix `models.py` (`add_compression_policy` → `CALL add_columnstore_policy`).
- **2026-05-12**: 🚨 Phase 1.3 BLOCKED. Shopee 2026 yêu cầu login để xem shop page + listing API (`search_items` 403). Quyết định: dừng crawl từ IP nhà để tránh ảnh hưởng kinh doanh thật. Chờ hạ tầng cách ly (VPS Singapore + proxy VN + account phụ).
- **2026-05-12**: ✅ Phase 2 DONE (code, không integrate Shopee thật). Image downloader → MinIO + dedup theo SHA256 sau resize. `CrawlJob` model + CLI `jobs`. FastAPI `/health` `/stats` `/jobs/recent`. Monitor pluggable Notifier (ConsoleNotifier giờ, TelegramNotifier Phase 7) + CLI `health-check`. Integration với orchestrator (image queue) đợi Phase 1.3.
- **2026-05-12**: ✅ Phase 4 DONE (code). `anthropic>=0.70.0` installed (0.101.0). `LLMExtractor.extract()` dùng `messages.parse()` với Pydantic schema. `ExtractorLog` table track cost/tokens. `budget.check_budget()` cap $10/ngày mặc định. `src/utils/snapshot.py` save failed HTML vào MinIO. CLI `test-extract` smoke test với "Áo thun nam" sample. Default model `claude-haiku-4-5` ($1/$5 per 1M). Pending: live test khi user có `ANTHROPIC_API_KEY` + integrate vào Shopee/TikTok client khi Phase 1.3 unblock.
- **2026-05-12**: 🐛 Fix 2 parser bugs sau live test: (1) `parse_rating` regex bị backtrack về integer khi rating decimal có > 2 digits sau dấu chấm (vd "4.8210đánh giá" → 4.0 thay vì 4.82) — fix: drop trailing `\b` lookahead, dùng strict `(?<!\d)([0-5])[.,](\d{1,2})` + lookbehind/lookahead khắt khe cho integer fallback. (2) DOM price extraction nhầm voucher / Shopee Pay refund (số tiền nhỏ) thành giá gốc — fix: filter chỉ giữ giá >= current price, range upper bound trong 2.5x, sanity check `price_before > price`. Verified: tất cả 10 SP test giờ có rating thật (4.92, 4.81, 3.00 etc.) và giá gốc Áo Polo Mac Arthur về đúng 498,889₫ thay vì 9,100₫.
- **2026-05-12**: 🎯 **Phase 1.3 UNBLOCKED** qua đổi kiến trúc sang **on-demand DOM-based scraping**. Lý do: tất cả API endpoint product (`search_items`, `item/get`) bị anti-bot 90309999 chặn ngay cả khi đã login. Nhưng shop page + product detail page (URL có slug đầy đủ) render đầy đủ trong DOM với cookie login. User scope đổi: từ cron 4 lần/ngày crawl all → on-demand `crawl-shop` / `crawl-keyword` chỉ chạy khi user trigger. Risk IP ban giảm đáng kể. New modules: `auth.py` (CloakBrowser persistent context + manual login), `dom_scraper.py`, `discover.py`, `parsers.py`, `reports/summary.py`. New CLI: `login`, `verify-auth`, `crawl-shop`, `crawl-keyword`. Test live: 10 SP crawled, 4 bảng summary, phát hiện flash sale -21%.
- _Cập nhật ở đây sau mỗi phase hoàn thành_

---

> 💡 **Tip**: In file này ra giấy hoặc dán lên Notion/Trello để theo dõi visual. Mỗi tuần review lại tiến độ và điều chỉnh timeline nếu cần.
