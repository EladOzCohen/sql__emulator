"""Shared harness for the MySQL-mode QA: compare VALUES, never just "it ran".

Two kinds of ground truth (there is no MySQL server here):
  oracle(sql)          run on SQLPad (MySQL mode) and on stdlib SQLite, compare.
                       Use for relational work: joins, CTEs, windows, aggregates.
                       Pass sqlite_sql= when SQLite needs different spelling.
  expect(sql, rows)    compare with the rows real MySQL 8 returns.
  expect_ok(sql)       valid MySQL that must not raise.
  expect_error(sql)    SQL that real MySQL rejects.

Each test module defines run(q: QA) and ends with  `main(run)`.
"""

from __future__ import annotations

import datetime as dt
import decimal
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.environ.get("SQLPAD_SRC") or ROOT)  # SQLPAD_SRC: test another copy

from sqlpad import core, dialects  # noqa: E402

# Real-server mode: SQLPAD_MYSQL=<option file> (or 1 for ~/.sqlpad_mysql.cnf, a [client]
# section with host/user/password/database of a scratch database). Every check then runs on
# MySQL too and the SERVER is the truth; the hand-written expectations are only cross-checked.
# Needs pymysql (QA only; the app itself never imports it). The scratch database is wiped.
MYSQL_CNF = os.environ.get("SQLPAD_MYSQL", "")
if MYSQL_CNF == "1":
    MYSQL_CNF = os.path.join(os.path.expanduser("~"), ".sqlpad_mysql.cnf")
# server errors about the QA account or a table only SQLPad's side has: not judged
_SETUP_ERRORS = {1044, 1045, 1142, 1146, 1227, 1370}

# Ties, NULLs, orphans, users without rows, mixed-case text, Hebrew, month edges.
TABLES = {
    "users": (
        "user_id INTEGER, name VARCHAR, country VARCHAR, signup_date DATE, referrer_id INTEGER, plan VARCHAR",
        [(1, "Alice", "IL", "2024-01-01", None, "free"),
         (2, "bob", "il", "2024-01-15", 1, "Pro"),
         (3, "Carol", "US", "2024-01-31", 1, "pro"),
         (4, "דנה", "IL", "2024-02-29", 2, "free"),
         (5, "Eve", None, "2024-03-01", None, None),
         (6, "Frank", "US", "2024-03-31", 3, "free"),
         (7, "Gil", "DE", "2024-12-30", 3, "Pro")]),
    "transactions": (
        "tx_id INTEGER, user_id INTEGER, amount DECIMAL(10,2), status VARCHAR, created_at TIMESTAMP, category VARCHAR",
        [(1, 1, "100.00", "paid", "2024-01-01 00:00:00", "food"),
         (2, 1, "50.50", "PAID", "2024-01-31 23:59:59", "toys"),
         (3, 1, "50.50", "failed", "2024-02-01 00:00:00", "food"),
         (4, 2, "200.00", "Paid", "2024-02-15 12:30:00", "books"),
         (5, 2, None, "paid", "2024-03-15 08:00:00", "food"),
         (6, 3, "10.00", "refunded", "2024-02-29 10:00:00", "toys"),
         (7, 3, "300.25", "paid", "2024-03-31 18:45:10", "books"),
         (8, 4, "100.00", "paid", "2024-03-01 09:00:00", None),
         (9, 6, "75.00", "paid", "2024-04-30 23:00:00", "food"),
         (10, 99, "5.00", "paid", "2024-05-05 05:05:05", "toys"),
         (11, 7, "100.00", "paid", "2025-01-01 00:00:01", "books"),
         (12, None, "1.00", "failed", "2024-06-06 06:06:06", "food")]),
    "events": (
        "event_id INTEGER, user_id INTEGER, event_type VARCHAR, event_date DATE",
        [(1, 1, "login", "2024-01-01"), (2, 1, "login", "2024-01-02"), (3, 1, "login", "2024-01-03"),
         (4, 1, "purchase", "2024-01-03"), (5, 1, "login", "2024-01-05"), (6, 2, "login", "2024-01-15"),
         (7, 2, "login", "2024-01-16"), (8, 2, "login", "2024-02-15"), (9, 3, "signup", "2024-01-31"),
         (10, 3, "login", "2024-02-01"), (11, 4, "login", "2024-02-29"), (12, 4, "login", "2024-03-01"),
         (13, 6, "purchase", "2024-04-30"), (14, 1, "login", "2024-01-05")]),
}


