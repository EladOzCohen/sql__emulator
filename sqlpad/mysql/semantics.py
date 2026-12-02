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
    "STD", "STDDEV", "STDDEV_POP", "STDDEV_SAMP", "VARIANCE", "VAR_POP", "VAR_SAMP", "_MY_NUM",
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
        # an exact value (5/2 is DECIMAL in MySQL) rounds half away from zero; a DOUBLE
        # (2.5e0, SQRT(..)) rounds half to even, which DuckDB's CAST already does
        number = (f"CAST({expr} AS BIGINT)" if _approximate(expr)
                  else f"CAST(system.main.round(CAST({expr} AS DECIMAL(38, 10))) AS BIGINT)")
        return _text_or(expr, f"CAST({_text_prefix(expr, r'^\s*[+-]?\d+')} AS BIGINT)", number)
    m = re.fullmatch(r"(DECIMAL|DEC|NUMERIC)( ?\( ?\d+ ?(, ?\d+ ?)?\))?", kind)
    if m:
        digits = re.findall(r"\d+", m.group(2) or "")
        p = int(digits[0]) if digits else 10
        s = int(digits[1]) if len(digits) > 1 else 0
        if not 0 <= s <= min(p, 30) or not 1 <= p <= 65:
            return None                                   # DuckDB reports the bad type
        p = min(p, 38)
        # '1e2' -> 100; a value too big for the type becomes its largest value (99999 for
        # DECIMAL(5,0)) as MySQL does with a warning, instead of DuckDB's overflow error
        pref = _text_prefix(expr, r'^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?')
        wide = f"DECIMAL(38, {s})"
        value = _text_or(expr,
                         f"(CASE WHEN {pref} ILIKE '%e%' THEN CAST(CAST({pref} AS DOUBLE) AS {wide}) "
                         f"ELSE CAST({pref} AS {wide}) END)",
                         f"CAST({expr} AS {wide})")
        top = "9" * (p - s) + ("." + "9" * s if s else "") if p > s else "0." + "9" * s
        limit = f"CAST('{top}' AS {wide})"
        return (f"CAST((CASE WHEN {value} > {limit} THEN {limit} WHEN {value} < -{limit} "
                f"THEN -{limit} ELSE {value} END) AS DECIMAL({p}, {s}))")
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
    # (NOT x) and (a AND b) / (a OR b) are conditions too: 1 / 0 in MySQL arithmetic
    return found or toks[first].kind == tr.WORD and toks[first].text.strip().upper() == "NOT"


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
PRELUDE: list[str] = [
    # text -> its leading number as MySQL reads it ('5 apples' -> 5, 'abc' -> 0, NULL -> NULL)
    "CREATE OR REPLACE TEMP MACRO _my_num(x) AS " + _TEXT_NUM.format(x="x"),
]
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


# --------------------------------------------------------------------------- #
#  Text used as a number: '10' + '5', text_col + 1, SUM(text_col), DATE_FORMAT(..) + 0
# --------------------------------------------------------------------------- #
# MySQL turns the text into its leading number ('5 apples' -> 5, 'abc' -> 0); DuckDB has
# no VARCHAR arithmetic at all. Which columns are text is known from the schema: the
# dialect's prepare() fills SCHEMA (column -> types, for the tables the statement names)
# right before translating.
SCHEMA: dict[str, set[str]] = {}


TABLES: set[str] = set()                 # tables (and views) named in the statement


def prepare(con, statement: str) -> None:
    global SCHEMA, TABLES
    SCHEMA, TABLES = {}, set()
    words = {w.lower() for w in re.findall(r"[^\W\d][\w$]*", statement)}
    try:
        rows = con.execute("SELECT lower(table_name), lower(column_name), data_type "
                           "FROM duckdb_columns() WHERE NOT internal").fetchall()
    except Exception:  # noqa: BLE001 - a hint only: without it nothing is rewritten
        return
    for table, column, data_type in rows:
        if table in words:
            SCHEMA.setdefault(column, set()).add(data_type)
            TABLES.add(table)


