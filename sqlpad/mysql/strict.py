"""Reject what DuckDB would accept but real MySQL 8 would not.

Practising on SQL that only works here is as harmful as a false error, so these
statements fail with a message that says what MySQL wants instead. Every check is
deliberately narrow: when in doubt the statement is let through.

`check` runs on the user's own tokens, before any rewrite, and never changes them.
"""

from __future__ import annotations

import duckdb

from .. import translate as tr
from .functions import MYSQL_FUNCTIONS

_PREFIX = "Not valid in MySQL 8: "

# every function DuckDB knows that MySQL does not (computed once, from DuckDB itself)
_DUCKDB_ONLY = frozenset(
    name.upper() for (name,) in duckdb.connect().execute(
        "SELECT DISTINCT function_name FROM duckdb_functions()").fetchall()
    if name.isidentifier() and name.lower() not in MYSQL_FUNCTIONS)
# words that precede "(" as syntax, or as a table / CTE name being declared
_SYNTAX_BEFORE_PAREN = frozenset(
    "IN ON AS BY OR AND NOT IS ALL ANY SOME OVER FROM JOIN SELECT WHERE WHEN THEN ELSE CASE "
    "VALUES VALUE EXISTS USING UNION INTERSECT EXCEPT WITH HAVING INTERVAL ROW PARTITION "
    "WINDOW RETURNING LATERAL DECIMAL NUMERIC VARCHAR CHAR INT INTEGER BIGINT DOUBLE FLOAT "
    "DATETIME BINARY VARBINARY SIGNED UNSIGNED ENUM SET KEY INDEX UNIQUE REFERENCES CHECK "
    "PRIMARY DEFAULT LIMIT DISTINCT LIKE BETWEEN XOR DIV".split())

# DuckDB / other-dialect functions that MySQL does not have -> what to use instead
_NOT_MYSQL_FUNCTIONS = {
    "DATE_TRUNC": "use DATE_FORMAT(d, '%Y-%m-01') for months, DATE(d) for days",
    "DATETRUNC": "use DATE_FORMAT(d, '%Y-%m-01')",
    "DATE_PART": "use EXTRACT(unit FROM d), YEAR(d), MONTH(d)",
    "DATEPART": "use EXTRACT(unit FROM d), YEAR(d), MONTH(d)",
    "DATE_DIFF": "use DATEDIFF(end, start) or TIMESTAMPDIFF(unit, start, end)",
    "DATEADD": "use DATE_ADD(d, INTERVAL n unit)",
    "GETDATE": "use NOW() or CURDATE()",
    "STRFTIME": "use DATE_FORMAT(d, format)",
    "STRPTIME": "use STR_TO_DATE(text, format)",
    "TO_CHAR": "use DATE_FORMAT(d, format) or FORMAT(n, decimals)",
    "TO_DATE": "use STR_TO_DATE(text, format)",
    "STRING_AGG": "use GROUP_CONCAT(x ORDER BY y SEPARATOR ',')",
    "LISTAGG": "use GROUP_CONCAT(x SEPARATOR ',')",
    "ARRAY_AGG": "use JSON_ARRAYAGG(x) or GROUP_CONCAT(x)",
    "MEDIAN": "MySQL has no MEDIAN: rank with ROW_NUMBER() and COUNT(*) OVER (), "
              "then AVG the middle row(s)",
    "PERCENTILE_CONT": "MySQL has no PERCENTILE_CONT: use ROW_NUMBER() / PERCENT_RANK()",
    "PERCENTILE_DISC": "MySQL has no PERCENTILE_DISC: use ROW_NUMBER() / CUME_DIST()",
    "QUANTILE_CONT": "use ROW_NUMBER() / PERCENT_RANK()",
    "QUANTILE": "use ROW_NUMBER() / PERCENT_RANK()",
    "MODE": "use GROUP BY + ORDER BY COUNT(*) DESC LIMIT 1",
    "COUNT_IF": "use SUM(condition) or COUNT(CASE WHEN condition THEN 1 END)",
    "COUNTIF": "use SUM(condition) or COUNT(CASE WHEN condition THEN 1 END)",
    "ARG_MAX": "use ROW_NUMBER() OVER (... ORDER BY ... DESC) and keep row 1",
    "ARG_MIN": "use ROW_NUMBER() OVER (... ORDER BY ...) and keep row 1",
    "MAX_BY": "use ROW_NUMBER() OVER (... ORDER BY ... DESC) and keep row 1",
    "MIN_BY": "use ROW_NUMBER() OVER (... ORDER BY ...) and keep row 1",
    "FIRST": "use FIRST_VALUE(x) OVER (...) or MIN()",
    "LAST": "use LAST_VALUE(x) OVER (...) or MAX()",
    "NVL": "use IFNULL(x, y) or COALESCE(x, y)",
    "NVL2": "use IF(x IS NOT NULL, a, b)",
    "IIF": "use IF(condition, a, b)",
    "LEN": "use CHAR_LENGTH(s)",
    "CHARINDEX": "use LOCATE(substring, s)",
    "SPLIT_PART": "use SUBSTRING_INDEX(s, delimiter, n)",
    "STARTS_WITH": "use s LIKE 'abc%'",
    "ENDS_WITH": "use s LIKE '%abc'",
    "CONTAINS": "use s LIKE '%abc%' or LOCATE()",
    "TRY_CAST": "use CAST(x AS type)",
    "SAFE_CAST": "use CAST(x AS type)",
    "SAFE_DIVIDE": "use a / NULLIF(b, 0)",
    "GENERATE_SERIES": "use WITH RECURSIVE",
    "UNNEST": "MySQL has no arrays",
    "EPOCH": "use UNIX_TIMESTAMP(d)",
}

