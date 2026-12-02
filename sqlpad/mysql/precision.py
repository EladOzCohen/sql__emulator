"""Decimal places of `/` and AVG, as MySQL shows them.

MySQL computes exact numbers (integers, DECIMAL) as DECIMAL: `a / b` gets the dividend's
scale + 4 (div_precision_increment), AVG(x) gets scale(x) + 4, + / - keep the larger
scale and * adds them. So 2/3 shows 0.6667, 1.25/3 shows 0.416667, AVG(int) shows 1.5000,
(2/3)*100 shows 66.6667 (the value inside stays precise; only the result is rounded).
DuckDB returns a DOUBLE for `/` and AVG and shows 0.6666666666666666.

This pre-rule works out the MySQL result scale of each SELECT-list item (and each
CONCAT argument, which turns the number into text) that contains `/` or AVG, from the
column types in semantics.SCHEMA, and casts the item to DECIMAL(38, scale). Anything it
cannot type exactly (DOUBLE columns, text, unknown functions) is left alone.
"""

from __future__ import annotations

from .. import translate as tr
from . import semantics

_INT_TYPES = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
              "UINTEGER", "UBIGINT", "BOOLEAN"}
_CLAUSE_END = {"FROM", "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "UNION", "INTERSECT",
               "EXCEPT", "WINDOW", "INTO", "FOR"}
_TEXT_ARG_FUNCS = {"CONCAT", "CONCAT_WS"}


class _Unknown(Exception):
    pass


def _column_scale(name: str):
    types = semantics.SCHEMA.get(name.lower())
    if not types or len(types) != 1:
        raise _Unknown
    t = next(iter(types))
    if t in _INT_TYPES:
        return 0
    if t.startswith("DECIMAL"):
        inside = t[t.index("(") + 1:t.index(")")] if "(" in t else "18,3"
        return int(inside.split(",")[1])
    raise _Unknown                                  # DOUBLE, text, dates: not exact