_TEXT_FUNCS = {"DATE_FORMAT", "TIME_FORMAT", "CONCAT", "CONCAT_WS", "SUBSTRING", "SUBSTR",
               "MID", "LEFT", "RIGHT", "LPAD", "RPAD", "TRIM", "LTRIM", "RTRIM", "REPLACE",
               "REVERSE", "UPPER", "LOWER", "UCASE", "LCASE", "SUBSTRING_INDEX", "FORMAT",
               "MONTHNAME", "DAYNAME", "REGEXP_SUBSTR", "REGEXP_REPLACE", "ELT", "REPEAT"}
_NUM_FN = "_my_num"
# functions whose first argument MySQL reads as a number
_NUMERIC_FIRST_ARG = {"SUM", "AVG", "ABS", "FLOOR", "CEIL", "CEILING", "SIGN", "SQRT", "EXP",
                      "LN", "LOG10", "LOG2", "ROUND", "TRUNCATE", "POW", "POWER", "STD",
                      "STDDEV", "STDDEV_POP", "STDDEV_SAMP", "VARIANCE", "VAR_POP", "VAR_SAMP"}


def _textual(toks, a: int, b: int) -> bool:
    """toks[a..b] (significant ends) is a text literal, a text column or a text function."""
    sig = [t for t in toks[a:b + 1] if t.kind not in (tr.WS, tr.COMMENT)]
    if not sig:
        return False
    if len(sig) == 1 and sig[0].kind == tr.STR:
        # X'41' / b'101' are a number already (the prefix is a word glued to the quote)
        return not (a > 0 and toks[a - 1].kind == tr.WORD and toks[a - 1].text.upper() in ("X", "B"))
    if sig[0].kind == tr.WORD and len(sig) > 2 and sig[1].is_punct("(") and sig[-1].is_punct(")"):
        return sig[0].upper in _TEXT_FUNCS and tr.match_paren(sig, 1) == len(sig) - 1
    names = sig[::2]
    if all(t.kind in (tr.WORD, tr.BQ, tr.DQ) for t in names) and \
            all(t.is_punct(".") for t in sig[1::2]) and len(sig) % 2 == 1:
        last = names[-1]
        name = (last.value if last.kind in (tr.BQ, tr.DQ) and last.value else last.text).lower()
        return SCHEMA.get(name) == {"VARCHAR"}
    return False


def _boolean(toks, a: int, b: int) -> bool:
    """TRUE / FALSE or a BOOLEAN column: MySQL computes with them as 1 / 0."""
    sig = [t for t in toks[a:b + 1] if t.kind not in (tr.WS, tr.COMMENT)]
    if len(sig) == 1 and sig[0].is_word("TRUE", "FALSE"):
        return True
    names = sig[::2]
    if sig and all(t.kind in (tr.WORD, tr.BQ, tr.DQ) for t in names) and             all(t.is_punct(".") for t in sig[1::2]) and len(sig) % 2 == 1:
        last = names[-1]
        name = (last.value if last.kind in (tr.BQ, tr.DQ) and last.value else last.text).lower()
        return SCHEMA.get(name) == {"BOOLEAN"}
    return False


