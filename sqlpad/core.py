"""Database plumbing: connect, import CSV, run statements."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

import duckdb

from .translate import UnsupportedSQL
from . import catalog


DEFAULT_DB = os.environ.get("SQLPAD_DB", "practice.duckdb")


@dataclass
class Result:
    """Outcome of running one SQL statement."""
    statement: str
    columns: list[str] | None      # None => statement returned no result set
    rows: list[tuple[Any, ...]]
    elapsed_ms: float
    error: str | None = None
    translated: str | None = None  # the SQL actually run, if the dialect rewrote it
    notes: list[str] = field(default_factory=list)  # real MySQL: rows affected, warnings

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def has_rows(self) -> bool:
        return self.columns is not None


def connect_ex(
    db_path: str = DEFAULT_DB,
    dialect: "dialects.Dialect | None" = None,
    databases: bool = True,
) -> tuple[duckdb.DuckDBPyConnection, "catalog.SyncReport | None"]:
    """Open the default database, attach/sync the data/ folder databases and
    restore the last active one. Returns (connection, sync report).

    `dialect` (optional) is applied after connecting: session settings, TEMP
    macros and registered functions. All of it is session-only, never persisted.
    """
    if dialect is not None and dialect.server:
        from .server import ServerConnection    # real MySQL: raises ServerError if unavailable

        con = ServerConnection()
        return con, (con.setup() if databases else None)
    con = duckdb.connect(db_path)
    report = catalog.setup(con) if databases else None
    if dialect is not None:
        dialect.apply(con)
    return con, report


def connect(
    db_path: str = DEFAULT_DB,
    dialect: "dialects.Dialect | None" = None,
    databases: bool = True,
) -> duckdb.DuckDBPyConnection:
    """Like connect_ex, for callers that don't need the sync report."""
    return connect_ex(db_path, dialect, databases)[0]


def run_statement(
    con: duckdb.DuckDBPyConnection,
    statement: str,
    dialect: "dialects.Dialect | None" = None,
) -> Result:
    """Execute a single SQL statement and capture columns/rows/timing/error.

    With a `dialect`, the statement is first translated to DuckDB SQL. If the
    translator rejects it or fails, nothing is run: running the untranslated text
    could silently do something else (or, for a DELETE, destroy data).
    On a real MySQL server connection the statement runs exactly as written.
    """
    if is_server(con):
        return con.run(statement)
    sql = statement
    if dialect is not None and dialect.prepare is not None:
        try:
            dialect.prepare(con, statement)     # e.g. which columns are text
        except Exception:  # noqa: BLE001 - a hint only, never blocks a query
            pass
    if dialect is not None and dialect.translate is not None:
        try:
            sql = dialect.translate(statement)
        except UnsupportedSQL as exc:
            return Result(statement, None, [], 0.0, error=str(exc))
        except Exception as exc:  # noqa: BLE001
            return Result(statement, None, [], 0.0, error=(
                "SQLPad internal translation bug - this is NOT necessarily an error in your SQL "
                f"({type(exc).__name__}: {exc})"))
    translated = sql if sql != statement else None
    if dialect is not None and dialect.lint is not None:
        try:
            problem = dialect.lint(con, statement)
        except Exception:  # noqa: BLE001 - an extra check must never block a query
            problem = None
        if problem:
            return Result(statement, None, [], 0.0, error=problem)
    start = time.perf_counter()
    try:
        if dialect is not None and dialect.execute is not None:
            cur = dialect.execute(con, statement, sql)      # e.g. MySQL transactions
        else:
            cur = con.execute(sql)
        elapsed = (time.perf_counter() - start) * 1000.0
        if cur is not None and cur.description:     # None: nothing but comments
            columns = [d[0] for d in cur.description]
            rows = cur.fetchall()
            if columns == ["Success"] and not rows:
                # USE / ATTACH etc. report a bare "Success" column: not a result set
                return Result(statement, None, [], elapsed, translated=translated)
            return Result(statement, columns, rows, elapsed, translated=translated)
        return Result(statement, None, [], elapsed, translated=translated)
    except Exception as exc:  # noqa: BLE001 - surface any engine error to the user
        elapsed = (time.perf_counter() - start) * 1000.0
        error = str(exc)
        if dialect is not None and dialect.explain_error is not None:
            error = dialect.explain_error(error)
        return Result(statement, None, [], elapsed, error=error, translated=translated)


