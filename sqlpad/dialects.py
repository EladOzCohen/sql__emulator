"""SQL dialect profiles.

SQLPad always runs on DuckDB underneath. A *dialect* adds a compatibility
"prelude" of TEMP macros so that syntax from MySQL or BigQuery runs unchanged,
plus a cheat-sheet of the differences that can't be papered over (those are
parser-level and no macro can fix them).

TEMP macros live only for the session and vanish on disconnect, so switching
dialects never contaminates your saved tables or another dialect.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from . import bigquery as _bigquery
from . import mysql as _mysql


@dataclass(frozen=True)
class Dialect:
    key: str
    title: str
    prompt: str
    scratch: str
    prelude: list[str] = field(default_factory=list)     # TEMP macros etc.
    session: list[str] = field(default_factory=list)     # SET ... statements
    translate: Callable[[str], str] | None = None        # SQL text -> DuckDB SQL
    register: Callable[[object], None] | None = None     # add Python functions
    lint: Callable[[object, str], "str | None"] | None = None   # why the source engine rejects it
    cheatsheet: str = ""
    explain_error: Callable[[str], str] | None = None    # add what the engine error means here
    prepare: Callable[[object, str], None] | None = None   # look at the schema before translating
    server: bool = False                                  # runs on a real MySQL server (server.py)
    execute: Callable[[object, str, str], object] | None = None  # (con, statement, sql) -> cursor

    def apply(self, con) -> None:
        """Configure a fresh connection for this dialect (session-only)."""
        for stmt in self.session:
            con.execute(stmt)
        if self.register is not None:
            self.register(con)
        for stmt in self.prelude:
            try:
                con.execute(stmt)
            except Exception as exc:  # noqa: BLE001 - one bad macro must not break the session
                import sys
                print(f"sqlpad: dialect '{self.key}' setup failed for "
                      f"{stmt[:70]!r}: {str(exc).splitlines()[0]}", file=sys.stderr)


# --------------------------------------------------------------------------- #
#  Standard / DuckDB — no translation, the engine's own friendly SQL
# --------------------------------------------------------------------------- #
_STANDARD = Dialect(
    key="standard",
    title="Standard / DuckDB",
    prompt="sql> ",
    scratch="query.sql",
    prelude=[],
    cheatsheet=(
        "Standard / DuckDB — the engine's native SQL. Friendly extras you can use:\n"
        "  SELECT * EXCLUDE (col)         drop columns from *\n"
        "  SELECT * REPLACE (x+1 AS x)    transform a column in *\n"
        "  GROUP BY ALL / ORDER BY ALL    group/order by every non-aggregate\n"
        "  QUALIFY <window predicate>     filter on window functions\n"
        "  SELECT 1 a, 2 b,              trailing commas are fine\n"
    ),
)


# --------------------------------------------------------------------------- #
#  MySQL-flavored
# --------------------------------------------------------------------------- #
_MYSQL = Dialect(
    key="mysql",
    title="MySQL-flavored",
    prompt="mysql> ",
    scratch="query_mysql.sql",
    session=_mysql.SESSION,
    translate=_mysql.build_translator(),
    lint=_mysql.lint.check,
    prepare=_mysql.semantics.prepare,
    execute=_mysql.execute,
    explain_error=_mysql.lint.explain_error,
    register=_mysql.register,
    prelude=_mysql.prelude(),
    cheatsheet=(
        "MySQL (runs on DuckDB; your query is translated: the 'SQL' button shows it)\n"
        "Works as in MySQL: joins, CTEs (incl. RECURSIVE), window functions and frames,\n"
        "  WITH ROLLUP, date / string / math / control functions, case-insensitive text,\n"
        "  backticks, LIMIT a, b, CAST / CONVERT, GROUP_CONCAT, SHOW / DESCRIBE,\n"
        "  CREATE TABLE as in a MySQL script, INSERT / UPDATE / DELETE (with JOIN).\n"
        "\n"
        "How to read an error:\n"
        "  'Not valid in MySQL 8'  real MySQL rejects this too; the message says what to write.\n"
        "  'SQLPad limitation'     your SQL is valid MySQL, SQLPad cannot run it.\n"
        "  '[SQLPad note]'         an engine error that MAY be SQLPad's fault: check with the SQL button.\n"
        "\n"
        "Known differences:\n"
        "  '/' and AVG show full precision (MySQL shows 4 extra digits): use ROUND(x, 4).\n"
        "  date + 1 and date - date are refused (MySQL returns nonsense): use DATEDIFF / INTERVAL.\n"
        "  GROUP BY a primary key does not let you select the table's other columns.\n"
        "  Not supported: @user variables, most ALTER TABLE forms, zero dates, CREATE DATABASE.\n"
        "  Text in arithmetic ('1' + 1) and in ABS / FLOOR / CEIL / SIGN is an error.\n"
        "  IFNULL(text_column, 0) fails: use a text default. TIME values are text.\n"
        "  CSV columns get guessed types: an all-empty column is text, decimals are DOUBLE.\n"
        "  Not every MySQL error is reproduced: SQL that runs here can still fail in MySQL.\n"
    ),
)


# --------------------------------------------------------------------------- #
#  BigQuery (GoogleSQL)
# --------------------------------------------------------------------------- #
_BIGQUERY = Dialect(
    key="bigquery",
    title="BigQuery (GoogleSQL)",
    prompt="bq> ",
    scratch="query_bigquery.sql",
    session=_bigquery.SESSION,
    translate=_bigquery.build_translator(),
    register=_bigquery.register,
    prelude=_bigquery.prelude(),
    cheatsheet=(
        "BigQuery / GoogleSQL (runs on DuckDB). Works natively — write it as-is:\n"
        "  QUALIFY, GROUP BY alias, GROUP BY ALL, trailing commas\n"
        "  COUNT_IF, APPROX_COUNT_DISTINCT, LOGICAL_AND/OR (as bool_and/bool_or)\n"
        "  STARTS_WITH, ENDS_WITH, REGEXP_EXTRACT, STRING_AGG, ARRAY_AGG, UNNEST\n"
        "Provided via the prelude:\n"
        "  SAFE_DIVIDE / SAFE_ADD / SAFE_SUBTRACT / SAFE_MULTIPLY / SAFE_NEGATE\n"
        "  FORMAT_DATE / PARSE_DATE / FORMAT_TIMESTAMP / PARSE_TIMESTAMP\n"
        "  REGEXP_CONTAINS, SPLIT, GENERATE_ARRAY\n"
        "\n"
        "Parser-level differences no macro can fix — translate these by hand:\n"
        "  SELECT * EXCEPT(col)        ->  SELECT * EXCLUDE (col)\n"
        "  SAFE_CAST(x AS INT64)       ->  TRY_CAST(x AS BIGINT)\n"
        "  DATE_TRUNC(d, MONTH)        ->  date_trunc('month', d)\n"
        "  DATE_DIFF(d1, d2, DAY)      ->  date_diff('day', d2, d1)   (note order)\n"
        "  STRUCT(1 AS a, 2 AS b)      ->  {'a': 1, 'b': 2}\n"
        "  UNNEST(arr) AS x            ->  UNNEST(arr) AS t(x)\n"
        "  COUNTIF(cond)               ->  count_if(cond)  (underscore)\n"
        "  SAFE.FN(...) prefix         ->  not supported; use the plain function\n"
        "  INT64/FLOAT64/STRING types  ->  BIGINT/DOUBLE/VARCHAR\n"
    ),
)


# --------------------------------------------------------------------------- #
#  MySQL on a real server — no emulation: every result and error is MySQL's own
# --------------------------------------------------------------------------- #
_MYSQL_SERVER = Dialect(
    key="mysql_server",
    title="MySQL (real server)",
    prompt="mysql8> ",
    scratch="query_mysql.sql",
    server=True,
    cheatsheet=(
        "MySQL (real server): your SQL runs on the MySQL server installed on this\n"
        "computer, exactly as written. Results and errors are MySQL's own, nothing\n"
        "is translated or emulated. Errors look like 'ERROR 1054: Unknown column ...'.\n"
        "\n"
        "Every data/<folder> is a database (USE shop;), every CSV in it a table.\n"
        "`practice` holds tables you create by hand. Settings: ~/.sqlpad_server.cnf\n"
    ),
)


DIALECTS: dict[str, Dialect] = {
    d.key: d for d in (_STANDARD, _MYSQL, _BIGQUERY, _MYSQL_SERVER)
}

# friendly aliases accepted on the command line / menu
_ALIASES = {
    "duckdb": "standard",
    "std": "standard",
    "default": "standard",
    "my": "mysql",
    "sql": "standard",
    "bq": "bigquery",
    "google": "bigquery",
    "googlesql": "bigquery",
    "server": "mysql_server",
    "real": "mysql_server",
    "mysql8": "mysql_server",
    "mysql-server": "mysql_server",
    "mysqlserver": "mysql_server",
}

DEFAULT_DIALECT = "standard"


def resolve(key: str | None) -> Dialect:
    """Map a user-supplied key/alias to a Dialect (defaults to standard)."""
    if not key:
        return DIALECTS[DEFAULT_DIALECT]
    norm = key.strip().lower()
    norm = _ALIASES.get(norm, norm)
    if norm not in DIALECTS:
        raise ValueError(
            f"unknown dialect '{key}'. choose: "
            + ", ".join(DIALECTS) + " (or aliases: bq, duckdb, my, server)"
        )
    return DIALECTS[norm]