# CAST(x AS ...) targets that MySQL does not accept
_NOT_CAST_TYPES = frozenset(
    "VARCHAR TEXT STRING INT INTEGER BIGINT SMALLINT TINYINT BOOLEAN BOOL TIMESTAMP "
    "INT64 FLOAT64 HUGEINT".split())

# reserved in MySQL 8 (many analysts trip on RANK): not usable as a bare name
_RESERVED_NAMES = frozenset(
    "RANK DENSE_RANK ROW_NUMBER ROWS GROUPS SYSTEM LEAD LAG NTILE FIRST_VALUE LAST_VALUE "
    "NTH_VALUE CUME_DIST PERCENT_RANK ORDER GROUP KEY KEYS RANGE CONDITION READ USAGE "
    "OVER WINDOW OF FUNCTION LATERAL EMPTY".split())

_AFTER_DERIVED_TABLE = frozenset(
    "WHERE GROUP ORDER HAVING LIMIT UNION INTERSECT EXCEPT JOIN LEFT RIGHT INNER CROSS "
    "NATURAL ON USING WINDOW STRAIGHT_JOIN".split())

_NOT_A_PREDICATE = frozenset(
    "FROM AS WHERE GROUP ORDER HAVING LIMIT UNION INTERSECT EXCEPT JOIN LEFT RIGHT INNER CROSS "
    "NATURAL ON USING WINDOW AND OR IS IN ASC DESC".split())

_BEFORE_TRAILING = frozenset("FROM WHERE GROUP ORDER HAVING LIMIT UNION WINDOW".split())


def _reject(what: str):
    raise tr.UnsupportedSQL(_PREFIX + what)


def _closing(punct, size: int, i: int) -> int:
    depth = 0
    for j in range(i, size):
        depth += (punct(j) == "(") - (punct(j) == ")")
        if depth == 0:
            return j
    return -1


def _argument_count(sig, punct, open_: int) -> int:
    depth, commas = 0, 0
    for j in range(open_, len(sig)):
        depth += (punct(j) == "(") - (punct(j) == ")")
        if depth == 0:
            return 0 if j == open_ + 1 else commas + 1
        commas += depth == 1 and punct(j) == ","
    return commas + 1


