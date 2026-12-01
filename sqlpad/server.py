"""Real MySQL server backend: SQL goes to an actual MySQL 8 server, untranslated.

Used by the "mysql_server" dialect on a computer where MySQL Server is installed.
Every result and every error comes from MySQL itself, so what you see is exactly
what MySQL does. (The "mysql" dialect is the emulator for computers without MySQL.)

Connection settings live in an option file outside the project (never committed):

    %USERPROFILE%\\.sqlpad_server.cnf      (or the path in $SQLPAD_SERVER_CNF)
    [client]
    host=localhost
    user=sqlpad
    password=...

Needs pymysql, imported only here, so the emulator modes never need it.

Databases mirror the DuckDB catalog: every data/<folder> becomes a MySQL database
with one table per CSV, and `practice` holds hand-made tables. A CSV is (re)loaded
only when it is new or changed; Reset rebuilds a database from its CSVs.
Column types: whole numbers -> INT/BIGINT, decimals -> DECIMAL(p,s) sized from the
data, text -> VARCHAR(255) or TEXT, dates -> DATE, date+time -> DATETIME,
true/false -> TINYINT(1) (MySQL's BOOLEAN).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from . import catalog

DEFAULT_DB = "practice"
SYSTEM_DBS = {"information_schema", "mysql", "performance_schema", "sys"}
_STATE_ACTIVE = "server_active"
_STATE_SOURCES = "server_sources"


class ServerError(RuntimeError):
    """MySQL mode cannot start (no pymysql, no settings file, cannot connect)."""


def cnf_path() -> Path:
    return Path(os.environ.get("SQLPAD_SERVER_CNF") or Path.home() / ".sqlpad_server.cnf")


def mq(name: str) -> str:
    """Quote a MySQL identifier."""
    return "`" + str(name).replace("`", "``") + "`"


def _conversions():
    from pymysql import converters
    from pymysql.constants import FIELD_TYPE

    conv = dict(converters.conversions)
    # keep MySQL's own text for dates and times: exactly what the mysql client shows
    for t in (FIELD_TYPE.DATE, FIELD_TYPE.DATETIME, FIELD_TYPE.TIMESTAMP, FIELD_TYPE.TIME):
        conv[t] = converters.through
    return conv


def _cell(value):
    if isinstance(value, (bytes, bytearray)):      # binary string: the mysql client shows hex
        return "0x" + bytes(value).hex().upper()
    return value


def _error_text(exc) -> str:
    args = getattr(exc, "args", ())
    if len(args) >= 2 and isinstance(args[0], int):
        return f"ERROR {args[0]}: {args[1]}"
    return str(exc)


class ServerConnection:
    """Quacks like the DuckDB connection for SQLPad's core/catalog functions."""

    is_mysql_server = True

    def __init__(self) -> None:
        try:
            import pymysql
        except ImportError as exc:
            raise ServerError("MySQL (real server) mode needs the pymysql package:\n"
                              "    python -m pip install pymysql") from exc
        path = cnf_path()
        if not path.is_file():
            raise ServerError(
                f"MySQL (real server) mode needs a settings file: {path}\n"
                "with these lines (a MySQL account that may create databases):\n"
                "    [client]\n    host=localhost\n    user=<user>\n    password=<password>")
        try:
            self.con = pymysql.connect(read_default_file=str(path), charset="utf8mb4",
                                       autocommit=True, conv=_conversions(), connect_timeout=5)
        except pymysql.MySQLError as exc:
            raise ServerError(f"cannot connect to MySQL ({_error_text(exc)}).\n"
                              "Is the MySQL80 service running, and are the settings in "
                              f"{path} right?") from exc
        self.version = self._scalar("SELECT VERSION()")

    # ------------------------------------------------------------------ basics
    def _scalar(self, sql: str, args=None):
        with self.con.cursor() as cur:
            cur.execute(sql, args)
            row = cur.fetchone()
        return row[0] if row else None

    def _all(self, sql: str, args=None) -> list[tuple]:
        with self.con.cursor() as cur:
            cur.execute(sql, args)
            return list(cur.fetchall())

    def close(self) -> None:
        try:
            self.con.close()
        except Exception:  # noqa: BLE001
            pass

    def run(self, statement: str):
        """Run one statement exactly as written. Returns a core.Result."""
        import pymysql

        from .core import Result

        start = time.perf_counter()
        try:
            self.con.ping(reconnect=True)
            with self.con.cursor() as cur:
                affected = cur.execute(statement)
                columns = [d[0] for d in cur.description] if cur.description else None
                rows = [tuple(_cell(v) for v in r) for r in cur.fetchall()] if columns else []
                warnings = getattr(cur, "warning_count", 0)
            elapsed = (time.perf_counter() - start) * 1000.0
            notes: list[str] = []
            if columns is None and affected:
                notes.append(f"{affected} row{'s' if affected != 1 else ''} affected")
            if warnings:
                for level, code, message in self._all("SHOW WARNINGS"):
                    notes.append(f"{level} {code}: {message}")
            self._remember_db()
            return Result(statement, columns, rows, elapsed, notes=notes)
        except pymysql.MySQLError as exc:
            elapsed = (time.perf_counter() - start) * 1000.0
            self._remember_db()
            return Result(statement, None, [], elapsed, error=_error_text(exc))

    def _remember_db(self) -> None:
        """Keep pymysql's reconnect database in step with USE."""
        try:
            self.con.db = self._scalar("SELECT DATABASE()")
        except Exception:  # noqa: BLE001
            pass

    # ----------------------------------------------------------- catalog ops
    def current_database(self) -> str:
        return self._scalar("SELECT DATABASE()") or "(none)"

    def _user_databases(self) -> list[str]:
        names = [r[0] for r in self._all("SHOW DATABASES")]
        # sqlpad_* are the QA scratch databases, not practice data
        return [n for n in names if n.lower() not in SYSTEM_DBS and not n.lower().startswith("sqlpad_")]

    def list_databases(self) -> list:
        folders = catalog.folder_databases()
        infos = [catalog.DbInfo(n, None, n.lower() == DEFAULT_DB, folders.get(n))
                 for n in self._user_databases()]
        infos.sort(key=lambda d: (not d.is_default, d.name.lower()))
        return infos

    def default_database(self) -> str:
        return DEFAULT_DB

    def describe_all(self) -> dict:
        dbs = self._user_databases()
        result: dict[str, list] = {n: [] for n in dbs}
        if not dbs:
            return result
        rows = self._all(
            "SELECT table_schema, table_name, column_name, column_type "
            "FROM information_schema.columns WHERE table_schema IN ("
            + ", ".join(["%s"] * len(dbs)) + ") "
            "ORDER BY table_schema, table_name, ordinal_position", dbs)
        index: dict[tuple, list] = {}
        for db, table, col, ctype in rows:
            if (db, table) not in index:
                index[(db, table)] = []
                result.setdefault(db, []).append((db, table, index[(db, table)]))
            index[(db, table)].append((col, ctype))
        return result

    def list_tables(self) -> list[str]:
        if self.current_database() == "(none)":
            return []
        return [r[0] for r in self._all("SHOW TABLES")]

    def use(self, name: str) -> None:
        known = {n.lower(): n for n in self._user_databases()}
        real = known.get(name.lower())
        if real is None:
            raise ValueError(f"unknown database '{name}'. Available: {', '.join(sorted(known.values()))}")
        self.con.select_db(real)
        catalog.remember_active(real, self)

    def setup(self):
        """On connect: create `practice`, load data/ folders, restore the active database."""
        try:
            self.con.cursor().execute(f"CREATE DATABASE IF NOT EXISTS {mq(DEFAULT_DB)}")
            report = self.sync()
        except Exception as exc:  # noqa: BLE001 - never block startup on this
            report = catalog.SyncReport(errors=[f"sync failed: {exc}"])
        wanted = catalog.load_state().get(_STATE_ACTIVE) or DEFAULT_DB
        known = {n.lower(): n for n in self._user_databases()}
        target = known.get(wanted.lower()) or known.get(DEFAULT_DB)
        if target:
            self.con.select_db(target)
        return report

    def sync(self, report=None):
        report = report or catalog.SyncReport()
        state = catalog.load_state()
        sources = state.setdefault(_STATE_SOURCES, {})
        existing = {n.lower() for n in self._all_db_names()}
        for name, folder in catalog.folder_databases().items():
            if name.lower() not in existing:
                try:
                    self.con.cursor().execute(
                        f"CREATE DATABASE {mq(name)} CHARACTER SET utf8mb4")
                except Exception as exc:  # noqa: BLE001
                    report.errors.append(f"{name}: cannot create database ({exc})")
                    continue
                sources.pop(name, None)          # new database: forget old load records
                report.created.append(name)
            known = sources.setdefault(name, {})
            for csv_path in catalog._csv_files(folder):
                table = catalog.ident(csv_path.stem)
                sig = catalog._signature(csv_path)
                if known.get(csv_path.name) == sig:
                    report.skipped += 1
                    continue
                try:
                    self._load(name, table, "SELECT * FROM read_csv_auto(?, header=true, sample_size=-1)",
                               [str(csv_path)])
                except Exception as exc:  # noqa: BLE001
                    first = str(exc).splitlines()[0] if str(exc) else repr(exc)
                    report.errors.append(f"{name}.{table}: {first}")
                    continue
                known[csv_path.name] = sig
                report.loaded.append(f"{name}.{table}")
        catalog.save_state(state)
        return report

    def _all_db_names(self) -> list[str]:
        return [r[0] for r in self._all("SHOW DATABASES")]

    def reset(self, name: str):
        folders = catalog.folder_databases()
        if name not in folders:
            raise ValueError(f"'{name}' is not built from a data/ folder, cannot reset")
        was_active = self.current_database()
        self.con.cursor().execute(f"DROP DATABASE IF EXISTS {mq(name)}")
        state = catalog.load_state()
        state.get(_STATE_SOURCES, {}).pop(name, None)
        catalog.save_state(state)
        report = self.sync()
        target = was_active if was_active != "(none)" else DEFAULT_DB
        if target.lower() in {n.lower() for n in self._all_db_names()}:
            self.con.select_db(target)
        else:
            self.con.select_db(DEFAULT_DB)
        return report

    def import_file(self, path: str, table: str, sheet=0) -> int:
        """Load a CSV or Excel file into a table of the active database."""
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        db = self._scalar("SELECT DATABASE()")
        if not db:
            raise ValueError("no active database: USE one first")
        ext = os.path.splitext(path)[1].lower()
        if ext in (".xlsx", ".xlsm", ".xls", ".xlsb"):
            import pandas as pd

            frame = pd.read_excel(path, sheet_name=sheet)
            return self._load(db, table, "SELECT * FROM frame", None, frame=frame)
        if ext in (".csv", ".tsv", ".txt", ""):
            return self._load(db, table, "SELECT * FROM read_csv_auto(?, header=true, sample_size=-1)",
                              [path])
        raise ValueError(f"unsupported file type '{ext}'. Use a CSV (.csv/.tsv) or Excel (.xlsx) file.")

    # ---------------------------------------------------------------- loading
    def _load(self, db: str, table: str, select_sql: str, params, frame=None) -> int:
        """Read data with DuckDB (type sniffing), create a MySQL table, insert the rows."""
        import duckdb

        local = duckdb.connect()
        try:
            if frame is not None:
                local.register("frame", frame)
            local.execute(f"CREATE TABLE t AS {select_sql}", params)
            if params:      # a CSV: keep its text too, so 320.00 becomes DECIMAL(5,2), not (3,0)
                local.execute("CREATE TABLE raw AS SELECT * FROM read_csv_auto(?, header=true, "
                              "all_varchar=true)", params)
            columns = local.execute("DESCRIBE t").fetchall()
            specs = [f"{mq(c[0])} {self._mysql_type(local, c[0], c[1])}" for c in columns]
            rows = local.execute("SELECT * FROM t").fetchall()
        finally:
            local.close()
        target = f"{mq(db)}.{mq(table)}"
        with self.con.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {target}")
            cur.execute(f"CREATE TABLE {target} ({', '.join(specs)}) DEFAULT CHARSET=utf8mb4")
            if rows:
                sql = f"INSERT INTO {target} VALUES ({', '.join(['%s'] * len(columns))})"
                clean = [tuple(_to_mysql(v) for v in r) for r in rows]
                for i in range(0, len(clean), 1000):
                    cur.executemany(sql, clean[i:i + 1000])
        return len(rows)

    @staticmethod
    def _mysql_type(local, column: str, dtype: str) -> str:
        col = '"' + column.replace('"', '""') + '"'
        t = dtype.upper()
        if t == "BOOLEAN":
            return "TINYINT(1)"
        if t in ("TINYINT", "SMALLINT", "INTEGER", "UTINYINT", "USMALLINT"):
            return "INT"
        if t in ("BIGINT", "UINTEGER"):
            lo, hi = local.execute(f"SELECT min({col}), max({col}) FROM t").fetchone()
            fits = lo is None or (-2**31 <= lo and hi < 2**31)
            return "INT" if fits else "BIGINT"
        if t in ("UBIGINT", "HUGEINT"):
            return "DECIMAL(38,0)"
        if t.startswith("DECIMAL"):
            return t
        if t in ("DOUBLE", "FLOAT", "REAL"):
            has_raw = local.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'raw'").fetchone()[0]
            if has_raw:     # the CSV's own text: trailing zeros count (320.00 -> scale 2)
                texts = [v.strip() for (v,) in local.execute(
                    f"SELECT {col} FROM raw WHERE trim({col}) <> ''").fetchall()]
            else:
                texts = [repr(float(v)) for (v,) in local.execute(
                    f"SELECT {col} FROM t WHERE {col} IS NOT NULL").fetchall()]
            scale = digits = 0
            for text in texts:
                if any(ch in text.lower() for ch in "ein"):   # 1e+30, inf, nan: keep it a DOUBLE
                    return "DOUBLE"
                whole, _, frac = text.lstrip("+-").partition(".")
                if not has_raw:
                    frac = frac.rstrip("0")
                scale, digits = max(scale, len(frac)), max(digits, len(whole.lstrip("0")))
            scale = min(scale, 10)
            digits = max(digits, 10)            # headroom, so INSERTing a bigger value still fits
            return f"DECIMAL({digits + scale},{scale})" if digits + scale <= 65 else "DOUBLE"
        if t == "DATE":
            return "DATE"
        if t.startswith("TIMESTAMP"):
            frac = local.execute(f"SELECT count(*) FROM t WHERE microsecond({col}) <> 0").fetchone()[0]
            return "DATETIME(6)" if frac else "DATETIME"
        if t == "TIME":
            return "TIME"
        if t == "VARCHAR":
            longest = local.execute(f"SELECT max(length({col})) FROM t").fetchone()[0] or 0
            return "VARCHAR(255)" if longest <= 255 else "TEXT"
        return "TEXT"


def _to_mysql(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return repr(value)                 # exact decimal text for DECIMAL columns
    if isinstance(value, (list, dict, tuple)):
        return str(value)
    return value
