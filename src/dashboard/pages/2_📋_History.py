"""History page — list crawl jobs + filter."""
from __future__ import annotations

import streamlit as st

from src.dashboard.db_helpers import get_recent_jobs, get_all_shops


st.set_page_config(page_title="History", page_icon="📋", layout="wide")
st.title("📋 Lịch sử crawl")

tab1, tab2 = st.tabs(["Crawl jobs", "Shops đã add"])

with tab1:
    limit = st.slider("Số job hiển thị", 10, 200, 50)
    df = get_recent_jobs(limit=limit)
    if df.empty:
        st.info("Chưa có crawl nào.")
    else:
        # Filter by status
        statuses = st.multiselect(
            "Filter status", df["Status"].unique().tolist(),
            default=df["Status"].unique().tolist(),
        )
        df_filtered = df[df["Status"].isin(statuses)]
        st.metric("Tổng", len(df_filtered))
        st.dataframe(df_filtered, use_container_width=True, hide_index=True)

with tab2:
    df_shops = get_all_shops()
    if df_shops.empty:
        st.info("Chưa có shop nào trong DB.")
    else:
        st.metric("Tổng shop", len(df_shops))
        st.dataframe(
            df_shops, use_container_width=True, hide_index=True,
            column_config={
                "Followers": st.column_config.NumberColumn(format="%d"),
                "Total items (Shopee)": st.column_config.NumberColumn(format="%d"),
                "Crawled products": st.column_config.NumberColumn(format="%d"),
            },
        )