def _declares_columns(sig, word, punct, open_: int) -> bool:
    """`name (a, b) AS (` : a CTE with a column list, not a call."""
    j = _closing(punct, len(sig), open_)
    return j > 0 and word(j + 1) == "AS" and punct(j + 2) == "("


def _check_derived_tables(sig, word, punct) -> None:
    for i in range(1, len(sig)):
        if punct(i) == "(" and word(i - 1) in ("FROM", "JOIN") and word(i + 1) in ("SELECT", "WITH"):
            if word(i - 1) == "FROM" and i >= 3 and punct(i - 3) == "(":
                continue                              # TRIM / EXTRACT (x FROM (...))
            if any(word(k) in ("BOTH", "LEADING", "TRAILING") for k in range(max(0, i - 4), i)):
                continue
            j = _closing(punct, len(sig), i)
            if j < 0:
                continue
            after = j + 1
            if (after == len(sig) or punct(after) in (")", ";", ",")
                    or word(after) in _AFTER_DERIVED_TABLE):
                _reject("every derived table must have an alias: FROM (SELECT ...) AS t.")


def _check_distinct_windows(sig, word, punct) -> None:
    for i in range(len(sig) - 2):
        if (word(i) in ("COUNT", "SUM", "AVG", "MIN", "MAX") and punct(i + 1) == "("
                and word(i + 2) == "DISTINCT"):
            j = _closing(punct, len(sig), i + 1)
            if j > 0 and word(j + 1) == "OVER":
                _reject(f"{word(i)}(DISTINCT ...) OVER is not supported. "
                        "Compute the distinct count in a CTE and join it.")


def _arguments(punct, open_: int, close: int) -> list[tuple[int, int]]:
    """[start, end) sig ranges of the top-level arguments of the call opened at `open_`."""
    out, depth, start = [], 0, open_ + 1
    for j in range(open_ + 1, close):
        p = punct(j)
        depth += (p == "(") - (p == ")")
        if depth == 0 and p == ",":
            out.append((start, j))
            start = j + 1
    if start < close:
        out.append((start, close))
    return out


def _check_window_calls(sig, word, punct) -> None:
    for i in range(len(sig) - 1):
        w = word(i)
        if w not in ("GROUP_CONCAT", "LAG", "LEAD", "NTH_VALUE") or punct(i + 1) != "(" \
                or punct(i - 1) == ".":
            continue
        close = _closing(punct, len(sig), i + 1)
        if close < 0:
            continue
        if w == "GROUP_CONCAT":
            if word(close + 1) == "OVER":
                _reject("GROUP_CONCAT() cannot be used as a window function (OVER). "
                        "Aggregate it with GROUP BY in a subquery / CTE and join that.")
            continue
        args = _arguments(punct, i + 1, close)
        if len(args) < 2:
            continue
        start, end = args[1]
        lit = sig[start] if end == start + 1 and sig[start].kind == tr.NUM else None
        whole = lit is not None and lit.text.isdigit()
        if w == "NTH_VALUE":
            if not (whole and int(lit.text) >= 1):
                _reject("NTH_VALUE(x, N) needs N as a whole number literal of 1 or more, "
                        "e.g. NTH_VALUE(x, 2).")
        elif not whole:
            _reject(f"the {w}() offset must be a whole number literal of 0 or more, "
                    f"e.g. {w}(x, 1). For the other direction use "
                    f"{'LEAD' if w == 'LAG' else 'LAG'}().")


_NAME_KINDS = (tr.WORD, tr.BQ, tr.STR, tr.DQ)
_NOT_A_NAME = frozenset(
    "NULL TRUE FALSE END UNKNOWN NOT BINARY DISTINCT INTERVAL EXISTS ALL ANY SOME CASE "
    "SELECT FROM AS AND OR IS IN LIKE BETWEEN DIV MOD XOR REGEXP RLIKE".split())


