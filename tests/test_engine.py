import sys
from pathlib import Path

import polars as pl
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import framesense as fs

DF = """import polars as pl
import altair as alt
df=pl.DataFrame({"region":["West"], "price":[10.0], "qty":[5]})
"""
BASE = ["region", "price", "qty"]


def cols(source, **params):
    return [
        name for name, _ in fs.respond(dict(source=source, **params)).get("columns", [])
    ]


@pytest.mark.parametrize(
    "expression",
    [
        "df['",
        'df.select("',
        "df.select(pl.col('pr",
        "df.select(pl.col(",
        "df.sort(['",
        "df.rename({'",
        "df.drop('",
        "df.group_by('",
        "df.filter((pl.col('price')>0) & (pl.col('",
        "df.filter(pl.col('",
        "df.with_columns(revenue=pl.col('price'), tax=pl.col('",
        "df.group_by('region').agg(total=pl.col('",
        "df.plot.bar(x='",
        "df.plot.point(color='",
        "df.plot.bar(x='region',tooltip=['",
        "alt.Chart(df).mark_bar().encode(y='",
        "alt.Chart(data=df).mark_line().encode(y=alt.Y('mean(",
        "alt.Chart(df).encode(alt.Color('",
        "chart=alt.Chart(df).mark_point()\nchart.encode(tooltip=[alt.Tooltip('",
        "from polars import col as c\ndf.filter(c('",
        "df.with_columns(pl.col('qty').sum().over('",
        "def report():\n    return df.select('",
        "df.select('region', pl.col(",
    ],
)
def test_positions(expression):
    assert cols(DF + expression) == BASE


@pytest.mark.parametrize(
    "expression",
    [
        "df.filter(pl.col('region')=='",
        "df.select(pl.lit('",
        "print('",
        "df.rename({'price':'",
        "df.with_columns(pl.col('price').alias('",
        "df.plot.bar(title='",
        "alt.Chart(df).encode(x=alt.X('region',title='",
        "df.write_csv('",
        "df.join(df,how='",
        "pl.col('",
        "# df.select('",
    ],
)
def test_non_column(expression):
    assert cols(DF + expression) == []


def test_schema_agrees_with_polars():
    data = pl.DataFrame({"region": ["West"], "price": [10.0], "qty": [5]})
    expected = (
        data.lazy()
        .filter(pl.col("qty") > 0)
        .with_columns(revenue=pl.col("qty") * pl.col("price"))
        .group_by("region")
        .agg(total=pl.col("revenue").sum(), n=pl.len())
        .sort("total")
        .rename({"region": "market"})
        .drop("n")
        .collect_schema()
    )
    source = (
        DF
        + """df = (df.lazy().filter(pl.col("qty")>0)
    .with_columns(revenue=pl.col("qty")*pl.col("price")))
summary = (
    df.group_by("region")
    .agg(total=pl.col("revenue").sum(),n=pl.len())
    .sort("total")
    .rename({"region":"market"}).drop("n")
    .collect()
)
summary.plot.bar(x="market:N", y="sum(to"""
    )
    result = fs.complete({"source": source})
    assert result["columns"] == [[k, str(v)] for k, v in expected.items()]
    assert result["prefix"] == "to"


def test_selector_and_when():
    assert cols(
        DF
        + """import polars.selectors as cs
df.select(cs.numeric().name.suffix("_n")).select('"""
    ) == ["price_n", "qty_n"]
    assert cols(
        DF
        + "df.select(pl.when(pl.col('qty')>1).then(1).otherwise(0).alias('flag')).select('"
    ) == ["flag"]


def test_join():
    source = DF + "right=pl.DataFrame({'key':[1],'price':[2]})\n"
    assert cols(source + "df.join(right,left_on='") == BASE
    assert cols(source + "df.join(right,left_on='qty',right_on='") == ["key", "price"]
    assert cols(
        source + "df.join(right,left_on='qty',right_on='key').select('"
    ) == BASE + ["price_right"]


def test_notebook():
    assert cols("df.select('", cells=[DF, "df=df.rename({'qty':'volume'})"]) == [
        "region",
        "price",
        "volume",
    ]
    assert cols(
        "df.with_columns(b=pl.col('a')*2).select('",
        cells=["df=unknown()"],
        live={"df": {"a": "Int64"}},
    ) == ["a", "b"]
    assert cols("df=unknown()\ndf.select('", live={"df": {"a": "Int64"}}) == []


