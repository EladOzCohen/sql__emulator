"""Names that are legal in MySQL but reserved by DuckDB.

`SELECT 1 AS offset`, a CTE called `end`, a column called `user`, or a bare alias
such as `COUNT(*) share` are fine in MySQL 8; DuckDB rejects them (a false error)
or, for `isnull` / `notnull`, silently reads them as operators. The user's tokens
are quoted before any other rewrite, so DuckDB sees plain identifiers.

Quoting also makes DuckDB-only syntax (QUALIFY, ILIKE, SIMILAR TO ...) fail, as it
does in MySQL.
"""

from __future__ import annotations

from .. import translate as tr
from . import strict

# never a keyword in MySQL syntax: an identifier wherever it is not a call name(...)
_ALWAYS = frozenset("""
analyse anti any array asof asymmetric at authorization cast collation concurrently
deferrable do freeze full glob ilike initially isnull lambda notnull only overlaps
pivot pivot_longer pivot_wider placing positional qualify returning semi setof
similar some summarize symmetric tablesample treat unpack unpivot user variadic verbose
""".upper().split())

# MySQL reserved words (and literals): never a bare alias, so never quoted as one
_RESERVED = frozenset("""
accessible add all alter analyze and as asc asensitive before between bigint binary blob
both by call cascade case change char character check collate column condition constraint
continue convert create cross cube cume_dist current_date current_time current_timestamp
current_user cursor database databases day_hour day_microsecond day_minute day_second dec
decimal declare default delayed delete dense_rank desc describe deterministic distinct
distinctrow div double drop dual each else elseif empty enclosed escaped except exists
exit explain false fetch first_value float for force foreign from fulltext function
generated get grant group grouping groups having high_priority hour_microsecond
hour_minute hour_second if ignore in index infile inner inout insensitive insert int
integer intersect interval into is iterate join json_table key keys kill lag last_value
lateral lead leading leave left like limit linear lines load localtime localtimestamp
lock long longblob longtext loop low_priority match maxvalue mediumblob mediumint
mediumtext middleint minute_microsecond minute_second mod modifies natural not null
nth_value ntile numeric of on optimize option optionally or order out outer outfile over
partition percent_rank precision primary procedure purge range rank read reads
read_write real recursive references regexp release rename repeat replace require
resignal restrict return revoke right rlike row rows row_number schema schemas select
sensitive separator set show signal smallint spatial specific sql ssl starting stored
straight_join system table terminated then tinyblob tinyint tinytext to trailing trigger
true undo union unique unlock unsigned update usage use using utc_date utc_time
utc_timestamp values varbinary varchar varying virtual when where while window with
write xor year_month zerofill unknown
""".upper().split())

_UNITS = frozenset("""
MICROSECOND SECOND MINUTE HOUR DAY WEEK MONTH QUARTER YEAR SECOND_MICROSECOND
MINUTE_MICROSECOND MINUTE_SECOND HOUR_MICROSECOND HOUR_SECOND HOUR_MINUTE
DAY_MICROSECOND DAY_SECOND DAY_MINUTE DAY_HOUR YEAR_MONTH
""".split())


# words after which an operand is still expected
_WANTS_OPERAND = frozenset("""
SELECT WHERE AND OR NOT XOR ON WHEN THEN ELSE BY HAVING FROM IN IS LIKE BETWEEN AS
LIMIT SET VALUES CASE DIV MOD DISTINCT ALL UNION OFFSET REGEXP RLIKE INTERVAL USING
WITH RETURN FOR LEADING TRAILING BOTH JOIN RECURSIVE INTO UPDATE TABLE VIEW SEPARATOR
CURRENT UNBOUNDED PRECEDING FOLLOWING SHOW DESCRIBE EXPLAIN COLLATE CHARSET
""".split())


def _ends_operand(toks: list[tr.Tok], i: int) -> bool:
    if i < 0:
        return False
    t = toks[i]
    if t.kind in (tr.NUM, tr.STR, tr.DQ, tr.BQ):
        return True
    if t.kind == tr.PUNCT:
        return t.text in (")", "]")
    return t.kind == tr.WORD and t.upper not in _WANTS_OPERAND


def _in_interval(toks: list[tr.Tok], i: int) -> bool:
    """Is toks[i] the unit of `INTERVAL expr UNIT`?"""
    depth = 0
    for j in range(i - 1, -1, -1):
        t = toks[j]
        if t.kind == tr.PUNCT and t.text in ")]":
            depth += 1
        elif t.kind == tr.PUNCT and t.text in "([":
            if depth == 0:
                return False
            depth -= 1
        elif depth == 0 and (t.is_punct(",", ";") or t.is_word("SELECT", "AS", "FROM", "WHERE")):
            return False
        elif depth == 0 and t.is_word("INTERVAL"):
            return not any(toks[k].kind == tr.WORD and toks[k].upper in _UNITS
                           and not toks[min(tr.next_sig(toks, k), len(toks) - 1)].is_punct("(")
                           for k in range(j + 1, i))
    return False


