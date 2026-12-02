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


_FROM_END = frozenset(
    "WHERE GROUP HAVING ORDER LIMIT WINDOW UNION INTERSECT EXCEPT FOR INTO LOCK OFFSET".split())
_JOIN_WORDS = frozenset("JOIN INNER CROSS LEFT RIGHT OUTER".split())


def _depth0(toks: list[tr.Tok], start: int, stop) -> int:
    """Index of the first depth-0 token from `start` for which stop(tok) holds (or the
    closing ')' of the enclosing group, or len(toks))."""
    depth = 0
    for j in range(start, len(toks)):
        t = toks[j]
        if t.kind == tr.PUNCT and t.text == "(":
            depth += 1
        elif t.kind == tr.PUNCT and t.text == ")":
            if depth == 0:
                return j
            depth -= 1
        elif depth == 0 and stop(t):
            return j
    return len(toks)


def _using_star(toks: list[tr.Tok], sel: int) -> list[tr.Tok] | None:
    """`SELECT * FROM a [LEFT|RIGHT|INNER] JOIN b USING (c)` at toks[sel]: the tokens with
    the `*` spelled out in MySQL's column order, or None when the query is not that shape."""
    frm = _depth0(toks, sel + 1, lambda t: t.is_word("FROM") or t.is_punct(";"))
    if frm >= len(toks) or not toks[frm].is_word("FROM"):
        return None
    items = [t for t in toks[sel + 1:frm] if t.kind not in (tr.WS, tr.COMMENT)]
    if items and items[0].is_word("DISTINCT", "ALL"):
        items = items[1:]
    if len(items) != 1 or not items[0].is_punct("*"):
        return None
    star = next(j for j in range(sel + 1, frm) if toks[j].is_punct("*"))
    end = _depth0(toks, frm + 1, lambda t: t.is_punct(";", ",") or t.kind == tr.WORD
                  and t.upper in _FROM_END)
    if end < len(toks) and toks[end].is_punct(","):
        return None                                      # FROM a, b ...
    sig = [j for j in range(frm + 1, end) if toks[j].kind not in (tr.WS, tr.COMMENT)]
    # factor, join words, factor, USING ( cols ) -- at depth 0
    depth, top = 0, []
    for j in sig:
        t = toks[j]
        if depth == 0:
            top.append(j)
        if t.is_punct("("):
            depth += 1
        elif t.is_punct(")"):
            depth -= 1
    joins = [n for n, j in enumerate(top) if toks[j].is_word("JOIN")]
    if len(joins) != 1 or any(toks[j].is_word("NATURAL", "ON", "STRAIGHT_JOIN") for j in top):
        return None
    n_join = joins[0]
    kw = n_join
    while kw > 0 and toks[top[kw - 1]].kind == tr.WORD and toks[top[kw - 1]].upper in _JOIN_WORDS:
        kw -= 1
    kind = {toks[top[n]].upper for n in range(kw, n_join)}
    if len(top) < 3 or not toks[top[-2]].is_word("USING") or not toks[top[-1]].is_punct("("):
        return None
    left, right = top[:kw], top[n_join + 1:-2]
    if not left or not right:
        return None
    close = tr.match_paren(toks, top[-1])
    cols = tr.split_args(toks, top[-1] + 1, close) if close > 0 else []
    names = [tr.strip(c) for c in cols]
    if not names or any(len(c) != 1 or c[0].kind not in (tr.WORD, tr.BQ) for c in names):
        return None
    col_list = ", ".join(c[0].text for c in names)
    if "RIGHT" in kind:              # the right table's columns lead
        qual = [toks[left[-1]], toks[right[-1]]]
        if any(q.kind not in (tr.WORD, tr.BQ) or q.upper in _NOT_A_TABLE_ALIAS for q in qual):
            return None
        expanded = (f"{col_list}, {qual[1].text}.* EXCLUDE ({col_list}), "
                    f"{qual[0].text}.* EXCLUDE ({col_list})")
    else:
        expanded = f"{col_list}, * EXCLUDE ({col_list})"
    return toks[:star] + tr.tokenize_plain(expanded) + toks[star + 1:]


def using_join_star(toks: list[tr.Tok]) -> list[tr.Tok]:
    """MySQL puts the USING columns first (once), then the left table's other columns, then
    the right table's (RIGHT JOIN: the right table's first); DuckDB keeps table order."""
    if not any(t.is_word("USING") for t in toks):
        return toks
    for sel in reversed([i for i, t in enumerate(toks) if t.is_word("SELECT")]):
        out = _using_star(toks, sel)
        if out is not None:
            toks = out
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


PRE_RULES: list = [user_variables, modifiers_and_hints, locking_clauses, values_row, joins,
                   using_join_star, huge_limit]