def _name_of(t) -> str | None:
    if t.kind == tr.WORD:          # `name` arrives here as WORD '"name"' with value 'name'
        if t.value is not None:
            return t.value
        return None if t.upper in _NOT_A_NAME else t.text
    if t.kind in (tr.BQ, tr.STR, tr.DQ):
        return t.value if t.value is not None else t.text
    return None


def _item_name(sig, word, punct, s: int, e: int) -> str | None:
    """Result column name of the SELECT item sig[s:e] when it is certain, else None."""
    n = e - s
    if n >= 3 and word(e - 2) == "AS":                          # expr AS name
        return _name_of(sig[e - 1]) if sig[e - 1].kind in _NAME_KINDS else None
    if n == 1 and sig[s].kind == tr.NUM:
        return sig[s].text
    if n in (1, 3) and sig[e - 1].kind in (tr.WORD, tr.BQ) and (n == 1 or punct(e - 2) == "."):
        return _name_of(sig[e - 1])                             # col / t.col
    if n < 2 or sig[e - 1].kind not in _NAME_KINDS:
        return None
    # implicit alias: `col name`, `t.col name`, `f(...) name`, `(...) name`, `1 name`
    first, before = sig[s], sig[e - 2]
    if sig[e - 1].kind in (tr.STR, tr.DQ) and before.kind in (tr.WORD, tr.STR, tr.DQ):
        return None                     # DATE '2024-01-01', _utf8mb4 'x', 'a' 'b'
    if n == 2:
        ok = first.kind in (tr.BQ, tr.NUM, tr.STR) or first.kind == tr.WORD and _name_of(first)
    elif n == 4:
        ok = punct(s + 1) == "." and first.kind in (tr.WORD, tr.BQ) and before.kind in (tr.WORD, tr.BQ)
    else:
        ok = punct(e - 2) == ")"
    return _name_of(sig[e - 1]) if ok else None


def _select_names(sig, word, punct, sel: int, stop: int) -> list[str | None]:
    """Names of the items of the SELECT at sig[sel] (up to its FROM / UNION / `stop`)."""
    names, depth, start = [], 0, sel + 1
    while start < stop and word(start) in ("DISTINCT", "ALL", "DISTINCTROW", "STRAIGHT_JOIN",
                                           "SQL_NO_CACHE", "SQL_CALC_FOUND_ROWS", "HIGH_PRIORITY"):
        start += 1
    j = start
    while j <= stop:
        p = punct(j) if j < stop else ","
        if j < stop and p == "(":
            depth += 1
        elif j < stop and p == ")":
            depth -= 1
        elif depth == 0 and (p == "," or j == stop or word(j) in (
                "FROM", "UNION", "INTERSECT", "EXCEPT", "INTO", "WHERE", "GROUP", "HAVING",
                "ORDER", "LIMIT", "WINDOW")):
            names.append(_item_name(sig, word, punct, start, j) if j > start else None)
            if p != "," or j == stop:
                break
            start = j + 1
        j += 1
    return names


