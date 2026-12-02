"""A SELECT alias used in WHERE, or later in the same SELECT list.

DuckDB allows it ("lateral aliases"); MySQL answers "Unknown column". Needs the
connection: if the name is also a real column, both engines mean the column.
"""

from __future__ import annotations

from .. import translate as tr

_UNITS = frozenset("microsecond second minute hour day week month quarter year".split())
_NOT_ALIAS = _UNITS | frozenset(
    "from as end null true false asc desc select distinct all and or not interval current".split())
_SET_OPERATORS = ("UNION", "INTERSECT", "EXCEPT")
_AFTER_WHERE = ("GROUP", "HAVING", "ORDER", "LIMIT", "WINDOW") + _SET_OPERATORS


def _name(t: tr.Tok) -> str | None:
    """The identifier a token spells, lower-cased."""
    if t.kind == tr.BQ:
        return (t.value or "").lower()
    if t.kind == tr.WORD:
        return t.text.strip('"').lower()
    return None


def _block_parts(sig: list[tr.Tok], start: int):
    """For the SELECT at sig[start]: (select items, WHERE span) as index ranges."""
    depth = 0
    items: list[tuple[int, int]] = []
    item = start + 1
    from_at = where = None
    i = start + 1
    while i < len(sig):
        t = sig[i]
        if t.is_punct("("):
            depth += 1
        elif t.is_punct(")"):
            if depth == 0:
                break
            depth -= 1
        elif depth == 0:
            if from_at is None and t.is_punct(","):
                items.append((item, i))
                item = i + 1
            elif from_at is None and t.is_word("FROM"):
                from_at = i
                items.append((item, i))
            elif t.is_word("WHERE") and where is None:
                where = [i + 1, None]
            elif where and where[1] is None and t.is_word(*_AFTER_WHERE):
                where[1] = i
            if t.is_word(*_SET_OPERATORS) or t.is_punct(";"):
                break
        i += 1
    if from_at is None:
        items.append((item, i))
    if where and where[1] is None:
        where[1] = i
    return items, where, i


def _alias_of(sig: list[tr.Tok], a: int, b: int) -> str | None:
    if b - a < 2:
        return None
    last, before = sig[b - 1], sig[b - 2]
    name = _name(last)
    if name is None or name in _NOT_ALIAS:
        return None
    if before.is_word("AS"):
        return name
    ends_operand = (before.kind in (tr.NUM, tr.STR, tr.BQ) or before.is_punct(")")
                    or (before.kind == tr.WORD and before.upper not in (
                        "SELECT", "DISTINCT", "ALL", "NOT", "AND", "OR", "IS", "THEN", "ELSE",
                        "WHEN", "CASE", "BY", "DIV", "MOD", "INTERVAL", "BINARY")))
    return name if ends_operand else None


def _references(sig: list[tr.Tok], a: int, b: int, name: str) -> bool:
    i = a
    while i < b:
        t = sig[i]
        if t.is_punct("(") and i + 1 < b and sig[i + 1].is_word("SELECT", "WITH"):
            depth = 0                                   # a subquery has its own names
            while i < b:
                depth += sig[i].is_punct("(") - sig[i].is_punct(")")
                if depth == 0:
                    break
                i += 1
        elif _name(t) == name:
            before = sig[i - 1] if i else None
            after = sig[i + 1] if i + 1 < len(sig) else None
            if not (before is not None and (before.is_punct(".") or before.is_word("AS"))) \
                    and not (after is not None and (after.is_punct("(", ".") or after.kind == tr.STR
                                                    or after.is_word("ROW"))):   # DATE '..', CURRENT ROW
                return True
        i += 1
    return False


_DATE_CALLS = frozenset(
    "CURDATE CURRENT_DATE DATE NOW SYSDATE LAST_DAY STR_TO_DATE DATE_ADD DATE_SUB ADDDATE "
    "SUBDATE TIMESTAMP TIMESTAMPADD CURRENT_TIMESTAMP LOCALTIME LOCALTIMESTAMP UTC_DATE "
    "UTC_TIMESTAMP FROM_DAYS MAKEDATE FROM_UNIXTIME CONVERT_TZ".split())
# the same values written without parentheses
_DATE_WORDS = frozenset("CURRENT_DATE CURRENT_TIMESTAMP LOCALTIME LOCALTIMESTAMP".split())
_KEEPS_TYPE = frozenset(("MIN", "MAX"))


def _date_operand(sig, i: int, step: int, date_columns: set) -> bool:
    """Is the operand next to an operator (step -1: left, +1: right) plainly a date?"""
    j = i + step
    if not 0 <= j < len(sig):
        return False
    if step == -1:
        if sig[j].is_punct(")"):
            depth = 0
            while j >= 0:
                depth += sig[j].is_punct(")") - sig[j].is_punct("(")
                if depth == 0:
                    break
                j -= 1
            return j > 0 and _date_call(sig, j - 1, date_columns)
        return _name(sig[j]) in date_columns or _bare_date_word(sig, j)
    while j + 2 < len(sig) and sig[j + 1].is_punct("."):
        j += 2
    if j + 1 < len(sig) and sig[j + 1].is_punct("("):
        return _date_call(sig, j, date_columns)
    return _name(sig[j]) in date_columns or _bare_date_word(sig, j)


def _bare_date_word(sig, j: int) -> bool:
    """CURRENT_DATE / CURRENT_TIMESTAMP ... written without parentheses."""
    return (sig[j].kind == tr.WORD and sig[j].upper in _DATE_WORDS
            and not (j > 0 and sig[j - 1].is_punct(".")))


