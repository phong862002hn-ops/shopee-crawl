"""Top Products page — cross-shop ranking + filter + price chart."""
from __future__ import annotations

import plotly.express as px
import streamlit as st

from src.dashboard.db_helpers import (
    get_all_shops, get_top_products, get_price_history,
)


st.set_page_config(page_title="Top Products", page_icon="🏆", layout="wide")
st.title("🏆 Top Products")
st.caption("Ranking SP cross-shop từ data đã crawl.")


# Filter shop
df_shops = get_all_shops()
shop_options = ["(Tất cả)"] + [
    f"@{r['Username']} — {r['Name']}" for _, r in df_shops.iterrows()
]
selected = st.multiselect("Lọc theo shop", shop_options, default=["(Tất cả)"])

shop_ids: list[int] | None = None
if "(Tất cả)" not in selected and selected:
    usernames = [s.split(" — ")[0].lstrip("@") for s in selected]
    shop_ids = df_shops[df_shops["Username"].isin(usernames)]["Shop ID"].tolist()

c1, c2 = st.columns(2)
sort_by = c1.selectbox(
    "Sort by",
    ["sold", "discount", "price_low", "price_high"],
    format_func=lambda x: {
        "sold": "Đã bán (nhiều nhất)",
        "discount": "% giảm (nhiều nhất)",
        "price_low": "Giá thấp nhất",
        "price_high": "Giá cao nhất",
    }[x],
)
limit = c2.slider("Số SP hiển thị", 10, 200, 50)

df = get_top_products(shop_ids=shop_ids, sort_by=sort_by, limit=limit)

if df.empty:
    st.info("Chưa có data — hãy crawl trước qua trang **Research**.")
else:
    st.metric("Số SP", len(df))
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

    # Price distribution chart
    st.divider()
    st.subheader("📊 Phân bố giá")
    fig = px.histogram(
        df, x="Giá", color="Shop", marginal="box",
        title="Histogram giá hiện tại",
    )
    st.plotly_chart(fig, use_container_width=True)

    # Sold vs Discount scatter
    st.subheader("Đã bán vs % giảm")
    fig2 = px.scatter(
        df, x="% giảm", y="Đã bán", color="Shop",
        hover_data=["Tên SP", "Giá"],
        title="Mối quan hệ giảm giá ↔ số bán",
    )
    st.plotly_chart(fig2, use_container_width=True)

    # Drill-down: select 1 SP để xem price history chart
    st.divider()
    st.subheader("📈 Lịch sử giá 1 SP")
    st.caption("Chỉ có data nếu SP đã được crawl ≥ 2 lần.")
    if len(df) > 0:
        # Build readable label
        df["_label"] = df.apply(
            lambda r: f"{r['Shop']}: {r['Tên SP'][:60]}", axis=1,
        )
        labels = df["_label"].tolist()
        selected_label = st.selectbox("Chọn SP", labels)
        if selected_label:
            row = df[df["_label"] == selected_label].iloc[0]
            history = get_price_history(
                # Lookup shop_id from shop username
                shop_id=df_shops[df_shops["Username"] == row["Shop"].lstrip("@")]["Shop ID"].iloc[0]
                if not df_shops[df_shops["Username"] == row["Shop"].lstrip("@")].empty else 0,
                item_id=row["Item ID"],
            )
            if history.empty or len(history) < 2:
                st.info("SP này mới crawl 1 lần, chưa có chart price history.")
            else:
                fig3 = px.line(
                    history, x="Time", y="Giá",
                    title=f"Giá theo thời gian — {row['Tên SP'][:80]}",
                    markers=True,
                )
                st.plotly_chart(fig3, use_container_width=True)
                st.dataframe(history, use_container_width=True, hide_index=True)