def _sqlite() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    for name, (cols, rows) in TABLES.items():
        spec = []
        for col in cols.replace("DECIMAL(10,2)", "REAL").split(", "):
            cname, ctype = col.split(" ", 1)
            if ctype in ("VARCHAR", "DATE", "TIMESTAMP"):
                ctype = "TEXT COLLATE NOCASE"
            spec.append(f"{cname} {ctype}")
        con.execute(f"CREATE TABLE {name} ({', '.join(spec)})")
        con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(rows[0]))})", rows)
    return con


def _mysql():
    """Connect to the scratch database, wipe it and load TABLES."""
    import pymysql

    own_db = os.environ.get("SQLPAD_MYSQL_DB")    # parallel runs: one scratch db each (sqlpad_*)
    con = pymysql.connect(read_default_file=MYSQL_CNF, charset="utf8mb4", autocommit=True)
    if own_db:
        if not own_db.startswith("sqlpad_"):
            raise SystemExit("SQLPAD_MYSQL_DB must start with sqlpad_ (it gets wiped)")
        con.cursor().execute(f"CREATE DATABASE IF NOT EXISTS `{own_db}` CHARACTER SET utf8mb4")
        con.select_db(own_db)
    with con.cursor() as cur:
        cur.execute("SET FOREIGN_KEY_CHECKS = 0")
        cur.execute("SELECT table_name, table_type FROM information_schema.tables "
                    "WHERE table_schema = DATABASE()")
        for name, kind in cur.fetchall():
            cur.execute(f"DROP {'VIEW' if kind == 'VIEW' else 'TABLE'} `{name}`")
        cur.execute("SET FOREIGN_KEY_CHECKS = 1")
        for name, (cols, rows) in TABLES.items():
            cols = cols.replace("VARCHAR", "VARCHAR(255)").replace("TIMESTAMP", "DATETIME")
            cur.execute(f"CREATE TABLE {name} ({cols})")
            cur.executemany(f"INSERT INTO {name} VALUES ({', '.join(['%s'] * len(rows[0]))})", rows)
    return con


def norm(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float, decimal.Decimal)):
        return round(float(value), 4)
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return round(float(value), 4) if value.strip()[:1] in "-0123456789." else value
        except ValueError:
            return value
    if isinstance(value, dt.timedelta):              # MySQL TIME (SQLPad shows TIME as text)
        secs = int(value.total_seconds())
        sign, secs = ("-" if secs < 0 else ""), abs(secs)
        return f"{sign}{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}"
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", "replace")
    return str(value)


def _rows(rows):
    return [tuple(norm(v) for v in r) for r in rows]


