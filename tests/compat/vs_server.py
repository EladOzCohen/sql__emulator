"""Run every MySQL manual case on SQLPad AND on a real MySQL 8 server; the server is the truth.

    python tests/compat/vs_server.py [--file numeric] [-v]

Needs SQLPAD_MYSQL (option file path, or 1 for ~/.sqlpad_mysql.cnf; see
tests/mysql_qa/harness.py) and pymysql. Cases in the known-skip lists are run too,
so the skips themselves get checked. Non-deterministic functions (NOW, RAND, UUID ...)
naturally differ; read those by eye.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_compat import SKIPS, core, dialects, equal, fmt, load_cases, render, rows_equal  # noqa: E402

CNF = os.environ.get("SQLPAD_MYSQL", "")
if CNF == "1":
    CNF = os.path.join(os.path.expanduser("~"), ".sqlpad_mysql.cnf")


def server_value(v):
    if isinstance(v, (bytes, bytearray)):
        try:
            return v.decode("utf-8")
        except UnicodeDecodeError:
            return v.decode("latin-1")
    if isinstance(v, dt.timedelta):
        secs = v.total_seconds()
        sign, secs = ("-" if secs < 0 else ""), abs(secs)
        whole = int(secs)
        frac = f"{secs - whole:.6f}"[1:].rstrip("0").rstrip(".")
        return f"{sign}{whole // 3600:02d}:{whole % 3600 // 60:02d}:{whole % 60:02d}{frac}"
    return v


def run_server(con, sql):
    import pymysql

    rows, err = None, None
    try:
        with con.cursor() as cur:
            for stmt in render.split_statements(sql):
                cur.execute(stmt)
                rows = list(cur.fetchall()) if cur.description else None
                low = stmt.lower()
                if "sql_mode" in low or "names" in low:
                    cur.execute("SET SESSION sql_mode = DEFAULT")
                    cur.execute("SET NAMES utf8mb4")
    except pymysql.MySQLError as exc:
        err = f"{exc.args[0]}: {exc.args[-1]}" if exc.args else str(exc)
    return rows, err


def main(argv=None) -> int:
    import pymysql

    ap = argparse.ArgumentParser()
    ap.add_argument("--file")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    dialect = dialects.resolve("mysql")
    con = core.connect(":memory:", dialect=dialect, databases=False)
    my = pymysql.connect(read_default_file=CNF, charset="utf8mb4", autocommit=True)
    kinds: Counter = Counter()
    for case in load_cases("mysql", args.file):
        rows, err = run_server(my, case["sql"])
        res = None
        for stmt in render.split_statements(case["sql"]):
            res = core.run_statement(con, stmt, dialect)
            if not res.ok:
                break
        ok = res is not None and res.ok
        tag = " (skipped case)" if case["id"] in SKIPS or case.get("expected_rows") is None else ""
        if err and not ok:
            kind, detail = "both-error", ""
        elif err:
            kind, detail = "ACCEPTED-INVALID", f"server {err[:160]}"
        elif not ok:
            kind, detail = "FALSE-REJECT", res.error.splitlines()[0][:160] if res else "no statement"
        else:
            want = [[fmt(server_value(v)) for v in r] for r in (rows or [])]
            if rows_equal(want, res.rows):
                kind, detail = "agree", ""
            else:
                got = [[fmt(v) for v in r] for r in res.rows]
                kind, detail = "WRONG", f"server {want[:3]} got {got[:3]}"
            if case.get("expected_rows") is not None and not rows_equal(
                    case["expected_rows"], [[server_value(v) for v in r] for r in (rows or [])]):
                kinds["manual!=server"] += 1
        kinds[kind + tag] += 1
        if kind not in ("agree", "both-error") and (args.verbose or not tag):
            print(f"{kind}{tag}: {case['id']}: {' '.join(case['sql'].split())[:150]}\n      {detail}")
    print("vs MySQL server:", ", ".join(f"{k}={n}" for k, n in sorted(kinds.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
