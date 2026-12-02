"""MySQL session behaviour around statements: transactions, AUTO_INCREMENT
counters after a failure, LAST_INSERT_ID().

DuckDB and MySQL disagree here:
  * after an error inside a transaction DuckDB aborts the whole transaction (a
    later COMMIT silently loses every change); MySQL undoes only the failed
    statement and keeps the transaction open;
  * DuckDB has no SAVEPOINT, no autocommit switch, and refuses COMMIT / ROLLBACK
    without a transaction (MySQL: no-ops);
  * MySQL commits implicitly before CREATE / ALTER / DROP / TRUNCATE / RENAME and
    START TRANSACTION, so a later ROLLBACK does not undo them;
  * a statement that fails before a row is stored (NOT NULL, too long, CHECK ...)
    consumes no AUTO_INCREMENT value in MySQL; a DuckDB sequence never goes back.

How it is done: `execute` (wired into core.run_statement) runs every statement.
The statements of an open transaction are remembered; when one fails, the DuckDB
transaction is rolled back, opened again and the earlier statements are run again
(ROLLBACK TO SAVEPOINT works the same way). AUTO_INCREMENT sequences are put back
where MySQL's counters would be. A transaction whose earlier statements cannot be
reproduced (RAND(), UUID()) is rolled back with a clear message instead.
"""

from __future__ import annotations

import re
import uuid
import weakref

from .. import translate as tr

_NOOP = 'SELECT 1 AS "Success" WHERE FALSE'
_STATES: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_AI_RE = re.compile(r"nextval\('((?:[^']|'')*_my_ai_[0-9a-f]+\"?)'\)", re.I)
_NAME = r"(`[^`]+`|[A-Za-z_$][\w$]*)"
_RANDOM = re.compile(r"\b(RAND|UUID|UUID_SHORT|RANDOM_BYTES|SYSDATE)\s*\(", re.I)
# statements whose replay changes nothing (not remembered in a transaction)
_READ_ONLY = {"SELECT", "SHOW", "DESCRIBE", "DESC", "EXPLAIN", "WITH", "TABLE", "VALUES", "("}
_WRITES = {"INSERT", "REPLACE", "UPDATE", "DELETE"}
_IMPLICIT_COMMIT = {"CREATE", "ALTER", "DROP", "TRUNCATE", "RENAME"}


class _State:
    def __init__(self):
        self.autocommit = True
        self.open = False               # a user transaction is open (DuckDB BEGIN done)
        self.read_only = False
        self.log: list[str] = []        # statements run in the open transaction
        self.savepoints: list[tuple[str, int]] = []   # (name lower, len(log))
        self.begin_seqs: dict = {}      # AUTO_INCREMENT counters at BEGIN
        self.begin_db = ""
        self.last_insert_id = 0


def state(con) -> _State:
    try:
        st = _STATES.get(con)
        if st is None:
            st = _STATES[con] = _State()
        return st
    except TypeError:                   # not weak-referenceable: one shared state
        return _FALLBACK


_FALLBACK = _State()


def register(con) -> None:
    st = state(con)
    from .helpers import BIGINT

    con.create_function("_my_last_insert_id", lambda: st.last_insert_id, [], BIGINT,
                        side_effects=True)


# --------------------------------------------------------------------------- #
#  Statement kinds
# --------------------------------------------------------------------------- #
def _strip_comments(sql: str) -> str:
    out = sql
    while True:
        new = re.sub(r"^\s*(--[^\n]*(\n|$)|#[^\n]*(\n|$)|/\*(?!!).*?\*/)", "", out, flags=re.S)
        if new == out:
            return out.strip().rstrip(";").strip()
        out = new


def _unquote(name: str) -> str:
    return name[1:-1] if name.startswith("`") else name