def _in_select_list(toks: list[tr.Tok], i: int) -> bool:
    depth = 0
    for j in range(i - 1, -1, -1):
        t = toks[j]
        if t.is_punct(")"):
            depth += 1
        elif t.is_punct("("):
            if depth == 0:
                return False
            depth -= 1
        elif depth == 0 and t.is_word("SELECT"):
            return True
        elif depth == 0 and t.is_word("FROM", "WHERE", "BY", "HAVING", "ON", "SET", "VALUES",
                                      "LIMIT", "TABLE", "INTO"):
            return False
    return False


def quote_names(toks: list[tr.Tok]) -> list[tr.Tok]:
    out = list(toks)
    open_cases: list[int] = []          # paren depth of every CASE still open
    depth = 0
    first = tr.next_sig(toks, -1)
    for i, t in enumerate(toks):
        if t.kind == tr.PUNCT:
            depth += (t.text == "(") - (t.text == ")")
            continue
        if t.kind != tr.WORD or t.text.startswith('"'):     # '"x"': string_aliases quoted it
            continue
        word = t.upper
        p, n = tr.prev_sig(toks, i), tr.next_sig(toks, i)
        prev = toks[p] if p >= 0 else None
        nxt = toks[n] if n < len(toks) else None
        qualified = (prev is not None and prev.is_punct(".")) or (nxt is not None and nxt.is_punct("."))
        called = nxt is not None and nxt.is_punct("(")
        if word == "CASE" and not qualified and not (prev is not None and prev.is_word("END", "AS")):
            open_cases.append(depth)
            continue

        quote = False
        if word == "END":
            closes = (open_cases and open_cases[-1] == depth and not qualified
                      and _ends_operand(toks, p))
            if closes:
                open_cases.pop()
            else:                       # `end` used as a name
                quote = i != first
        elif word == "OFFSET":
            before = toks[tr.prev_sig(toks, p)] if p > 0 else None
            quote = not (before is not None and before.is_word("LIMIT"))
        elif word in _ALWAYS:
            statement_verb = i == first or (prev is not None and prev.is_word("SHOW"))
            quote = not called and not statement_verb
        if not quote and word not in _RESERVED and word not in ("END", "OFFSET") \
                and not qualified and not called:
            # `COUNT(*) start`: DuckDB refuses many words as an alias without AS
            ends_item = nxt is None or nxt.is_punct(",", ";", ")") or nxt.is_word(*_ITEM_END)
            quote = (ends_item and t.text[:1] != "@" and _ends_operand(toks, p)
                     and _in_select_list(toks, i)
                     and not (word in _UNITS and _in_interval(toks, i)))
        if quote:
            name = t.text.lower() if word in ("ISNULL", "NOTNULL") else t.text
            out[i] = tr.Tok(tr.WORD, tr.quote_ident(name), t.text)
    return out


def minus_minus(toks: list[tr.Tok]) -> list[tr.Tok]:
    """MySQL `1--1` is 1 - (-1); DuckDB would read `--1` as a comment."""
    out = list(toks)
    for i in range(1, len(out)):
        if out[i].is_punct("-") and out[i - 1].kind == tr.PUNCT and out[i - 1].text.strip() == "-":
            out[i] = tr.Tok(tr.PUNCT, " -")
    return out


# words after which a quoted text is a value, never an alias
_BEFORE_LITERAL = _WANTS_OPERAND | frozenset("""
DATE TIME TIMESTAMP ESCAPE COMMENT DEFAULT BINARY CHARSET CHARACTER ENGINE COLLATE N X B
""".split())


# words that end a SELECT-list item, besides FROM
_ITEM_END = ("FROM", "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "UNION", "INTERSECT", "EXCEPT",
             "INTO", "WINDOW", "FOR")