class QA:
    def __init__(self):
        self.dialect = dialects.resolve("mysql")
        self.con = core.connect(":memory:", dialect=self.dialect, databases=False)
        for name, (cols, rows) in TABLES.items():
            self.con.execute(f"CREATE TABLE {name} ({cols})")
            self.con.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(rows[0]))})", rows)
        self.lite = _sqlite()
        self.my = _mysql() if MYSQL_CNF else None
        self.my_res = (None, None)          # (rows, (code, message)) of the last statement
        self.total = 0
        self.failures: list[str] = []

    def run_sql(self, sql):
        sql = sql.strip().rstrip(";")
        res = core.run_statement(self.con, sql, self.dialect)
        if self.my is not None:             # same statement on both, so DDL/DML state stays in step
            self.my_res = self._my_run(sql, keep=res.ok)
        return res

    def _my_run(self, sql, keep=True):
        """keep=False: SQLPad refused it, so roll the server back too (DML; DDL commits anyway)."""
        import pymysql

        try:
            with self.my.cursor() as cur:
                cur.execute("BEGIN")
                try:
                    cur.execute(sql)
                    return (list(cur.fetchall()) if cur.description else None), None
                finally:
                    cur.execute("COMMIT" if keep else "ROLLBACK")
                    low = sql.lower()
                    if "sql_mode" in low or "names" in low:   # SQLPad keeps MySQL 8 defaults
                        cur.execute("SET SESSION sql_mode = DEFAULT")
                        cur.execute("SET NAMES utf8mb4")
        except pymysql.MySQLError as exc:
            code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else 0
            return None, (code, str(exc.args[-1]) if exc.args else str(exc))

    def _server(self, sql, res, want, ordered, error=False, neutral=False):
        """Real-server mode: judge SQLPad against MySQL, then the test against MySQL.

        neutral=True (diff_file.py): no expectation at all, only SQLPad vs the server.
        """
        rows, err = self.my_res
        if neutral:
            if err and err[0] not in _SETUP_ERRORS and not res.ok:
                return                      # both reject: they agree
            if err is None and res.ok and rows is None:
                return                      # DDL / DML on both
        if err and err[0] in _SETUP_ERRORS:
            self._fail("MY-SETUP", sql, f"server {err[0]}: {err[1]}", res)
            return
        if err:
            if res.ok:
                self._fail("ACCEPTED-INVALID", sql, f"server {err[0]}: {err[1]}", res)
            elif not error:
                self._fail("BAD-TEST", sql, f"both reject, test expects success. server {err[0]}: {err[1]}", res)
            return
        if not res.ok:
            self._fail("FALSE-REJECT", sql, "server accepts. SQLPad: " + res.error.replace("\n", " "), res)
            return
        if rows is None and not error and want is None:
            return                          # DDL/DML: no result set (DuckDB returns a Count row)
        server, got = _rows(rows or []), _rows(res.rows)
        if not ordered:
            server, got = sorted(server, key=repr), sorted(got, key=repr)
        if got != server:
            self._fail("WRONG", sql, f"got    {got}\n      server {server}", res)
        if error:
            self._fail("BAD-TEST", sql, "test expects an error, but the server accepts it", res)
        elif want is not None:
            want = _rows(want) if ordered else sorted(_rows(want), key=repr)
            if want != server:
                self._fail("BAD-EXPECT", sql, f"test wants {want}\n      server     {server}", res)

    def _fail(self, kind, sql, detail, res=None):
        ran = ""
        if res is not None and res.translated:
            ran = "\n      ran as: " + " ".join(res.translated.split())[:300]
        self.failures.append(f"{kind}: {' '.join(sql.split())[:300]}\n      {detail[:400]}{ran}")

    def _compare(self, sql, res, want, ordered):
        got = _rows(res.rows)
        want = _rows(want)
        if not ordered:
            got, want = sorted(got, key=repr), sorted(want, key=repr)
        if got != want:
            self._fail("WRONG", sql, f"got  {got}\n      want {want}", res)

    def oracle(self, sql, sqlite_sql=None, ordered=True):
        """ordered=False when the query has no ORDER BY that fixes the row order."""
        self.total += 1
        if self.my is not None:
            self._server(sql, self.run_sql(sql), None, ordered)
            return
        try:
            want = self.lite.execute((sqlite_sql or sql).strip().rstrip(";")).fetchall()
        except sqlite3.Error as exc:
            self._fail("BAD-TEST", sql, f"sqlite oracle failed: {exc}")
            return
        res = self.run_sql(sql)
        if not res.ok:
            self._fail("ERROR", sql, res.error.replace("\n", " "), res)
            return
        self._compare(sql, res, want, ordered)

    def expect(self, sql, rows, ordered=True):
        self.total += 1
        res = self.run_sql(sql)
        if self.my is not None:
            self._server(sql, res, rows, ordered)
            return
        if not res.ok:
            self._fail("ERROR", sql, res.error.replace("\n", " "), res)
            return
        self._compare(sql, res, rows, ordered)

    def expect_ok(self, sql):
        self.total += 1
        res = self.run_sql(sql)
        if self.my is not None:             # the server also gives the values to compare
            self._server(sql, res, None, ordered=False)
            return
        if not res.ok:
            self._fail("ERROR", sql, res.error.replace("\n", " "), res)

    def expect_error(self, sql):
        self.total += 1
        res = self.run_sql(sql)
        if self.my is not None:
            self._server(sql, res, None, ordered=False, error=True)
            return
        if res.ok:
            self._fail("ACCEPTED-INVALID", sql, "real MySQL rejects this", res)


def main(run) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    qa = QA()
    run(qa)
    for failure in qa.failures:
        print(failure, flush=True)
    if qa.my is not None:
        from collections import Counter
        kinds = Counter(f.split(":", 1)[0] for f in qa.failures)
        print("vs MySQL server:", ", ".join(f"{k}={n}" for k, n in sorted(kinds.items())) or "all agree")
    print(f"checks={qa.total} failures={len(qa.failures)}")
    raise SystemExit(1 if qa.failures else 0)