def classify(statement: str) -> tuple[str, str | None]:
    """(kind, argument). Kinds: begin, begin_ro, commit, commit_chain, rollback,
    rollback_to, savepoint, release, autocommit, implicit (commits first), write,
    read, other."""
    s = _strip_comments(statement)
    u = re.sub(r"\s+", " ", s).upper()
    m = re.fullmatch(r"START TRANSACTION( (WITH CONSISTENT SNAPSHOT|READ ONLY|READ WRITE)"
                     r"( ?, ?(WITH CONSISTENT SNAPSHOT|READ ONLY|READ WRITE))*)?|BEGIN( WORK)?", u)
    if m:
        return ("begin_ro" if "READ ONLY" in u else "begin"), None
    m = re.fullmatch(r"COMMIT( WORK)?( AND (NO )?CHAIN)?( (NO )?RELEASE)?", u)
    if m:
        if m.group(4) and not m.group(5):
            return "unsupported", "COMMIT ... RELEASE (it closes the connection)"
        return ("commit_chain" if m.group(2) and not m.group(3) else "commit"), None
    m = re.fullmatch(r"ROLLBACK( WORK)?( AND (NO )?CHAIN)?( (NO )?RELEASE)?", u)
    if m:
        if m.group(4) and not m.group(5):
            return "unsupported", "ROLLBACK ... RELEASE (it closes the connection)"
        return ("rollback_chain" if m.group(2) and not m.group(3) else "rollback"), None
    m = re.fullmatch(r"ROLLBACK(?:\s+WORK)?\s+TO\s+(?:SAVEPOINT\s+)?" + _NAME, s, re.I | re.S)
    if m:
        return "rollback_to", _unquote(m.group(1))
    m = re.fullmatch(r"SAVEPOINT\s+" + _NAME, s, re.I)
    if m:
        return "savepoint", _unquote(m.group(1))
    m = re.fullmatch(r"RELEASE\s+SAVEPOINT\s+" + _NAME, s, re.I)
    if m:
        return "release", _unquote(m.group(1))
    m = re.fullmatch(r"SET\s+(?:SESSION\s+|LOCAL\s+|@@SESSION\.|@@LOCAL\.|@@)?AUTOCOMMIT\s*:?=\s*"
                     r"('?)(\w+)\1", s, re.I)
    if m:
        value = m.group(2).upper()
        if value in ("1", "ON", "TRUE"):
            return "autocommit", "1"
        if value in ("0", "OFF", "FALSE"):
            return "autocommit", "0"
        return "bad_autocommit", m.group(2)
    words = u.split(" ")
    head = words[0] if words else ""
    if head.startswith("("):
        head = "("
    if head in ("CREATE", "DROP") and len(words) > 1 and words[1] in ("TEMPORARY", "TEMP"):
        return "write", None            # no implicit commit for temporary tables
    if head in _IMPLICIT_COMMIT or (head == "LOCK" and len(words) > 1 and words[1] == "TABLES"):
        return "implicit", head
    if head in _WRITES:
        return "write", None
    if head in _READ_ONLY:
        return "read", None
    return "other", head


def is_transaction_statement(statement: str) -> bool:
    return classify(statement)[0] in (
        "begin", "begin_ro", "commit", "commit_chain", "rollback", "rollback_chain",
        "rollback_to", "savepoint", "release", "autocommit", "bad_autocommit", "unsupported")


def rule_transactions(toks: list[tr.Tok]) -> list[tr.Tok]:
    """Transaction statements are carried out by `execute`; DuckDB runs a no-op."""
    sig = [t for t in toks if t.kind not in (tr.WS, tr.COMMENT)]
    if not sig or not sig[0].is_word("START", "BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT",
                                     "RELEASE", "SET"):
        return toks
    kind, arg = classify(tr.text_of(toks))
    if kind == "unsupported":
        raise tr.UnsupportedSQL(f"SQLPad limitation: {arg} is not supported")
    if kind == "bad_autocommit":
        raise tr.UnsupportedSQL(f"Not valid in MySQL 8: Variable 'autocommit' can't be set to "
                                f"the value of '{arg}' (ERROR 1231)")
    if is_transaction_statement(tr.text_of(toks)):
        return tr.tokenize_plain(_NOOP)
    return toks