def text_arithmetic(toks: list[tr.Tok]) -> list[tr.Tok]:
    if not SCHEMA and not any(t.kind == tr.STR or t.is_word("TRUE", "FALSE") for t in toks):
        return toks
    wraps: set[tuple[int, int]] = set()
    bools: set[tuple[int, int]] = set()             # text used as a condition: number <> 0
    ints: set[tuple[int, int]] = set()              # TRUE / a BOOLEAN column in arithmetic: 1 / 0
    between: list[int] = []                          # paren depths of BETWEENs awaiting AND
    depth = 0
    for k, t in enumerate(toks):
        if t.is_punct("("):
            depth += 1
        elif t.is_punct(")"):
            depth -= 1
        elif t.is_word("BETWEEN"):
            between.append(depth)
            continue
        elif between and between[-1] == depth and t.kind == tr.WORD and t.text.strip().upper() == "AND":
            between.pop()                            # x BETWEEN a AND b: not a logical AND
            continue
        is_op = (t.kind == tr.PUNCT and t.text in ("+", "-", "*", "/", "%")) or t.is_word("DIV", "MOD")
        if is_op:
            r = tr.next_sig(toks, k)
            l_end = tr.prev_sig(toks, k)
            back = [l_end]                          # INTERVAL 1 DAY + '2018-12-31'
            for _ in range(3):
                back.append(tr.prev_sig(toks, back[-1]) if back[-1] >= 0 else -1)
            near_interval = (r < len(toks) and toks[r].is_word("INTERVAL")) or \
                any(j >= 0 and toks[j].is_word("INTERVAL") for j in back)
            if near_interval:
                continue
            if l_end >= 0:
                l_start = tr.primary_start(toks, k)
                if l_start >= 0 and _textual(toks, l_start, l_end):
                    wraps.add((l_start, l_end))
                elif l_start >= 0 and _boolean(toks, l_start, l_end):
                    ints.add((l_start, l_end))
            if r < len(toks):
                r_end = tr.primary_end(toks, r) - 1
                if r_end >= r and _textual(toks, r, r_end):
                    wraps.add((r, r_end))
                elif r_end >= r and _boolean(toks, r, r_end):
                    ints.add((r, r_end))
        elif (t.kind == tr.WORD and t.text.strip().upper() in ("OR", "AND", "XOR")) or t.is_punct("||", "&&"):   # 'a' || 'b' is OR in MySQL: text -> number
            l_end, r = tr.prev_sig(toks, k), tr.next_sig(toks, k)
            if l_end >= 0:
                l_start = tr.primary_start(toks, k)
                before = tr.prev_sig(toks, l_start) if l_start >= 0 else -1
                if l_start >= 0 and _bool_edge(toks, before) and _textual(toks, l_start, l_end):
                    bools.add((l_start, l_end))
            if r < len(toks):
                r_end = tr.primary_end(toks, r) - 1
                after = tr.next_sig(toks, r_end) if r_end >= r else len(toks)
                if r_end >= r and _bool_edge(toks, after) and _textual(toks, r, r_end):
                    bools.add((r, r_end))
        elif t.kind == tr.WORD and t.upper in _NUMERIC_FIRST_ARG:
            o = tr.next_sig(toks, k)
            if o < len(toks) and toks[o].is_punct("("):
                c = tr.match_paren(toks, o)
                if c < 0:
                    continue
                depth, comma = 0, c                    # the first argument ends at a comma
                for j in range(o + 1, c):
                    if toks[j].is_punct("(", "[", "{"):
                        depth += 1
                    elif toks[j].is_punct(")", "]", "}"):
                        depth -= 1
                    elif depth == 0 and toks[j].is_punct(","):
                        comma = j
                        break
                a, b = tr.next_sig(toks, o), tr.prev_sig(toks, comma)
                if a <= b and _textual(toks, a, b):
                    wraps.add((a, b))
                elif a <= b and _boolean(toks, a, b):
                    ints.add((a, b))
        elif t.is_word("IF"):                           # IF('a', 1, 2): text condition -> number <> 0
            o = tr.next_sig(toks, k)
            if o < len(toks) and toks[o].is_punct("("):
                c = tr.match_paren(toks, o)
                args = tr.split_args(toks, o + 1, c) if c > 0 else []
                if len(args) == 3:
                    a = tr.next_sig(toks, o)
                    b = a + len(args[0]) - 1
                    while b > a and toks[b].kind in (tr.WS, tr.COMMENT):
                        b -= 1
                    if _textual(toks, a, b):
                        bools.add((a, b))
    if not wraps and not bools and not ints:
        return toks
    out = list(toks)
    spans = [(a, b, f"{_NUM_FN}(", ")") for a, b in wraps - bools]
    spans += [(a, b, "CAST(", " AS INTEGER)") for a, b in ints]
    spans += [(a, b, f"({_NUM_FN}(", ") <> 0)") for a, b in bools]
    for a, b, head, tail in sorted(spans, reverse=True):   # right to left keeps indexes valid
        out[a:b + 1] = tr.tokenize_plain(head) + out[a:b + 1] + tr.tokenize_plain(tail)
    return out


_BOOL_EDGES = {"OR", "AND", "XOR", "NOT", "WHERE", "ON", "HAVING", "WHEN", "THEN", "ELSE",
               "SELECT", "FROM", "AS", "END", "ORDER", "GROUP", "LIMIT", "UNION"}


