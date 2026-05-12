"""Main page Streamlit — Home / Overview.

Chạy: `python -m src.cli dashboard` (hoặc `streamlit run src/dashboard/app.py`).
"""
from __future__ import annotations

import streamlit as st

from src.dashboard.db_helpers import get_overview_stats, get_recent_jobs


st.set_page_config(
    page_title="Shopee Competitor Intel",
    page_icon="🛒",
    layout="wide",
)

st.title("🛒 Shopee Competitor Intel")
st.caption("Dashboard local — research đối thủ on-demand")

stats = get_overview_stats()

# 4 metric cards
c1, c2, c3, c4 = st.columns(4)
c1.metric("Đối thủ", stats["n_competitors"])
c2.metric("Shop đã crawl", stats["n_shops"])
c3.metric("SP active", f"{stats['n_products']:,}")
c4.metric("Snapshots", f"{stats['n_snapshots']:,}")

st.divider()

# Jobs summary
st.subheader("📋 Crawl jobs gần đây")
df_jobs = get_recent_jobs(limit=10)
if df_jobs.empty:
    st.info("Chưa có crawl job nào. Vào trang **Research** để bắt đầu.")
else:
    st.dataframe(
        df_jobs[["ID", "Username", "Status", "Started", "Duration (s)", "Products", "New", "Changed"]],
        use_container_width=True, hide_index=True,
    )

st.divider()

with st.expander("ℹ️ Hướng dẫn sử dụng"):
    st.markdown("""
    **Sidebar bên trái có 4 trang:**

    1. **🔍 Research** — Gõ keyword hoặc tên shop → bot crawl → hiện báo cáo
    2. **📋 History** — Xem chi tiết các lần crawl
    3. **🏆 Top Products** — Cross-shop ranking, filter theo shop/sort
    4. **🔥 Flash Sales** — SP đang giảm giá / mới hạ giá

    **Lưu ý:**
    - Lần đầu dùng cần `python -m src.cli login` trong terminal để login account Shopee phụ
    - Mỗi crawl mất 3-15 phút tùy số shop/SP. Bot tự chạy trong background, bạn có thể chuyển trang khác.
    """)
