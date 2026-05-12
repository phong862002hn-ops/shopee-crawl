"""Flash Sales page — SP đang giảm + recent price drops."""
from __future__ import annotations

import streamlit as st

from src.dashboard.db_helpers import get_flash_sales, get_recent_price_drops


st.set_page_config(page_title="Flash Sales", page_icon="🔥", layout="wide")
st.title("🔥 Flash Sales")
st.caption("SP đang giảm giá (latest snapshot) + giá giảm mới gần đây (so với snapshot trước).")


tab1, tab2 = st.tabs(["⚡ Đang giảm giá", "📉 Vừa giảm giá"])

with tab1:
    threshold = st.slider("Threshold % giảm", 5, 80, 20, step=5)
    df = get_flash_sales(threshold=threshold, limit=100)
    if df.empty:
        st.info(f"Không có SP nào giảm ≥ {threshold}%.")
    else:
        st.metric("SP đang giảm", len(df))
        st.dataframe(
            df.drop(columns=["Image", "Item ID"], errors="ignore"),
            use_container_width=True, hide_index=True,
            column_config={
                "Giá": st.column_config.NumberColumn(format="%d ₫"),
                "Giá gốc": st.column_config.NumberColumn(format="%d ₫"),
                "% giảm": st.column_config.NumberColumn(format="%d%%"),
                "Đã bán": st.column_config.NumberColumn(format="%d"),
                "Rating": st.column_config.NumberColumn(format="%.2f"),
            },
        )

with tab2:
    st.markdown("So sánh 2 snapshot mới nhất của mỗi SP. Chỉ có data khi crawl ≥ 2 lần.")
    min_drop = st.slider("Min % drop", 1, 50, 5)
    df = get_recent_price_drops(min_drop_pct=min_drop)
    if df.empty:
        st.info("Chưa phát hiện giá giảm. Crawl lại sau một thời gian để so sánh.")
    else:
        st.metric("SP giảm giá", len(df))
        st.dataframe(
            df, use_container_width=True, hide_index=True,
            column_config={
                "Giá cũ": st.column_config.NumberColumn(format="%d ₫"),
                "Giá mới": st.column_config.NumberColumn(format="%d ₫"),
                "% giảm": st.column_config.NumberColumn(format="%d%%"),
            },
        )