def _bool_edge(toks, i: int) -> bool:
    """toks[i] ends / starts a whole boolean operand (not part of a comparison)."""
    if i < 0 or i >= len(toks):
        return True
    t = toks[i]
    return (t.kind == tr.WORD and t.text.strip().upper() in _BOOL_EDGES) or t.is_punct("(", ")", ",", ";")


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


def _ident(t) -> str | None:
    if t.kind in (tr.BQ, tr.DQ):
        return (t.value or "").lower()
    return t.text.lower() if t.kind == tr.WORD else None


def cte_self_reference(toks: list[tr.Tok]) -> list[tr.Tok]:
    """WITH a AS (... FROM a ...) without RECURSIVE: in MySQL the inner `a` is not the
    CTE but a table of that name; when there is none, error 1146."""
    w = tr.next_sig(toks, -1)
    if w >= len(toks) or not toks[w].is_word("WITH"):
        return toks
    i = tr.next_sig(toks, w)
    if i < len(toks) and toks[i].is_word("RECURSIVE"):
        return toks
    while i < len(toks):
        name = _ident(toks[i])
        j = tr.next_sig(toks, i)
        if j < len(toks) and toks[j].is_punct("("):           # column list
            j = tr.next_sig(toks, tr.match_paren(toks, j))
        if name is None or j >= len(toks) or not toks[j].is_word("AS"):
            return toks
        o = tr.next_sig(toks, j)
        if o >= len(toks) or not toks[o].is_punct("("):
            return toks
        c = tr.match_paren(toks, o)
        if c < 0:
            return toks
        for k in range(o + 1, c):
            if _ident(toks[k]) == name:
                p = tr.prev_sig(toks, k)
                if p >= 0 and toks[p].is_word("FROM", "JOIN") and name not in TABLES:
                    raise tr.UnsupportedSQL(
                        f"Not valid in MySQL 8: the CTE '{name}' refers to itself, which needs "
                        f"WITH RECURSIVE (MySQL error 1146: Table '{name}' doesn't exist).")
        n = tr.next_sig(toks, c)
        if n < len(toks) and toks[n].is_punct(","):
            i = tr.next_sig(toks, n)
            continue
        return toks
    return toks


def distinct_order_by(toks: list[tr.Tok]) -> list[tr.Tok]:
    """SELECT DISTINCT a FROM t ORDER BY b: MySQL error 3065 when b is not selected."""
    first = tr.next_sig(toks, -1)
    if first >= len(toks) or not toks[first].is_word("SELECT"):
        return toks
    d = tr.next_sig(toks, first)
    if d >= len(toks) or not toks[d].is_word("DISTINCT"):
        return toks
    depth, items, start, order_at, end_select = 0, [], tr.next_sig(toks, d), None, None
    for k in range(start, len(toks)):
        t = toks[k]
        if t.is_punct("("):
            depth += 1
        elif t.is_punct(")"):
            depth -= 1
        elif depth == 0:
            if t.is_word("UNION", "INTERSECT", "EXCEPT"):
                return toks
            if end_select is None and (t.is_punct(",") or t.is_word("FROM")):
                items.append(toks[start:k])
                start = k + 1
                if t.is_word("FROM"):
                    end_select = k
            elif t.is_word("ORDER") and order_at is None:
                order_at = k
    if order_at is None or end_select is None:
        return toks
    names = set()
    for item in items:
        sig = tr.strip(item)
        if any(x.is_punct("*") for x in sig):
            return toks                       # SELECT DISTINCT * / t.*: cannot tell
        if sig:
            names.add(_ident(sig[-1]))        # alias, or the column itself (t.col -> col)
    b = tr.next_sig(toks, order_at)
    if b >= len(toks) or not toks[b].is_word("BY"):
        return toks
    k = tr.next_sig(toks, b)
    depth, cur = 0, []
    for t in toks[k:] + [tr.Tok(tr.PUNCT, ",")]:
        if t.is_punct("("):
            depth += 1
        elif t.is_punct(")"):
            depth -= 1
        if depth == 0 and (t.is_punct(",", ";") or t.is_word("LIMIT", "FOR")):
            sig = [x for x in cur if x.kind not in (tr.WS, tr.COMMENT)]
            if sig and sig[-1].is_word("ASC", "DESC"):
                sig = sig[:-1]
            plain = (sig and len(sig) % 2 == 1 and all(x.kind in (tr.WORD, tr.BQ, tr.DQ) for x in sig[::2])
                     and all(x.is_punct(".") for x in sig[1::2]))
            if plain and _ident(sig[-1]) not in names:
                raise tr.UnsupportedSQL(
                    f"Not valid in MySQL 8: with SELECT DISTINCT, ORDER BY {tr.text_of(sig)} must be "
                    "one of the selected columns (MySQL error 3065). Add it to the SELECT list, or "
                    "use GROUP BY.")
            cur = []
            if not t.is_punct(","):
                break
            continue
        cur.append(t)
    return toks


