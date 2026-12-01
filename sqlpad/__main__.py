"""SQLPad command-line entry point.

Usage:
  python -m sqlpad watch   [query.sql]      live .sql file runner (default)
  python -m sqlpad repl                     interactive SQL prompt
  python -m sqlpad import  <csv> <table>    load a CSV into a table
  python -m sqlpad run     "<sql>"          run one query and print it
  python -m sqlpad tables                   list tables

Pick a dialect to practice with -d/--dialect: standard (DuckDB), mysql, or
bigquery. For watch/repl, if you omit it you'll get a small menu.

The database persists in practice.duckdb (override with --db or $SQLPAD_DB).
"""

from __future__ import annotations

import argparse
import sys

from . import catalog, core, dialects, render, repl as repl_mod, watch as watch_mod
from .server import ServerError


def _choose_dialect() -> dialects.Dialect:
    """Interactive entry menu (only used when stdin is a real terminal)."""
    ordered = [dialects.DIALECTS[k] for k in ("standard", "mysql", "bigquery", "mysql_server")]
    print("Which SQL dialect do you want to practice?")
    for i, d in enumerate(ordered, start=1):
        print(f"  {i}) {d.title}")
    try:
        choice = input("> ").strip()
    except EOFError:
        choice = ""
    mapping = {"1": "standard", "2": "mysql", "3": "bigquery", "4": "mysql_server"}
    key = mapping.get(choice, choice or "standard")
    try:
        return dialects.resolve(key)
    except ValueError:
        print("(not recognised — using Standard / DuckDB)")
        return dialects.DIALECTS["standard"]


def _resolve_dialect(arg: str | None, interactive_ok: bool) -> dialects.Dialect:
    if arg:
        return dialects.resolve(arg)
    if interactive_ok and sys.stdin.isatty():
        return _choose_dialect()
    return dialects.DIALECTS[dialects.DEFAULT_DIALECT]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sqlpad", description="Local SQL practice with DuckDB.")
    parser.add_argument("--db", default=core.DEFAULT_DB, help="database file (default: practice.duckdb)")
    parser.add_argument("-d", "--dialect", default=None,
                        help="standard | mysql | bigquery | mysql_server (aliases: duckdb, bq, server)")
    sub = parser.add_subparsers(dest="cmd")

    p_watch = sub.add_parser("watch", help="watch a .sql file and re-run on save")
    p_watch.add_argument("file", nargs="?", default=None,
                         help="defaults to the dialect's scratch file")

    sub.add_parser("repl", help="interactive SQL prompt")

    sub.add_parser("ide", help="native PyQt5 SQL IDE (editor + results grid)")

    p_import = sub.add_parser("import", help="load a CSV or Excel file into a table")
    p_import.add_argument("file")
    p_import.add_argument("table")
    p_import.add_argument("--sheet", default="0",
                          help="Excel sheet index (0-based) or name; default 0")

    p_run = sub.add_parser("run", help="run one query and print results")
    p_run.add_argument("sql")

    sub.add_parser("tables", help="list tables in the active database")

    sub.add_parser("databases", help="list databases (folders under data/)")
    sub.add_parser("sync", help="load new/changed CSVs from data/ into their databases")
    p_reset = sub.add_parser("reset", help="rebuild a database from its CSVs (discards changes)")
    p_reset.add_argument("database")
    p_reset.add_argument("-y", "--yes", action="store_true", help="skip the confirmation prompt")

    args = parser.parse_args(argv)
    cmd = args.cmd or "watch"   # default action is the watcher

    try:
        if cmd == "watch":
            dial = _resolve_dialect(args.dialect, interactive_ok=True)
            watch_mod.watch(getattr(args, "file", None), db_path=args.db, dialect=dial)
            return 0

        if cmd == "repl":
            dial = _resolve_dialect(args.dialect, interactive_ok=True)
            repl_mod.repl(db_path=args.db, dialect=dial)
            return 0

        if cmd == "ide":
            from . import ide as ide_mod  # lazy: only import PyQt5 when needed
            dial = _resolve_dialect(args.dialect, interactive_ok=False)
            return ide_mod.run_ide(db_path=args.db, dialect=dial)

        # non-interactive commands: dialect only matters for its translation/macros
        dial = _resolve_dialect(args.dialect, interactive_ok=False)

        if cmd == "import":
            con = core.connect(args.db, dialect=dial)
            try:
                sheet = int(args.sheet) if args.sheet.isdigit() else args.sheet
                n = core.import_file(con, args.file, args.table, sheet=sheet)
                print(f"loaded {n} rows into '{args.table}' (db: {args.db})")
            finally:
                con.close()
            return 0

        if cmd == "run":
            con = core.connect(args.db, dialect=dial)
            try:
                for stmt in render.split_statements(args.sql, dial.key):
                    res = core.run_statement(con, stmt, dial)
                    if not res.ok:
                        print(f"Error: {res.error}", file=sys.stderr)
                        return 1
                    if res.has_rows:
                        print(render.render_table(res.columns, res.rows))
                    else:
                        print("ok")
                    for note in res.notes:
                        print(note)
            finally:
                con.close()
            return 0

        if cmd == "tables":
            con = core.connect(args.db)
            try:
                tables = core.list_tables(con)
                print("\n".join(tables) if tables else "(no tables)")
            finally:
                con.close()
            return 0

        if cmd == "databases":
            con = core.connect(args.db)
            try:
                repl_mod.show_databases(con)
            finally:
                con.close()
            return 0

        if cmd == "sync":
            con = core.connect(args.db, databases=False)
            try:
                repl_mod.print_sync(catalog.sync(con))
            finally:
                con.close()
            return 0

        if cmd == "reset":
            if not args.yes:
                answer = input(f"This DISCARDS all changes in '{args.database}' and "
                               "reloads its CSVs. Type the database name to confirm: ")
                if answer.strip() != args.database:
                    print("cancelled.")
                    return 1
            con = core.connect(args.db)
            try:
                repl_mod.print_sync(catalog.reset(con, args.database))
            finally:
                con.close()
            return 0
    except (ValueError, ServerError) as exc:   # unknown dialect / not resettable / no MySQL
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
