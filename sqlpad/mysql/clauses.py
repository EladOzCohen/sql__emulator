"""Valid MySQL clauses that DuckDB does not parse: joins, hints, modifiers, locks."""

from __future__ import annotations

import re

from .. import translate as tr

_MODIFIERS = ("SQL_NO_CACHE", "SQL_CACHE", "SQL_CALC_FOUND_ROWS", "SQL_SMALL_RESULT",
              "SQL_BIG_RESULT", "SQL_BUFFER_RESULT", "HIGH_PRIORITY", "STRAIGHT_JOIN")
_NOT_A_TABLE_ALIAS = frozenset(
    "ON USING WHERE GROUP ORDER HAVING LIMIT UNION INTERSECT EXCEPT JOIN LEFT RIGHT INNER "
    "CROSS NATURAL WINDOW FOR LOCK SET STRAIGHT_JOIN USE FORCE IGNORE".split())


def _cut(toks: list[tr.Tok], start: int, end: int, replacement: str = " ") -> list[tr.Tok]:
    return toks[:start] + tr.tokenize_plain(replacement) + toks[end:]


def _words_from(toks, i, *words) -> int:
    """If the significant tokens from i spell `words`, the index of the last one."""
    j = i
    for n, w in enumerate(words):
        if n:
            j = tr.next_sig(toks, j)
        if j >= len(toks) or not toks[j].is_word(w):
            return -1
    return j


def modifiers_and_hints(toks: list[tr.Tok]) -> list[tr.Tok]:
    i = 0
    while i < len(toks):
        t = toks[i]
        p = tr.prev_sig(toks, i)
        prev = toks[p] if p >= 0 else None
        if t.is_word("DISTINCTROW"):
            toks[i] = tr.Tok(tr.WORD, "DISTINCT")
        elif t.is_word(*_MODIFIERS) and prev is not None and prev.is_word("SELECT", "DISTINCT", "ALL", *_MODIFIERS):
            toks = _cut(toks, i, i + 1)
            continue
        elif t.is_word("STRAIGHT_JOIN"):
            toks[i] = tr.Tok(tr.WORD, "JOIN")
        elif t.is_word("USE", "FORCE", "IGNORE") and p >= 0:
            k = tr.next_sig(toks, i)
            if k < len(toks) and toks[k].is_word("INDEX", "KEY"):
                o = tr.next_sig(toks, k)
                while o < len(toks) and not toks[o].is_punct("("):
                    o = tr.next_sig(toks, o)              # FOR JOIN / FOR ORDER BY
                c = tr.match_paren(toks, o) if o < len(toks) else -1
                if c > 0:
                    toks = _cut(toks, i, c + 1)
                    continue
        i += 1
    return toks


def locking_clauses(toks: list[tr.Tok]) -> list[tr.Tok]:
    for i, t in enumerate(toks):
        if t.is_word("FOR"):
            k = tr.next_sig(toks, i)
            if k < len(toks) and toks[k].is_word("UPDATE", "SHARE"):
                end = len(toks)
                depth = 0
                for j in range(k + 1, len(toks)):
                    if toks[j].is_punct("("):
                        depth += 1
                    elif toks[j].is_punct(")"):
                        if depth == 0:
                            end = j
                            break
                        depth -= 1
                return locking_clauses(_cut(toks, i, end))
        end = _words_from(toks, i, "LOCK", "IN", "SHARE", "MODE") if t.is_word("LOCK") else -1
        if end > 0:
            return locking_clauses(_cut(toks, i, end + 1))
    return toks


def _table_factor_end(toks, i) -> int:
    """Index just past `table [AS] alias` / `(subquery) [AS] alias [(cols)]` after toks[i]."""
    end = tr.primary_end(toks, i + 1)
    if end < 0:
        return -1
    k = tr.next_sig(toks, end - 1)
    if k < len(toks) and toks[k].is_word("AS"):
        k = tr.next_sig(toks, k)
        end = k + 1
    elif k < len(toks) and toks[k].kind in (tr.WORD, tr.BQ) and toks[k].upper not in _NOT_A_TABLE_ALIAS:
        end = k + 1
    return end


def joins(toks: list[tr.Tok]) -> list[tr.Tok]:
    """MySQL: `a JOIN b` without ON is a cross join; `a CROSS JOIN b ON ...` is an inner join."""
    i = 0
    while i < len(toks):
        if toks[i].is_word("JOIN"):
            p = tr.prev_sig(toks, i)
            prev = toks[p] if p >= 0 else None
            if prev is not None and not prev.is_word("LEFT", "RIGHT", "OUTER", "NATURAL", "FULL"):
                end = _table_factor_end(toks, i)
                if end > 0:
                    k = tr.next_sig(toks, end - 1)
                    constrained = k < len(toks) and toks[k].is_word("ON", "USING")
                    cross = prev.is_word("CROSS")
                    if cross and constrained:
                        toks[p] = tr.Tok(tr.WORD, "INNER")
                    elif not cross and not constrained and (
                            k >= len(toks) or toks[k].is_punct(")", ";", ",")
                            or toks[k].is_word("WHERE", "GROUP", "ORDER", "HAVING", "LIMIT", "UNION",
                                               "JOIN", "LEFT", "RIGHT", "CROSS", "INNER", "WINDOW")):
                        if prev.is_word("INNER"):
                            toks[p] = tr.Tok(tr.WORD, "CROSS")
                        else:
                            toks = toks[:i] + tr.tokenize_plain("CROSS ") + toks[i:]
                            i += 2
        i += 1
    return toks


def values_row(toks: list[tr.Tok]) -> list[tr.Tok]:
    """`VALUES ROW(1,2), ROW(3,4)` -> `VALUES (1,2), (3,4)`."""
    inside = False
    out: list[tr.Tok] = []
    for i, t in enumerate(toks):
        if t.is_word("VALUES"):
            inside = True
        if inside and t.is_word("ROW"):
            k = tr.next_sig(toks, i)
            p = tr.prev_sig(toks, i)
            if k < len(toks) and toks[k].is_punct("(") and p >= 0 and (
                    toks[p].is_word("VALUES") or toks[p].is_punct(",")):
                continue
        out.append(t)
    return out


def huge_limit(toks: list[tr.Tok]) -> list[tr.Tok]:
    """The manual's `LIMIT 5, 18446744073709551615` means "all the rest"."""
    return [tr.Tok(tr.NUM, "9223372036854775807")
            if t.kind == tr.NUM and re.fullmatch(r"1844674407370955161\d", t.text) else t for t in toks]


def user_variables(toks: list[tr.Tok]) -> list[tr.Tok]:
    if any(t.kind == tr.WORD and t.text.startswith("@") and not t.text.startswith("@@") for t in toks):
        raise tr.UnsupportedSQL(
            "SQLPad limitation (valid in MySQL): user variables such as @x are not supported. "
            "Use a CTE or window functions instead.")
    return toks


PRE_RULES: list = [user_variables, modifiers_and_hints, locking_clauses, values_row, joins, huge_limit]
