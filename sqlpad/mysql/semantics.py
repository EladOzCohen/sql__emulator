"""Places where DuckDB's meaning differs from MySQL 8 in everyday analyst SQL.

ROUND, CAST / CONVERT, GREATEST / LEAST, text mixed into IF / IFNULL / COALESCE /
CASE, arithmetic on conditions, and date columns compared with datetime text.
"""

from __future__ import annotations

import re

from .. import translate as tr

# --------------------------------------------------------------------------- #
#  ROUND: MySQL results are exact decimals, rounded half away from zero
# --------------------------------------------------------------------------- #
_INT = re.compile(r"\s*([+-]?)\s*(\d+)\s*")

# Arguments that are approximate (DOUBLE) in MySQL whatever DuckDB makes of them: text,
# 1e3-style literals and functions that return DOUBLE. MySQL rounds those with rint():
# half to even on the binary value, so ROUND(2.5e0) = 2 and ROUND('12.345', 2) = 12.34.
# (CSV decimal columns stay exact here, as DECIMAL columns are in a real MySQL table.)
_STR_LIT = re.compile(r"\s*[Ee]?(?:'(?:[^'\\]|''|\\.)*'|\"(?:[^\"\\]|\"\"|\\.)*\")\s*", re.S)
_E_LIT = re.compile(r"\s*[+-]?(?:\d+\.?\d*|\.\d+)[eE][+-]?\d+\s*")
_CALL = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\(")
_APPROX_FUNCS = {
    "SQRT", "POW", "POWER", "EXP", "LN", "LOG", "LOG2", "LOG10", "RAND", "RANDOM", "PI",
    "SIN", "COS", "TAN", "COT", "ASIN", "ACOS", "ATAN", "ATAN2", "DEGREES", "RADIANS",
    "STD", "STDDEV", "STDDEV_POP", "STDDEV_SAMP", "VARIANCE", "VAR_POP", "VAR_SAMP",
}


def _whole_call(text: str, open_at: int) -> bool:
    """True when the parenthesis at open_at closes at the very end of text."""
    depth, quote, i = 0, None, open_at
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return not text[i + 1:].strip()
        i += 1
    return False


def _approximate(text: str) -> bool:
    if _STR_LIT.fullmatch(text) or _E_LIT.fullmatch(text):
        return True
    m = _CALL.match(text)
    return bool(m and m.group(1).split(".")[-1].upper() in _APPROX_FUNCS
                and _whole_call(text, m.end() - 1))


def _h_round(args: list[tr.Arg]):
    """ROUND(x, d) with a literal d -> DECIMAL with d places.

    DuckDB's `/` and AVG give DOUBLE; going through DECIMAL(38,12) makes 5/8 round
    to 0.63 (not 0.62) and keeps the trailing zeros ('40.00%') as MySQL does.
    """
    if len(args) not in (1, 2):
        return None
    places = 0
    if len(args) == 2:
        m = _INT.fullmatch(args[1].text)
        if not m:                       # ROUND(x, column): DuckDB needs a DOUBLE for that
            return (f"system.main.round(CAST(({args[0].text}) AS DOUBLE), "
                    f"CAST(({args[1].text}) AS INTEGER))")
        places = int(m.group(2)) * (-1 if m.group(1) == "-" else 1)
    if _approximate(args[0].text):      # MySQL: DOUBLE result, rint() = half to even
        scale = f"1e{places}"
        value = f"CAST(({args[0].text}) AS DOUBLE)"
        if _STR_LIT.fullmatch(args[0].text):    # text -> its leading number, else 0 ('abc' -> 0)
            value = (f"COALESCE(TRY_CAST(regexp_extract(({args[0].text}), "
                     r"'^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?') AS DOUBLE), 0)")
        return f"(system.main.round_even({value} * {scale}, 0) / {scale})"
    places = max(-20, min(places, 12))
    return (f"CAST(system.main.round(CAST(({args[0].text}) AS DECIMAL(38, 12)), {places}) "
            f"AS DECIMAL(38, {max(places, 0)}))")


# --------------------------------------------------------------------------- #
#  CAST / CONVERT
# --------------------------------------------------------------------------- #
_TEMPORAL_TYPES = ("'DATE', 'TIMESTAMP', 'TIMESTAMP WITH TIME ZONE', 'TIMESTAMP_NS', "
                   "'TIMESTAMP_MS', 'TIMESTAMP_S'")


def _text_prefix(expr: str, pattern: str) -> str:
    """The leading number of a text as text ('0' when there is none)."""
    return (f"COALESCE(NULLIF(regexp_extract(CAST({expr} AS VARCHAR), '{pattern}'), ''), "
            f"CASE WHEN {expr} IS NULL THEN NULL ELSE '0' END)")


def _text_or(expr: str, for_text: str, otherwise: str) -> str:
    """Pick at run time: the column's type is not known when translating."""
    return f"(CASE WHEN typeof({expr}) = 'VARCHAR' THEN {for_text} ELSE {otherwise} END)"


def _cast(expr: str, target: str) -> str | None:
    """DuckDB text for MySQL's CAST(expr AS target); None if it runs unchanged."""
    kind = " ".join(target.upper().split())
    # text is read like MySQL: its leading number ('12abc' -> 12, 'abc' -> 0, '1.9' -> 1 for
    # SIGNED), dates in any MySQL spelling ('20240131', '2024/1/5'), invalid dates -> NULL
    if re.fullmatch(r"(SIGNED|UNSIGNED)( INTEGER| INT)?", kind):
        return _text_or(expr, f"CAST({_text_prefix(expr, r'^\s*[+-]?\d+')} AS BIGINT)",
                        f"CAST({expr} AS BIGINT)")
    m = re.fullmatch(r"(DECIMAL|DEC|NUMERIC)( ?\( ?\d+ ?(, ?\d+ ?)?\))?", kind)
    if m:
        target_type = "DECIMAL" + m.group(2).strip() if m.group(2) else "DECIMAL(10, 0)"
        return _text_or(expr, f"CAST({_text_prefix(expr, r'^\s*[+-]?(\d+\.?\d*|\.\d+)')} AS {target_type})",
                        f"CAST({expr} AS {target_type})")
    if kind == "DATE":
        return (f"(CASE WHEN typeof({expr}) IN ({_TEMPORAL_TYPES}) THEN CAST({expr} AS DATE) "
                f"ELSE _my_date(CAST({expr} AS VARCHAR)) END)")
    if re.fullmatch(r"DATETIME( ?\( ?\d ?\))?", kind):
        return (f"(CASE WHEN typeof({expr}) IN ({_TEMPORAL_TYPES}) THEN CAST({expr} AS TIMESTAMP) "
                f"ELSE _my_timestamp(CAST({expr} AS VARCHAR)) END)")
    m = re.fullmatch(r"N?CHAR ?\( ?(\d+) ?\)( (CHARACTER SET|CHARSET) \w+)?", kind)
    if m:
        return f"system.main.left(CAST({expr} AS VARCHAR), {m.group(1)})"
    if re.fullmatch(r"N?CHAR( (CHARACTER SET|CHARSET) \w+)?", kind):
        return f"CAST({expr} AS VARCHAR)"
    return None


def _split_cast(arg: tr.Arg) -> tuple[str, str] | None:
    depth, at = 0, None
    for i, t in enumerate(arg.toks):
        if t.is_punct("("):
            depth += 1
        elif t.is_punct(")"):
            depth -= 1
        elif depth == 0 and t.is_word("AS"):
            at = i
    if at is None:
        return None
    return tr.text_of(arg.toks[:at]), tr.text_of(arg.toks[at + 1:])


def _h_cast(args: list[tr.Arg]):
    if len(args) != 1:
        return None
    parts = _split_cast(args[0])
    return _cast(*parts) if parts else None


def _h_convert(args: list[tr.Arg]):
    if len(args) == 2:                                    # CONVERT(x, type)
        expr, target = args[0].text, args[1].text
        return _cast(expr, target) or f"CAST({expr} AS {target})"
    if len(args) == 1:                                    # CONVERT(x USING charset)
        m = re.fullmatch(r"(.*)\s+USING\s+\w+", args[0].text, re.I | re.S)
        return f"({m.group(1)})" if m else None
    return None


# --------------------------------------------------------------------------- #
#  NULL-propagating GREATEST / LEAST
# --------------------------------------------------------------------------- #
def _null_propagating(name: str):
    def handler(args: list[tr.Arg]):
        if len(args) < 2:
            return None
        values = [a.text for a in args]
        any_null = " OR ".join(f"({v}) IS NULL" for v in values)
        # pick with plain comparisons: they follow the session collation (no case, no
        # accents) as MySQL does; DuckDB's least()/greatest() compare text by bytes
        op = "<" if name == "least" else ">"
        whens = []
        for i, v in enumerate(values[:-1]):
            conds = [f"({v}) {op}{'' if j < i else '='} ({w})"
                     for j, w in enumerate(values) if j != i]
            whens.append(f"WHEN {' AND '.join(conds)} THEN ({v})")
        return (f"(CASE WHEN {any_null} THEN NULL {' '.join(whens)} "
                f"ELSE ({values[-1]}) END)")
    return handler


# --------------------------------------------------------------------------- #
#  IF / IFNULL / COALESCE / CASE with a text branch: MySQL returns text
# --------------------------------------------------------------------------- #
_NUMBER_OR_DATE = re.compile(r"\s*([+-]?(\d+(\.\d*)?|\.\d+)|\d{2,4}-\d\d?-\d\d?([ T][\d:.]+)?)\s*")


def _is_words(value: str | None) -> bool:
    """A string literal that can only be text ('n/a', 'TOTAL'), not a number or date."""
    return value is not None and not _NUMBER_OR_DATE.fullmatch(value)


def _as_text(expr_toks: list[tr.Tok]) -> str:
    text = tr.text_of(expr_toks)
    stripped = tr.strip(expr_toks)
    if tr.is_string_literal(expr_toks) is not None or (len(stripped) == 1 and stripped[0].is_word("NULL")):
        return text
    return f"CAST({text} AS VARCHAR)"


def _text_branches(name: str, first_value: int):
    def handler(args: list[tr.Arg]):
        if len(args) <= first_value or not any(_is_words(a.literal()) for a in args[first_value:]):
            return None
        head = [a.text for a in args[:first_value]]
        return f"{name}({', '.join(head + [_as_text(a.toks) for a in args[first_value:]])})"
    return handler


def case_text_branches(toks: list[tr.Tok]) -> list[tr.Tok]:
    """CASE WHEN c THEN count ELSE 'few' END: make every branch text."""
    out = list(toks)
    stack: list[dict] = []
    edits: list[tuple[int, int]] = []
    depth = 0
    for i, t in enumerate(out):
        if t.kind == tr.PUNCT:
            depth += (t.text == "(") - (t.text == ")")
            continue
        if t.is_word("CASE"):
            stack.append({"depth": depth, "branches": [], "open": None})
        elif stack and depth == stack[-1]["depth"] and t.is_word("THEN", "ELSE", "WHEN", "END"):
            case = stack[-1]
            if case["open"] is not None:
                case["branches"].append((case["open"], i))
                case["open"] = None
            if t.is_word("THEN", "ELSE"):
                case["open"] = i + 1
            elif t.is_word("END"):
                stack.pop()
                if any(_is_words(tr.is_string_literal(out[a:b])) for a, b in case["branches"]):
                    edits.extend(case["branches"])
    for a, b in sorted(set(edits), reverse=True):
        segment = out[a:b]
        core = tr.strip(segment)
        if not core or tr.is_string_literal(segment) is not None:
            continue
        if any(a < x and y < b for x, y in edits):        # holds a nested CASE we also edit
            continue
        out[a:b] = tr.tokenize_plain(f" {_as_text(segment)} ")
    return out


# --------------------------------------------------------------------------- #
#  Arithmetic on conditions: SUM((status = 'paid') * amount)
# --------------------------------------------------------------------------- #
_COMPARISON = ("=", "<>", "!=", "<", ">", "<=", ">=", "<=>")
_NOT_A_CALL = frozenset("SELECT WHERE AND OR NOT ON WHEN THEN ELSE BY HAVING CASE DISTINCT".split())


def _is_condition(toks: list[tr.Tok], open_: int, close: int) -> bool:
    first = tr.next_sig(toks, open_)
    if first >= close or toks[first].is_word("SELECT", "WITH", "CASE"):
        return False
    depth, found = 0, False
    for t in toks[open_ + 1:close]:
        if t.is_punct("("):
            depth += 1
        elif t.is_punct(")"):
            depth -= 1
        elif depth == 0 and (t.is_punct(",") or t.is_word("CASE")):
            return False
        elif depth == 0 and ((t.kind == tr.PUNCT and t.text in _COMPARISON)
                             or t.is_word("LIKE", "IN", "BETWEEN", "IS", "REGEXP", "RLIKE")):
            found = True
    return found


def _condition_columns(toks: list[tr.Tok]) -> list[tuple[int, int]]:
    """Select items that are a bare condition (`status = 'paid' AS is_paid`).
    MySQL returns 1 / 0, which later arithmetic relies on."""
    spans: list[tuple[int, int]] = []
    for s, t in enumerate(toks):
        if not t.is_word("SELECT"):
            continue
        depth, found, cases = 0, False, 0
        start = tr.next_sig(toks, s)
        if start < len(toks) and toks[start].is_word("DISTINCT", "ALL"):
            start = tr.next_sig(toks, start)
        for j in range(start, len(toks) + 1):
            x = toks[j] if j < len(toks) else None
            ends = x is None or (depth == 0 and (x.is_punct(",", ";", ")")
                                 or x.is_word("FROM", "UNION", "INTERSECT", "EXCEPT", "WHERE",
                                              "ORDER", "LIMIT")))
            if ends:
                if found:
                    last = tr.prev_sig(toks, j)
                    before = tr.prev_sig(toks, last)
                    if before >= start and toks[before].is_word("AS"):
                        last = tr.prev_sig(toks, before)
                    elif (before >= start and toks[last].kind in (tr.WORD, tr.BQ)
                          and not toks[last].is_word("NULL", "TRUE", "FALSE", "END", "UNKNOWN")
                          and (toks[before].kind in (tr.NUM, tr.STR) or toks[before].is_punct(")"))):
                        last = before                         # alias without AS
                    spans.append((start, last + 1))
                if x is None or not x.is_punct(","):
                    break
                start, found = tr.next_sig(toks, j), False
                continue
            if x.is_punct("("):
                depth += 1
            elif x.is_punct(")"):
                depth -= 1
            elif x.is_word("CASE"):
                cases += 1
            elif x.is_word("END") and cases:
                cases -= 1
            elif depth == 0 and not cases and (
                    (x.kind == tr.PUNCT and x.text in _COMPARISON)
                    or x.is_word("LIKE", "IN", "BETWEEN", "IS", "REGEXP", "RLIKE")):
                found = True
    return spans


def boolean_arithmetic(toks: list[tr.Tok]) -> list[tr.Tok]:
    """MySQL conditions are 1/0; DuckDB cannot multiply or add booleans."""
    wrap: list[tuple[int, int]] = []
    for i, t in enumerate(toks):
        if not t.is_punct("("):
            continue
        close = tr.match_paren(toks, i)
        if close < 0 or not _is_condition(toks, i, close):
            continue
        p, n = tr.prev_sig(toks, i), tr.next_sig(toks, close)
        start = i
        if p >= 0 and toks[p].kind == tr.WORD and toks[p].upper not in _NOT_A_CALL:
            if not toks[p].is_word("MAX", "MIN", "ANY_VALUE"):
                continue                                  # some other function call
            start, p = p, tr.prev_sig(toks, p)            # MAX(a = 'x') is 1 / 0 too
        before = p >= 0 and toks[p].is_punct("+", "-", "*", "/")
        if before and toks[p].text == "*":                # SELECT * (…) is not a product
            q = tr.prev_sig(toks, p)
            before = q >= 0 and (toks[q].kind in (tr.NUM, tr.STR) or toks[q].is_punct(")")
                                 or (toks[q].kind == tr.WORD and toks[q].upper not in _NOT_A_CALL))
        after = n < len(toks) and toks[n].is_punct("+", "-", "*", "/")
        flag = start != i                                 # MAX(cond): always 1 / 0 in MySQL
        end = close
        if flag and n < len(toks) and toks[n].is_word("OVER"):
            m = tr.next_sig(toks, n)
            if m < len(toks):
                end = tr.match_paren(toks, m) if toks[m].is_punct("(") else m
        if end > 0 and (flag or before or after):
            wrap.append((start, end))
    for i, t in enumerate(toks):                          # EXISTS (...) + 1
        if t.is_word("EXISTS"):
            k = tr.next_sig(toks, i)
            c = tr.match_paren(toks, k) if k < len(toks) and toks[k].is_punct("(") else -1
            n, p = tr.next_sig(toks, c) if c > 0 else len(toks), tr.prev_sig(toks, i)
            if c > 0 and ((n < len(toks) and toks[n].is_punct("+", "-", "*", "/"))
                          or (p >= 0 and toks[p].is_punct("+", "-"))):
                wrap.append((i, c))
    wrap.extend((a, b - 1) for a, b in _condition_columns(toks))
    out: list[tr.Tok] = []
    opens: dict = {}
    closes: dict = {}
    for a, b in wrap:
        opens[a] = opens.get(a, 0) + 1
        closes[b] = closes.get(b, 0) + 1
    for i, t in enumerate(toks):
        out.extend(tr.tokenize_plain("TRY_CAST(" * opens.get(i, 0)))
        out.append(t)
        out.extend(tr.tokenize_plain(" AS INTEGER)" * closes.get(i, 0)))
    return out


# --------------------------------------------------------------------------- #
#  date_column = '2024-01-15 12:00:00' must not be cut down to a DATE
# --------------------------------------------------------------------------- #
_DATETIME_TEXT = re.compile(r"\d{4}-\d\d-\d\d[ T](?!00:00(:00(\.0+)?)?$)\d\d:\d\d(:\d\d(\.\d+)?)?")


def datetime_literals(toks: list[tr.Tok]) -> list[tr.Tok]:
    out = list(toks)
    between = 0                       # how many BETWEEN bounds are still to come
    for i, t in enumerate(toks):
        if t.is_word("BETWEEN"):
            between = 2
        if t.kind != tr.STR or t.value is None:
            continue
        p, n = tr.prev_sig(toks, i), tr.next_sig(toks, i)
        prev = toks[p] if p >= 0 else None
        nxt = toks[n] if n < len(toks) else None
        bound = between and prev is not None and prev.is_word("BETWEEN", "AND")
        if bound:
            between -= 1
        compared = bound or any(x is not None and x.kind == tr.PUNCT and x.text in _COMPARISON
                                for x in (prev, nxt))
        if compared and _DATETIME_TEXT.fullmatch(t.value):
            out[i] = tr.Tok(tr.WORD, f"CAST({t.text} AS TIMESTAMP)")
    return out


# --------------------------------------------------------------------------- #
#  Text compared with a number: MySQL compares both as DOUBLE
# --------------------------------------------------------------------------- #
# `zip = 2134`, `code > 5`, `s IN (1, 2)`, `'0.01' = 0`: MySQL turns the text into its
# leading number ('02134' -> 2134, '10abc' -> 10, 'abc' -> 0). DuckDB casts the text to the
# literal's type instead and fails on '10' -> DECIMAL(3,2) or 'abc' -> INTEGER. The column
# type is only known when the query runs, so the rewrite decides there with typeof():
# numbers and dates keep the original comparison untouched.
_CMP_OPS = {"=", "<>", "!=", "<", ">", "<=", ">="}
_ARITH = {"+", "-", "*", "/", "%", "||", "&&", ".", "::", "^", "&", "|", "<<", ">>"}
_ARITH_WORDS = {"DIV", "MOD", "BINARY", "INTERVAL", "COLLATE", "ESCAPE"}
_NOT_OPERAND = {"END", "NULL", "TRUE", "FALSE", "ALL", "ANY", "SOME", "SELECT", "THEN",
                "ELSE", "WHEN", "AND", "OR", "NOT", "ON", "WHERE", "HAVING", "IN"}
_SKIP_STATEMENTS = {"UPDATE", "INSERT", "REPLACE", "SET", "CREATE", "ALTER", "CALL", "DO"}
_TEXT_NUM = (r"(CASE WHEN {x} IS NULL THEN NULL ELSE COALESCE(TRY_CAST(regexp_extract("
             r"CAST({x} AS VARCHAR), '^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?') "
             r"AS DOUBLE), 0) END)")


def _operand_start(toks, end: int) -> int:
    """Start of a column reference / text literal ending at toks[end], else -1."""
    t = toks[end]
    if t.kind == tr.STR:
        return end
    if t.kind not in (tr.WORD, tr.BQ, tr.DQ) or (t.kind == tr.WORD and t.upper in _NOT_OPERAND):
        return -1
    start = end
    while True:
        p = tr.prev_sig(toks, start)
        if p >= 0 and toks[p].is_punct("."):
            q = tr.prev_sig(toks, p)
            if q >= 0 and toks[q].kind in (tr.WORD, tr.BQ, tr.DQ):
                start = q
                continue
            return -1
        return start


def _operand_end(toks, start: int) -> int:
    t = toks[start]
    if t.kind == tr.STR:
        return start
    if t.kind not in (tr.WORD, tr.BQ, tr.DQ) or (t.kind == tr.WORD and t.upper in _NOT_OPERAND):
        return -1
    end = start
    while True:
        n = tr.next_sig(toks, end)
        if n < len(toks) and toks[n].is_punct("."):
            m = tr.next_sig(toks, n)
            if m < len(toks) and toks[m].kind in (tr.WORD, tr.BQ, tr.DQ):
                end = m
                continue
            return -1
        if n < len(toks) and toks[n].is_punct("("):
            return -1                                   # a function call, not a column
        return end


def _number_at(toks, i: int) -> int:
    """End index of a numeric literal (optional sign) starting at toks[i], else -1."""
    if i < len(toks) and toks[i].is_punct("+", "-"):
        i = tr.next_sig(toks, i)
    if i < len(toks) and toks[i].kind == tr.NUM and not toks[i].text.lower().startswith("0x"):
        return i
    return -1


def _free_before(toks, i: int) -> bool:
    p = tr.prev_sig(toks, i)
    return p < 0 or not ((toks[p].kind == tr.PUNCT and toks[p].text in _ARITH)
                         or (toks[p].kind == tr.WORD and toks[p].upper in _ARITH_WORDS))


def _free_after(toks, i: int) -> bool:
    n = tr.next_sig(toks, i)
    return n >= len(toks) or not ((toks[n].kind == tr.PUNCT and toks[n].text in _ARITH)
                                  or (toks[n].kind == tr.WORD and toks[n].upper in _ARITH_WORDS))


def text_number_compare(toks: list[tr.Tok]) -> list[tr.Tok]:
    # SET a = 1 is an assignment; the translated text of an INSERT / UPDATE may not start
    # with its verb (ON CONFLICT DO UPDATE SET ...), so look at every word
    if any(t.kind == tr.WORD and t.upper in _SKIP_STATEMENTS for t in toks):
        return toks
    spans: list[tuple[int, int, str, str]] = []       # (start, end, operand, rest-with-op)
    i = 0
    while i < len(toks):
        t = toks[i]
        found = None
        if t.kind == tr.PUNCT and t.text in _CMP_OPS:
            left_end, right = tr.prev_sig(toks, i), tr.next_sig(toks, i)
            if left_end >= 0:
                s = _operand_start(toks, left_end)
                num_end = _number_at(toks, right)
                if s >= 0 and num_end >= 0 and _free_before(toks, s) and _free_after(toks, num_end):
                    found = (s, num_end, tr.text_of(toks[s:left_end + 1]),
                             "{x} " + tr.text_of(toks[i:num_end + 1]))
            if found is None and left_end >= 0 and right < len(toks):
                num_start = left_end
                p = tr.prev_sig(toks, num_start)
                if p >= 0 and toks[p].is_punct("+", "-") and _free_before(toks, p):
                    num_start = p
                e = _operand_end(toks, right)
                if (toks[left_end].kind == tr.NUM and not toks[left_end].text.lower().startswith("0x")
                        and e >= 0 and _free_before(toks, num_start) and _free_after(toks, e)):
                    found = (num_start, e, tr.text_of(toks[right:e + 1]),
                             tr.text_of(toks[num_start:i + 1]) + " {x}")
        elif t.is_word("IN"):
            k = tr.prev_sig(toks, i)
            negate = k >= 0 and toks[k].is_word("NOT")
            left_end = tr.prev_sig(toks, k) if negate else k
            o = tr.next_sig(toks, i)
            if left_end >= 0 and o < len(toks) and toks[o].is_punct("("):
                close = tr.match_paren(toks, o)
                s = _operand_start(toks, left_end)
                items = tr.split_args(toks, o + 1, close) if close > 0 else []
                numeric = items and all(
                    (lambda sig: sig and _number_at(sig, 0) == len(sig) - 1)(tr.strip(a)) for a in items)
                if s >= 0 and numeric and _free_before(toks, s):
                    found = (s, close, tr.text_of(toks[s:left_end + 1]),
                             "{x} " + tr.text_of(toks[(k if negate else i):close + 1]))
        if found:
            spans.append(found)
            i = found[1] + 1
        else:
            i += 1
    if not spans:
        return toks
    out: list[tr.Tok] = []
    pos = 0
    for start, end, x, rest in spans:
        out.extend(toks[pos:start])
        conv = _TEXT_NUM.format(x=x)
        text = (f"(CASE WHEN typeof({x}) = 'VARCHAR' THEN {rest.format(x=conv)} "
                f"ELSE {rest.format(x=x)} END)")
        out.extend(tr.tokenize_plain(text))
        pos = end + 1
    out.extend(toks[pos:])
    return out


# a bound such as '2024-01-31' is already midnight, which is what MySQL compares with
PRELUDE: list[str] = []
HANDLERS: dict = {
    "ROUND": _h_round,
    "CAST": _h_cast,
    "DATE": lambda args: _cast(args[0].text, "DATE") if len(args) == 1 else None,
    "CONVERT": _h_convert,
    "GREATEST": _null_propagating("greatest"),
    "LEAST": _null_propagating("least"),
    "IF": _text_branches("if", 1),
    "IFNULL": _text_branches("coalesce", 0),
    "COALESCE": _text_branches("coalesce", 0),
}
def _select_item_literal(toks, i: int, p: int, n: int) -> bool:
    """toks[i] is a whole SELECT-list item (`SELECT 1, 1 UNION ...`): the anchor of a
    recursive CTE fixes its column types, so a running product needs BIGINT there."""
    if n < len(toks) and not (toks[n].is_punct(",", ")") or toks[n].is_word("AS", "FROM", "UNION")):
        return False
    if p < 0:
        return False
    if toks[p].is_word("SELECT"):
        return True
    if not toks[p].is_punct(","):
        return False
    depth = 0
    for j in range(p - 1, -1, -1):              # the clause this comma list belongs to
        t = toks[j]
        if t.is_punct(")"):
            depth += 1
        elif t.is_punct("("):
            if depth == 0:
                return False
            depth -= 1
        elif depth == 0 and t.kind == tr.WORD and t.upper in (
                "SELECT", "BY", "FROM", "WHERE", "VALUES", "IN", "HAVING", "ON"):
            return t.upper == "SELECT"
    return False


def bigint_literals(toks: list[tr.Tok]) -> list[tr.Tok]:
    """Whole-number literals next to + - * become BIGINT.

    DuckDB types 1000 as INTEGER and fails on overflow (123456789 * 1000, a running
    product in a recursive CTE); MySQL computes integer arithmetic in BIGINT.
    """
    recursive = any(t.is_word("RECURSIVE") for t in toks)
    out: list[tr.Tok] = []
    for i, t in enumerate(toks):
        if t.kind == tr.NUM and t.text.isdigit() and int(t.text) < 2 ** 63:
            p, n = tr.prev_sig(toks, i), tr.next_sig(toks, i)
            if p >= 0 and toks[p].is_punct("+", "-"):         # a sign, not a sum: ROUND(x, -1)
                q = tr.prev_sig(toks, p)
                if q < 0 or toks[q].kind == tr.WORD and toks[q].upper not in ("END",) \
                        or (toks[q].kind == tr.PUNCT and toks[q].text not in (")", "]")):
                    p = -1
            if ((p >= 0 and toks[p].is_punct("+", "-", "*"))
                    or (n < len(toks) and toks[n].is_punct("+", "-", "*"))
                    or (recursive and _select_item_literal(toks, i, p, n))):
                out.append(tr.Tok(tr.WORD, f"CAST({t.text} AS BIGINT)"))
                continue
        out.append(t)
    return out


def typed_literals(toks: list[tr.Tok]) -> list[tr.Tok]:
    """DATE '2024-01-31' / TIMESTAMP '...' -> one CAST(...) primary, so later rules
    (d + INTERVAL 1 DAY, comparisons) treat the whole literal as one value."""
    out: list[tr.Tok] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t.is_word("DATE", "TIMESTAMP"):
            n = tr.next_sig(toks, i)
            p = tr.prev_sig(toks, i)
            after_dot = p >= 0 and toks[p].is_punct(".")
            if n < len(toks) and toks[n].kind == tr.STR and not after_dot:
                out.extend(tr.tokenize_plain(f"CAST({toks[n].text} AS {t.upper})"))
                i = n + 1
                continue
        out.append(t)
        i += 1
    return out


PRE_RULES: list = [typed_literals, datetime_literals, boolean_arithmetic]
POST_RULES: list = [case_text_branches]


def register(con) -> None:
    pass