def _dml_target(toks) -> str | None:
    """The table an UPDATE / DELETE / INSERT ... VALUES writes to (single-table forms)."""
    i = tr.next_sig(toks, -1)
    if i >= len(toks):
        return None
    verb = toks[i].upper if toks[i].kind == tr.WORD else ""
    j = tr.next_sig(toks, i)
    while j < len(toks) and toks[j].is_word("LOW_PRIORITY", "QUICK", "IGNORE", "INTO"):
        if verb == "DELETE" and toks[j].is_word("QUICK", "LOW_PRIORITY", "IGNORE"):
            pass
        j = tr.next_sig(toks, j)
    if verb == "DELETE":
        if j >= len(toks) or not toks[j].is_word("FROM"):
            return None                       # DELETE a FROM a JOIN ..: other rules handle it
        j = tr.next_sig(toks, j)
    elif verb not in ("UPDATE", "INSERT", "REPLACE"):
        return None
    if j >= len(toks):
        return None
    name = _ident(toks[j])
    n = tr.next_sig(toks, j)
    while n < len(toks) and toks[n].is_punct("."):   # db.table
        j = tr.next_sig(toks, n)
        name = _ident(toks[j]) if j < len(toks) else None
        n = tr.next_sig(toks, j)
    if verb in ("INSERT", "REPLACE"):
        if not any(t.is_word("VALUES", "VALUE", "SET") for t in toks):
            return None                       # INSERT .. SELECT FROM t is allowed in MySQL
    return name


def dml_reads_target(toks: list[tr.Tok]) -> list[tr.Tok]:
    """MySQL error 1093: UPDATE / DELETE whose subquery reads the table being changed
    (DELETE FROM t WHERE id = (SELECT MAX(id) FROM t)). Allowed when that read sits in
    a derived table (FROM (SELECT .. FROM t) x), which MySQL materializes first."""
    target = _dml_target(toks)
    if not target:
        return toks
    for k, t in enumerate(toks):
        if _ident(t) != target:
            continue
        p = tr.prev_sig(toks, k)
        if p < 0 or not toks[p].is_word("FROM", "JOIN"):
            continue
        depth, derived, inside = 0, False, False
        for j in range(k - 1, -1, -1):            # walk out through the enclosing parentheses
            if toks[j].is_punct(")"):
                depth += 1
            elif toks[j].is_punct("("):
                if depth:
                    depth -= 1
                    continue
                first = tr.next_sig(toks, j)
                if first < len(toks) and toks[first].is_word("SELECT", "WITH"):
                    inside = True
                    before = tr.prev_sig(toks, j)
                    if before >= 0 and (toks[before].is_word("FROM", "JOIN") or toks[before].is_punct(",")):
                        derived = True
        if inside and not derived:
            raise tr.UnsupportedSQL(
                f"Not valid in MySQL 8: you can't specify target table '{target}' for update in "
                "FROM clause (MySQL error 1093). Wrap the subquery in a derived table: "
                f"... IN (SELECT id FROM (SELECT id FROM {target} ...) AS x).")
    return toks


PRE_RULES: list = [dml_reads_target, cte_self_reference, distinct_order_by, typed_literals, text_arithmetic,
                   datetime_literals, boolean_arithmetic]
POST_RULES: list = [case_text_branches]


def register(con) -> None:
    pass