# --------------------------------------------------------------------------- #
#  AUTO_INCREMENT counters
# --------------------------------------------------------------------------- #
def _q(name: str) -> str:
    return tr.quote_ident(name)


def counters(con) -> dict:
    """{(db, schema, table, column): (sequence reference, next value)}."""
    try:
        seqs = {(d.lower(), n): (last + 1 if last is not None else start)
                for d, n, start, last in con.execute(
                    "SELECT database_name, sequence_name, start_value, last_value "
                    "FROM duckdb_sequences() WHERE sequence_name LIKE '\\_my\\_ai\\_%' ESCAPE '\\'"
                ).fetchall()}
        cols = con.execute(
            "SELECT database_name, schema_name, table_name, column_name, column_default "
            "FROM duckdb_columns() WHERE column_default LIKE '%\\_my\\_ai\\_%' ESCAPE '\\'"
        ).fetchall()
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for db, schema, table, column, default in cols:
        m = _AI_RE.search(default or "")
        if not m:
            continue
        ref = m.group(1).replace("''", "'")
        name = ref.split(".")[-1].strip('"')
        nxt = seqs.get((db.lower(), name))
        if nxt is not None:
            out[(db, schema, table, column)] = (ref, nxt)
    return out


def _move_counter(con, key, ref: str, have: int, want: int) -> None:
    """Make the AUTO_INCREMENT column `key` hand out `want` next."""
    db, schema, table, column = key
    if want > have:
        con.execute(f"SELECT count(nextval({tr.quote_string(ref)})) FROM range({want - have})")
        return
    seq = f"_my_ai_{uuid.uuid4().hex[:12]}"
    path = ".".join(p if re.fullmatch(r"[A-Za-z_]\w*", p) else _q(p) for p in (db, "main", seq))
    temp = "TEMP " if db == "temp" else ""
    con.execute(f"CREATE {temp}SEQUENCE {path} START {max(want, 1)}")
    con.execute(f"ALTER TABLE {_q(db)}.{_q(schema)}.{_q(table)} ALTER COLUMN {_q(column)} "
                f"SET DEFAULT nextval({tr.quote_string(path)})")
    try:
        con.execute(f"DROP SEQUENCE IF EXISTS {ref}")
    except Exception:  # noqa: BLE001 - an unused sequence left behind is harmless
        pass


def set_counters(con, want: dict, only_back: bool = False) -> None:
    now = counters(con)
    for key, (_, target) in want.items():
        if key in now and now[key][1] != target and not (only_back and target > now[key][1]):
            _move_counter(con, key, now[key][0], now[key][1], target)


# --------------------------------------------------------------------------- #
#  Running statements
# --------------------------------------------------------------------------- #
class _Done:
    """A finished result (the DuckDB connection object is reused by later calls)."""

    def __init__(self, description, rows):
        self.description = description
        self._rows = rows

    def fetchall(self):
        return self._rows


def _run(con, sql: str) -> _Done:
    cur = con.execute(sql)
    description = cur.description if cur is not None else None
    rows = cur.fetchall() if description else []
    return _Done(description, rows)


def _current_db(con) -> str:
    return con.execute("SELECT current_database()").fetchone()[0]


def _begin(con, st: _State, read_only: bool = False) -> None:
    st.begin_seqs = counters(con)
    st.begin_db = _current_db(con)
    con.execute("BEGIN TRANSACTION")
    st.open, st.read_only, st.log, st.savepoints = True, read_only, [], []


def _end(con, st: _State, verb: str) -> None:
    if st.open:
        try:
            con.execute(verb)
        except Exception:  # noqa: BLE001 - e.g. nothing to roll back
            pass
    st.open, st.read_only, st.log, st.savepoints = False, False, [], []


