"""Research page — trigger crawl + monitor progress + show summary."""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import streamlit as st

from src.dashboard.db_helpers import (
    get_top_products, get_flash_sales, get_recent_price_drops,
    get_recent_jobs,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
PYTHON_BIN = PROJECT_ROOT / ".venv" / "bin" / "python"


st.set_page_config(page_title="Research", page_icon="🔍", layout="wide")
st.title("🔍 Research")
st.caption("Gõ keyword hoặc tên shop → bot crawl → báo cáo tự động.")


def _spawn_crawl(args: list[str]) -> subprocess.Popen:
    """Spawn subprocess chạy CLI command. Trả Popen object."""
    cmd = [str(PYTHON_BIN), "-m", "src.cli", *args]
    return subprocess.Popen(
        cmd, cwd=str(PROJECT_ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )


def _render_results(shop_filter: list[int] | None = None):
    """Render 3 bảng summary (top SP, flash sale, price drops)."""
    st.subheader("🏆 Top SP bán chạy")
    df = get_top_products(shop_ids=shop_filter, sort_by="sold", limit=20)
    if df.empty:
        st.info("Chưa có data.")
    else:
        st.dataframe(
            df[["Shop", "Tên SP", "Giá", "Giá gốc", "% giảm", "Đã bán", "Rating", "Còn hàng"]],
            use_container_width=True, hide_index=True,
            column_config={
                "Giá": st.column_config.NumberColumn(format="%d ₫"),
                "Giá gốc": st.column_config.NumberColumn(format="%d ₫"),
                "% giảm": st.column_config.NumberColumn(format="%d%%"),
                "Đã bán": st.column_config.NumberColumn(format="%d"),
                "Rating": st.column_config.NumberColumn(format="%.2f"),
            },
        )

    st.subheader("🔥 Đang giảm giá nhiều")
    df_sale = get_flash_sales(threshold=20, limit=20)
    if df_sale.empty:
        st.info("Không có SP nào giảm >= 20%.")
    else:
        st.dataframe(
            df_sale[["Shop", "Tên SP", "Giá", "Giá gốc", "% giảm", "Đã bán", "Rating"]],
            use_container_width=True, hide_index=True,
            column_config={
                "Giá": st.column_config.NumberColumn(format="%d ₫"),
                "Giá gốc": st.column_config.NumberColumn(format="%d ₫"),
                "% giảm": st.column_config.NumberColumn(format="%d%%"),
            },
        )

    st.subheader("📉 Giá giảm gần đây")
    df_drop = get_recent_price_drops(min_drop_pct=5)
    if df_drop.empty:
        st.caption("Chưa phát hiện SP giảm giá (cần crawl ≥ 2 lần để so sánh).")
    else:
        st.dataframe(
            df_drop, use_container_width=True, hide_index=True,
            column_config={
                "Giá cũ": st.column_config.NumberColumn(format="%d ₫"),
                "Giá mới": st.column_config.NumberColumn(format="%d ₫"),
                "% giảm": st.column_config.NumberColumn(format="%d%%"),
            },
        )


# ============================================================
# Crawl trigger UI
# ============================================================

# Init session state
if "crawl_proc" not in st.session_state:
    st.session_state.crawl_proc = None
    st.session_state.crawl_started_at = None
    st.session_state.crawl_label = None
    st.session_state.last_crawl_done_at = None

# Nếu có process đang chạy, hiện progress
proc: subprocess.Popen | None = st.session_state.crawl_proc

if proc is not None:
    rc = proc.poll()
    if rc is None:
        # Still running
        elapsed = (datetime.utcnow() - st.session_state.crawl_started_at).total_seconds()
        st.info(f"⏳ **{st.session_state.crawl_label}** — đang crawl... ({elapsed:.0f}s elapsed)")

        # Auto-fetch latest progress from CrawlJob table
        jobs = get_recent_jobs(limit=5)
        if not jobs.empty:
            st.caption("Crawl jobs trong 5 phút qua:")
            st.dataframe(
                jobs[["ID", "Username", "Status", "Duration (s)", "Products", "New", "Changed"]],
                use_container_width=True, hide_index=True,
            )

        if st.button("🛑 Stop crawl"):
            proc.terminate()
            time.sleep(1)
            if proc.poll() is None:
                proc.kill()
            st.session_state.crawl_proc = None
            st.session_state.crawl_started_at = None
            st.warning("Đã dừng crawl.")
            st.rerun()

        # Auto refresh sau 3s
        time.sleep(3)
        st.rerun()
    else:
        # Done
        st.session_state.crawl_proc = None
        st.session_state.last_crawl_done_at = datetime.utcnow()
        elapsed = (st.session_state.last_crawl_done_at - st.session_state.crawl_started_at).total_seconds()
        if rc == 0:
            st.success(f"✅ **{st.session_state.crawl_label}** xong trong {elapsed:.0f}s")
        else:
            st.error(f"❌ Crawl failed (exit code {rc}) sau {elapsed:.0f}s")
            output = proc.stdout.read() if proc.stdout else ""
            with st.expander("Xem log lỗi"):
                st.code(output[-3000:])
        # Reset, không rerun để user vẫn thấy thông báo
else:
    # No crawl running — show input form
    tab1, tab2 = st.tabs(["🔤 Theo keyword", "🏪 Theo tên shop"])

    with tab1:
        st.markdown("Bot sẽ tìm top N shop bán keyword này, crawl mỗi shop M sản phẩm.")
        with st.form("keyword_form"):
            keyword = st.text_input("Keyword", placeholder="vd: áo thun nam, son môi, kem chống nắng...")
            c1, c2 = st.columns(2)
            top_shops = c1.slider("Số shop top", 1, 10, 3)
            products_per_shop = c2.slider("SP / shop", 5, 50, 10)
            est_min = (15 + top_shops * products_per_shop * 7) / 60  # rough estimate
            st.caption(f"⏱ Ước tính: ~{est_min:.0f} phút (15s discover + ~7s/SP)")
            submitted = st.form_submit_button("🚀 Start crawl", type="primary")

        if submitted and keyword.strip():
            args = ["crawl-keyword", keyword.strip(),
                    "--top-shops", str(top_shops),
                    "--products-per-shop", str(products_per_shop)]
            st.session_state.crawl_proc = _spawn_crawl(args)
            st.session_state.crawl_started_at = datetime.utcnow()
            st.session_state.crawl_label = f"Keyword '{keyword}' (top {top_shops} shops × {products_per_shop} SP)"
            st.rerun()

    with tab2:
        st.markdown("Crawl 1 shop cụ thể (đã biết username).")
        with st.form("shop_form"):
            username = st.text_input("Username", placeholder="vd: ver.dan, macarthur.men, wassup0.vn")
            max_products = st.slider("Số SP cần lấy", 5, 100, 20)
            est_min = max_products * 7 / 60
            st.caption(f"⏱ Ước tính: ~{est_min:.0f} phút")
            submitted2 = st.form_submit_button("🚀 Start crawl", type="primary")

        if submitted2 and username.strip():
            args = ["crawl-shop", username.strip(), "--max-products", str(max_products)]
            st.session_state.crawl_proc = _spawn_crawl(args)
            st.session_state.crawl_started_at = datetime.utcnow()
            st.session_state.crawl_label = f"Shop @{username} ({max_products} SP)"
            st.rerun()

st.divider()

# Latest results — always show
st.header("📊 Báo cáo data hiện có")
_render_results()
