"""MySQL data setup and DML: CREATE / DROP / TRUNCATE TABLE, INSERT / REPLACE,
UPDATE, DELETE and the SET lines found in pasted MySQL scripts.

Principle: the data afterwards must be what MySQL 8 would hold. A form that
cannot be reproduced raises `tr.UnsupportedSQL` (nothing runs); it is never
passed to DuckDB to run with different semantics.

How the harder parts work:
  * multi-table DELETE / UPDATE collect the target's rowids (and the new
    values) in a subquery over the user's own table references;
  * AUTO_INCREMENT is a column default `nextval('..._my_ai_xxxx')`. Before a
    statement touches such a table the sequence is moved past max(column), so
    explicitly loaded ids are never handed out again;
  * ON UPDATE CURRENT_TIMESTAMP is remembered as a column comment and added to
    later UPDATE statements.

Everything is read from the DuckDB catalog while translating; translating has no
side effects. Generated function calls are spelled `system.main.fn` so that no
MySQL handler or macro rewrites them.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from .. import translate as tr

_CON = None          # the connection of the current session (set by register)
# the INSERT just translated, if its table has AUTO_INCREMENT (read by session.py):
# ((db, schema, table, column), ids it generates or None = one per row inserted, rows or None)
LAST_INSERT = None

_ON_UPDATE = "sqlpad:on_update"
_ON_UPDATE_FSP = "sqlpad:on_update_fsp"
_AI_RE = re.compile(r"nextval\('((?:[^']|'')*_my_ai_[0-9a-f]+\"?)'\)", re.I)
_NOW_SECONDS = "system.main.date_trunc('second', system.main.current_localtimestamp())"
_NOW_FULL = "system.main.current_localtimestamp()"
_NOOP = 'SELECT 1 AS "Success" WHERE FALSE'     # run_statement shows no result for this
_AGGREGATES = {"SUM", "COUNT", "AVG", "MIN", "MAX", "GROUP_CONCAT", "STD", "STDDEV",
               "VARIANCE", "BIT_AND", "BIT_OR", "BIT_XOR", "JSON_ARRAYAGG",
               "JSON_OBJECTAGG", "OVER"}


def register(con) -> None:
    global _CON
    _CON = con


def _fail(message: str):
    raise tr.UnsupportedSQL(f"SQLPad: {message} (nothing was changed)")


# --------------------------------------------------------------------------- #
#  Token cursor
# --------------------------------------------------------------------------- #
class _Cur:
    """The significant tokens of a statement; text slices keep the original spacing."""

    def __init__(self, toks: list[tr.Tok]):
        self.toks = toks
        self.idx = [i for i, t in enumerate(toks) if t.kind not in (tr.WS, tr.COMMENT)]
        self.s = [toks[i] for i in self.idx]
        self.n = len(self.s)

    def word(self, i: int, *names: str) -> bool:
        return 0 <= i < self.n and self.s[i].is_word(*names)

    def punct(self, i: int, *chars: str) -> bool:
        return 0 <= i < self.n and self.s[i].is_punct(*chars)

    def up(self, i: int) -> str:
        return self.s[i].upper if 0 <= i < self.n and self.s[i].kind == tr.WORD else ""

    def close(self, i: int) -> int:
        """Position of the ')' matching the '(' at position i."""
        depth = 0
        for j in range(i, self.n):
            if self.s[j].is_punct("("):
                depth += 1
            elif self.s[j].is_punct(")"):
                depth -= 1
                if depth == 0:
                    return j
        _fail("unbalanced parentheses")

    def find(self, start: int, end: int, test) -> int:
        """First position in [start, end) at parenthesis depth 0 passing test, else -1."""
        depth = 0
        for j in range(start, end):
            t = self.s[j]
            if t.is_punct("(", "[", "{"):
                depth += 1
            elif t.is_punct(")", "]", "}"):
                depth -= 1
            elif depth == 0 and test(j):
                return j
        return -1

    def split(self, start: int, end: int) -> list[tuple[int, int]]:
        """[start, end) split at top-level commas."""
        out = []
        while True:
            j = self.find(start, end, lambda k: self.punct(k, ","))
            if j < 0:
                out.append((start, end))
                return out
            out.append((start, j))
            start = j + 1

    def text(self, start: int, end: int) -> str:
        if start >= end:
            return ""
        return tr.text_of(self.toks[self.idx[start]:self.idx[end - 1] + 1])

    def name(self, i: int) -> tuple[list[str], int]:
        """`a`, `a.b`, `a.b.c` at position i -> (parts, next position)."""
        if not (i < self.n and self.s[i].kind == tr.WORD):
            _fail("expected a table or column name")
        parts = [_ident(self.s[i])]
        i += 1
        while self.punct(i, ".") and i + 1 < self.n and self.s[i + 1].kind == tr.WORD:
            parts.append(_ident(self.s[i + 1]))
            i += 2
        return parts, i


def _ident(t: tr.Tok) -> str:
    return t.value if t.value is not None else t.text.strip('"')


def _q(name: str) -> str:
    return tr.quote_ident(name)


def _qn(parts: list[str]) -> str:
    return ".".join(_q(p) for p in parts)


def _lit(value: str) -> str:
    return tr.quote_string(value)


# --------------------------------------------------------------------------- #
#  Catalog
# --------------------------------------------------------------------------- #
@dataclass
class _Column:
    name: str
    default: str | None
    comment: str | None
    type: str


@dataclass
class _Table:
    db: str
    schema: str
    name: str
    sql: str
    columns: list[_Column] = field(default_factory=list)
    keys: list[list[str]] = field(default_factory=list)   # PRIMARY KEY / UNIQUE, lower case

    @property
    def full(self) -> str:
        return _qn([self.db, self.schema, self.name])

    def column(self, name: str) -> _Column | None:
        return next((c for c in self.columns if c.name.lower() == name.lower()), None)

    @property
    def auto(self) -> tuple[_Column, str] | None:
        """(column, sequence name) of the AUTO_INCREMENT column."""
        for c in self.columns:
            m = _AI_RE.search(c.default or "")
            if m:
                return c, m.group(1).replace("''", "'")
        return None


def _rows(sql: str, params: list) -> list[tuple]:
    if _CON is None:
        _fail("no database connection to check the table against")
    return _CON.execute(sql, params).fetchall()


def _lookup(parts: list[str]) -> _Table | None:
    """The base table `parts` refers to (temporary tables first); None if none."""
    current = _rows("SELECT system.main.current_database()", [])[0][0]
    low = [p.lower() for p in parts]
    if len(low) == 1:
        wanted = [("temp", "main", low[0]), (current.lower(), "main", low[0])]
    elif len(low) == 2:
        wanted = [(low[0], "main", low[1]), (current.lower(), low[0], low[1])]
        if low[0] == current.lower():
            wanted.insert(0, ("temp", "main", low[1]))
    else:
        wanted = [tuple(low[-3:])]
    for db, schema, name in wanted:
        found = _rows(
            "SELECT database_name, schema_name, table_name, sql FROM duckdb_tables() "
            "WHERE lower(database_name) = lower(?) AND lower(schema_name) = lower(?) "
            "AND lower(table_name) = lower(?)", [db, schema, name])
        if not found:
            continue
        table = _Table(*found[0])
        key = [table.db, table.schema, table.name]
        where = "WHERE database_name = ? AND schema_name = ? AND table_name = ?"
        table.columns = [_Column(*r) for r in _rows(
            "SELECT column_name, column_default, comment, data_type FROM duckdb_columns() "
            f"{where} ORDER BY column_index", key)]
        table.keys = [[c.lower() for c in r[0]] for r in _rows(
            f"SELECT constraint_column_names FROM duckdb_constraints() {where} "
            "AND constraint_type IN ('PRIMARY KEY', 'UNIQUE') ORDER BY constraint_index", key)]
        for (exprs,) in _rows(f"SELECT expressions FROM duckdb_indexes() {where} AND is_unique",
                              key):
            cols = [e.strip().strip("'\"").lower() for e in str(exprs).strip("[]").split(",")]
            table.keys.append(cols)
        return table
    return None


# --------------------------------------------------------------------------- #
#  AUTO_INCREMENT
# --------------------------------------------------------------------------- #
def _new_sequence(db: str, temp: bool, start: int = 1) -> tuple[str, str]:
    """(CREATE SEQUENCE statement, the name to put inside nextval('...'))."""
    seq = f"_my_ai_{uuid.uuid4().hex[:12]}"
    path = ["temp" if temp else db, "main", seq]
    ref = ".".join(p if re.fullmatch(r"[A-Za-z_]\w*", p) else _q(p) for p in path)
    create = f"CREATE {'TEMP ' if temp else ''}SEQUENCE {ref} START {start}"
    return create, ref


def _sync_auto(table: _Table) -> list[str]:
    """Statements that move the sequence past the ids already in the table."""
    auto = table.auto
    if auto is None:
        return []
    column, ref = auto
    seq = ref.split(".")[-1].strip('"')
    state = _rows("SELECT last_value, start_value FROM duckdb_sequences() "
                  "WHERE sequence_name = ? AND database_name = ?", [seq, table.db])
    if not state:
        _fail(f"the AUTO_INCREMENT sequence of table '{table.name}' is missing")
    last, start = state[0]
    next_free = start if last is None else last + 1
    top = _rows(f"SELECT system.main.max({_q(column.name)}) FROM {table.full}", [])[0][0]
    if top is None or top < next_free:
        return []
    gap = int(top) - next_free + 1
    if gap <= 2_000_000:
        return [f"(SELECT system.main.count(system.main.nextval({_lit(ref)})) "
                f"FROM system.main.range({gap}))"]
    create, new_ref = _new_sequence(table.db, table.db == "temp", int(top) + 1)
    return [create, f"ALTER TABLE {table.full} ALTER COLUMN {_q(column.name)} "
                    f"SET DEFAULT nextval({_lit(new_ref)})"]


# --------------------------------------------------------------------------- #
#  Table references (the part between FROM / UPDATE and WHERE / SET)
# --------------------------------------------------------------------------- #
_NOT_AN_ALIAS = {"JOIN", "INNER", "LEFT", "RIGHT", "CROSS", "NATURAL", "ON", "USING", "WHERE",
                 "STRAIGHT_JOIN", "OUTER", "FULL", "USE", "FORCE", "IGNORE", "SET", "ORDER",
                 "LIMIT", "PARTITION", "GROUP", "AS"}


@dataclass
class _Ref:
    parts: list[str] | None      # None: derived table
    alias: str | None

    @property
    def exposed(self) -> str:
        return self.alias if self.alias is not None else self.parts[-1]


def _table_refs(c: _Cur, start: int, end: int) -> list[_Ref]:
    refs: list[_Ref] = []
    i, expect = start, True
    while i < end:
        if expect:
            if c.punct(i, "("):
                if not c.word(i + 1, "SELECT", "WITH"):
                    _fail("a parenthesised join is not supported in DELETE / UPDATE")
                parts, i = None, c.close(i) + 1
            else:
                parts, i = c.name(i)
            alias = None
            if c.word(i, "AS") and i + 1 < end:
                alias, i = _ident(c.s[i + 1]), i + 2
            elif i < end and c.s[i].kind == tr.WORD and c.up(i) not in _NOT_AN_ALIAS:
                alias, i = _ident(c.s[i]), i + 1
            if parts is None and alias is None:
                _fail("every derived table needs an alias")
            refs.append(_Ref(parts, alias))
            expect = False
        elif c.punct(i, "("):
            i = c.close(i) + 1
        else:
            expect = c.punct(i, ",") or c.word(i, "JOIN", "STRAIGHT_JOIN")
            i += 1
    if not refs or expect:
        _fail("cannot read the table list")
    names = [r.exposed.lower() for r in refs]
    if any(names.count(r.exposed.lower()) > 1 and r.alias is not None for r in refs):
        _fail("not unique table/alias")
    return refs


def _match_ref(refs: list[_Ref], qualifier: list[str]) -> _Ref:
    """The table reference a name such as `a` or `db.t` points at."""
    low = [p.lower() for p in qualifier]
    hits = []
    for r in refs:
        if len(low) == 1:
            if r.exposed.lower() == low[0]:
                hits.append(r)
        elif r.alias is None and r.parts is not None:
            have = [p.lower() for p in r.parts]
            if have == low or (len(have) == 1 and have[0] == low[-1]):
                hits.append(r)
    if len(hits) != 1:
        _fail(f"unknown or ambiguous table '{'.'.join(qualifier)}' in the table list "
              "(a table that has an alias must be referred to by the alias)")
    return hits[0]


def _base_table(parts: list[str]) -> _Table:
    table = _lookup(parts)
    if table is None:
        _fail(f"table '{'.'.join(parts)}' does not exist (views and CTEs cannot be changed)")
    return table


def _need_rowid(table: _Table) -> None:
    if table.column("rowid") is not None:
        _fail(f"table '{table.name}' has a column named rowid, so this form cannot be "
              "reproduced safely")


# --------------------------------------------------------------------------- #
#  DELETE
# --------------------------------------------------------------------------- #
def _clauses(c: _Cur, start: int, words: tuple[str, ...]) -> dict[str, tuple[int, int]]:
    """Top-level clauses from `start`: {word: (body start, body end)}."""
    marks = []
    i = start
    while True:
        j = c.find(i, c.n, lambda k: c.up(k) in words)
        if j < 0:
            break
        marks.append(j)
        i = j + 1
    out: dict[str, tuple[int, int]] = {}
    order = [words.index(c.up(m)) for m in marks]
    if order != sorted(set(order)):
        _fail("clauses are repeated or out of order")
    for k, m in enumerate(marks):
        end = marks[k + 1] if k + 1 < len(marks) else c.n
        out[c.up(m)] = (m + 1, end)
    if (marks[0] if marks else c.n) != start:
        _fail(f"unsupported syntax near '{c.text(start, marks[0] if marks else c.n)[:60]}'")
    return out


def _reject_words(c: _Cur, start: int, words: tuple[str, ...], what: str) -> None:
    j = c.find(start, c.n, lambda k: c.up(k) in words)
    if j >= 0:
        _fail(f"{c.up(j)} is not supported in {what}")


def _order_limit(c: _Cur, clauses: dict[str, tuple[int, int]], verb: str) -> str:
    tail = ""
    if "ORDER" in clauses:
        tail += f" ORDER {c.text(*clauses['ORDER'])}"
    if "LIMIT" in clauses:
        a, b = clauses["LIMIT"]
        if b - a != 1 or c.s[a].kind != tr.NUM or not c.s[a].text.isdigit():
            _fail(f"{verb} ... LIMIT takes a single row count")
        tail += f" LIMIT {c.s[a].text}"
    return tail


def _do_delete(c: _Cur) -> str:
    i = 1
    while c.word(i, "LOW_PRIORITY", "QUICK", "IGNORE"):
        i += 1
    _reject_words(c, i, ("RETURNING",), "a MySQL DELETE")

    def target(j: int) -> tuple[list[str], int]:
        parts, j = c.name(j)
        if c.punct(j, ".") and c.punct(j + 1, "*"):
            j += 2
        return parts, j

    if c.word(i, "FROM"):
        parts, j = target(i + 1)
        alias, k = None, j
        if c.word(k, "AS") and k + 1 < c.n:
            alias, k = _ident(c.s[k + 1]), k + 2
        elif k < c.n and c.s[k].kind == tr.WORD and c.up(k) not in _NOT_AN_ALIAS:
            alias, k = _ident(c.s[k]), k + 1
        if alias is None and c.word(j, "USING"):
            return _multi_delete(c, parts, j + 1)
        if c.punct(k, ",") or c.word(k, "USING"):
            _fail("deleting from more than one table in one statement is not supported")
        # single-table form
        cl = _clauses(c, k, ("WHERE", "ORDER", "LIMIT"))
        table = _base_table(parts)
        sync = _sync_auto(table)
        source = _qn(parts) + (f" AS {_q(alias)}" if alias is not None else "")
        where = f" WHERE {c.text(*cl['WHERE'])}" if "WHERE" in cl else ""
        if "WHERE" in cl and not c.text(*cl["WHERE"]):
            _fail("empty WHERE clause")
        if "ORDER" not in cl and "LIMIT" not in cl:
            return "; ".join(sync + [f"DELETE FROM {source}{where}"])
        _need_rowid(table)
        tail = _order_limit(c, cl, "DELETE")
        ref = _q(alias if alias is not None else parts[-1])
        return "; ".join(sync + [
            f"DELETE FROM {_qn(parts)} WHERE rowid IN "
            f"(SELECT {ref}.rowid FROM {source}{where}{tail})"])

    parts, j = target(i)
    if c.punct(j, ","):
        _fail("deleting from more than one table in one statement is not supported; "
              "write one DELETE per table")
    if not c.word(j, "FROM"):
        _fail("unsupported DELETE form")
    return _multi_delete(c, parts, j + 1)


def _multi_delete(c: _Cur, target: list[str], start: int) -> str:
    _reject_words(c, start, ("ORDER", "LIMIT", "GROUP", "HAVING", "UNION", "RETURNING"),
                  "a multi-table DELETE")
    w = c.find(start, c.n, lambda k: c.word(k, "WHERE"))
    end = w if w >= 0 else c.n
    refs = _table_refs(c, start, end)
    ref = _match_ref(refs, target)
    if ref.parts is None:
        _fail("the table to delete from cannot be a derived table")
    table = _base_table(ref.parts)
    _need_rowid(table)
    where = ""
    if w >= 0:
        if not c.text(w + 1, c.n):
            _fail("empty WHERE clause")
        where = f" WHERE {c.text(w + 1, c.n)}"
    sql = (f"DELETE FROM {table.full} WHERE rowid IN "
           f"(SELECT {_q(ref.exposed)}.rowid FROM {c.text(start, end)}{where})")
    return "; ".join(_sync_auto(table) + [sql])


# --------------------------------------------------------------------------- #
#  Assignments (UPDATE ... SET, ON DUPLICATE KEY UPDATE, INSERT ... SET)
# --------------------------------------------------------------------------- #
def _assignments(c: _Cur, start: int, end: int) -> list[tuple[list[str], int, int]]:
    """[(target name parts, value start, value end)]."""
    out = []
    for a, b in c.split(start, end):
        if a >= b:
            _fail("empty assignment")
        parts, j = c.name(a)
        if not (c.punct(j, "=", ":=") and j + 1 < b):
            _fail(f"cannot read the assignment '{c.text(a, b)[:60]}'")
        out.append((parts, j + 1, b))
    return out


def _column_refs(c: _Cur, a: int, b: int):
    """(column name lower, qualifier lower or None) for every identifier in [a, b)."""
    for k in range(a, b):
        t = c.s[k]
        if t.kind != tr.WORD or c.punct(k + 1, "(", ".") or c.word(k - 1, "AS"):
            continue
        qualifier = None
        if c.punct(k - 1, ".") and k - 2 >= a:
            qualifier = _ident(c.s[k - 2]).lower()
        yield _ident(t).lower(), qualifier


def _check_order(c: _Cur, items: list[tuple[str, int, int]], own: set[str]) -> None:
    """MySQL assigns left to right (a later value sees the new one); DuckDB does not."""
    done: list[str] = []
    for column, a, b in items:
        for name, qualifier in _column_refs(c, a, b):
            if name in done and (qualifier is None or qualifier in own):
                _fail(f"'{name}' is assigned and then read by a later assignment. MySQL "
                      "would use the new value and DuckDB the old one: reorder the "
                      "assignments or use two statements")
        if column in done:
            _fail(f"column '{column}' is assigned twice")
        done.append(column)


def _differs(column: str, value: str) -> str:
    """Case-sensitive 'the stored value changes' test."""
    return (f"system.main.encode(({column})::VARCHAR) IS DISTINCT FROM "
            f"system.main.encode((system.main.cast_to_type(({value}), {column}))::VARCHAR)")


def _auto_timestamps(table: _Table, assigned: dict[str, str], prefix: str) -> list[str]:
    """Extra assignments for ON UPDATE CURRENT_TIMESTAMP columns.

    `assigned` maps a column (lower case) to the SQL of its new value.
    """
    extra = []
    for col in table.columns:
        if col.comment not in (_ON_UPDATE, _ON_UPDATE_FSP) or col.name.lower() in assigned:
            continue
        if any(v.strip().upper() == "DEFAULT" for v in assigned.values()):
            _fail("SET col = DEFAULT on a table with ON UPDATE CURRENT_TIMESTAMP is not "
                  "supported")
        changed = " OR ".join(
            _differs(prefix + _q(table.column(name).name), value)
            for name, value in assigned.items())
        now = _NOW_FULL if col.comment == _ON_UPDATE_FSP else _NOW_SECONDS
        extra.append(f"{_q(col.name)} = CASE WHEN {changed} THEN {now} "
                     f"ELSE {prefix}{_q(col.name)} END")
    return extra


# --------------------------------------------------------------------------- #
#  UPDATE
# --------------------------------------------------------------------------- #
def _do_update(c: _Cur) -> str:
    i = 1
    if c.word(i, "LOW_PRIORITY"):
        i += 1
    if c.word(i, "IGNORE"):
        _fail("UPDATE IGNORE is not supported")
    if c.word(i, "OR"):
        _fail("UPDATE OR ... is not MySQL syntax")
    s = c.find(i, c.n, lambda k: c.word(k, "SET"))
    if s < 0:
        _fail("UPDATE without SET")
    _reject_words(c, s + 1, ("RETURNING", "FROM"), "a MySQL UPDATE")
    t = c.find(s + 1, c.n, lambda k: c.word(k, "ORDER", "LIMIT"))
    end = c.n if t < 0 else t
    limits = _clauses(c, t, ("ORDER", "LIMIT")) if t >= 0 else {}
    w = c.find(s + 1, end, lambda k: c.word(k, "WHERE"))
    where = ""
    if w >= 0:
        where = c.text(w + 1, end)
        if not where:
            _fail("empty WHERE clause")
        end = w
    refs = _table_refs(c, i, s)
    assigns = _assignments(c, s + 1, end)

    single = len(refs) == 1 and refs[0].parts is not None and c.find(
        i, s, lambda k: c.punct(k, ",") or c.word(k, "JOIN", "ON", "USING")) < 0

    # which table is being updated
    tables: dict[int, _Table | None] = {}

    def table_of(r: _Ref) -> _Table | None:
        if id(r) not in tables:
            tables[id(r)] = _lookup(r.parts) if r.parts is not None else None
        return tables[id(r)]

    targets: list[_Ref] = []
    for parts, _, _ in assigns:
        column = parts[-1]
        if len(parts) > 1:
            ref = _match_ref(refs, parts[:-1])
        else:
            hits = [r for r in refs if table_of(r) is not None and table_of(r).column(column)]
            if len(refs) == 1:
                ref = refs[0]
            elif len(hits) != 1 or any(table_of(r) is None for r in refs):
                _fail(f"cannot tell which table column '{column}' belongs to: write it as "
                      "alias.column")
            else:
                ref = hits[0]
        targets.append(ref)
    if any(t is not targets[0] for t in targets):
        _fail("updating two tables in one statement is not supported; write one UPDATE "
              "per table")
    ref = targets[0]
    if ref.parts is None:
        _fail("a derived table cannot be updated")
    table = _base_table(ref.parts)
    for parts, _, _ in assigns:
        if table.column(parts[-1]) is None:
            _fail(f"unknown column '{parts[-1]}' in table '{table.name}'")

    items = [(parts[-1].lower(), a, b) for parts, a, b in assigns]
    _check_order(c, items, {ref.exposed.lower()})
    values = {name: c.text(a, b) for name, a, b in items}
    names = {name: _q(table.column(name).name) for name in values}
    sync = _sync_auto(table)

    if limits and not single:
        _fail("ORDER BY / LIMIT are not allowed in a multi-table UPDATE")
    if single:
        sets = [f"{names[k]} = {v}" for k, v in values.items()]
        sets += _auto_timestamps(table, values, "")
        source = _qn(ref.parts) + (f" AS {_q(ref.alias)}" if ref.alias is not None else "")
        sql = f"UPDATE {source} SET {', '.join(sets)}"
        if limits:
            _need_rowid(table)
            inner = f"SELECT {_q(ref.exposed)}.rowid FROM {source}"
            if where:
                inner += f" WHERE {where}"
            sql += f" WHERE rowid IN ({inner}{_order_limit(c, limits, 'UPDATE')})"
        elif where:
            sql += f" WHERE {where}"
        return "; ".join(sync + [sql])

    _need_rowid(table)
    for name, a, b in items:
        if c.word(a, "DEFAULT") and b - a == 1:
            _fail("SET col = DEFAULT is not supported in a multi-table UPDATE")
        k = a
        while k < b:
            if c.punct(k, "(") and c.word(k + 1, "SELECT", "WITH"):
                k = c.close(k) + 1
                continue
            if c.up(k) in _AGGREGATES and c.punct(k + 1, "("):
                _fail("aggregate and window functions are not allowed in SET")
            k += 1

    # on-update timestamps are computed inside the subquery, where all names are visible
    own = _q(ref.exposed) + "."
    columns = list(names.values())
    exprs = list(values.values())
    for col in table.columns:
        if col.comment in (_ON_UPDATE, _ON_UPDATE_FSP) and col.name.lower() not in values:
            changed = " OR ".join(_differs(own + names[k], v) for k, v in values.items())
            now = _NOW_FULL if col.comment == _ON_UPDATE_FSP else _NOW_SECONDS
            columns.append(_q(col.name))
            exprs.append(f"CASE WHEN {changed} THEN {now} ELSE {own}{_q(col.name)} END")

    row = ", ".join(f"({v})" for v in values.values())
    guard = (f"system.main.count(DISTINCT system.main.encode("
             f"(system.main.row({row}))::VARCHAR)) > 1")
    message = ("SQLPad: one row of the updated table matches several joined rows that give "
               "different new values; MySQL would pick one of them arbitrarily (nothing was "
               "changed)")
    picks = [f"CASE WHEN {guard} THEN system.main.error({_lit(message)}) "
             f"ELSE system.main.first({expr}) END AS _my_v{n}" for n, expr in enumerate(exprs)]
    cond = f"({where}) AND " if where else ""
    inner = (f"SELECT {own}rowid AS _my_rid, {', '.join(picks)} FROM {c.text(i, s)} "
             f"WHERE {cond}{own}rowid IS NOT NULL GROUP BY {own}rowid")
    sets = ", ".join(f"{col} = _my_src._my_v{n}" for n, col in enumerate(columns))
    sql = (f"UPDATE {table.full} AS _my_upd SET {sets} FROM ({inner}) AS _my_src "
           "WHERE _my_upd.rowid = _my_src._my_rid")
    return "; ".join(sync + [sql])


# --------------------------------------------------------------------------- #
#  INSERT / REPLACE
# --------------------------------------------------------------------------- #
def _do_insert(c: _Cur) -> str:
    mode = "plain"
    i = 1
    if c.word(0, "REPLACE"):
        mode = "replace"
    if c.word(i, "OR"):                     # produced by rules.insert_forms
        mode = "replace" if c.word(i + 1, "REPLACE") else "ignore"
        i += 2
    while c.word(i, "LOW_PRIORITY", "DELAYED", "HIGH_PRIORITY", "IGNORE"):
        if c.word(i, "IGNORE"):
            mode = "ignore"
        i += 1
    if c.word(i, "INTO"):
        i += 1
    parts, i = c.name(i)
    if c.word(i, "PARTITION"):
        _fail("PARTITION is not supported")

    columns: list[str] | None = None
    if c.punct(i, "(") and not c.word(i + 1, "SELECT", "WITH") and not c.punct(i + 1, "("):
        close = c.close(i)
        columns = []
        for a, b in c.split(i + 1, close):
            if a < b:
                names, j = c.name(a)
                if j != b:
                    _fail("cannot read the column list")
                columns.append(names[-1])
        i = close + 1

    # the ON DUPLICATE KEY UPDATE tail
    def is_odku(k: int) -> bool:
        return (c.word(k, "ON") and c.word(k + 1, "DUPLICATE") and c.word(k + 2, "KEY")
                and c.word(k + 3, "UPDATE"))

    dup = c.find(i, c.n, is_odku)
    end = dup if dup >= 0 else c.n
    if c.find(i, c.n, lambda k: c.word(k, "RETURNING")
              or (c.word(k, "ON") and c.word(k + 1, "CONFLICT"))) >= 0:
        _fail("ON CONFLICT / RETURNING are not MySQL syntax")

    rows: list[list[str]] | None = None
    query: str | None = None
    row_alias: str | None = None

    def take_alias(j: int) -> int:
        nonlocal row_alias
        if c.word(j, "AS") and j + 1 < end:
            row_alias = _ident(c.s[j + 1]).lower()
            j += 2
            if c.punct(j, "("):
                _fail("column aliases after the row alias are not supported")
        return j

    if c.word(i, "VALUES", "VALUE"):
        j, rows = i + 1, []
        while True:
            if c.word(j, "ROW"):
                j += 1
            if not c.punct(j, "("):
                _fail("cannot read the VALUES list")
            close = c.close(j)
            rows.append([c.text(a, b) for a, b in c.split(j + 1, close) if a < b])
            j = close + 1
            if not c.punct(j, ","):
                break
            j += 1
        if take_alias(j) != end:
            _fail("unexpected text after the VALUES list")
    elif c.word(i, "SET"):
        if columns is not None:
            _fail("INSERT ... SET cannot have a column list")
        stop = c.find(i + 1, end, lambda k: c.word(k, "AS"))
        stop = end if stop < 0 else stop
        assigns = _assignments(c, i + 1, stop)
        columns = [p[-1] for p, _, _ in assigns]
        names = {n.lower() for n in columns}
        for _, a, b in assigns:
            if any(n in names for n, q in _column_refs(c, a, b) if q is None) and \
                    c.find(a, b, lambda k: c.word(k, "SELECT")) < 0 and \
                    not any(c.punct(k, "(") and c.word(k + 1, "SELECT") for k in range(a, b)):
                _fail("a value in INSERT ... SET that reads another column is not supported")
        rows = [[c.text(a, b) for _, a, b in assigns]]
        if take_alias(stop) != end:
            _fail("unexpected text after INSERT ... SET")
    elif c.word(i, "SELECT", "WITH", "TABLE") or c.punct(i, "("):
        query = c.text(i, end)
    else:
        if mode == "plain" and dup < 0:         # e.g. DuckDB's DEFAULT VALUES: nothing to fix
            table = _lookup(parts)
            if table is not None and table.auto is not None:
                _fail("unsupported INSERT form for an AUTO_INCREMENT table")
            return f"INSERT INTO {_qn(parts)} {c.text(i, c.n)}"
        _fail("unsupported INSERT form")

    table = _lookup(parts)
    verb = {"plain": "INSERT", "ignore": "INSERT OR IGNORE",
            "replace": "INSERT OR REPLACE"}[mode]
    prefix: list[str] = []
    conflict = ""

    if table is None:                           # a view or a missing table
        if mode != "plain" or dup >= 0:
            _fail(f"table '{'.'.join(parts)}' does not exist")
    else:
        if rows == [[]] or (rows and not any(rows)) or columns == []:
            _fail("VALUES () with no values is not supported")
        all_columns = [col.name for col in table.columns]
        listed = columns if columns is not None else all_columns
        lower = [n.lower() for n in listed]
        if rows is not None and any(len(r) != len(listed) for r in rows):
            _fail("Column count doesn't match value count")
        if dup >= 0 and mode != "plain":
            _fail("ON DUPLICATE KEY UPDATE together with IGNORE / REPLACE is not supported")
        if mode != "plain" or dup >= 0:
            if not table.keys:                  # nothing can conflict: a plain insert
                verb, mode, dup_used = "INSERT", "plain", False
            else:
                dup_used = dup >= 0
                if (mode == "replace" or dup_used) and len(table.keys) > 1:
                    _fail(f"table '{table.name}' has several PRIMARY KEY / UNIQUE keys; "
                          "REPLACE and ON DUPLICATE KEY UPDATE are only supported with one")
        else:
            dup_used = False

        # REPLACE removes the old row, so columns that are not given must be reset
        if mode == "replace":
            missing = [n for n in all_columns if n.lower() not in lower]
            if missing:
                if rows is None:
                    _fail("REPLACE ... SELECT must list every column of the table "
                          f"(missing: {', '.join(missing)})")
                columns = listed + missing
                listed = columns
                lower = [n.lower() for n in listed]
                rows = [r + ["DEFAULT"] * len(missing) for r in rows]

        auto = table.auto
        if auto is not None:
            prefix += _sync_auto(table)
            name = auto[0].name.lower()
            if rows is not None and name in lower:
                at = lower.index(name)
                explicit_seen = False
                for r in rows:
                    value = r[at].strip()
                    if value.upper() in ("NULL", "DEFAULT", "0", "'0'"):
                        if explicit_seen:
                            _fail("one INSERT gives explicit ids and then asks for automatic "
                                  "ones; split it into two statements")
                        r[at] = "DEFAULT"
                    else:
                        explicit_seen = True
            global LAST_INSERT
            key = (table.db, table.schema, table.name, auto[0].name)
            if rows is not None:
                generated = len(rows) if name not in lower else \
                    sum(r[lower.index(name)] == "DEFAULT" for r in rows)
                LAST_INSERT = (key, generated, len(rows))
            else:
                LAST_INSERT = (key, None if name not in lower else 0, None)

        if rows is not None:
            _temporal_values(table, listed, rows)
        guard_source = (rows, query)
        prefix += _key_guards(table, listed, guard_source, mode, dup_used)

        if dup_used:
            conflict = _on_duplicate(c, dup + 4, table, row_alias)

    sql = f"{verb} INTO {_qn(parts)}"
    if columns is not None:
        sql += " (" + ", ".join(_q(n) for n in columns) + ")"
    if rows is not None:
        sql += " VALUES " + ", ".join("(" + ", ".join(r) + ")" for r in rows)
    else:
        sql += f" {query}"
    return "; ".join(prefix + [sql + conflict])


def _temporal_values(table: _Table, listed: list[str], rows: list[list[str]]) -> None:
    """Text such as '20240229' or '2024/2/29 12:30' going into a DATE / DATETIME column:
    MySQL reads every spelling it knows; DuckDB only ISO text. Rewritten in place."""
    from .temporal import parse_temporal      # noqa: PLC0415  (temporal is a sibling module)

    for at, name in enumerate(listed):
        column = table.column(name)
        kind = column.type.upper() if column is not None else ""
        if kind != "DATE" and not kind.startswith("TIMESTAMP"):
            continue
        for r in rows:
            value = tr.is_string_literal(tr.tokenize_plain(r[at]))
            if value is None or re.fullmatch(r"\d{4}-\d\d-\d\d( \d\d:\d\d:\d\d(\.\d{1,6})?)?",
                                             value):
                continue
            d = parse_temporal(value)
            when = d.to_datetime() if d is not None else None
            if when is None:
                continue                        # not a date: DuckDB rejects it, as MySQL does
            text = when.date().isoformat() if kind == "DATE" else when.isoformat(sep=" ")
            r[at] = _lit(text)


def _key_guards(table: _Table, listed: list[str], source, mode: str,
                upsert: bool) -> list[str]:
    """Checks for the cases where DuckDB's unique keys behave unlike MySQL's.

    * MySQL compares text keys case-insensitively, DuckDB's unique index does not;
    * for REPLACE / ON DUPLICATE KEY UPDATE, rows of one statement that share a
      key are applied one after the other by MySQL; DuckDB keeps the first.
    """
    rows, query = source
    lower = [n.lower() for n in listed]
    ordered = mode == "replace" or upsert
    guards = []
    for key in table.keys:
        cols = [table.column(k) for k in key]
        if any(col is None for col in cols):
            if ordered:
                _fail("REPLACE / ON DUPLICATE KEY UPDATE on an expression index is not "
                      "supported")
            continue
        text = [col.type.upper().startswith("VARCHAR") for col in cols]
        if not ordered and not any(text):
            continue
        names = [f"_my_k{n}" for n in range(len(key))]
        if rows is not None:
            tuples = []
            for r in rows:
                values = []
                for col in cols:
                    value = r[lower.index(col.name.lower())] if col.name.lower() in lower \
                        else "DEFAULT"
                    if value.strip().upper() == "DEFAULT":
                        default = col.default
                        value = "NULL" if default is None or "nextval(" in default else default
                    values.append(value)
                tuples.append(values)
            if any(all(row[n].upper() == "NULL" for row in tuples) for n in range(len(key))):
                continue                        # NULL never conflicts
            body = ", ".join("(" + ", ".join(v) + ")" for v in tuples)
            new = f"(VALUES {body}) AS _my_new({', '.join(names)})"
        else:
            if any(col.name.lower() not in lower for col in cols):
                continue
            inner = ", ".join(
                f"_my_q.{_q('_my_c%d' % lower.index(col.name.lower()))} AS {n}"
                for col, n in zip(cols, names))
            aliases = ", ".join(_q(f"_my_c{n}") for n in range(len(listed)))
            new = f"(SELECT {inner} FROM ({query}) AS _my_q({aliases})) AS _my_new"
        notnull = " AND ".join(f"{n} IS NOT NULL" for n in names)
        exact = ["system.main.encode((%s)::VARCHAR)" for _ in names]
        having = "system.main.count(*) > 1"
        if not ordered:
            distinct = ", ".join(e % n for e, n in zip(exact, names))
            having += f" AND system.main.count(DISTINCT (system.main.row({distinct}))) > 1"
        message = ("SQLPad: two rows of this statement have the same unique key; MySQL would "
                   "apply them one after the other (or reject text keys that differ only in "
                   "case). Split the statement (nothing was changed)")
        guards.append(f"(SELECT system.main.error({_lit(message)}) FROM {new} "
                      f"WHERE {notnull} GROUP BY {', '.join(names)} HAVING {having})")
        if any(text):
            same = " AND ".join(f"_my_t.{_q(col.name)} = _my_new.{n}"
                                for col, n in zip(cols, names))
            differs = " OR ".join(
                f"system.main.encode(_my_t.{_q(col.name)}) IS DISTINCT FROM "
                f"system.main.encode((_my_new.{n})::VARCHAR)"
                for col, n, is_text in zip(cols, names, text) if is_text)
            message = ("SQLPad: a text key equals an existing one except for letter case; "
                       "MySQL treats them as duplicates, DuckDB's unique index does not "
                       "(nothing was changed)")
            guards.append(f"(SELECT system.main.error({_lit(message)}) FROM {table.full} "
                          f"AS _my_t, {new} WHERE {same} AND ({differs}) LIMIT 1)")
    return guards


def _on_duplicate(c: _Cur, start: int, table: _Table, row_alias: str | None) -> str:
    assigns = _assignments(c, start, c.n)
    key = table.keys[0]
    items = [(p[-1].lower(), a, b) for p, a, b in assigns]
    for column, _, _ in items:
        if table.column(column) is None:
            _fail(f"unknown column '{column}' in ON DUPLICATE KEY UPDATE")

    values: dict[str, str] = {}
    kept: list[tuple[str, int, int]] = []
    for column, a, b in items:
        value = _render(c, a, b, row_alias)
        bare = value.replace('"', "").lower()
        if bare in (column, f"{table.name.lower()}.{column}"):
            continue                            # col = col: changes nothing
        if key == [column] and bare == f"excluded.{column}":
            continue                            # the key already equals the new value
        values[column] = value
        kept.append((column, a, b))

    if not values:
        return " ON CONFLICT DO NOTHING"
    if any(column in key for column in values):
        _fail("changing a key column in ON DUPLICATE KEY UPDATE is not supported")
    done: list[str] = []
    for column, a, b in kept:
        k = a
        while k < b:
            if c.word(k, "VALUES") and c.punct(k + 1, "("):
                k = c.close(k + 1) + 1
                continue
            t = c.s[k]
            if t.kind == tr.WORD and _ident(t).lower() in done and not c.punct(k + 1, "(", "."):
                qualifier = _ident(c.s[k - 2]).lower() if c.punct(k - 1, ".") else None
                if qualifier in (None, table.name.lower()):
                    _fail(f"'{_ident(t)}' is assigned and then read by a later assignment; "
                          "MySQL would use the new value and DuckDB the old one")
            k += 1
        if column in done:
            _fail(f"column '{column}' is assigned twice")
        done.append(column)
    prefix = _q(table.name) + "."
    sets = [f"{_q(table.column(k).name)} = {v}" for k, v in values.items()]
    sets += _auto_timestamps(table, values, prefix)
    return " ON CONFLICT DO UPDATE SET " + ", ".join(sets)


def _render(c: _Cur, a: int, b: int, row_alias: str | None) -> str:
    """Text of [a, b) with VALUES(col) / row_alias.col turned into excluded.col."""
    out = ""
    k = a
    last = a
    while k < b:
        replacement, nxt = None, k + 1
        if c.word(k, "VALUES") and c.punct(k + 1, "("):
            close = c.close(k + 1)
            names, _ = c.name(k + 2)
            replacement, nxt = f"excluded.{_q(names[-1])}", close + 1
        elif (row_alias is not None and c.s[k].kind == tr.WORD and k + 2 < b
              and _ident(c.s[k]).lower() == row_alias and c.punct(k + 1, ".")):
            replacement, nxt = f"excluded.{_q(_ident(c.s[k + 2]))}", k + 3
        if replacement is not None:
            if k > last:
                out += tr.detokenize(c.toks[c.idx[last]:c.idx[k]])
            out += replacement + " "
            last = nxt
        k = nxt
    if last < b:
        out += c.text(last, b)
    return out.strip()


# --------------------------------------------------------------------------- #
#  CREATE TABLE
# --------------------------------------------------------------------------- #
_PLAIN_TYPES = {
    "INT": "INTEGER", "INTEGER": "INTEGER", "INT4": "INTEGER", "MEDIUMINT": "INTEGER",
    "INT3": "INTEGER", "TINYINT": "TINYINT", "INT1": "TINYINT", "SMALLINT": "SMALLINT",
    "INT2": "SMALLINT", "BIGINT": "BIGINT", "INT8": "BIGINT", "BOOL": "TINYINT",
    "BOOLEAN": "TINYINT", "DATE": "DATE", "DATETIME": "TIMESTAMP", "TIMESTAMP": "TIMESTAMP",
    "TIME": "TIME", "YEAR": "SMALLINT", "JSON": "JSON",
}
_UNSIGNED = {"TINYINT": ("SMALLINT", 255), "INT1": ("SMALLINT", 255),
             "SMALLINT": ("INTEGER", 65535), "INT2": ("INTEGER", 65535),
             "MEDIUMINT": ("INTEGER", 16777215), "INT3": ("INTEGER", 16777215),
             "INT": ("BIGINT", 4294967295), "INTEGER": ("BIGINT", 4294967295),
             "INT4": ("BIGINT", 4294967295), "BIGINT": ("BIGINT", None),
             "INT8": ("BIGINT", None)}
_TEXT_TYPES = {"CHAR", "VARCHAR", "NCHAR", "NVARCHAR", "CHARACTER", "TEXT", "TINYTEXT",
               "MEDIUMTEXT", "LONGTEXT", "STRING"}
_BLOB_TYPES = {"BINARY", "VARBINARY", "BLOB", "TINYBLOB", "MEDIUMBLOB", "LONGBLOB"}
_TABLE_OPTIONS = {"ENGINE", "AUTO_INCREMENT", "CHARSET", "CHARACTER", "COLLATE", "COMMENT",
                  "ROW_FORMAT", "KEY_BLOCK_SIZE", "PACK_KEYS", "AVG_ROW_LENGTH", "MAX_ROWS",
                  "MIN_ROWS", "CHECKSUM", "DELAY_KEY_WRITE", "STATS_PERSISTENT",
                  "STATS_AUTO_RECALC", "STATS_SAMPLE_PAGES", "COMPRESSION", "ENCRYPTION"}


@dataclass
class _ColumnDef:
    name: str
    type: str = ""
    parts: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    auto: bool = False
    comment: str | None = None


def _column_def(c: _Cur, a: int, b: int, constraints: list[str],
                case_sensitive_default: bool) -> _ColumnDef:
    if c.s[a].kind not in (tr.WORD,):
        _fail(f"cannot read the column definition '{c.text(a, b)[:60]}'")
    col = _ColumnDef(_ident(c.s[a]))
    name = _q(col.name)
    i = a + 1
    if i >= b:
        _fail(f"column '{col.name}' has no type")
    kind = _ident(c.s[i]).upper()
    type_start = i
    i += 1
    if kind == "DOUBLE" and c.word(i, "PRECISION"):
        i += 1
    if kind in ("CHARACTER", "CHAR") and c.word(i, "VARYING"):
        i += 1
    if kind == "LONG" and c.word(i, "VARCHAR", "TEXT"):
        kind, i = "LONGTEXT", i + 1
    args: list[str] = []
    if i < b and c.punct(i, "("):
        close = c.close(i)
        args = [c.text(x, y) for x, y in c.split(i + 1, close)]
        i = close + 1
    type_end = i
    unsigned = False
    while i < b and c.up(i) in ("UNSIGNED", "SIGNED", "ZEROFILL"):
        unsigned = unsigned or c.up(i) in ("UNSIGNED", "ZEROFILL")   # padding is display only
        i += 1

    if kind == "SERIAL":
        col.type, col.auto = "BIGINT", True
        constraints.append(f"UNIQUE ({name})")
    elif unsigned and kind in _UNSIGNED:
        col.type, top = _UNSIGNED[kind]
        col.checks.append(f"{name} >= 0" + (f" AND {name} <= {top}" if top else ""))
    elif kind in _PLAIN_TYPES:
        col.type = _PLAIN_TYPES[kind]
        if kind in ("MEDIUMINT", "INT3"):
            col.checks.append(f"{name} >= -8388608 AND {name} <= 8388607")
    elif kind in ("DECIMAL", "NUMERIC", "DEC", "FIXED"):
        size = args + ["10", "0"][len(args):]
        col.type = f"DECIMAL({size[0]}, {size[1]})"
    elif kind in ("FLOAT", "DOUBLE", "REAL", "FLOAT4", "FLOAT8"):
        if len(args) == 2:
            col.type = f"DECIMAL({args[0]}, {args[1]})"
        elif kind in ("FLOAT", "FLOAT4") and (not args or int(args[0]) <= 24):
            col.type = "FLOAT"
        else:
            col.type = "DOUBLE"
    elif kind in _TEXT_TYPES:
        col.type = "VARCHAR"
        if args and args[0].isdigit():
            col.checks.append(f"system.main.length({name}) <= {args[0]}")
    elif kind in _BLOB_TYPES:
        col.type = "BLOB"
    elif kind == "ENUM":
        col.type = "VARCHAR"
        allowed = ", ".join(f"system.main.encode({v})" for v in args)
        col.checks.append(f"system.main.encode({name}) IN ({allowed})")
    elif kind in ("SET", "BIT", "GEOMETRY", "POINT", "LINESTRING", "POLYGON"):
        _fail(f"column type {kind} is not supported")
    else:
        _fail(f"'{c.text(type_start, type_end)[:40]}' is not a supported MySQL column type "
              f"(column '{col.name}')")
    if unsigned and kind not in _UNSIGNED:
        col.checks.append(f"{name} >= 0")

    case_sensitive: bool | None = None
    while i < b:
        word = c.up(i)
        if word == "NOT" and c.word(i + 1, "NULL"):
            col.parts.append("NOT NULL")
            i += 2
        elif word == "NULL":
            i += 1
        elif word == "DEFAULT" and i + 1 < b:
            j = i + 1
            if c.up(j) in ("CURRENT_TIMESTAMP", "NOW", "LOCALTIMESTAMP", "LOCALTIME"):
                j += 1
                fsp = False
                if c.punct(j, "("):
                    close = c.close(j)
                    fsp = c.text(j + 1, close) not in ("", "0")
                    j = close + 1
                value = _NOW_FULL if fsp else _NOW_SECONDS
            elif c.punct(j, "("):
                close = c.close(j)
                value, j = c.text(j + 1, close), close + 1
            else:
                if c.punct(j, "-", "+"):
                    j += 1
                if c.punct(j + 1, "("):
                    j = c.close(j + 1) + 1
                else:
                    j += 1
                value = c.text(i + 1, j)
            if value.upper() != "NULL":
                col.parts.append(f"DEFAULT ({value})")
            i = j
        elif word == "ON" and c.word(i + 1, "UPDATE") and \
                c.up(i + 2) in ("CURRENT_TIMESTAMP", "NOW", "LOCALTIMESTAMP", "LOCALTIME"):
            i += 3
            col.comment = _ON_UPDATE
            if c.punct(i, "("):
                close = c.close(i)
                if c.text(i + 1, close) not in ("", "0"):
                    col.comment = _ON_UPDATE_FSP
                i = close + 1
        elif word == "AUTO_INCREMENT":
            col.auto, i = True, i + 1
        elif word == "PRIMARY" and c.word(i + 1, "KEY"):
            constraints.append(f"PRIMARY KEY ({name})")
            i += 2
        elif word == "KEY":
            constraints.append(f"PRIMARY KEY ({name})")
            i += 1
        elif word == "UNIQUE":
            constraints.append(f"UNIQUE ({name})")
            i += 2 if c.word(i + 1, "KEY") else 1
        elif word == "COMMENT" and i + 1 < b:
            i += 2
        elif word == "CHARACTER" and c.word(i + 1, "SET"):
            i += 3
        elif word == "CHARSET":
            i += 2
        elif word == "COLLATE" and i + 1 < b:
            collation = _ident(c.s[i + 1]).lower() if c.s[i + 1].kind != tr.STR \
                else (c.s[i + 1].value or "").lower()
            case_sensitive = collation.endswith(("_bin", "_cs")) or collation in ("c", "binary")
            i += 2
        elif word == "CHECK" and c.punct(i + 1, "("):
            close = c.close(i + 1)
            col.checks.append(c.text(i + 2, close))
            i = close + 1
        elif word == "CONSTRAINT":
            i += 1 if c.word(i + 1, "CHECK") else 2
        elif word == "VISIBLE":
            i += 1
        elif word == "REFERENCES":              # MySQL ignores inline references
            break
        elif word in ("GENERATED", "AS"):
            if word == "GENERATED":
                i += 2                          # GENERATED ALWAYS
            if not (c.word(i, "AS") and c.punct(i + 1, "(")):
                _fail(f"cannot read the generated column '{col.name}'")
            close = c.close(i + 1)
            col.parts.append(f"AS ({c.text(i + 2, close)}) VIRTUAL")
            i = close + 1
            if c.word(i, "VIRTUAL", "STORED"):
                i += 1
        else:
            _fail(f"unsupported column option '{c.text(i, b)[:40]}' on column '{col.name}'")
    if case_sensitive is None:
        case_sensitive = case_sensitive_default
    if case_sensitive and col.type == "VARCHAR":
        col.type = "VARCHAR COLLATE C"
    return col


def _key_columns(c: _Cur, i: int, b: int, what: str) -> str:
    """The `(a, b DESC)` of a PRIMARY / UNIQUE key (after an optional name)."""
    while i < b and not c.punct(i, "("):
        i += 1
    if i >= b:
        _fail(f"cannot read the {what}")
    close = c.close(i)
    names = []
    for x, y in c.split(i + 1, close):
        if not (c.s[x].kind == tr.WORD and (y - x == 1 or (y - x == 2
                                                            and c.word(x + 1, "ASC", "DESC")))):
            _fail(f"a {what} on a column prefix or expression is not supported")
        names.append(_q(_ident(c.s[x])))
    return ", ".join(names)


def _table_options(c: _Cur, i: int) -> tuple[dict[str, str], int]:
    """Options such as ENGINE=InnoDB -> ({name: value}, position where they stop)."""
    options: dict[str, str] = {}
    while i < c.n:
        if c.punct(i, ","):
            i += 1
            continue
        if c.word(i, "DEFAULT"):
            i += 1
        word = c.up(i)
        if word not in _TABLE_OPTIONS:
            break
        i += 1
        if word == "CHARACTER" and c.word(i, "SET"):
            i += 1
        if c.punct(i, "="):
            i += 1
        if i >= c.n:
            _fail(f"table option {word} has no value")
        options[word] = _ident(c.s[i])
        i += 1
    return options, i


def _do_create(c: _Cur) -> str | None:
    i = 1
    if c.word(i, "OR") and c.word(i + 1, "REPLACE"):
        if c.word(i + 2, "TABLE", "TEMP", "TEMPORARY"):
            _fail("CREATE OR REPLACE TABLE is not MySQL syntax; use DROP TABLE IF EXISTS first")
        return None
    temp = False
    if c.word(i, "TEMPORARY", "TEMP"):
        temp, i = True, i + 1
    if not c.word(i, "TABLE"):
        return None
    i += 1
    if_not_exists = False
    if c.word(i, "IF") and c.word(i + 1, "NOT") and c.word(i + 2, "EXISTS"):
        if_not_exists, i = True, i + 3
    parts, i = c.name(i)
    header = "CREATE " + ("TEMP " if temp else "") + "TABLE " + \
        ("IF NOT EXISTS " if if_not_exists else "") + _qn(parts)

    def exists() -> bool:
        found = _lookup(parts)
        return found is not None and (found.db == "temp") == temp

    # LIKE other_table
    like_at = i + 1 if c.punct(i, "(") and c.word(i + 1, "LIKE") else i
    if c.word(like_at, "LIKE"):
        source_parts, j = c.name(like_at + 1)
        if j + (like_at > i) != c.n:
            _fail("unexpected text after CREATE TABLE ... LIKE")
        if if_not_exists and exists():
            return _NOOP
        return _create_like(parts, header, temp, _base_table(source_parts))

    # CREATE TABLE x [options] [AS] SELECT ...
    body = None
    if c.punct(i, "(") and not c.word(i + 1, "SELECT", "WITH"):
        close = c.close(i)
        body = (i + 1, close)
        i = close + 1
    options, i = _table_options(c, i)
    if c.word(i, "IGNORE", "REPLACE"):
        _fail("CREATE TABLE ... IGNORE/REPLACE SELECT is not supported")
    had_as = c.word(i, "AS")
    if had_as:
        i += 1
    if i < c.n:
        if not (c.word(i, "SELECT", "WITH") or c.punct(i, "(")):
            _fail(f"unsupported table option or clause '{c.text(i, c.n)[:40]}'")
        if body is not None:
            _fail("a column list together with SELECT is not supported; create the table, "
                  "then use INSERT ... SELECT")
        return f"{header} AS {c.text(i, c.n)}"
    if body is None or had_as:
        return None                             # incomplete: DuckDB reports it

    case_sensitive = options.get("COLLATE", "").lower().endswith(("_bin", "_cs"))
    columns: list[_ColumnDef] = []
    constraints: list[str] = []
    for a, b in c.split(*body):
        if a >= b:
            _fail("empty element in the column list")
        j = a
        if c.word(j, "CONSTRAINT"):
            j += 1
            if not c.word(j, "PRIMARY", "UNIQUE", "FOREIGN", "CHECK"):
                j += 1
        if c.word(j, "PRIMARY") and c.word(j + 1, "KEY"):
            constraints.append(f"PRIMARY KEY ({_key_columns(c, j + 2, b, 'PRIMARY KEY')})")
        elif c.word(j, "UNIQUE"):
            constraints.append(f"UNIQUE ({_key_columns(c, j + 1, b, 'UNIQUE key')})")
        elif c.word(j, "FOREIGN") and c.word(j + 1, "KEY"):
            continue
        elif c.word(j, "CHECK") and c.punct(j + 1, "("):
            constraints.append(f"CHECK ({c.text(j + 2, c.close(j + 1))})")
        elif c.word(j, "KEY", "INDEX", "FULLTEXT", "SPATIAL") and _is_index(c, j, b):
            continue
        else:
            columns.append(_column_def(c, a, b, constraints, case_sensitive))

    if sum(col.auto for col in columns) > 1:
        _fail("a table can have only one AUTO_INCREMENT column")
    if sum(k.startswith("PRIMARY KEY") for k in constraints) > 1:
        _fail("multiple primary keys")

    before: list[str] = []
    elements: list[str] = []
    for col in columns:
        defs = list(col.parts)
        if col.auto:
            if not re.fullmatch(r"(TINY|SMALL|BIG)?INT(EGER)?", col.type):
                _fail("AUTO_INCREMENT is only supported on an integer column")
            current = _rows("SELECT system.main.current_database()", [])[0][0]
            db = parts[-2] if len(parts) > 1 else current
            start = options.get("AUTO_INCREMENT", "1")
            if not start.isdigit():
                _fail("AUTO_INCREMENT= needs a number")
            create, ref = _new_sequence(db, temp, max(int(start), 1))
            before.append(create)
            defs = [d for d in defs if not d.startswith("DEFAULT") and d != "NOT NULL"]
            defs += ["NOT NULL", f"DEFAULT nextval({_lit(ref)})"]
            col.checks.append(f"{_q(col.name)} <> 0")
        defs += [f"CHECK ({x})" for x in col.checks]
        elements.append(" ".join([_q(col.name), col.type] + defs))
    if if_not_exists and exists():
        return _NOOP
    after = [f"COMMENT ON COLUMN {_qn(parts)}.{_q(col.name)} IS {_lit(col.comment)}"
             for col in columns if col.comment]
    create = f"{header} ({', '.join(elements + constraints)})"
    return "; ".join(before + [create] + after)


def _is_index(c: _Cur, j: int, b: int) -> bool:
    """`KEY name (cols)` / `INDEX (cols)` as opposed to a column called `key`."""
    k = j + 1
    if c.word(k, "KEY", "INDEX"):
        k += 1
    if k < b and c.s[k].kind == tr.WORD and not c.word(k, "USING"):
        if c.punct(k, "("):
            return True
        # `index_name (` is an index; `key VARCHAR(10)` is a column
        if c.up(k) in _TEXT_TYPES | _BLOB_TYPES | set(_PLAIN_TYPES) | set(_UNSIGNED) | \
                {"DECIMAL", "NUMERIC", "FLOAT", "DOUBLE", "ENUM"}:
            return False
        k += 1
    if c.word(k, "USING"):
        k += 2
    return c.punct(k, "(")


def _create_like(parts: list[str], header: str, temp: bool, source: _Table) -> str:
    sql = source.sql.strip().rstrip(";")
    body = sql[sql.index("(", re.search(r"\bTABLE\b", sql).end()):]
    if "(" in source.name or "REFERENCES" in sql:
        _fail("cannot copy this table definition")
    statements: list[str] = []
    auto = source.auto
    if auto is not None:
        current = _rows("SELECT system.main.current_database()", [])[0][0]
        create, ref = _new_sequence(parts[-2] if len(parts) > 1 else current, temp)
        statements.append(create)
        found = _AI_RE.search(body)
        if not found:
            _fail("cannot copy the AUTO_INCREMENT column")
        body = body[:found.start()] + f"nextval({_lit(ref)})" + body[found.end():]
    # the catalog prints builtins without a schema; keep MySQL's macros away from them
    body = re.sub(r"(?<![\w.\"'])(length|encode|date_trunc|current_localtimestamp)\(",
                  r"system.main.\1(", body)
    statements.append(f"{header}{body}")
    statements += [f"COMMENT ON COLUMN {_qn(parts)}.{_q(col.name)} IS {_lit(col.comment)}"
                   for col in source.columns if col.comment]
    return "; ".join(statements)


# --------------------------------------------------------------------------- #
#  DROP / TRUNCATE
# --------------------------------------------------------------------------- #
def _do_drop(c: _Cur) -> str | None:
    i = 1
    temp = False
    if c.word(i, "TEMPORARY", "TEMP"):
        temp, i = True, i + 1
    if not c.word(i, "TABLE", "TABLES"):
        if temp:
            _fail("only DROP TEMPORARY TABLE is supported")
        return None
    i += 1
    if_exists = False
    if c.word(i, "IF") and c.word(i + 1, "EXISTS"):
        if_exists, i = True, i + 2
    end = c.n - 1 if c.word(c.n - 1, "RESTRICT", "CASCADE") and c.n - 1 > i else c.n
    targets = []
    for a, b in c.split(i, end):
        parts, j = c.name(a)
        if j != b:
            _fail("cannot read the list of tables to drop")
        targets.append(parts)

    found: list[tuple[list[str], _Table | None]] = []
    for parts in targets:
        lookup = ["temp", "main", parts[-1]] if temp else parts
        table = _lookup(lookup)
        # MySQL drops nothing when one of the tables is unknown; so must we
        if table is None and not if_exists and (len(targets) > 1 or temp):
            _fail(f"Unknown table '{'.'.join(parts)}'")
        found.append((parts, table))
    if len({".".join(p).lower() for p in targets}) != len(targets):
        _fail("Not unique table/alias")

    statements, cleanup = [], []
    for parts, table in found:
        if table is None:
            if temp:
                continue                        # never fall through to a permanent table
            statements.append(f"DROP TABLE {'IF EXISTS ' if if_exists else ''}{_qn(parts)}")
        else:
            statements.append(f"DROP TABLE {table.full}")
            if table.auto is not None:
                cleanup.append(f"DROP SEQUENCE IF EXISTS {table.auto[1]}")
    if not statements:
        return _NOOP
    return "; ".join(statements + cleanup)


def _do_truncate(c: _Cur) -> str | None:
    i = 2 if c.word(1, "TABLE") else 1
    parts, j = c.name(i)
    if j != c.n:
        _fail("TRUNCATE takes one table")
    table = _lookup(parts)
    if table is None or table.auto is None:
        return f"TRUNCATE TABLE {_qn(parts)}"
    column, _ = table.auto                      # MySQL restarts the counter
    create, ref = _new_sequence(table.db, table.db == "temp")
    return "; ".join([
        create,
        f"ALTER TABLE {table.full} ALTER COLUMN {_q(column.name)} "
        f"SET DEFAULT nextval({_lit(ref)})",
        f"TRUNCATE TABLE {table.full}"])


# --------------------------------------------------------------------------- #
#  SET and friends
# --------------------------------------------------------------------------- #
_IGNORED_VARIABLES = {
    "sql_mode", "foreign_key_checks", "unique_checks", "sql_notes", "sql_warnings",
    "sql_safe_updates", "character_set_client", "character_set_results",
    "character_set_connection", "collation_connection", "sql_quote_show_create",
    "innodb_strict_mode", "max_allowed_packet", "net_write_timeout", "net_read_timeout",
    "default_storage_engine",
}
_CHANGES_PARSING = {"ANSI", "ANSI_QUOTES", "PIPES_AS_CONCAT", "NO_BACKSLASH_ESCAPES",
                    "NO_AUTO_VALUE_ON_ZERO"}


def _do_set(c: _Cur) -> str | None:
    i = 1
    if c.word(i, "NAMES", "CHARSET") or (c.word(i, "CHARACTER") and c.word(i + 1, "SET")):
        return _NOOP
    if c.word(i, "SESSION", "GLOBAL", "LOCAL") and c.word(i + 1, "TRANSACTION") \
            or c.word(i, "TRANSACTION"):
        return _NOOP
    for a, b in c.split(i, c.n):
        j = a
        if c.word(j, "SESSION", "GLOBAL", "LOCAL"):
            j += 1
        if not (j < b and c.s[j].kind == tr.WORD):
            return None
        name = _ident(c.s[j]).lower()
        j += 1
        if name in ("@@session", "@@global", "@@local") and c.punct(j, "."):
            name = _ident(c.s[j + 1]).lower()
            j += 2
        name = name[2:] if name.startswith("@@") else name
        if name == "group_concat_max_len" and j + 2 == b and c.s[j + 1].kind == tr.NUM                 and c.s[j + 1].text.isdigit() and int(c.s[j + 1].text) >= 100_000:
            continue
        if name not in _IGNORED_VARIABLES or not c.punct(j, "=", ":="):
            return None                         # not ours: DuckDB runs or rejects it
        if name == "sql_mode" and j + 2 == b and c.s[j + 1].kind == tr.STR:
            modes = {m.strip().upper() for m in (c.s[j + 1].value or "").split(",")}
            if modes & _CHANGES_PARSING:
                _fail("sql_mode " + ", ".join(sorted(modes & _CHANGES_PARSING))
                      + " is not supported (it changes how SQL is read or how ids are assigned)")
    return _NOOP


# --------------------------------------------------------------------------- #
#  The rule
# --------------------------------------------------------------------------- #
_VERBS = {"DELETE": _do_delete, "UPDATE": _do_update, "INSERT": _do_insert,
          "REPLACE": _do_insert, "CREATE": _do_create, "DROP": _do_drop,
          "TRUNCATE": _do_truncate, "SET": _do_set}


def _statement(toks: list[tr.Tok]) -> list[tr.Tok]:
    c = _Cur(toks)
    if not c.n:
        return toks
    head = c.up(0)
    if head == "WITH":
        j = c.find(1, c.n, lambda k: c.up(k) in ("SELECT", "DELETE", "UPDATE", "INSERT"))
        if j >= 0 and c.up(j) in ("DELETE", "UPDATE"):
            _fail(f"WITH ... {c.up(j)} is not supported; put the query in a subquery")
        return toks
    if head == "EXPLAIN" and c.word(1, "ANALYZE") and c.up(2) in ("DELETE", "UPDATE",
                                                                  "INSERT", "REPLACE"):
        _fail("EXPLAIN ANALYZE of a data change is not supported")
    if head in ("LOCK", "UNLOCK") and c.word(1, "TABLES", "TABLE"):
        return tr.tokenize_plain(_NOOP)
    if head not in _VERBS or (head == "REPLACE" and c.punct(1, "(")):
        return toks
    try:
        out = _VERBS[head](c)
    except tr.UnsupportedSQL:
        raise
    except Exception as exc:  # noqa: BLE001 - never run a statement we failed to analyse
        _fail(f"could not translate this {head} safely ({type(exc).__name__}: {exc})")
    return toks if out is None else tr.tokenize_plain(out)


def rule_ddl_dml(toks: list[tr.Tok]) -> list[tr.Tok]:
    """Rewrite data-definition / data-change statements; queries pass through."""
    global LAST_INSERT
    LAST_INSERT = None
    pieces: list[list[tr.Tok]] = [[]]
    for t in toks:
        if t.is_punct(";"):
            pieces.append([])
        else:
            pieces[-1].append(t)
    real = [p for p in pieces if any(t.kind not in (tr.WS, tr.COMMENT) for t in p)]
    if len(real) <= 1:
        if not real:
            return toks
        out = _statement(real[0])
        return toks if out is real[0] else out
    # several statements in one string are translated against today's catalog,
    # so a data change among them cannot be analysed reliably
    for p in real:
        first = next(t for t in p if t.kind not in (tr.WS, tr.COMMENT))
        if first.is_word("DELETE", "UPDATE", "INSERT", "REPLACE", "TRUNCATE", "DROP",
                         "CREATE", "WITH"):
            _fail("run data-changing statements one at a time")
    return toks


PRELUDE: list = []
HANDLERS: dict = {}
PRE_RULES = [rule_ddl_dml]
POST_RULES: list = []