def _check_duplicate_columns(sig, word, punct) -> None:
    """A derived table / CTE / view whose columns repeat a name: MySQL error 1060."""
    def duplicate(names):
        seen = set()
        for name in names:
            if name is None:
                continue
            key = name.casefold()
            if key in seen:
                return name
            seen.add(key)
        return None

    def opens_select(close_at: int) -> bool:
        """The ')' at sig[close_at] closes a `(SELECT ...` group."""
        depth = 0
        for j in range(close_at, -1, -1):
            depth += (punct(j) == ")") - (punct(j) == "(")
            if depth == 0:
                return word(j + 1) == "SELECT"
        return False

    if word(0) == "CREATE":      # CREATE TABLE t [AS] SELECT ... / CREATE VIEW v AS SELECT ...
        sel = next((j for j in range(len(sig)) if word(j) == "SELECT"), -1)
        if sel > 0 and not any(punct(j) == "(" for j in range(sel)):
            dup = duplicate(_select_names(sig, word, punct, sel, len(sig) - (punct(len(sig) - 1) == ";")))
            if dup is not None:
                _reject(f"duplicate column name '{dup}'. Give each column its own alias (AS ...).")

    for i in range(1, len(sig) - 1):
        if punct(i) != "(":
            continue
        close = _closing(punct, len(sig), i)
        if close < 0:
            continue
        if word(i + 1) != "SELECT":
            # a column list: `(SELECT ...) [AS] t (a, b)` or `WITH name (a, b) AS (SELECT`
            named = i >= 2 and sig[i - 1].kind in (tr.WORD, tr.BQ)
            derived_list = named and (
                punct(i - 2) == ")" and opens_select(i - 2)
                or word(i - 2) == "AS" and punct(i - 3) == ")" and opens_select(i - 3))
            cte_list = named and (word(i - 2) in ("WITH", "RECURSIVE") or punct(i - 2) == ",") \
                and word(close + 1) == "AS" and punct(close + 2) == "(" and word(close + 3) == "SELECT"
            if derived_list or cte_list:
                parts = _arguments(punct, i, close)
                if all(b == a + 1 for a, b in parts):
                    dup = duplicate(_name_of(sig[a]) for a, _ in parts)
                    if dup is not None:
                        _reject(f"duplicate column name '{dup}' in a column list.")
            continue
        derived = word(i - 1) in ("FROM", "JOIN", "LATERAL") or punct(i - 1) == ","
        if derived:
            k = close + 1 + (word(close + 1) == "AS")
            if not (k < len(sig) and sig[k].kind in (tr.WORD, tr.BQ)) or punct(k + 1) == "(":
                continue                      # no alias (rejected elsewhere) or a column list
        elif not (word(i - 1) == "AS" and punct(i - 2) != ")"):
            continue                          # only derived tables, CTEs, views, CREATE .. AS
        dup = duplicate(_select_names(sig, word, punct, i + 1, close))
        if dup is not None:
            _reject(f"duplicate column name '{dup}' in a derived table / CTE. "
                    "Give each column its own alias (AS ...).")
# --------------------------------------------------------------------------- #
#  Units of INTERVAL / EXTRACT / TIMESTAMPDIFF / TIMESTAMPADD
# --------------------------------------------------------------------------- #
_SIMPLE_UNITS = frozenset("MICROSECOND SECOND MINUTE HOUR DAY WEEK MONTH QUARTER YEAR".split())
_TSI_UNITS = frozenset(f"SQL_TSI_{u}" for u in _SIMPLE_UNITS - {"MICROSECOND"})
_TSD_UNITS = _SIMPLE_UNITS | _TSI_UNITS                      # TIMESTAMPDIFF / TIMESTAMPADD
_INTERVAL_UNITS = _TSD_UNITS | frozenset(
    "SECOND_MICROSECOND MINUTE_MICROSECOND MINUTE_SECOND HOUR_MICROSECOND HOUR_SECOND "
    "HOUR_MINUTE DAY_MICROSECOND DAY_SECOND DAY_MINUTE DAY_HOUR YEAR_MONTH".split())
_UNIT_HINT = ("Use MICROSECOND, SECOND, MINUTE, HOUR, DAY, WEEK, MONTH, QUARTER or YEAR "
              "(singular, no quotes)")
# words that continue an expression (so they are not where the unit goes)
_OPERATOR_WORDS = frozenset("AND OR XOR NOT IS LIKE IN BETWEEN REGEXP RLIKE SOUNDS DIV MOD "
                            "COLLATE ESCAPE BINARY MEMBER OF OVER".split())
_VALUE_WORDS = frozenset("NULL TRUE FALSE UNKNOWN".split())


