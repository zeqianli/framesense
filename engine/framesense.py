"""Column completion worker. Document syntax is data, never executable Python."""

import ast
import csv
import io
import json
import operator
import re
import sys
import tokenize
from functools import lru_cache
from pathlib import Path

import polars as pl
from polars.lazyframe.group_by import LazyGroupBy

MARK = "__framesense_cursor_59db__"
CLOSE = {"(": ")", "[": "]", "{": "}"}


def cursor_tree(source, quoted=True):
    # Parse only the prefix. Closing real tokens avoids counting brackets in strings/comments.
    match = re.search(r"""(['"])((?:[^'"\\\n]|\\.)*)$""", source)
    if not quoted:
        match = None
    prefix = match[2] if match else ""
    quote = match[1] if match else ""
    code = (source[: match.start()] if match else source) + repr(MARK)
    stack = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(code).readline):
            if token.type != tokenize.OP:
                continue
            if token.string in CLOSE:
                stack.append(CLOSE[token.string])
            elif token.string in CLOSE.values():
                stack.pop()
    except tokenize.TokenError:
        pass
    code += "".join(reversed(stack))
    try:
        tree = ast.parse(code)
    except SyntaxError:
        if match:
            return cursor_tree(source, quoted=False)
        # A dictionary key in rename({...}) still needs a value.
        if not stack or stack[-1] != "}":
            raise
        tree = ast.parse(code[: -len(stack)] + ": None" + code[-len(stack) :])
    parents = {
        child: obj for obj in ast.walk(tree) for child in ast.iter_child_nodes(obj)
    }
    cur = next(n for n in parents if isinstance(n, ast.Constant) and n.value == MARK)
    path = [cur]
    while path[-1] in parents:
        path.append(parents[path[-1]])
    return path, prefix, quote


@lru_cache(128)
def statements(cell):
    try:
        return ast.parse(cell).body
    except SyntaxError:
        return []


def names(words):
    return frozenset(words.split())


# Every dispatch target below belongs to the worker, never to an object from user code.
FRAME = names("""select select_seq with_columns with_columns_seq group_by filter sort drop rename
    join join_asof explode unnest unpivot with_row_index unique drop_nulls drop_nans
    head tail slice reverse fill_null fill_nan cast shift sum mean max min median std var
    null_count first last top_k bottom_k select_seq""")
EXPR = names("""alias sum min max mean median std var count len first last n_unique unique
    cast over filter sort sort_by round abs sqrt log exp pow diff shift fill_null fill_nan
    is_null is_not_null is_in is_between is_nan is_finite clip drop_nulls cum_sum cum_max
    cum_min rank rolling_mean rolling_sum rolling_max rolling_min dt str struct name list
    flatten explode mode quantile all any not_ reverse""")
NAMESPACE = {
    "dt": names(
        "year month day date hour minute second weekday week quarter truncate strftime"
    ),
    "str": names(
        "to_date to_datetime strptime contains starts_with ends_with to_uppercase to_lowercase strip_chars replace replace_all split len_chars"
    ),
    "struct": names("field"),
    "name": names("suffix prefix keep to_lowercase to_uppercase"),
    "list": names("first last len get sum mean min max"),
}
METHODS = FRAME | EXPR | names("agg when then otherwise").union(*NAMESPACE.values())
FUNCS = names("""col all exclude len first last sum min max mean median std var count n_unique
    when lit concat_str concat_list struct coalesce sum_horizontal min_horizontal max_horizontal
    any_horizontal all_horizontal duration date datetime concat""")
