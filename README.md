# Shopee Competitor Scraper

Hệ thống thu thập dữ liệu giá và sản phẩm của đối thủ trên Shopee, dùng CloakBrowser để tránh bị chặn.

## Kiến trúc

```
CloakBrowser → Lấy cookie hợp lệ
       ↓
httpx (HTTP/2) → Gọi Shopee API /api/v4/
       ↓
Pydantic → Validate + normalize
       ↓
PostgreSQL + TimescaleDB → Lưu trữ
```

## Cài đặt

### 1. Yêu cầu hệ thống

- Python 3.11+
- Docker + Docker Compose
- (Production) Proxy VN — khuyến nghị 3-5 proxy residential

### 2. Setup

```bash
# Clone & cài deps
cd shopee_scraper
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Cài CloakBrowser binary
python -c "from cloakbrowser import ensure_binary; ensure_binary()"

# Copy env file
cp .env.example .env
# Sửa .env: đổi password, thêm PROXY_URL nếu có

# Khởi động database + MinIO
docker compose up -d

# Đợi postgres ready (~10s) rồi init schema
python -m src.cli init-db
```

### 3. Thêm đối thủ

```bash
# username là phần sau shopee.vn/
python -m src.cli add-competitor "Shop Thoi Trang ABC" shop.thoitrang.abc

# Thêm nhiều đối thủ
python -m src.cli add-competitor "Đối thủ 2" username2
python -m src.cli add-competitor "Đối thủ 3" username3
```

### 4. Chạy crawl

```bash
# Crawl 1 shop, giới hạn 5 trang (test)
python -m src.cli crawl shop.thoitrang.abc --max-pages 5

# Crawl 1 shop FULL
python -m src.cli crawl shop.thoitrang.abc

# Crawl tất cả đối thủ active
python -m src.cli crawl-all

# Xem stats
python -m src.cli stats
```

## Lịch crawl tự động (cron)

Thêm vào crontab (`crontab -e`):

```cron
# Crawl giá 4 lần/ngày
0 6,12,18,0 * * * cd /path/to/shopee_scraper && .venv/bin/python -m src.cli crawl-all >> logs/cron.log 2>&1

# Backup database hàng ngày 3AM
0 3 * * * docker exec competitor_postgres pg_dump -U postgres competitor_intel | gzip > backups/db_$(date +\%Y\%m\%d).sql.gz
```

## Hoặc dùng systemd timer (production)

File `/etc/systemd/system/shopee-crawl.service`:
```ini
[Unit]
Description=Shopee Competitor Crawl

[Service]
Type=oneshot
User=youruser
WorkingDirectory=/path/to/shopee_scraper
ExecStart=/path/to/shopee_scraper/.venv/bin/python -m src.cli crawl-all
```

File `/etc/systemd/system/shopee-crawl.timer`:
```ini
[Unit]
Description=Run shopee crawler every 6 hours

[Timer]
OnCalendar=*-*-* 06,12,18,00:00:00
Persistent=true
RandomizedDelaySec=1800

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl enable --now shopee-crawl.timer
```

## Cấu trúc thư mục

```
shopee_scraper/
├── config/
│   └── settings.py       # Đọc env, type-safe config
├── src/
│   ├── shopee/
│   │   ├── schemas.py    # Pydantic models cho data Shopee
│   │   ├── session.py    # Quản lý cookie session với CloakBrowser
│   │   └── client.py     # API client gọi /api/v4/
│   ├── db/
│   │   ├── models.py     # SQLAlchemy models + TimescaleDB setup
│   │   └── repository.py # CRUD + change detection
│   ├── orchestrator.py   # Logic crawl chính
│   └── cli.py            # Typer CLI
├── docker-compose.yml    # Postgres + MinIO + Redis
├── .env.example
└── requirements.txt
```

## Lưu ý quan trọng

### Về tần suất crawl

- **Đừng crawl quá thường xuyên.** 4 lần/ngày là đủ cho price tracking.
- Random `REQUEST_DELAY_MIN` và `MAX` (2-5s) đã được tích hợp sẵn.
- `MAX_CONCURRENT_SHOPS=3`: chạy song song 3 shop, đừng tăng cao hơn nếu không có nhiều proxy.

### Về proxy

- **Local test** không cần proxy, nhưng IP có thể bị throttle sau vài chục lần crawl.
- **Production** PHẢI dùng proxy VN (residential). Khuyến nghị: ProxyEmpire, Bright Data, IPRoyal.
- Mỗi shop nên dùng 1 proxy riêng (cấu hình trong session.py).

### Về cookie

- Cookie từ CloakBrowser tự refresh sau 60 phút.
- Nếu API trả 403 nhiều lần, cookie có thể đã bị flag — `session.invalidate()` tự xử lý.

### Về thay đổi API Shopee

- Shopee có thể đổi endpoint hoặc header bất cứ lúc nào.
- Test định kỳ: `python -m src.cli crawl <some_shop> --max-pages 1`
- Khi gãy: kiểm tra response trực tiếp bằng browser DevTools (Network tab), tìm `/api/v4/` để biết format mới.

## Bước tiếp theo

Module này chỉ là Shopee. Để có hệ thống hoàn chỉnh, bạn còn cần:

1. **Lazada/Tiki scrapers** — tương tự nhưng API khác
2. **Image downloader → MinIO** — tải ảnh sản phẩm về để backup
3. **AI Extractor** — fallback dùng Claude khi API đổi cấu trúc
4. **Daily Report Generator** — Claude phân tích price changes và sinh báo cáo
5. **Dashboard** — Streamlit hoặc Next.js
6. **Alert system** — Telegram bot báo biến động lớn