def _interval_unit(sig, word, punct, i: int) -> None:
    """`INTERVAL expr unit` at sig[i]: reject a missing or unknown unit (MySQL: error 1064).
    Anything this scan does not understand is let through."""
    k = i + 1
    operand = False
    if punct(k) == "(":                       # INTERVAL(N, N1, ...) is a function
        close = _closing(punct, len(sig), k)
        if close < 0 or _argument_count(sig, punct, k) > 1:
            return
        k, operand = close + 1, True
    cases = 0
    while k < len(sig):
        t = sig[k]
        if t.kind == tr.PUNCT:
            p = t.text
            if p == "(":
                close = _closing(punct, len(sig), k)
                if close < 0:
                    return
                k, operand = close + 1, True
                continue
            if p in (")", ",", ";"):
                break
            if p == "?":
                operand = True
            elif p == "@":
                return
            else:
                operand = False                # an operator, '.', ...
        elif t.kind == tr.WORD:
            w = t.upper
            if operand and cases == 0 and w in _INTERVAL_UNITS and punct(k + 1) != "(":
                return                         # the unit: fine
            if w == "CASE":
                cases, operand = cases + 1, False
            elif w == "END" and cases:
                cases, operand = cases - 1, True
            elif cases and w in ("WHEN", "THEN", "ELSE"):
                operand = False
            elif w in _OPERATOR_WORDS:
                operand = False
            elif w in _VALUE_WORDS:
                operand = True
            elif w == "INTERVAL":
                return
            elif not operand:
                operand = True                 # a column or a function name
            elif cases:
                return
            else:
                if w.endswith("S") and w[:-1] in _SIMPLE_UNITS or w in (
                        "MILLISECOND", "FORTNIGHT", "DECADE", "CENTURY", "MILLENNIUM", "EPOCH",
                        "DOW", "DOY", "ISODOW", "ISOYEAR") or w in _UNITISH:
                    _reject(f"INTERVAL ... {t.text}: '{t.text}' is not an interval unit. "
                            f"{_UNIT_HINT}, or a compound unit such as DAY_HOUR.")
                break                          # FROM, AS, WHERE ...: the unit is missing
        elif t.kind == tr.BQ and operand:
            _reject(f"INTERVAL ... {t.text}: a unit cannot be quoted. {_UNIT_HINT}.")
        elif t.kind == tr.STR and operand and sig[k - 1].kind == tr.STR:
            pass                               # 'a' 'b' is one string
        elif t.kind in (tr.NUM, tr.STR, tr.BQ) and not operand:
            operand = True
        else:
            return
        k += 1
    if not operand or cases:
        return
    first = sig[i + 1] if i + 1 < len(sig) else None
    if first is not None and first.kind == tr.STR and any(c.isalpha() for c in (first.value or "")):
        _reject("INTERVAL '1 day'. Write INTERVAL 1 DAY.")
    _reject("INTERVAL needs a unit: INTERVAL 1 DAY, INTERVAL 2 HOUR ...")


_UNITISH = frozenset(u + "S" for u in _SIMPLE_UNITS) | frozenset(
    "DAYOFWEEK DAYOFYEAR WEEKDAY MONTHNAME DAYNAME WEEKOFYEAR YEARWEEK FRAC_SECOND "
    "SQL_TSI_MICROSECOND SQL_TSI_FRAC_SECOND NANOSECOND NANOSECONDS".split())


def _unit_argument(sig, word, punct, i: int) -> None:
    """EXTRACT(unit FROM d), TIMESTAMPDIFF(unit, a, b), TIMESTAMPADD(unit, n, d)."""
    name = word(i)
    if punct(i + 1) != "(" or punct(i - 1) == "." or i + 2 >= len(sig):
        return
    t = sig[i + 2]
    after = word(i + 3) == "FROM" if name == "EXTRACT" else punct(i + 3) == ","
    units = _INTERVAL_UNITS if name == "EXTRACT" else _TSD_UNITS
    example = "EXTRACT(YEAR FROM d)" if name == "EXTRACT" else f"{name}(DAY, ...)"
    if t.kind in (tr.STR, tr.BQ) and after:
        _reject(f"{name}({t.text} ...): the unit is a keyword, not a quoted string. "
                f"Write {example}.")
    if t.kind == tr.WORD and after and t.upper not in units:
        _reject(f"{name}({t.text} ...): '{t.text}' is not a unit here. {_UNIT_HINT}"
                + (", or a compound unit such as YEAR_MONTH." if name == "EXTRACT" else "."))