SELECTORS = names(
    "all by_name by_dtype numeric integer float string temporal boolean starts_with ends_with contains matches date datetime categorical"
)
DTYPES = {
    str(t): t
    for t in (
        pl.Int8,
        pl.Int16,
        pl.Int32,
        pl.Int64,
        pl.UInt8,
        pl.UInt16,
        pl.UInt32,
        pl.UInt64,
        pl.Float32,
        pl.Float64,
        pl.String,
        pl.Boolean,
        pl.Date,
        pl.Datetime,
        pl.Time,
        pl.Null,
        pl.Categorical,
    )
}
DTYPES["Utf8"] = pl.String
READERS = names("read_csv scan_csv read_parquet scan_parquet read_ipc scan_ipc")
OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.Gt: operator.gt,
    ast.LtE: operator.le,
    ast.GtE: operator.ge,
}
COLUMN_ARGS = names(
    "select select_seq with_columns with_columns_seq group_by sort drop rename explode unnest top_k bottom_k filter"
)
CHANNELS = names(
    "x y x2 y2 xError yError color fill stroke size shape opacity text tooltip detail row column facet order theta radius longitude latitude href url key strokeDash"
)
PLOTS = names(
    "bar point line area scatter hist rect tick circle boxplot rule text arc heatmap"
)


def empty(schema):
    return pl.LazyFrame(schema=schema)


@lru_cache(128)
def metadata(path, stamp, kind, opts):
    options = json.loads(opts)
    if kind == "parquet":
        # Use a local path so the native reader can seek directly to the footer.
        return pl.scan_parquet(path, glob=False).collect_schema()
    if kind == "ipc":
        return pl.read_ipc_schema(path)
    with path.open("rb") as f:
        # Bound even malformed quoted records. Never infer types by scanning the file.
        def header_lines():
            remaining = 65536
            while True:
                raw = f.readline(remaining + 1)
                if not raw:
                    return
                remaining -= len(raw)
                if remaining < 0:
                    raise ValueError("header exceeds 64 KiB")
                yield raw.decode("utf-8-sig")

        lines = header_lines()
        for _ in range(options.get("skip_lines", 0)):
            next(lines)
        comment = options.get("comment_prefix")
        rows = csv.reader(
            (line for line in lines if not comment or not line.startswith(comment)),
            delimiter=options.get("separator", ","),
            quotechar=options.get("quote_char", '"'),
            strict=True,
        )
        for _ in range(options.get("skip_rows", 0)):
            next(rows)
        fields = next(row for row in rows if row)
        if not options.get("has_header", True):
            fields = [f"column_{i + 1}" for i in range(len(fields))]
        return dict.fromkeys(fields, pl.Unknown)