def string_aliases(toks: list[tr.Tok]) -> list[tr.Tok]:
    """`COUNT(*) 'Total'` / `user_id "id"`: an alias written as a string, without AS."""
    out = list(toks)
    for i, t in enumerate(toks):
        if t.kind != tr.STR or t.prefix or not t.value:
            continue
        p, n = tr.prev_sig(toks, i), tr.next_sig(toks, i)
        nxt = toks[n] if n < len(toks) else None
        if not (nxt is None or nxt.is_punct(",", ";", ")") or nxt.is_word("FROM")
                or (nxt.is_word(*_ITEM_END) and _in_select_list(toks, i))):   # SELECT 1 'x' ORDER BY ..
            continue
        if not _ends_operand(toks, p) or toks[p].kind == tr.STR:     # 'a' 'b' concatenates
            continue
        prev = toks[p]
        if prev.kind == tr.WORD and (prev.upper in _BEFORE_LITERAL or prev.text.startswith("_")):
            continue
        if _in_interval(toks, i):
            continue
        out[i] = tr.Tok(tr.WORD, tr.quote_ident(t.value), t.value)   # quote_names leaves it
    return out


def hash_comments(toks: list[tr.Tok]) -> list[tr.Tok]:
    """`# comment` -> `/* comment */` (DuckDB does not know `#` comments)."""
    return [tr.Tok(tr.COMMENT, "/*" + t.text[1:].replace("*/", "* /") + " */")
            if t.kind == tr.COMMENT and t.text.startswith("#") else t for t in toks]



# Every MySQL 8.0 reserved word (information_schema.KEYWORDS, RESERVED = 1; 262 words,
# read from MySQL 8.0.46). Unquoted, none can be an alias, with or without AS (all checked
# on the server); MEMBER and SOUNDS cannot be a bare alias either.
_MYSQL_RESERVED = frozenset("""
accessible add all alter analyze and as asc asensitive before between bigint binary blob
both by call cascade case change char character check collate column condition
constraint continue convert create cross cube cume_dist current_date current_time
current_timestamp current_user cursor database databases day_hour day_microsecond
day_minute day_second dec decimal declare default delayed delete dense_rank desc
describe deterministic distinct distinctrow div double drop dual each else elseif empty
enclosed escaped except exists exit explain false fetch first_value float float4 float8
for force foreign from fulltext function generated get grant group grouping groups
having high_priority hour_microsecond hour_minute hour_second if ignore in index infile
inner inout insensitive insert int int1 int2 int3 int4 int8 integer intersect interval
into io_after_gtids io_before_gtids is iterate join json_table key keys kill lag
last_value lateral lead leading leave left like limit linear lines load localtime
localtimestamp lock long longblob longtext loop low_priority master_bind
master_ssl_verify_server_cert match maxvalue mediumblob mediumint mediumtext middleint
minute_microsecond minute_second mod modifies natural no_write_to_binlog not nth_value
ntile null numeric of on optimize optimizer_costs option optionally or order out outer
outfile over partition percent_rank precision primary procedure purge range rank read
read_write reads real recursive references regexp release rename repeat replace require
resignal restrict return revoke right rlike row row_number rows schema schemas
second_microsecond select sensitive separator set show signal smallint spatial specific
sql sql_big_result sql_calc_found_rows sql_small_result sqlexception sqlstate sqlwarning
ssl starting stored straight_join system table terminated then tinyblob tinyint tinytext
to trailing trigger true undo union unique unlock unsigned update usage use using
utc_date utc_time utc_timestamp values varbinary varchar varcharacter varying virtual
when where while window with write xor year_month zerofill
""".upper().split())
_NO_BARE_ALIAS = _MYSQL_RESERVED | {"MEMBER", "SOUNDS"}


def reserved_aliases(toks: list[tr.Tok]) -> list[tr.Tok]:
    """`SELECT COUNT(*) lines`, `SELECT 1 AS rank`: MySQL error 1064, so refuse it too."""
    for i, t in enumerate(toks):
        if t.kind != tr.WORD:
            continue
        word = t.upper
        if word not in _NO_BARE_ALIAS:
            continue
        p, n = tr.prev_sig(toks, i), tr.next_sig(toks, i)
        prev = toks[p] if p >= 0 else None
        nxt = toks[n] if n < len(toks) else None
        if (prev is not None and prev.is_punct(".")) or (nxt is not None and nxt.is_punct(".", "(")):
            continue
        ends_item = nxt is None or nxt.is_punct(",", ";", ")") or nxt.is_word("FROM")
        if not ends_item or not _in_select_list(toks, i):
            continue
        with_as = prev is not None and prev.is_word("AS")
        bare = not with_as and _ends_operand(toks, p)
        if (with_as and word in _MYSQL_RESERVED) or bare:
            raise tr.UnsupportedSQL(
                f"Not valid in MySQL 8: '{t.text}' is a reserved word, so it cannot be an alias "
                f"as written (MySQL error 1064). Quote it with backticks: `{t.text}`, or pick "
                "another name.")
    return toks


NAME_RULES: list = [hash_comments, minus_minus, strict.check, reserved_aliases, string_aliases, quote_names]