def _check_temporal_units(sig, word, punct) -> None:
    for i, t in enumerate(sig):
        if t.kind != tr.WORD or punct(i - 1) == ".":
            continue
        if t.upper == "INTERVAL":
            _interval_unit(sig, word, punct, i)
        elif t.upper in ("EXTRACT", "TIMESTAMPDIFF", "TIMESTAMPADD"):
            _unit_argument(sig, word, punct, i)


def check(toks: list[tr.Tok]) -> list[tr.Tok]:
    sig = [t for t in toks if t.kind not in (tr.WS, tr.COMMENT)]
    if not sig:
        return toks

    def word(i: int) -> str:
        return sig[i].upper if 0 <= i < len(sig) and sig[i].kind == tr.WORD else ""

    def punct(i: int) -> str:
        return sig[i].text if 0 <= i < len(sig) and sig[i].kind == tr.PUNCT else ""

    if word(0) in ("FROM", "SUMMARIZE", "PRAGMA", "PIVOT", "UNPIVOT"):
        _reject(f"a statement cannot start with {word(0)}.")

    _check_derived_tables(sig, word, punct)
    _check_distinct_windows(sig, word, punct)
    _check_window_calls(sig, word, punct)
    _check_duplicate_columns(sig, word, punct)
    _check_temporal_units(sig, word, punct)

    is_query = word(0) in ("SELECT", "WITH") or punct(0) == "("

    # which "(" each token is inside of, to find CAST(... AS type)
    opened: list[int] = []
    for i, t in enumerate(sig):
        if t.kind == tr.PUNCT:
            text = t.text
            if text == "(":
                opened.append(i)
            elif text == ")" and opened:
                opened.pop()
            elif text in ("[", "{"):
                _reject(f"'{text}' list / struct literals do not exist.")
            elif text == "~":
                if not (i == 0 or sig[i - 1].kind == tr.PUNCT and sig[i - 1].text != ")"
                        or word(i - 1) in ("SELECT", "WHERE", "AND", "OR")):
                    _reject("'~' is not a match operator. Use REGEXP.")
            elif text in ("*", "/") and punct(i + 1) == text:
                _reject(f"'{text}{text}'. Use " + ("POW(x, y)." if text == "*" else "DIV."))
            elif text == "::":
                _reject("'::' casts. Use CAST(x AS type).")
            elif text == "=" and punct(i + 1) == "=" and i + 1 < len(sig):
                _reject("'=='. Use a single '='.")
            elif text == "," and (i + 1 == len(sig) or punct(i + 1) in (")", ";")
                                  or word(i + 1) in _BEFORE_TRAILING):
                _reject("trailing comma" + (f" before {word(i + 1)}." if word(i + 1) else "."))
            continue
        if t.kind != tr.WORD:
            continue
        w = t.upper
        if (word(i - 1) == "AS" and w in _RESERVED_NAMES
                and not (opened and word(opened[-1] - 1) == "CAST")):
            _reject(f"{w} is a reserved word. Pick another name or write it in `backticks`.")
        qualified = punct(i - 1) == "."
        aliased = word(i - 1) == "AS"
        if qualified:
            continue
        if (punct(i + 1) == "(" and is_query and w in _DUCKDB_ONLY and w not in _NOT_MYSQL_FUNCTIONS
                and w not in _SYNTAX_BEFORE_PAREN and not aliased
                and word(i - 1) not in ("WITH", "RECURSIVE")
                and not _declares_columns(sig, word, punct, i + 1)):
            _reject(f"there is no function {w}().")
        if punct(i + 1) == "(":
            if w in ("MIN", "MAX") and _argument_count(sig, punct, i + 1) > 1:
                _reject(f"{w}() takes one argument. For the smallest / largest of several values "
                        "use LEAST() / GREATEST().")
            if w in ("GREATEST", "LEAST") and _argument_count(sig, punct, i + 1) < 2:
                _reject(f"{w}() needs at least two arguments.")
            if (w in _NOT_MYSQL_FUNCTIONS and is_query and not aliased
                    and word(i - 1) not in ("INTO", "TABLE", "WITH", "RECURSIVE")
                    and not _declares_columns(sig, word, punct, i + 1)):
                _reject(f"there is no function {w}(): {_NOT_MYSQL_FUNCTIONS[w]}.")
            if w == "COUNT" and punct(i + 2) == ")":
                _reject("COUNT() needs an argument: COUNT(*) or COUNT(column).")
            if w == "FILTER" and punct(i - 1) == ")" and word(i + 2) == "WHERE":
                _reject("FILTER (WHERE ...). Use SUM(CASE WHEN ... THEN x END) or SUM(condition).")
        if aliased:
            if opened and word(opened[-1] - 1) == "CAST" and w in _NOT_CAST_TYPES:
                _reject(f"CAST(x AS {w}). Use SIGNED, UNSIGNED, DECIMAL(p,s), CHAR, DATE, "
                        "DATETIME or DOUBLE.")
            continue
        if w in ("REPLACE", "RENAME") and punct(i - 1) == "*" and punct(i + 1) == "(" \
                and (word(i - 2) == "SELECT" or punct(i - 2) in (",", ".")):
            _reject(f"SELECT * {w}(...). List the columns you want.")
        if w == "SAMPLE" and word(i - 1) == "USING":
            _reject("USING SAMPLE. Use ORDER BY RAND() LIMIT n.")
        if w == "BY" and word(i + 1) == "NAME" and word(i - 1) in ("UNION", "ALL"):
            _reject("UNION BY NAME.")
        if w == "FULL" and word(i + 1) in ("JOIN", "OUTER") and not any(
                word(j) == "FULL" and punct(j + 1) == "." for j in range(len(sig))):
            _reject("there is no FULL [OUTER] JOIN. Combine a LEFT JOIN and a RIGHT JOIN with UNION.")
        elif (w == "QUALIFY" and word(i - 1) not in ("WITH", "AS", "SELECT", "BY", "FROM", "JOIN")
              and punct(i - 1) != ","
              and (punct(i + 1) == "(" or (word(i + 1) and word(i + 1) not in _NOT_A_PREDICATE))):
            _reject("there is no QUALIFY. Compute the window function in a CTE or subquery "
                    "and filter it with WHERE outside.")
        elif w == "ILIKE" and i + 1 < len(sig) and sig[i + 1].kind == tr.STR:
            _reject("there is no ILIKE. LIKE is already case-insensitive.")
        elif w == "BY" and word(i + 1) == "ALL" and word(i - 1) in ("GROUP", "ORDER"):
            _reject(f"{word(i - 1)} BY ALL. List the columns.")
        elif w == "NULLS" and word(i + 1) in ("FIRST", "LAST"):
            _reject("NULLS FIRST / LAST. NULLs sort first in ASC; use ORDER BY x IS NULL, x.")
        elif w == "DISTINCT" and word(i + 1) == "ON" and punct(i + 2) == "(":
            _reject("DISTINCT ON. Use ROW_NUMBER() and keep row 1.")
        elif w == "LIMIT" and word(i + 1) == "ALL":
            _reject("LIMIT ALL.")
        elif w == "EXCLUDE" and punct(i - 1) == "*":
            _reject("SELECT * EXCLUDE. List the columns you want.")
    return toks
