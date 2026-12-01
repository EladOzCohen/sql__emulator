"""Run every statement of .sql files on SQLPad (MySQL mode) AND a real MySQL 8; report differences.

    SQLPAD_MYSQL=1 python tests/mysql_qa/diff_file.py queries.sql [more.sql ...]

The scratch database starts with harness.TABLES (users, transactions, events); a file
may CREATE / INSERT its own tables (statements run on both engines, in order). The
server is the truth. Rows are compared in order only when the statement has a top-level
ORDER BY. Kinds: WRONG (values differ), FALSE-REJECT (SQLPad errors, MySQL runs it),
ACCEPTED-INVALID (MySQL errors, SQLPad runs it), MY-SETUP (server-side setup problem).
"""

from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import MYSQL_CNF, QA  # noqa: E402

from sqlpad import render  # noqa: E402


def top_level_order_by(sql: str) -> bool:
    flat = sql
    while True:                         # drop (...) groups: window / subquery ORDER BYs
        reduced = re.sub(r"\([^()]*\)", " ", flat)
        if reduced == flat:
            break
        flat = reduced
    return re.search(r"\bORDER\s+BY\b", flat, re.IGNORECASE) is not None


def main(paths: list[str]) -> int:
    if not MYSQL_CNF:
        print("set SQLPAD_MYSQL=1 (see harness.py)")
        return 2
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    q = QA()
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for stmt in render.split_statements(text, "mysql"):
            q.total += 1
            res = q.run_sql(stmt)
            q._server(stmt, res, None, ordered=top_level_order_by(stmt), neutral=True)
    kinds: dict[str, int] = {}
    for failure in q.failures:
        print(failure, flush=True)
        kind = failure.split(":", 1)[0]
        kinds[kind] = kinds.get(kind, 0) + 1
    summary = ", ".join(f"{k}={n}" for k, n in sorted(kinds.items())) or "all agree"
    print(f"statements={q.total} differences={len(q.failures)} ({summary})")
    return 1 if q.failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