def import_csv(
    con: duckdb.DuckDBPyConnection,
    csv_path: str,
    table: str,
    replace: bool = True,
) -> int:
    """Load a CSV file into a persisted table. Returns the row count.

    DuckDB sniffs the delimiter, header and column types automatically.
    """
    if not os.path.exists(csv_path):
        raise FileNotFoundError(csv_path)
    verb = "CREATE OR REPLACE TABLE" if replace else "CREATE TABLE IF NOT EXISTS"
    # read_csv_auto handles delimiter/type sniffing; parameterise the path only.
    con.execute(
        f"{verb} {table} AS "
        "SELECT * FROM read_csv_auto(?, header=true, sample_size=-1)",
        [csv_path],
    )
    (count,) = con.execute(f"SELECT count(*) FROM {table}").fetchone()
    return int(count)


def import_excel(
    con: duckdb.DuckDBPyConnection,
    xlsx_path: str,
    table: str,
    sheet: int | str = 0,
    replace: bool = True,
) -> int:
    """Load one sheet of an Excel file into a persisted table.

    Uses pandas (+openpyxl) so it works fully offline — no DuckDB extension
    download needed. `sheet` is a 0-based index or a sheet name.
    """
    if not os.path.exists(xlsx_path):
        raise FileNotFoundError(xlsx_path)
    import pandas as pd  # lazy: keeps watcher/REPL startup light

    df = pd.read_excel(xlsx_path, sheet_name=sheet)
    verb = "CREATE OR REPLACE TABLE" if replace else "CREATE TABLE IF NOT EXISTS"
    con.register("__sqlpad_import_df", df)
    try:
        con.execute(f"{verb} {table} AS SELECT * FROM __sqlpad_import_df")
    finally:
        con.unregister("__sqlpad_import_df")
    (count,) = con.execute(f"SELECT count(*) FROM {table}").fetchone()
    return int(count)


_EXCEL_EXT = {".xlsx", ".xlsm", ".xls", ".xlsb"}
_CSV_EXT = {".csv", ".tsv", ".txt", ""}


def import_file(
    con: duckdb.DuckDBPyConnection,
    path: str,
    table: str,
    sheet: int | str = 0,
    replace: bool = True,
) -> int:
    """Import a CSV or Excel file into a table, dispatching on file extension."""
    if is_server(con):
        return con.import_file(path, table, sheet=sheet)
    ext = os.path.splitext(path)[1].lower()
    if ext in _EXCEL_EXT:
        return import_excel(con, path, table, sheet=sheet, replace=replace)
    if ext in _CSV_EXT:
        return import_csv(con, path, table, replace=replace)
    raise ValueError(
        f"unsupported file type '{ext}'. Use a CSV (.csv/.tsv) or Excel (.xlsx) file."
    )


def is_server(con) -> bool:
    """True for a real MySQL server connection (sqlpad.server.ServerConnection)."""
    return getattr(con, "is_mysql_server", False)


def list_tables(con: duckdb.DuckDBPyConnection) -> list[str]:
    if is_server(con):
        return con.list_tables()
    rows = con.execute("SHOW TABLES").fetchall()
    return [r[0] for r in rows]


def table_schema(con: duckdb.DuckDBPyConnection, table: str) -> Result:
    if is_server(con):
        return con.run(f"DESCRIBE {table}")
    return run_statement(con, f"DESCRIBE {table}")