def test_files(tmp_path, monkeypatch):
    path = tmp_path / "orders.parquet"
    pl.DataFrame({"region": ["West"], "amount": [1]}).write_parquet(path)
    (tmp_path / "orders.tsv").write_text("id\tamount\n1\t2\n")
    (tmp_path / "orders.csv").write_text('skip\n"first,last",amount\n1,2\n')

    def forbidden(*args, **kwargs):
        pytest.fail("data processing was triggered")

    for reader in ["read_csv", "read_parquet", "scan_csv"]:
        monkeypatch.setattr(pl, reader, forbidden)
    monkeypatch.setattr(pl.LazyFrame, "collect", forbidden)

    def check(expr, **kw):
        return cols(
            "from pathlib import Path\nDATA=Path('.')\n" + expr + ".select('",
            base=str(tmp_path),
            root=str(tmp_path),
            **kw,
        )

    for mode in ["read", "scan"]:
        assert check(f"pl.{mode}_parquet(DATA/'orders.parquet').select(pl.all())") == [
            "region",
            "amount",
        ]
        assert check(f"pl.{mode}_csv('orders.tsv', separator='\\t')") == [
            "id",
            "amount",
        ]
    assert check("pl.read_csv('orders.csv',skip_rows=1)") == ["first,last", "amount"]
    assert check("pl.read_csv('orders.tsv', separator='\\t',has_header=False)") == [
        "column_1",
        "column_2",
    ]
    assert check("pl.read_csv('orders.tsv')", files=False) == []
    assert check("pl.read_csv('https://example.org/data')") == []
    assert check("pl.read_parquet('orders.parquet')", files=False) == []
    sub = tmp_path / "inner"
    sub.mkdir()
    (sub / "link.csv").symlink_to(tmp_path / "orders.csv")
    assert not cols("pl.read_csv('link.csv').select('", base=str(sub), root=str(sub))


def test_writes_are_never_called(tmp_path, monkeypatch):
    target = tmp_path / "protected.csv"
    target.write_text("precious")
    write = f"open({str(target)!r},'w').write('overwritten')"

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected method invoked")

    monkeypatch.setattr(pl.LazyFrame, "sink_csv", forbidden)
    monkeypatch.setattr(pl.DataFrame, "write_csv", forbidden)
    source = (
        DF
        + f"""{write}
df.write_csv({str(target)!r})
df.lazy().sink_csv({str(target)!r})
unused = pl.read_csv('unrelated.csv')
df.select('"""
    )
    assert cols(source) == BASE
    for expr in [
        write,
        f"df.lazy().sink_csv({str(target)!r})",
        "df.pipe(danger)",
        "df.map_batches(lambda x: x)",
        f"df.select(pl.col({write}))",
        "__import__('os').system('false')",
        "df.select(pl.col('price').map_elements(danger))",
    ]:
        assert not cols(DF + f"out={expr}\nout.select('")
    assert target.read_text() == "precious"


def test_reassignments_and_selectors():
    assert (
        cols(
            DF
            + """import polars.selectors as cs
old=df
df=df.drop('price')
old.select(cs.by_name('"""
        )
        == BASE
    )
    assert cols(DF + "df.filter(region='") == []
    assert cols(
        DF + "df.with_columns(pl.col('qty').alias('units')).select('"
    ) == BASE + ["units"]


def test_example_csv():
    folder = str(Path(__file__).resolve().parents[1] / "examples")
    source = """import polars as pl
summary = (
    pl.scan_csv("sales.csv")
    .filter(pl.col("quantity") > 0)
    .with_columns(revenue=pl.col("price") * pl.col("quantity"))
    .group_by("region")
    .agg(total=pl.col("revenue").sum())
    .collect()
)
summary.plot.bar(x="region:N", y='"""
    assert cols(source, base=folder, root=folder) == ["region", "total"]


def test_header_budget(tmp_path):
    source = tmp_path / "data.csv"
    req = {"base": str(tmp_path), "root": str(tmp_path)}
    source.write_bytes(b"id,name\n" + b"\xff" * 120000)
    assert cols("pl.read_csv('data.csv').select('", **req) == ["id", "name"]
    source.write_bytes(b"x" * 70000 + b"\n")
    assert not cols("pl.read_csv('data.csv').select('", **req)
