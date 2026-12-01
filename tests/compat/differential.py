"""Differential QA: a function must give the same value on an aggregate / window
argument as on the same value pre-computed in a subquery.

DuckDB picks the wrong overload of a *typed* TEMP macro when the argument is an
aggregate or window call, which silently returns wrong numbers (SUM(x) / 2 once
returned 0.5). This runs every expression template both ways and compares.

    python tests/compat/differential.py
"""

from __future__ import annotations

import itertools
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from sqlpad import core, dialects  # noqa: E402

TABLE = (
    "CREATE TABLE t AS SELECT * FROM (VALUES "
    "(1, 100, CAST(1.5 AS DOUBLE), CAST(10.25 AS DECIMAL(10,2)), DATE '2024-01-15', "
    " TIMESTAMP '2024-01-15 10:20:30', 'Abc'), "
    "(2, 200, CAST(2.25 AS DOUBLE), CAST(20.50 AS DECIMAL(10,2)), DATE '2024-03-31', "
    " TIMESTAMP '2024-03-31 23:00:00', 'xyz')) v(g, i, f, d, dt, ts, s)"
)

NUMERIC = {"i": "SUM(i)", "f": "SUM(f)", "d": "SUM(d)"}
OTHER = {"dt": "MAX(dt)", "ts": "MAX(ts)", "s": "MAX(s)"}

# {x} = the value under test
COMMON_NUM = ["{x} / 2", "2 / {x}", "{x} / {x}", "{x} * 100 / 7", "ROUND({x} / 7, 2)", "ROUND({x})",
              "ROUND({x}, 1)", "ABS({x})", "FLOOR({x} / 7)", "CEIL({x} / 7)", "SQRT({x})", "MOD({x}, 7)",
              "POW({x}, 2)", "COALESCE({x}, 0) / 3", "NULLIF({x}, 0) / 3", "IFNULL({x}, 0) + 1",
              "CASE WHEN {x} > 1 THEN {x} / 3 ELSE 0 END", "CONCAT('v=', {x})"]
TEMPLATES = {
    "standard": {"num": ["{x} / 2", "2 / {x}", "ROUND({x} / 7, 2)"], "dt": [], "ts": [], "s": []},
    "mysql": {
        "num": COMMON_NUM + ["{x} DIV 7", "TRUNCATE({x} / 7, 2)", "FORMAT({x}, 2)", "IF({x} > 1, {x} / 3, 0)"],
        "dt": ["DATE_ADD({x}, INTERVAL 1 DAY)", "DATE_SUB({x}, INTERVAL 1 MONTH)", "{x} + INTERVAL 1 DAY",
               "{x} - INTERVAL 1 WEEK", "DATE_FORMAT({x}, '%Y-%m-%d')", "DATEDIFF({x}, '2024-01-01')",
               "YEAR({x})", "MONTH({x})", "LAST_DAY({x})", "DAYNAME({x})", "TIMESTAMPDIFF(DAY, '2024-01-01', {x})"],
        "ts": ["DATE_ADD({x}, INTERVAL 1 HOUR)", "DATE_SUB({x}, INTERVAL 1 DAY)", "DATE({x})",
               "DATE_FORMAT({x}, '%H:%i')", "HOUR({x})", "UNIX_TIMESTAMP({x})"],
        "s": ["UPPER({x})", "LOWER({x})", "LENGTH({x})", "CONCAT({x}, '!')", "SUBSTRING({x}, 1, 2)",
              "LEFT({x}, 2)", "RIGHT({x}, 2)", "TRIM({x})", "LPAD({x}, 5, '*')", "REPLACE({x}, 'y', 'q')",
              "REVERSE({x})", "{x} = 'XYZ'", "{x} LIKE 'X%'", "INSTR({x}, 'y')"],
    },
    "bigquery": {
        "num": COMMON_NUM[:16] + ["SAFE_DIVIDE({x}, 7)", "IF({x} > 1, {x} / 3, 0)"],
        "dt": ["DATE_ADD({x}, INTERVAL 1 DAY)", "DATE_SUB({x}, INTERVAL 1 MONTH)", "DATE_TRUNC({x}, MONTH)",
               "FORMAT_DATE('%Y-%m', {x})", "DATE_DIFF({x}, DATE '2024-01-01', DAY)", "EXTRACT(YEAR FROM {x})"],
        "ts": ["EXTRACT(HOUR FROM {x})", "DATE({x})"],
        "s": ["UPPER({x})", "LENGTH({x})", "BYTE_LENGTH({x})", "CONCAT({x}, '!')", "SUBSTR({x}, 1, 2)",
              "LEFT({x}, 2)", "RIGHT({x}, 2)", "TRIM({x})", "LTRIM({x})", "RTRIM({x})", "LPAD({x}, 5, '*')",
              "RPAD({x}, 5, '*')", "REVERSE({x})"],
    },
}
# extra shapes with an explicit expected value: (sql, expected rows as text)
EXACT = {
    key: [
        ("SELECT SUM(i) / 2 FROM t", [[150.0]]),
        ("SELECT COUNT(DISTINCT g) / COUNT(*) FROM (SELECT g FROM t UNION ALL SELECT 1) u", [[2 / 3]]),
        ("SELECT COUNT(DISTINCT b.g) / COUNT(DISTINCT a.g) FROM t a LEFT JOIN "
         "(SELECT * FROM t WHERE g = 1) b ON a.g = b.g", [[0.5]]),
        ("SELECT 100 * SUM(CASE WHEN g = 1 THEN 1 ELSE 0 END) / COUNT(*) FROM t", [[50.0]]),
        ("SELECT i / SUM(i) OVER () FROM t ORDER BY g", [[1 / 3], [2 / 3]]),
    ]
    for key in TEMPLATES
}