class Resolver:
    def __init__(self, request, path):
        self.req = request
        self.bindings = {}
        self.memo = {}
        self.budget = 3000

        for cell in request.get("cells", []):
            self.index(statements(cell))
        for key, schema in request.get("live", {}).items():
            self.bindings[key] = (schema, None)
        for parent, child in zip(path[:0:-1], path[-2::-1]):
            body = getattr(parent, "body", None)
            if isinstance(body, list) and child in body:
                if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for arg in parent.args.args + parent.args.kwonlyargs:
                        self.bindings.pop(arg.arg, None)
                self.index(body[: body.index(child)])

    def index(self, body):
        for stmt in body:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                for item in stmt.names:
                    name = item.asname or item.name.split(".")[0]
                    full = (
                        f"{stmt.module}.{item.name}"
                        if isinstance(stmt, ast.ImportFrom)
                        else item.name
                    )
                    self.bindings[name] = (full, None)
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                # Capture just the names this RHS references, before reassignment.
                before = (
                    {
                        n.id: self.bindings[n.id]
                        for n in ast.walk(stmt.value)
                        if isinstance(n, ast.Name) and n.id in self.bindings
                    }
                    if stmt.value
                    else {}
                )
                for target in (
                    stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                ):
                    if isinstance(target, ast.Name):
                        self.bindings[target.id] = (stmt.value, before)
            elif isinstance(
                stmt, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)
            ):
                self.bindings[stmt.name] = (None, None)

    def symbol(self, node, env):
        if isinstance(node, ast.Name):
            ref = env.get(
                node.id, ({"pl": "polars", "alt": "altair"}.get(node.id), None)
            )[0]
            return ref if isinstance(ref, str) else ""
        if isinstance(node, ast.Attribute):
            return self.symbol(node.value, env) + "." + node.attr
        return ""

    def reader(self, kind, args, kw):
        if "schema" in kw and kind == "csv" and isinstance(kw["schema"], dict):
            schema = kw["schema"].copy()
        else:
            if not self.req.get("files", True):
                raise ValueError()
            source = args[0] if args else kw["source"]
            if not isinstance(source, (str, Path)):
                raise ValueError("expected local path")
            source = str(source)
            if "://" in source or source.startswith(("//", "\\\\")):
                raise ValueError()
            base = Path(self.req["base"])
            path = (base / source).resolve(strict=True)
            if not self.req.get("external") and not path.is_relative_to(
                Path(self.req["root"]).resolve()
            ):
                raise ValueError()
            if not path.is_file():
                raise ValueError()
            stat = path.stat()
            opts = {
                k: v
                for k, v in kw.items()
                if k
                in (
                    "separator",
                    "quote_char",
                    "skip_rows",
                    "skip_lines",
                    "comment_prefix",
                    "has_header",
                )
            }
            schema = dict(
                metadata(path, (stat.st_mtime_ns, stat.st_size), kind, json.dumps(opts))
            )
        if kw.get("columns") is not None:
            keys = list(schema)
            schema = {
                k: schema[k]
                for c in kw["columns"]
                for k in [keys[c] if isinstance(c, int) else c]
            }
        if kw.get("new_columns"):
            renames = dict(zip(schema, kw["new_columns"]))
            schema = {renames.get(k, k): v for k, v in schema.items()}
        if isinstance(kw.get("schema_overrides"), dict):
            schema.update(kw["schema_overrides"])
        if kw.get("row_index_name"):
            schema = {kw["row_index_name"]: pl.UInt32, **schema}
        if kw.get("include_file_paths"):
            schema[kw["include_file_paths"]] = pl.String
        return empty(schema)

    def value(self, node, env):
        self.budget -= 1
        if self.budget < 0:
            raise ValueError()
        val = lambda n: self.value(n, env)
        if isinstance(node, ast.Constant) and type(node.value) in (
            str,
            int,
            float,
            bool,
            type(None),
        ):
            return node.value
        if isinstance(node, ast.Name):
            ref, scope = env[node.id]
            if isinstance(ref, dict):
                return empty({k: DTYPES.get(v, pl.Unknown) for k, v in ref.items()})
            if isinstance(ref, ast.AST):
                if ref not in self.memo:
                    self.memo[ref] = self.value(ref, scope)
                return self.memo[ref]
        if isinstance(node, (ast.List, ast.Tuple)):
            return [val(x) for x in node.elts]
        if isinstance(node, ast.Dict):
            return {val(k): val(v) for k, v in zip(node.keys, node.values)}
        if isinstance(node, ast.UnaryOp):
            return {ast.USub: operator.neg, ast.Invert: operator.invert}[type(node.op)](
                val(node.operand)
            )
        if isinstance(node, (ast.BinOp, ast.Compare)):
            left = val(node.left)
            if isinstance(node, ast.Compare):
                (op,) = node.ops
                right = val(node.comparators[0])
            else:
                op, right = node.op, val(node.right)
            if isinstance(left, pl.Expr) or isinstance(right, pl.Expr):
                return OPS[type(op)](left, right)
            if isinstance(left, Path) and isinstance(op, ast.Div):
                return left / right
            if (
                isinstance(op, ast.Add)
                and type(left) == type(right)
                and type(left) in (str, list)
                and len(left) + len(right) < 65536
            ):
                return left + right
        symbol = self.symbol(node, env)
        if symbol.startswith("polars.") and symbol[7:] in DTYPES:
            return DTYPES[symbol[7:]]
        if isinstance(node, ast.Call):
            return self.call(node, env)
        raise ValueError("unsupported syntax")

    def call(self, node, env):
        symbol = self.symbol(node.func, env)
        method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        obj = node.func.value if method else None
        if symbol in ("polars.DataFrame", "polars.LazyFrame"):
            options = {k.arg: k.value for k in node.keywords}
            if "schema" in options:
                return empty(self.value(options["schema"], env))
            data = node.args[0] if node.args else options["data"]
            if isinstance(data, ast.Dict):
                # Only inspect keys and individual scalar literals. Never build a frame from rows.
                schema = {}
                for key, v in zip(data.keys, data.values):
                    first = (
                        v.elts[0]
                        if isinstance(v, (ast.List, ast.Tuple)) and v.elts
                        else v
                    )
                    dtype = (
                        {
                            int: pl.Int64,
                            float: pl.Float64,
                            str: pl.String,
                            bool: pl.Boolean,
                        }.get(type(first.value))
                        if isinstance(first, ast.Constant)
                        else None
                    )
                    schema[self.value(key, env)] = dtype or pl.Unknown
                return empty(schema)
            return empty(dict.fromkeys(self.value(data, env).keys(), pl.Unknown))
        if symbol == "altair.Chart":
            return self.value(
                node.args[0]
                if node.args
                else next(k.value for k in node.keywords if k.arg == "data"),
                env,
            )
        # These operations do not alter column names. Never invoke collect/fetch.
        if (
            method
            in (
                "lazy",
                "collect",
                "rechunk",
                "sample",
                "clone",
                "cache",
                "fetch",
                "to_pandas",
                "to_arrow",
                "encode",
                "properties",
                "interactive",
            )
            or method.startswith("mark_")
            and method[5:] in PLOTS
        ):
            frame = self.value(obj, env)
            if isinstance(frame, pl.LazyFrame):
                return frame
            raise ValueError()
        allowed_symbol = (
            symbol == "pathlib.Path"
            or symbol.startswith("polars.")
            and symbol[7:] in READERS | FUNCS
            or symbol.startswith("polars.selectors.")
            and method in SELECTORS
        )
        if not allowed_symbol and method not in METHODS:
            raise ValueError("unregistered call")
        if any(k.arg is None for k in node.keywords):
            raise ValueError()
        args = [self.value(n, env) for n in node.args]
        kw = {k.arg: self.value(k.value, env) for k in node.keywords}
        if symbol == "pathlib.Path":
            return Path(*args)
        if symbol.startswith("polars."):
            name = symbol[7:]
            if name in READERS:
                return self.reader(name.split("_")[1], args, kw)
            if name in FUNCS:
                if name == "concat" and not all(
                    isinstance(x, (pl.Expr, pl.LazyFrame)) for x in args[0]
                ):
                    raise ValueError()
                return getattr(pl, name)(*args, **kw)
            if name.startswith("selectors.") and name[10:] in SELECTORS:
                return getattr(pl.selectors, name[10:])(*args, **kw)
        if isinstance(obj, ast.Attribute) and method in NAMESPACE.get(obj.attr, ()):
            expr = self.value(obj.value, env)
            if isinstance(expr, pl.Expr):
                return getattr(getattr(expr, obj.attr), method)(*args, **kw)
        receiver = self.value(obj, env)
        if isinstance(receiver, pl.LazyFrame) and method in FRAME:
            return getattr(receiver, method)(*args, **kw)
        if isinstance(receiver, pl.Expr) and method in EXPR:
            return getattr(receiver, method)(*args, **kw)
        if method == "agg" and isinstance(receiver, LazyGroupBy):
            return receiver.agg(*args, **kw)
        if method in ("when", "then", "otherwise") and type(receiver).__name__ in (
            "When",
            "Then",
            "ChainedWhen",
            "ChainedThen",
        ):
            return getattr(receiver, method)(*args, **kw)
        raise ValueError("unregistered call")

    def target(self, path):
        # Ascend through expression wrappers to the frame that supplies their input.
        column = chart = False
        env = self.bindings
        for i, n in enumerate(path[1:], 1):
            child = path[i - 1]
            if isinstance(n, (ast.List, ast.Tuple, ast.keyword, ast.Starred)):
                continue
            if isinstance(n, ast.Set) or (isinstance(n, ast.Dict) and child in n.keys):
                continue
            if isinstance(n, ast.Subscript) and child is n.slice:
                return n.value, False
            if isinstance(n, (ast.BinOp, ast.Compare, ast.UnaryOp, ast.BoolOp)):
                if column:
                    continue
                break
            if not isinstance(n, ast.Call):
                break
            key = child.arg if isinstance(child, ast.keyword) else None
            symbol = self.symbol(n.func, env)
            if symbol == "polars.selectors.by_name":
                column = True
                continue
            if symbol.startswith("polars.") and symbol[7:] in FUNCS - {
                "lit",
                "len",
                "duration",
                "date",
                "datetime",
                "concat",
            }:
                column = True
                continue
            if symbol.startswith("altair.") and symbol[7:].lower() in {
                c.lower() for c in CHANNELS
            }:
                if key not in (None, "field", "shorthand"):
                    break
                chart = True
                continue
            if not isinstance(n.func, ast.Attribute):
                break
            obj, method = n.func.value, n.func.attr
            if (
                method in PLOTS
                and isinstance(obj, ast.Attribute)
                and obj.attr == "plot"
            ):
                if key in CHANNELS or key is None or chart:
                    return obj.value, True
                break
            if method == "encode" and (key in CHANNELS or chart):
                return obj, True
            if (
                method == "agg"
                and isinstance(obj, ast.Call)
                and isinstance(obj.func, ast.Attribute)
                and obj.func.attr == "group_by"
            ):
                return obj.func.value, False
            if method in ("join", "join_asof"):
                if key == "right_on":
                    return n.args[0] if n.args else next(
                        k.value for k in n.keywords if k.arg == "other"
                    ), False
                if key in ("left_on", "on", "by", "by_left") or (
                    key is None and child in n.args[1:]
                ):
                    return obj, False
                if key == "by_right":
                    return n.args[0], False
                break
            if method in ("over", "sort_by", "exclude", "then", "otherwise", "when"):
                column = True
                continue
            if method in FRAME:
                positional = method in COLUMN_ARGS and key is None
                named_expr = (
                    method
                    in (
                        "select",
                        "select_seq",
                        "with_columns",
                        "with_columns_seq",
                        "group_by",
                    )
                    and key != "maintain_order"
                )
                if (
                    column
                    or positional
                    or named_expr
                    or key in ("subset", "by", "index", "on")
                ):
                    return obj, False
                break
            if not column:
                break
        raise ValueError("no column context")


def complete(req):
    path, prefix, quote = cursor_tree(req["source"])
    resolver = Resolver(req, path)
    target, chart = resolver.target(path)
    if chart:
        prefix = re.sub(r"^[a-zA-Z_]+\(", "", prefix)
        if ":" in prefix:
            return {}
    frame = resolver.value(target, resolver.bindings)
    if not isinstance(frame, pl.LazyFrame):
        return {}
    schema = frame.collect_schema()
    return {
        "prefix": prefix,
        "quote": quote,
        "chart": chart,
        "columns": [[k, str(v) if v != pl.Null else ""] for k, v in schema.items()],
    }


def respond(req):
    try:
        return complete(req)
    except Exception:  # noqa: BLE001 - isolate malformed requests in the persistent worker
        # An unsupported node, unreadable source or incomplete expression fails closed.
        return {}


if __name__ == "__main__":
    for line in sys.stdin:
        request = json.loads(line)
        print(json.dumps({"id": request["id"], **respond(request)}), flush=True)