def _dialect():
    from ..dialects import resolve

    return resolve("mysql")


def _replay(con, st: _State, statements: list[str], counters_after: dict, db_now: str) -> None:
    """Roll the DuckDB transaction back and run `statements` again in a new one."""
    try:
        con.execute("ROLLBACK")
    except Exception:  # noqa: BLE001
        pass
    set_counters(con, st.begin_seqs)            # the replay hands out the same ids
    con.execute("BEGIN TRANSACTION")
    dialect = _dialect()
    try:
        con.execute(f"USE {_q(st.begin_db)}")
        for statement in statements:
            if dialect.prepare is not None:
                dialect.prepare(con, statement)
            con.execute(dialect.translate(statement))
        set_counters(con, counters_after)
        con.execute(f"USE {_q(db_now)}")
    except Exception as exc:  # noqa: BLE001
        _end(con, st, "ROLLBACK")
        try:
            con.execute(f"USE {_q(db_now)}")
        except Exception:  # noqa: BLE001
            pass
        raise tr.UnsupportedSQL(
            "SQLPad: DuckDB cannot keep a transaction open after an error, and re-running "
            f"its earlier statements failed ({exc}); the whole transaction was ROLLED BACK. "
            "(MySQL would have kept it open.)") from exc


def _unreproducible(statements: list[str]) -> bool:
    return any(_RANDOM.search(s) for s in statements)


def _insert_info():
    from . import ddl

    return ddl.LAST_INSERT


def _after_insert(con, st: _State, result: _Done, info) -> None:
    """LAST_INSERT_ID(): the first id generated by the last INSERT that generated one."""
    if info is None:
        return
    key, generated, _ = info
    if generated is None:                       # INSERT ... SELECT: the rows inserted
        try:
            generated = int(result.fetchall()[0][0])
        except Exception:  # noqa: BLE001
            return
    if generated <= 0:
        return
    now = counters(con)
    if key in now:
        st.last_insert_id = now[key][1] - generated


def _after_insert_safe(con, st: _State, result: _Done, info) -> None:
    try:
        _after_insert(con, st, result, info)
    except Exception:  # noqa: BLE001 - the statement itself succeeded
        pass


def _keeps_counter(error: str, info) -> bool:
    """Does MySQL use up the AUTO_INCREMENT values of this failed INSERT?

    A duplicate key is found after the id is taken (used up); NOT NULL, a value too
    long, CHECK ... fail before (nothing used) - for a one-row INSERT. For several rows
    MySQL takes the ids of all rows once the first one is stored: kept as DuckDB did."""
    if "Duplicate key" in error or "duplicate key" in error:
        return True
    return info is None or info[2] != 1