class _Parser:
    """Scale of an expression; also records whether it divides or averages."""

    def __init__(self, toks: list[tr.Tok]):
        self.t = [t for t in toks if t.kind not in (tr.WS, tr.COMMENT)]
        self.i = 0
        self.divides = False

    def peek(self, k: int = 0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def take(self):
        tok = self.peek()
        if tok is None:
            raise _Unknown
        self.i += 1
        return tok

    def parse(self) -> int:
        s = self.additive()
        if self.peek() is not None:
            raise _Unknown
        return s

    def additive(self) -> int:
        s = self.multiplicative()
        while self.peek() is not None and self.peek().is_punct("+", "-"):
            self.take()
            s = max(s, self.multiplicative())
        return s

    def multiplicative(self) -> int:
        s = self.unary()
        while True:
            tok = self.peek()
            if tok is None:
                return s
            if tok.is_punct("*"):
                self.take()
                s = s + self.unary()
            elif tok.is_punct("/"):
                self.take()
                self.unary()
                self.divides = True
                s = s + 4
            elif tok.is_word("DIV"):
                self.take()
                self.unary()
                s = 0
            elif tok.is_punct("%") or tok.is_word("MOD"):
                self.take()
                s = max(s, self.unary())
            else:
                return s

    def unary(self) -> int:
        if self.peek() is not None and self.peek().is_punct("+", "-"):
            self.take()
        return self.primary()

    def args(self) -> list[list[tr.Tok]]:
        open_tok = self.take()
        if not open_tok.is_punct("("):
            raise _Unknown
        start = self.i
        depth = 1
        while depth:
            tok = self.take()
            if tok.is_punct("("):
                depth += 1
            elif tok.is_punct(")"):
                depth -= 1
        inner = self.t[start:self.i - 1]
        return [list(a) for a in tr.split_args(inner, 0, len(inner))] if inner else []

    def sub(self, toks: list[tr.Tok]) -> int:
        p = _Parser(toks)
        s = p.parse()
        self.divides = self.divides or p.divides
        return s

    def primary(self) -> int:
        tok = self.take()
        if tok.kind == tr.NUM:
            text = tok.text.lower()
            if "e" in text or text.startswith("0x"):
                raise _Unknown                      # 1e3 is a DOUBLE in MySQL
            return len(text.split(".")[1]) if "." in text else 0
        if tok.is_punct("("):
            self.i -= 1
            inner = self.args()
            if len(inner) != 1:
                raise _Unknown
            return self.sub(inner[0])
        if tok.kind == tr.WORD and self.peek() is not None and self.peek().is_punct("("):
            name = tok.upper
            args = self.args()
            if self.peek() is not None and self.peek().is_word("OVER"):   # AVG(x) OVER (...)
                self.take()
                if self.peek() is not None and self.peek().is_punct("("):
                    self.args()
                else:
                    self.take()                     # a named WINDOW
                if name not in ("SUM", "AVG", "MIN", "MAX", "COUNT"):
                    raise _Unknown
            if name == "COUNT":
                return 0
            if name in ("SUM", "MIN", "MAX", "ABS", "ANY_VALUE") and len(args) == 1:
                return self.sub(_strip_distinct(args[0]))
            if name == "AVG" and len(args) == 1:
                self.divides = True
                return self.sub(_strip_distinct(args[0])) + 4
            if name in ("FLOOR", "CEIL", "CEILING", "SIGN"):
                return 0
            if name in ("ROUND", "TRUNCATE") and args:
                inner = self.sub(args[0])
                if len(args) == 1:
                    return 0
                d = tr.strip(args[1])
                if len(d) == 1 and d[0].kind == tr.NUM and d[0].text.isdigit():
                    return min(int(d[0].text), inner)
                if len(d) == 2 and d[0].is_punct("-") and d[1].kind == tr.NUM:
                    return 0
                raise _Unknown
            if name in ("COALESCE", "IFNULL", "GREATEST", "LEAST", "NULLIF") and args:
                use = args[:1] if name == "NULLIF" else args
                return max(self.sub(a) for a in use)
            if name == "IF" and len(args) == 3:
                return max(self.sub(args[1]), self.sub(args[2]))
            raise _Unknown
        if tok.kind in (tr.WORD, tr.BQ, tr.DQ):
            if tok.kind == tr.WORD and tok.upper in ("NULL",):
                return 0
            if tok.kind == tr.WORD and tok.upper in ("CASE", "SELECT", "INTERVAL", "DATE",
                                                     "TIMESTAMP", "TRUE", "FALSE", "NOT"):
                raise _Unknown
            name = tok.value if tok.kind in (tr.BQ, tr.DQ) and tok.value else tok.text
            while self.peek() is not None and self.peek().is_punct("."):
                self.take()
                nxt = self.take()
                if nxt.kind not in (tr.WORD, tr.BQ, tr.DQ):
                    raise _Unknown
                name = nxt.value if nxt.kind in (tr.BQ, tr.DQ) and nxt.value else nxt.text
            if self.peek() is not None and self.peek().is_word("OVER"):
                raise _Unknown
            return _column_scale(name)
        raise _Unknown


def _strip_distinct(arg: list[tr.Tok]) -> list[tr.Tok]:
    sig = tr.strip(arg)
    if sig and sig[0].is_word("DISTINCT", "ALL"):
        return sig[1:]
    return arg


def _scale_of(toks: list[tr.Tok]):
    """(scale, divides) or None."""
    p = _Parser(toks)
    try:
        s = p.parse()
    except (_Unknown, IndexError, ValueError):
        return None
    return s, p.divides


def _item_spans(toks: list[tr.Tok]) -> list[tuple[int, int]]:
    """(start, end) of the expression part of every SELECT-list item and CONCAT argument."""
    spans: list[tuple[int, int]] = []
    for i, t in enumerate(toks):
        if t.is_word("SELECT"):
            j = tr.next_sig(toks, i)
            while j < len(toks) and toks[j].is_word("DISTINCT", "ALL", "SQL_CALC_FOUND_ROWS",
                                                     "STRAIGHT_JOIN", "HIGH_PRIORITY"):
                j = tr.next_sig(toks, j)
            start, depth = j, 0
            k = j
            while k < len(toks):
                tk = toks[k]
                if tk.is_punct("("):
                    depth += 1
                elif tk.is_punct(")"):
                    if depth == 0:
                        break
                    depth -= 1
                elif depth == 0 and (tk.is_punct(",", ";") or
                                     (tk.kind == tr.WORD and tk.upper in _CLAUSE_END)):
                    spans.append(_without_alias(toks, start, k))
                    if not tk.is_punct(","):
                        start = -1
                        break
                    start = k + 1
                k += 1
            if start >= 0 and start < k:
                spans.append(_without_alias(toks, start, k))
        elif t.kind == tr.WORD and t.upper in _TEXT_ARG_FUNCS:
            o = tr.next_sig(toks, i)
            if o < len(toks) and toks[o].is_punct("("):
                c = tr.match_paren(toks, o)
                if c > 0:
                    depth, start = 0, o + 1
                    for k in range(o + 1, c + 1):
                        tk = toks[k]
                        if tk.is_punct("("):
                            depth += 1
                        elif tk.is_punct(")") and depth:
                            depth -= 1
                        elif depth == 0 and (tk.is_punct(",") or k == c):
                            spans.append((start, k))
                            start = k + 1
    return spans


def _without_alias(toks, start: int, end: int) -> tuple[int, int]:
    """Drop `[AS] alias` from toks[start:end]; returns the expression's [start, end)."""
    last = tr.prev_sig(toks, end)
    if last >= start and toks[last].kind in (tr.WORD, tr.BQ, tr.DQ, tr.STR):
        before = tr.prev_sig(toks, last)
        if before >= start and toks[before].is_word("AS"):
            return start, before
        if (before >= start and toks[last].kind != tr.STR and not toks[before].is_punct(".")
                and toks[before].kind in (tr.WORD, tr.BQ, tr.DQ, tr.NUM)
                or before >= start and toks[before].is_punct(")")):
            return start, last
    return start, end


def division_scale(toks: list[tr.Tok]) -> list[tr.Tok]:
    if not any(t.is_punct("/") or t.is_word("AVG") for t in toks):
        return toks
    edits = []
    for start, end in _item_spans(toks):
        part = toks[start:end]
        if not part or not any(t.is_punct("/") or t.is_word("AVG") for t in part):
            continue
        found = _scale_of(part)
        if found is None or not found[1]:
            continue
        scale = min(found[0], 30)
        a, b = start, end
        while a < b and toks[a].kind in (tr.WS, tr.COMMENT):
            a += 1
        while b > a and toks[b - 1].kind in (tr.WS, tr.COMMENT):
            b -= 1
        edits.append((a, b, scale))
    if not edits:
        return toks
    out = list(toks)
    for a, b, scale in sorted(edits, reverse=True):
        out[a:b] = (tr.tokenize_plain("CAST((") + out[a:b]
                    + tr.tokenize_plain(f") AS DECIMAL(38, {scale}))"))
    return out


PRELUDE: list[str] = []
HANDLERS: dict = {}
PRE_RULES: list = [division_scale]
POST_RULES: list = []


def register(con) -> None:
    pass
