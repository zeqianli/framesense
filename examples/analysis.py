"""Open this file and invoke completion inside any field string."""

from pathlib import Path

import altair as alt
import polars as pl

sales = pl.scan_csv(Path("sales.csv"))
summary = (
    sales.filter(pl.col("quantity") > 0)
    .with_columns(revenue=pl.col("price") * pl.col("quantity"))
    .group_by("region")
    .agg(total=pl.col("revenue").sum(), orders=pl.len())
    .collect()
)

bar = summary.plot.bar(x="region:N", y="total:Q", color="region:N")
chart = (
    alt.Chart(summary)
    .mark_point()
    .encode(x=alt.X("orders:Q"), y=alt.Y("total:Q"), tooltip=["region:N"])
)