def execute(con, statement: str, sql: str):
    """Run translated `sql` for the MySQL `statement` with MySQL's session semantics."""
    st = state(con)
    kind, arg = classify(statement)

    if kind in ("begin", "begin_ro"):
        if st.open:
            _end(con, st, "COMMIT")             # implicit commit
        _begin(con, st, read_only=kind == "begin_ro")
        return _run(con, sql)
    if kind in ("commit", "commit_chain", "rollback", "rollback_chain"):
        was_open = st.open
        _end(con, st, "COMMIT" if kind.startswith("commit") else "ROLLBACK")
        if kind.endswith("chain") and was_open:
            _begin(con, st)
        return _run(con, sql)
    if kind == "autocommit":
        if arg == "1":
            if st.open:
                _end(con, st, "COMMIT")         # MySQL commits when autocommit goes back on
            st.autocommit = True
        else:
            st.autocommit = False
        return _run(con, sql)
    if kind in ("savepoint", "release", "rollback_to"):
        name = arg.lower()
        if kind == "savepoint":
            if not st.open and not st.autocommit:
                _begin(con, st)
            if st.open:
                st.savepoints = [s for s in st.savepoints if s[0] != name]
                st.savepoints.append((name, len(st.log)))
            return _run(con, sql)
        at = next((k for k, s in enumerate(st.savepoints) if s[0] == name), None) \
            if st.open else None
        if at is None:
            raise tr.UnsupportedSQL(f"Not valid in MySQL 8: SAVEPOINT {arg} does not exist "
                                    "(ERROR 1305)")
        if kind == "release":
            st.savepoints = st.savepoints[:at]
            return _run(con, sql)
        keep = st.log[:st.savepoints[at][1]]
        if len(keep) < len(st.log):
            if _unreproducible(keep):
                raise tr.UnsupportedSQL(
                    "SQLPad limitation: ROLLBACK TO SAVEPOINT runs the statements before the "
                    "savepoint again, and they use RAND() / UUID(), which cannot be repeated "
                    "exactly (nothing was changed; use ROLLBACK)")
            _replay(con, st, keep, counters(con), _current_db(con))   # ids stay used
            st.log = keep
        st.savepoints = st.savepoints[:at + 1]
        return _run(con, sql)

    if kind == "implicit" and st.open:
        _end(con, st, "COMMIT")
    if st.open and st.read_only and kind in ("write", "implicit"):
        raise tr.UnsupportedSQL("Not valid in MySQL 8: Cannot execute statement in a READ ONLY "
                                "transaction (ERROR 1792)")
    if not st.open and not st.autocommit and kind not in ("implicit",):
        _begin(con, st)

    info = _insert_info() if kind == "write" else None
    if st.open:
        before = counters(con) if kind == "write" else {}
        db_now = _current_db(con)
        try:
            result = _run(con, sql)
        except Exception as exc:
            error = str(exc)
            if "transaction is aborted" in error.lower() or _aborted(con):
                after = counters(con)
                target = after if _keeps_counter(error, info) else {**after, **{
                    k: v for k, v in before.items() if k in after}}
                if _unreproducible(st.log):
                    _end(con, st, "ROLLBACK")
                    set_counters(con, target, only_back=True)
                    raise tr.UnsupportedSQL(
                        f"{error}\nSQLPad: DuckDB cannot keep a transaction open after an "
                        "error, and the transaction's earlier statements use RAND() / UUID(), "
                        "which cannot be repeated exactly: the whole transaction was ROLLED "
                        "BACK. (MySQL would have undone only this statement.)") from exc
                _replay(con, st, st.log, target, db_now)
            raise
        if kind != "read":
            st.log.append(statement)
        if kind == "write":
            _after_insert_safe(con, st, result, info)
        return result

    if kind not in ("write", "implicit"):
        return _run(con, sql)
    before = counters(con) if kind == "write" else {}
    try:
        con.execute("BEGIN TRANSACTION")
    except Exception:  # noqa: BLE001 - e.g. a transaction opened outside SQLPad
        return _run(con, sql)
    try:
        result = _run(con, sql)
        con.execute("COMMIT")
    except Exception as exc:
        try:
            con.execute("ROLLBACK")
        except Exception:  # noqa: BLE001
            pass
        if kind == "write" and not _keeps_counter(str(exc), info):
            set_counters(con, before, only_back=True)
        raise
    if kind == "write":
        _after_insert_safe(con, st, result, info)
    return result


def _aborted(con) -> bool:
    try:
        con.execute("SELECT 1").fetchall()
        return False
    except Exception as exc:  # noqa: BLE001
        return "aborted" in str(exc).lower()


PRELUDE = [
    "CREATE OR REPLACE TEMP MACRO last_insert_id() AS _my_last_insert_id()",
]
def _h_last_insert_id(args):
    if args:
        raise tr.UnsupportedSQL("SQLPad limitation: LAST_INSERT_ID(expr) (setting the value) is "
                                "not supported; LAST_INSERT_ID() is")
    return None


HANDLERS: dict = {"LAST_INSERT_ID": _h_last_insert_id}
PRE_RULES = [rule_transactions]
POST_RULES: list = []