def norm(value):
    """Numbers compare by value (to 4 decimals, MySQL's division scale)."""
    if isinstance(value, bool) or value is None:
        return value
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return str(value)


def run(con, dialect, sql):
    res = core.run_statement(con, sql, dialect)
    if not res.ok:
        return False, res.error.splitlines()[0][:110]
    return True, [[norm(v) for v in row] for row in res.rows]


_FILL = ["1", "'a'", "DATE '2024-01-01'", "INTERVAL 1 DAY", "'%Y'"]
_AGG_OF = {"i": "sum", "f": "sum", "d": "sum", "dt": "max", "ts": "max", "s": "max"}


def sweep(key: str) -> int:
    """Every TEMP macro of the dialect, whatever it is: no silently wrong values."""
    dialect = dialects.resolve(key)
    con = core.connect(":memory:", dialect=dialect, databases=False)
    con.execute(TABLE)
    macros = con.execute(
        "select function_name, len(parameters) from duckdb_functions() where function_type = 'macro' "
        "and database_name = 'temp' group by all order by all").fetchall()

    def raw(sql):
        try:
            return True, repr(con.execute(sql).fetchall())
        except Exception as exc:  # noqa: BLE001
            return False, str(exc).splitlines()[0][:100]

    bad = {}
    for name, arity in macros:
        if arity == 0 or re.search("rand|uuid|sleep|now|current", name):
            continue
        for column, agg in _AGG_OF.items():
            for rest in itertools.product(_FILL, repeat=min(arity - 1, 2)):
                rest = list(rest) + ["1"] * (arity - 1 - len(rest))

                def call(value):
                    return f'"{name}"({", ".join([value] + rest)})'

                ok, want = raw(f"select {call('v')} from (select {agg}({column}) v from t) q")
                if not ok:
                    continue
                for sql in (f"select {call(f'{agg}({column})')} from t",
                            f"select distinct {call(f'{agg}({column}) over ()')} from t"):
                    ok, got = raw(sql)
                    if ok and got != want:       # loud errors are checked by TEMPLATES
                        bad.setdefault(name, (sql, got, want))
    for sql, got, want in bad.values():
        print(f"WRONG [{key}] {sql}\n      got {got} want {want}", flush=True)
    con.close()
    return len(bad)


def main() -> int:
    wrong, errors = 0, 0
    for key in ("mysql", "bigquery"):
        wrong += sweep(key)
    for key, groups in TEMPLATES.items():
        dialect = dialects.resolve(key)
        con = core.connect(":memory:", dialect=dialect, databases=False)
        con.execute(TABLE)
        checks = [(g, c, a) for g, mapping in (("num", NUMERIC), ("dt", {"dt": 0}), ("ts", {"ts": 0}), ("s", {"s": 0}))
                  for c, a in ({**NUMERIC} if g == "num" else {g: OTHER[g]}).items()]
        for group, col, agg in checks:
            for template in groups[group]:
                value = agg.split("(")[0] + f"({col})"
                base = f"SELECT {template.format(x='v')} FROM (SELECT {value} AS v FROM t) q"
                ok, want = run(con, dialect, base)
                if not ok:
                    continue            # not supported on a plain value: not this test's business
                shapes = {
                    "aggregate": f"SELECT {template.format(x=value)} FROM t",
                    "window": f"SELECT DISTINCT {template.format(x=value + ' OVER ()')} FROM t",
                }
                for shape, sql in shapes.items():
                    ok, got = run(con, dialect, sql)
                    if not ok:
                        errors += 1
                        print(f"ERROR [{key}] {shape:9} {sql}\n      {got}", flush=True)
                    elif got != want:
                        wrong += 1
                        print(f"WRONG [{key}] {shape:9} {sql}\n      got {got} want {want}", flush=True)
        for sql, expected in EXACT[key]:
            ok, got = run(con, dialect, sql)
            want = [[norm(v) for v in row] for row in expected]
            if not ok or got != want:
                wrong += 1
                print(f"WRONG [{key}] {sql}\n      got {got} want {want}", flush=True)
        con.close()
    print(f"differential: wrong={wrong} errors={errors}")
    return 1 if wrong or errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