def _date_call(sig, name_at: int, date_columns: set) -> bool:
    word = sig[name_at].upper if sig[name_at].kind == tr.WORD else ""
    if word in _DATE_CALLS:
        return True
    if word in _KEEPS_TYPE and name_at + 3 < len(sig):      # MAX(d) / MAX(t.d)
        k = name_at + 2
        while k + 2 < len(sig) and sig[k + 1].is_punct("."):
            k += 2
        return _name(sig[k]) in date_columns and sig[k + 1].is_punct(")")
    return False


def check_date_arithmetic(con, sig) -> str | None:
    """`d + 1`, `end_date - start_date`: MySQL turns the dates into numbers like
    20240131 (so the answer is nonsense); DuckDB counts days. Refuse both."""
    operators = [i for i, t in enumerate(sig) if t.is_punct("+", "-")]
    if not operators:
        return None
    used = {_name(t) for t in sig} - {None}
    rows = [(n, t) for table, n, t in con.execute(
        "SELECT lower(table_name), lower(column_name), data_type FROM duckdb_columns() "
        "WHERE NOT internal").fetchall() if table in used]     # only tables named here
    dated = {n for n, t in rows if t == "DATE" or t.startswith("TIMESTAMP")}
    dated -= {n for n, t in rows if not (t == "DATE" or t.startswith("TIMESTAMP"))}
    dated -= {_name(sig[i]) for i in range(1, len(sig)) if sig[i - 1].is_word("AS")}   # redefined
    for i in operators:
        if i == 0 or i + 1 >= len(sig):
            continue
        left, right = _date_operand(sig, i, -1, dated), _date_operand(sig, i, 1, dated)
        number_right = sig[i + 1].kind == tr.NUM and (
            i + 2 >= len(sig) or not sig[i + 2].is_punct("*", "/"))
        number_left = sig[i - 1].kind == tr.NUM and (
            i < 2 or not sig[i - 2].is_punct("*", "/", "-", "+"))
        if (left and (right or number_right)) or (right and number_left):
            return ("Not what you expect in MySQL 8: '+' / '-' on a date turns it into a number "
                    "such as 20240131. Use DATEDIFF(end, start), TIMESTAMPDIFF(unit, start, end) "
                    "or date + INTERVAL n DAY.")
    return None


def check(con, statement: str) -> str | None:
    """Every lint that needs the connection."""
    sig = [t for t in tr.tokenize(statement, mysql_comments=True)
           if t.kind not in (tr.WS, tr.COMMENT)]
    if not sig or not sig[0].is_word("SELECT", "WITH") and not sig[0].is_punct("("):
        return None
    return check_date_arithmetic(con, sig) or check_alias_use(con, statement)


def check_alias_use(con, statement: str) -> str | None:
    """An error message if the statement leans on a lateral alias, else None."""
    sig = [t for t in tr.tokenize(statement, mysql_comments=True)
           if t.kind not in (tr.WS, tr.COMMENT)]
    if not sig or not sig[0].is_word("SELECT", "WITH") and not sig[0].is_punct("("):
        return None
    columns = None
    for start, token in enumerate(sig):
        if not token.is_word("SELECT"):
            continue
        items, where, block_end = _block_parts(sig, start)
        for index, (a, b) in enumerate(items):
            name = _alias_of(sig, a, b)
            if name is None:
                continue
            spans = [(x, y, "later in the same SELECT list") for x, y in items[index + 1:]]
            if where:
                spans.append((where[0], where[1], "in WHERE"))
            for x, y, place in spans:
                if not _references(sig, x, y, name):
                    continue
                # the name may come from the FROM clause, a CTE or an outer query
                own = [(start, items[-1][1])] + ([(where[0], where[1])] if where else [])
                outside = [t for k, t in enumerate(sig)
                           if not any(p <= k < q for p, q in own)
                           and not (start <= k < block_end and _after_from(sig, items, where, k))]
                if any(_name(t) == name for t in outside):
                    continue
                if columns is None:          # columns of the tables this statement names only
                    used = {_name(t) for t in sig} - {None}
                    columns = {c for table, c in con.execute(
                        "SELECT DISTINCT lower(table_name), lower(column_name) FROM duckdb_columns() "
                        "WHERE NOT internal").fetchall() if table in used}
                if name not in columns:
                    return (f"Not valid in MySQL 8: Unknown column '{name}'. A SELECT alias cannot be used "
                            f"{place}. Repeat the expression, or compute it in a CTE / subquery first.")
    return None


def _after_from(sig, items, where, k) -> bool:
    """Is k in this block's GROUP BY / HAVING / ORDER BY (where aliases are legal)?"""
    seen = False
    for i in range(items[-1][1], k + 1):
        if sig[i].is_word("GROUP", "HAVING", "ORDER"):
            seen = True
    return seen


_LIMITATION = ("\n[SQLPad note] This message comes from the DuckDB engine. If your SQL is valid MySQL 8, "
               "this may be a SQLPad limitation: see the translated SQL (the SQL button).")


def explain_error(error: str) -> str:
    """Say when an error may not be the user's fault."""
    if "must appear in the GROUP BY clause" in error:
        return (error + "\n[SQLPad note] MySQL rejects this too, except when GROUP BY holds the table's "
                "PRIMARY KEY (SQLPad cannot allow that case): add the column to GROUP BY.")
    if error.startswith(("Parser Error", "Not implemented Error", "INTERNAL Error")) \
            or "No function matches" in error or error.startswith("Conversion Error"):
        return error + _LIMITATION
    return error
