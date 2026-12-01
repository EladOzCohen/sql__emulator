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

# fine in DuckDB except as an alias written without AS
_BARE_ALIAS = frozenset("""
bit boolean coalesce columns data day extract first grouping_id hour last level map
microsecond minute month name national nchar next none nullif overlay position quarter
second share struct substring time timestamp trim try_cast type value week year
xmlattributes xmlconcat xmlelement xmlexists xmlforest xmlnamespaces xmlparse xmlpi
xmlroot xmlserialize xmltable end offset
""".upper().split())

# words after which an operand is still expected
_WANTS_OPERAND = frozenset("""
SELECT WHERE AND OR NOT XOR ON WHEN THEN ELSE BY HAVING FROM IN IS LIKE BETWEEN AS
LIMIT SET VALUES CASE DIV MOD DISTINCT ALL UNION OFFSET REGEXP RLIKE INTERVAL USING
WITH RETURN FOR LEADING TRAILING BOTH JOIN RECURSIVE INTO UPDATE TABLE VIEW SEPARATOR
CURRENT UNBOUNDED PRECEDING FOLLOWING SHOW DESCRIBE EXPLAIN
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
            return True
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
        if t.kind != tr.WORD:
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
        if not quote and word in _BARE_ALIAS and word not in ("END", "OFFSET") and not qualified:
            ends_item = nxt is None or nxt.is_punct(",", ";", ")") or nxt.is_word("FROM")
            quote = (ends_item and _ends_operand(toks, p) and not _in_interval(toks, i)
                     and not (prev is not None and prev.is_word("END") and word == "END"))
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


def string_aliases(toks: list[tr.Tok]) -> list[tr.Tok]:
    """`COUNT(*) 'Total'` / `user_id "id"`: an alias written as a string, without AS."""
    out = list(toks)
    for i, t in enumerate(toks):
        if t.kind != tr.STR or t.prefix or not t.value:
            continue
        p, n = tr.prev_sig(toks, i), tr.next_sig(toks, i)
        nxt = toks[n] if n < len(toks) else None
        if not (nxt is None or nxt.is_punct(",", ";", ")") or nxt.is_word("FROM")):
            continue
        if not _ends_operand(toks, p) or toks[p].kind == tr.STR:     # 'a' 'b' concatenates
            continue
        prev = toks[p]
        if prev.kind == tr.WORD and (prev.upper in _BEFORE_LITERAL or prev.text.startswith("_")):
            continue
        if _in_interval(toks, i):
            continue
        out[i] = tr.Tok(tr.WORD, tr.quote_ident(t.value), t.value)
    return out


def hash_comments(toks: list[tr.Tok]) -> list[tr.Tok]:
    """`# comment` -> `/* comment */` (DuckDB does not know `#` comments)."""
    return [tr.Tok(tr.COMMENT, "/*" + t.text[1:].replace("*/", "* /") + " */")
            if t.kind == tr.COMMENT and t.text.startswith("#") else t for t in toks]


NAME_RULES: list = [hash_comments, minus_minus, strict.check, string_aliases, quote_names]
