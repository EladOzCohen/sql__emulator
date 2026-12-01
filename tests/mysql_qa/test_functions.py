"""Functions applied to table columns, aggregates, window results and CTE outputs.

Expected values are what MySQL 8 returns (default utf8mb4_0900_ai_ci collation,
ONLY_FULL_GROUP_BY, UTC-independent where possible). Date expectations are
derived with the Python helpers below, never from SQLPad output.
"""

import calendar
import datetime as dt

from harness import TABLES, main

TX = TABLES["transactions"][1]
USERS = TABLES["users"][1]
TS = [dt.datetime.fromisoformat(r[4]) for r in TX]          # ordered by tx_id
SD = [dt.date.fromisoformat(r[3]) for r in USERS]           # ordered by user_id
N = None


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return d.replace(year=y, month=m + 1, day=min(d.day, calendar.monthrange(y, m + 1)[1]))


def last_day(d):
    return dt.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def months_between(a, b):
    """TIMESTAMPDIFF(MONTH, a, b): complete months, truncated toward zero."""
    if b < a:
        return -months_between(b, a)
    m = (b.year - a.year) * 12 + b.month - a.month
    ka = (a.day,) + (a.timetuple()[3:6])
    kb = (b.day,) + (b.timetuple()[3:6])
    return m - 1 if m > 0 and kb < ka else m


def trunc(x):
    return int(x)


def date_checks(q):
    def per_user(expr, fn):
        q.expect(f"SELECT user_id, {expr} FROM users ORDER BY user_id",
                 [(i + 1, fn(d)) for i, d in enumerate(SD)])

    def per_tx(expr, fn):
        q.expect(f"SELECT tx_id, {expr} FROM transactions ORDER BY tx_id",
                 [(i + 1, fn(t)) for i, t in enumerate(TS)])

    for col, per, kind in (("signup_date", per_user, "d"), ("created_at", per_tx, "t")):
        per(f"DATE_FORMAT({col}, '%Y-%m')", lambda d: d.strftime("%Y-%m"))
        per(f"DATE_FORMAT({col}, '%Y-%m-01')", lambda d: d.strftime("%Y-%m-01"))
        per(f"DATE_FORMAT({col}, '%d/%m/%y %b %M %a %W')", lambda d: d.strftime("%d/%m/%y %b %B %a %A"))
        per(f"DATE_FORMAT({col}, '%x-W%v')", lambda d: "%d-W%02d" % d.isocalendar()[:2])
        per(f"DATE_FORMAT({col}, '%Y-%U')", lambda d: d.strftime("%Y-%U"))
        per(f"DATE_FORMAT({col}, '%H:%i:%s')",
            lambda d: d.strftime("%H:%M:%S") if kind == "t" else "00:00:00")
        per(f"YEAR({col})", lambda d: d.year)
        per(f"MONTH({col})", lambda d: d.month)
        per(f"DAY({col})", lambda d: d.day)
        per(f"DAYOFMONTH({col})", lambda d: d.day)
        per(f"QUARTER({col})", lambda d: (d.month + 2) // 3)
        per(f"WEEK({col})", lambda d: int(d.strftime("%U")))
        per(f"WEEK({col}, 1)", lambda d: _week1(d))
        per(f"WEEK({col}, 3)", lambda d: d.isocalendar()[1])
        per(f"WEEKOFYEAR({col})", lambda d: d.isocalendar()[1])
        per(f"YEARWEEK({col})", lambda d: _yearweek0(d))
        per(f"YEARWEEK({col}, 1)", lambda d: d.isocalendar()[0] * 100 + d.isocalendar()[1])
        per(f"WEEKDAY({col})", lambda d: d.weekday())
        per(f"DAYOFWEEK({col})", lambda d: d.isoweekday() % 7 + 1)
        per(f"DAYOFYEAR({col})", lambda d: d.timetuple().tm_yday)
        per(f"DAYNAME({col})", lambda d: d.strftime("%A"))
        per(f"MONTHNAME({col})", lambda d: d.strftime("%B"))
        per(f"EXTRACT(YEAR FROM {col})", lambda d: d.year)
        per(f"EXTRACT(MONTH FROM {col})", lambda d: d.month)
        per(f"EXTRACT(DAY FROM {col})", lambda d: d.day)
        per(f"EXTRACT(QUARTER FROM {col})", lambda d: (d.month + 2) // 3)
        per(f"EXTRACT(WEEK FROM {col})", lambda d: int(d.strftime("%U")))
        per(f"EXTRACT(YEAR_MONTH FROM {col})", lambda d: d.year * 100 + d.month)
        per(f"DATE({col})", lambda d: _d(d))
        per(f"LAST_DAY({col})", lambda d: last_day(_d(d)))
        per(f"DATEDIFF({col}, '2024-01-01')", lambda d: (_d(d) - dt.date(2024, 1, 1)).days)
        per(f"DATEDIFF('2024-03-01', {col})", lambda d: (dt.date(2024, 3, 1) - _d(d)).days)
        per(f"DATE_FORMAT(DATE_SUB({col}, INTERVAL DAYOFMONTH({col}) - 1 DAY), '%Y-%m-%d')",
            lambda d: _d(d).replace(day=1))
        per(f"DATE(DATE_SUB({col}, INTERVAL WEEKDAY({col}) DAY))",
            lambda d: _d(d) - dt.timedelta(days=d.weekday()))
        per(f"DATE_ADD(LAST_DAY({col}), INTERVAL 1 DAY)",
            lambda d: last_day(_d(d)) + dt.timedelta(1))
        per(f"DATE_ADD(LAST_DAY(DATE_SUB({col}, INTERVAL 1 MONTH)), INTERVAL 1 DAY)",
            lambda d: _d(d).replace(day=1))
        per(f"LAST_DAY({col}) + INTERVAL 1 DAY - INTERVAL 1 MONTH", lambda d: _d(d).replace(day=1))
        per(f"CAST(DATE_FORMAT({col}, '%Y-%m-01') AS DATE)", lambda d: _d(d).replace(day=1))
        per(f"STR_TO_DATE(CONCAT(YEAR({col}), '-', MONTH({col}), '-01'), '%Y-%m-%d')",
            lambda d: _d(d).replace(day=1))
        # interval arithmetic keeps the type of the column
        per(f"DATE_ADD({col}, INTERVAL 1 DAY)", lambda d: d + dt.timedelta(1))
        per(f"DATE_SUB({col}, INTERVAL 1 WEEK)", lambda d: d - dt.timedelta(7))
        per(f"DATE_ADD({col}, INTERVAL 1 MONTH)", lambda d: add_months(d, 1))
        per(f"DATE_SUB({col}, INTERVAL 1 MONTH)", lambda d: add_months(d, -1))
        per(f"{col} + INTERVAL 1 QUARTER", lambda d: add_months(d, 3))
        per(f"{col} - INTERVAL 1 YEAR", lambda d: add_months(d, -12))
        per(f"INTERVAL 1 DAY + {col}", lambda d: d + dt.timedelta(1))
        per(f"ADDDATE({col}, 30)", lambda d: d + dt.timedelta(30))
        per(f"SUBDATE({col}, 30)", lambda d: d - dt.timedelta(30))
        per(f"TIMESTAMPADD(MONTH, 1, {col})", lambda d: add_months(d, 1))
        per(f"DATE_ADD({col}, INTERVAL 36 HOUR)",
            lambda d: _t(d) + dt.timedelta(hours=36))
        per(f"{col} - INTERVAL 90 MINUTE", lambda d: _t(d) - dt.timedelta(minutes=90))
        per(f"DATE_ADD({col}, INTERVAL '1-2' YEAR_MONTH)", lambda d: add_months(d, 14))
        per(f"DATE_ADD({col}, INTERVAL user_id DAY)" if col == "signup_date"
            else f"DATE_ADD({col}, INTERVAL tx_id DAY)",
            _Counter())
        per(f"TIMESTAMPDIFF(DAY, {col}, '2024-03-31')",
            lambda d: trunc((dt.datetime(2024, 3, 31) - _t(d)).total_seconds() / 86400))
        per(f"TIMESTAMPDIFF(WEEK, '2024-03-01', {col})",
            lambda d: trunc((_t(d) - dt.datetime(2024, 3, 1)).total_seconds() / 604800))
        per(f"TIMESTAMPDIFF(MONTH, {col}, '2024-03-31')",
            lambda d: months_between(_t(d), dt.datetime(2024, 3, 31)))
        per(f"TIMESTAMPDIFF(MONTH, '2024-02-29', {col})",
            lambda d: months_between(dt.datetime(2024, 2, 29), _t(d)))
        per(f"TIMESTAMPDIFF(YEAR, {col}, '2025-01-01')",
            lambda d: trunc(months_between(_t(d), dt.datetime(2025, 1, 1)) / 12))
        per(f"TIMESTAMPDIFF(HOUR, {col}, '2024-03-01 00:00:00')",
            lambda d: trunc((dt.datetime(2024, 3, 1) - _t(d)).total_seconds() / 3600))
        per(f"UNIX_TIMESTAMP({col}) - UNIX_TIMESTAMP('2024-01-01')",
            # session time zone = system zone, so DST shifts count (as in MySQL)
            lambda d: int(_t(d).timestamp() - dt.datetime(2024, 1, 1).timestamp()))
        per(f"FROM_UNIXTIME(UNIX_TIMESTAMP({col}))", lambda d: _t(d))
        per(f"CAST({col} AS DATE)", lambda d: _d(d))
        per(f"CONVERT({col}, DATE)", lambda d: _d(d))
        per(f"CAST({col} AS DATETIME)", lambda d: _t(d))
        per(f"CAST({col} AS CHAR)", lambda d: str(d))
        per(f"CONCAT({col}, '')", lambda d: str(d))
        per(f"LEFT({col}, 7)", lambda d: str(d)[:7])
        per(f"SUBSTRING({col}, 1, 4)", lambda d: str(d)[:4])


class _Counter:
    """per-row `col + INTERVAL id DAY` (rows arrive in id order)."""

    def __init__(self):
        self.i = 0

    def __call__(self, d):
        self.i += 1
        return d + dt.timedelta(self.i)


def _d(x):
    return x.date() if isinstance(x, dt.datetime) else x


def _t(x):
    return x if isinstance(x, dt.datetime) else dt.datetime(x.year, x.month, x.day)


def _week1(d):
    # mode 1: Monday first, week 1 has >3 days this year; days before it are week 0
    y, w, _ = d.isocalendar()
    if y < d.year:
        return 0
    if y > d.year:
        return _week1(d - dt.timedelta(7)) + 1
    return w


def _yearweek0(d):
    u = int(d.strftime("%U"))
    if u == 0:
        prev = dt.date(d.year - 1, 12, 31)
        return (d.year - 1) * 100 + int(prev.strftime("%U"))
    return d.year * 100 + u


def comparison_checks(q):
    def ids(where, want, table="transactions", key="tx_id"):
        q.expect(f"SELECT {key} FROM {table} WHERE {where} ORDER BY {key}", [(i,) for i in want])

    ids("created_at <= '2024-01-31'", [1])
    ids("created_at < '2024-02-01'", [1, 2])
    ids("created_at BETWEEN '2024-01-01' AND '2024-01-31'", [1])
    ids("created_at BETWEEN '2024-01-01' AND '2024-01-31 23:59:59'", [1, 2])
    ids("created_at = '2024-01-01'", [1])
    ids("created_at > '2024-03-31'", [7, 9, 10, 11, 12])
    ids("DATE(created_at) = '2024-01-31'", [2])
    ids("DATE(created_at) BETWEEN '2024-02-01' AND '2024-02-29'", [3, 4, 6])
    ids("DATE(created_at) IN ('2024-01-01', '2024-03-01')", [1, 8])
    ids("CAST(created_at AS DATE) <= '2024-01-31'", [1, 2])
    ids("created_at >= '2024-1-1' AND created_at < '2024-2-1'", [1, 2])
    ids("created_at LIKE '2024-02%'", [3, 4, 6])
    ids("DATE_FORMAT(created_at, '%Y-%m') = '2024-03'", [5, 7, 8])
    ids("MONTH(created_at) = 3 AND YEAR(created_at) = 2024", [5, 7, 8])
    ids("EXTRACT(YEAR_MONTH FROM created_at) = 202402", [3, 4, 6])
    ids("created_at >= DATE_SUB('2024-04-30', INTERVAL 30 DAY) AND created_at < '2024-05-01'", [7, 9])
    ids("created_at >= '2024-03-31' - INTERVAL 1 MONTH AND created_at < '2024-03-01'", [6])
    ids("created_at >= DATE('2024-03-31') AND created_at < DATE('2024-03-31') + INTERVAL 1 DAY", [7])
    ids("created_at BETWEEN DATE('2024-01-01') AND LAST_DAY('2024-01-01')", [1])
    ids("signup_date BETWEEN '2024-01-01' AND '2024-01-31'", [1, 2, 3], "users", "user_id")
    ids("signup_date = '2024-02-29'", [4], "users", "user_id")
    ids("signup_date >= '2024-03-01 00:00:00'", [5, 6, 7], "users", "user_id")
    ids("signup_date < '2024-01-15 12:00:00'", [1, 2], "users", "user_id")
    ids("signup_date IN ('2024-01-01', '2024-03-31')", [1, 6], "users", "user_id")
    ids("signup_date LIKE '2024-03%'", [5, 6], "users", "user_id")
    ids("DATEDIFF(CURDATE(), signup_date) > 100", [1, 2, 3, 4, 5, 6, 7], "users", "user_id")
    ids("signup_date < CURDATE() - INTERVAL 1 YEAR", [1, 2, 3, 4, 5, 6], "users", "user_id") \
        if dt.date.today() < dt.date(2025, 12, 30) else \
        ids("signup_date < CURDATE() - INTERVAL 1 YEAR", [1, 2, 3, 4, 5, 6, 7], "users", "user_id")
    ids("created_at < NOW() - INTERVAL 30 DAY", list(range(1, 13)))
    ids("created_at > CURRENT_DATE - INTERVAL 100 YEAR", list(range(1, 13)))
    today = dt.date.today()
    q.expect("SELECT user_id, DATEDIFF(CURDATE(), signup_date) FROM users ORDER BY user_id",
             [(i + 1, (today - d).days) for i, d in enumerate(SD)])
    q.expect("SELECT user_id, TIMESTAMPDIFF(YEAR, signup_date, CURDATE()) FROM users ORDER BY user_id",
             [(i + 1, months_between(_t(d), _t(today)) // 12) for i, d in enumerate(SD)])
    q.expect("SELECT CURDATE() - INTERVAL 1 DAY", [(today - dt.timedelta(1),)])
    q.expect("SELECT DATE_SUB(CURDATE(), INTERVAL 1 MONTH)", [(add_months(today, -1),)])
    q.expect("SELECT DATE_FORMAT(NOW(), '%Y-%m-%d'), YEAR(NOW()), DATEDIFF(NOW(), CURDATE())",
             [(today.isoformat(), today.year, 0)])
    q.expect_ok("SELECT DATEDIFF(NOW(), MAX(created_at)), TIMESTAMPDIFF(DAY, MIN(created_at), NOW()) FROM transactions")

    # joins with date strings / date expressions
    q.expect("SELECT u.user_id, COUNT(e.event_id) FROM users u LEFT JOIN events e "
             "ON e.user_id = u.user_id AND e.event_date >= '2024-02-01' GROUP BY u.user_id ORDER BY 1",
             [(1, 0), (2, 1), (3, 1), (4, 2), (5, 0), (6, 1), (7, 0)])
    q.expect("SELECT u.user_id, e.event_id FROM users u JOIN events e ON e.user_id = u.user_id "
             "AND e.event_date = u.signup_date ORDER BY 1, 2", [(1, 1), (2, 6), (3, 9), (4, 11)])
    q.expect("SELECT u.user_id, COUNT(*) FROM users u JOIN events e ON e.user_id = u.user_id AND "
             "e.event_date BETWEEN u.signup_date AND DATE_ADD(u.signup_date, INTERVAL 1 DAY) "
             "GROUP BY u.user_id ORDER BY 1", [(1, 2), (2, 2), (3, 2), (4, 2)])
    q.expect("SELECT u.user_id, t.tx_id FROM users u JOIN transactions t ON t.user_id = u.user_id "
             "AND DATE(t.created_at) = u.signup_date ORDER BY 1, 2", [(1, 1)])
    q.expect("SELECT u.user_id, t.tx_id FROM users u JOIN transactions t ON t.user_id = u.user_id "
             "AND t.created_at <= u.signup_date + INTERVAL 30 DAY ORDER BY 1, 2",
             [(1, 1), (1, 2), (2, 3 + 1)] if False else
             [(i, t) for i, t in sorted((r[1], r[0]) for r in TX if r[1] and r[1] <= 7
                                        and TS[r[0] - 1] <= _t(SD[r[1] - 1]) + dt.timedelta(30))])
    q.expect("SELECT COUNT(*) FROM events a JOIN events b ON a.user_id = b.user_id "
             "AND b.event_date = a.event_date + INTERVAL 1 DAY AND a.event_type='login' AND b.event_type='login'",
             [(4,)])
    q.expect("SELECT COUNT(*) FROM events a JOIN events b ON a.user_id = b.user_id "
             "AND DATEDIFF(b.event_date, a.event_date) = 1 AND a.event_type='login' AND b.event_type='login'",
             [(4,)])


def agg_window_cte_checks(q):
    lo, hi = min(TS), max(TS)
    q.expect("SELECT MIN(created_at), MAX(created_at) FROM transactions", [(lo, hi)])
    q.expect("SELECT DATE(MIN(created_at)), DATE(MAX(created_at)) FROM transactions", [(lo.date(), hi.date())])
    q.expect("SELECT DATEDIFF(MAX(created_at), MIN(created_at)) FROM transactions", [((hi.date() - lo.date()).days,)])
    q.expect("SELECT DATE_FORMAT(MAX(created_at), '%Y-%m'), YEAR(MIN(created_at)), MONTHNAME(MAX(created_at)), "
             "LAST_DAY(MIN(created_at)) FROM transactions", [("2025-01", 2024, "January", dt.date(2024, 1, 31))])
    q.expect("SELECT TIMESTAMPDIFF(MONTH, MIN(created_at), MAX(created_at)) FROM transactions", [(12,)])
    q.expect("SELECT DATE_ADD(MAX(created_at), INTERVAL 1 DAY), MAX(created_at) - INTERVAL 1 MONTH FROM transactions",
             [(hi + dt.timedelta(1), add_months(hi, -1))])
    q.expect("SELECT DATE_ADD(MAX(signup_date), INTERVAL 1 DAY), MIN(signup_date) - INTERVAL 1 DAY, "
             "MAX(signup_date) + INTERVAL 1 MONTH FROM users",
             [(dt.date(2024, 12, 31), dt.date(2023, 12, 31), dt.date(2025, 1, 30))])
    q.expect("SELECT DATEDIFF(MAX(signup_date), MIN(signup_date)) FROM users", [(364,)])
    q.expect("SELECT CONCAT(MIN(signup_date), ' to ', MAX(signup_date)) FROM users", [("2024-01-01 to 2024-12-30",)])
    q.expect("SELECT COALESCE(MAX(created_at), '1970-01-01') FROM transactions WHERE tx_id = 1", [("2024-01-01 00:00:00",)])
    q.expect("SELECT IFNULL(MAX(signup_date), 'none') FROM users", [("2024-12-30",)])
    q.expect("SELECT IFNULL(MAX(signup_date), 'none') FROM users WHERE user_id > 100", [("none",)])
    q.expect("SELECT user_id, DATEDIFF(MAX(created_at), MIN(created_at)) d FROM transactions "
             "WHERE user_id IN (1,2,3) GROUP BY user_id ORDER BY user_id", [(1, 31), (2, 29), (3, 31)])
    q.expect("SELECT user_id, MAX(DATE(created_at)) FROM transactions WHERE user_id <= 3 GROUP BY user_id ORDER BY 1",
             [(1, "2024-02-01"), (2, "2024-03-15"), (3, "2024-03-31")])

    lag = ("SELECT tx_id, {expr} FROM (SELECT tx_id, user_id, created_at, LAG(created_at) OVER "
           "(PARTITION BY user_id ORDER BY created_at) p FROM transactions WHERE user_id = 1) x ORDER BY tx_id")
    q.expect(lag.format(expr="p"), [(1, N), (2, TS[0]), (3, TS[1])])
    q.expect(lag.format(expr="DATEDIFF(created_at, p)"), [(1, N), (2, 30), (3, 1)])
    q.expect(lag.format(expr="TIMESTAMPDIFF(SECOND, p, created_at)"),
             [(1, N), (2, int((TS[1] - TS[0]).total_seconds())), (3, 1)])
    q.expect(lag.format(expr="TIMESTAMPDIFF(DAY, p, created_at)"), [(1, N), (2, 30), (3, 0)])
    q.expect(lag.format(expr="DATE_FORMAT(p, '%Y-%m')"), [(1, N), (2, "2024-01"), (3, "2024-01")])
    q.expect(lag.format(expr="MONTH(created_at) - MONTH(p)"), [(1, N), (2, 0), (3, 1)])
    q.expect("SELECT tx_id, DATEDIFF(created_at, LAG(created_at) OVER (ORDER BY created_at)) FROM transactions "
             "WHERE user_id = 1 ORDER BY tx_id", [(1, N), (2, 30), (3, 1)])
    q.expect("SELECT tx_id, DATE_ADD(LAG(created_at) OVER (ORDER BY created_at), INTERVAL 1 DAY) FROM transactions "
             "WHERE user_id = 1 ORDER BY tx_id",
             [(1, N), (2, TS[0] + dt.timedelta(1)), (3, TS[1] + dt.timedelta(1))])
    q.expect("SELECT event_id, DATEDIFF(event_date, LAG(event_date, 1, event_date) OVER (ORDER BY event_date, event_id)) "
             "FROM events WHERE user_id = 2 ORDER BY event_id", [(6, 0), (7, 1), (8, 30)])
    q.expect("SELECT user_id, DATE_FORMAT(MIN(created_at) OVER (PARTITION BY user_id), '%Y-%m') m FROM transactions "
             "WHERE user_id = 3", [(3, "2024-02"), (3, "2024-02")])
    # gaps and islands
    q.expect("WITH d AS (SELECT DISTINCT user_id, event_date FROM events WHERE event_type='login' AND user_id=1), "
             "g AS (SELECT user_id, event_date, DATE_SUB(event_date, INTERVAL ROW_NUMBER() OVER "
             "(PARTITION BY user_id ORDER BY event_date) DAY) grp FROM d) "
             "SELECT MIN(event_date), MAX(event_date), COUNT(*), grp FROM g GROUP BY grp ORDER BY 1",
             [("2024-01-01", "2024-01-03", 3, "2023-12-31"), ("2024-01-05", "2024-01-05", 1, "2024-01-01")])
    q.expect("WITH g AS (SELECT event_date - INTERVAL ROW_NUMBER() OVER (ORDER BY event_date) DAY AS grp FROM events "
             "WHERE user_id = 2) SELECT grp, COUNT(*) FROM g GROUP BY grp ORDER BY grp",
             [("2024-01-14", 2), ("2024-02-12", 1)])
    q.expect("SELECT DATE_SUB(event_date, INTERVAL RANK() OVER (ORDER BY event_date) DAY) FROM events "
             "WHERE user_id = 2 ORDER BY event_date", [("2024-01-14",), ("2024-01-14",), ("2024-02-12",)])
    # monthly report through CTEs
    cte = ("WITH m AS (SELECT DATE_FORMAT(created_at, '%Y-%m') ym, SUM(amount) s, COUNT(*) c FROM transactions "
           "WHERE status = 'paid' GROUP BY ym) ")
    q.expect(cte + "SELECT ym, s, c FROM m ORDER BY ym",
             [("2024-01", 150.5, 2), ("2024-02", 200, 1), ("2024-03", 400.25, 3), ("2024-04", 75, 1),
              ("2024-05", 5, 1), ("2025-01", 100, 1)])
    q.expect(cte + "SELECT ym, ROUND(100 * (s - LAG(s) OVER (ORDER BY ym)) / LAG(s) OVER (ORDER BY ym), 2) FROM m ORDER BY ym",
             [("2024-01", N), ("2024-02", 32.89), ("2024-03", 100.13), ("2024-04", -81.26), ("2024-05", -93.33), ("2025-01", 1900)])
    q.expect(cte + "SELECT CONCAT(ym, '-01'), STR_TO_DATE(CONCAT(ym, '-01'), '%Y-%m-%d') FROM m WHERE ym = '2024-02'",
             [("2024-02-01", dt.date(2024, 2, 1))])
    q.expect(cte + "SELECT a.ym, b.ym FROM m a JOIN m b ON b.ym = DATE_FORMAT(DATE_ADD(CONCAT(a.ym, '-01'), INTERVAL 1 MONTH), '%Y-%m') ORDER BY 1",
             [("2024-01", "2024-02"), ("2024-02", "2024-03"), ("2024-03", "2024-04"), ("2024-04", "2024-05")])
    q.expect(cte + "SELECT PERIOD_DIFF(REPLACE(MAX(ym), '-', ''), REPLACE(MIN(ym), '-', '')) FROM m", [(12,)])
    q.expect("WITH f AS (SELECT user_id, MIN(created_at) first_at FROM transactions WHERE user_id <= 3 GROUP BY user_id) "
             "SELECT user_id, first_at, DATE(first_at), DATE_FORMAT(first_at, '%Y-%m'), DATE_ADD(first_at, INTERVAL 7 DAY) FROM f ORDER BY user_id",
             [(1, TS[0], TS[0].date(), "2024-01", TS[0] + dt.timedelta(7)),
              (2, TS[3], TS[3].date(), "2024-02", TS[3] + dt.timedelta(7)),
              (3, TS[5], TS[5].date(), "2024-02", TS[5] + dt.timedelta(7))])
    q.expect("WITH f AS (SELECT user_id, DATE(MIN(created_at)) fd FROM transactions GROUP BY user_id) "
             "SELECT COUNT(*) FROM f JOIN transactions t ON t.user_id = f.user_id AND t.created_at > f.fd + INTERVAL 7 DAY "
             "AND t.created_at <= DATE_ADD(f.fd, INTERVAL 30 DAY)", [(1,)])
    q.expect("WITH c AS (SELECT user_id, DATE_FORMAT(signup_date, '%Y-%m-01') cohort FROM users) "
             "SELECT c.user_id, TIMESTAMPDIFF(MONTH, c.cohort, e.event_date) FROM c JOIN events e USING (user_id) "
             "WHERE c.user_id = 2 ORDER BY 2", [(2, 0), (2, 0), (2, 1)])
    q.expect("WITH c AS (SELECT user_id, DATE_FORMAT(signup_date, '%Y-%m-01') cohort FROM users) "
             "SELECT DATEDIFF(e.event_date, c.cohort), DATE_ADD(c.cohort, INTERVAL 1 MONTH) FROM c JOIN events e USING (user_id) "
             "WHERE c.user_id = 3 ORDER BY 1", [(30, "2024-02-01"), (31, "2024-02-01")])
    q.expect("WITH RECURSIVE cal AS (SELECT DATE('2024-01-01') d UNION ALL SELECT DATE_ADD(d, INTERVAL 1 DAY) FROM cal "
             "WHERE d < '2024-01-07') SELECT cal.d, COUNT(e.event_id) FROM cal LEFT JOIN events e ON e.event_date = cal.d "
             "GROUP BY cal.d ORDER BY cal.d",
             [(f"2024-01-0{i}", c) for i, c in zip(range(1, 8), [1, 1, 2, 0, 2, 0, 0])])
    q.expect("WITH RECURSIVE cal AS (SELECT CAST('2024-01-31' AS DATE) d UNION ALL SELECT d + INTERVAL 1 MONTH FROM cal "
             "WHERE d < '2024-04-01') SELECT d FROM cal ORDER BY d",
             [("2024-01-31",), ("2024-02-29",), ("2024-03-29",), ("2024-04-29",)])
    q.expect("SELECT DATE_FORMAT(created_at, '%Y-%m') AS month, COUNT(DISTINCT user_id) FROM transactions "
             "GROUP BY DATE_FORMAT(created_at, '%Y-%m') HAVING month < '2024-04' ORDER BY month",
             [("2024-01", 1), ("2024-02", 3), ("2024-03", 3)])
    q.expect("SELECT MONTHNAME(created_at) mn, COUNT(*) FROM transactions WHERE created_at < '2024-04-01' "
             "GROUP BY MONTH(created_at), MONTHNAME(created_at) ORDER BY MONTH(created_at)",
             [("January", 2), ("February", 3), ("March", 3)])
    q.expect("SELECT YEAR(created_at), QUARTER(created_at), SUM(amount) FROM transactions GROUP BY 1, 2 ORDER BY 1, 2",
             [(2024, 1, 811.25), (2024, 2, 81), (2025, 1, 100)])


def time_checks(q):
    def per_tx(expr, fn, where="tx_id IN (1,2,4,7,10)"):
        rows = [(i, fn(TS[i - 1])) for i in (1, 2, 4, 7, 10)]
        q.expect(f"SELECT tx_id, {expr} FROM transactions WHERE {where} ORDER BY tx_id", rows)

    per_tx("HOUR(created_at)", lambda t: t.hour)
    per_tx("MINUTE(created_at)", lambda t: t.minute)
    per_tx("SECOND(created_at)", lambda t: t.second)
    per_tx("EXTRACT(HOUR FROM created_at)", lambda t: t.hour)
    per_tx("EXTRACT(MINUTE FROM created_at)", lambda t: t.minute)
    per_tx("TIME(created_at)", lambda t: t.strftime("%H:%M:%S"))
    per_tx("TIME_TO_SEC(TIME(created_at))", lambda t: t.hour * 3600 + t.minute * 60 + t.second)
    per_tx("TIME_FORMAT(created_at, '%H:%i')", lambda t: t.strftime("%H:%M"))
    per_tx("DATE_FORMAT(created_at, '%h:%i %p')", lambda t: t.strftime("%I:%M %p"))
    per_tx("DATE_FORMAT(created_at, '%k|%l|%e|%c|%D')",
           lambda t: "%d|%d|%d|%d|%d%s" % (t.hour, t.hour % 12 or 12, t.day, t.month, t.day,
                                          {1: "st", 31: "st", 2: "nd", 3: "rd"}.get(t.day, "th")))
    per_tx("TIMEDIFF(created_at, DATE_FORMAT(created_at, '%Y-%m-%d 00:00:00'))", lambda t: t.strftime("%H:%M:%S"))
    per_tx("SEC_TO_TIME(TIMESTAMPDIFF(SECOND, DATE(created_at), created_at))", lambda t: t.strftime("%H:%M:%S"))
    q.expect("SELECT tx_id FROM transactions WHERE TIME(created_at) >= '12:00:00' ORDER BY 1",
             [(i + 1,) for i, t in enumerate(TS) if t.hour >= 12])
    q.expect("SELECT tx_id FROM transactions WHERE HOUR(created_at) BETWEEN 8 AND 10 ORDER BY 1", [(5,), (6,), (8,)])
    q.expect("SELECT ADDTIME(created_at, '01:00:00') FROM transactions WHERE tx_id = 2", [("2024-02-01 00:59:59",)])
    q.expect("SELECT TIMESTAMP(signup_date) FROM users WHERE user_id = 1", [("2024-01-01 00:00:00",)])
    q.expect("SELECT TO_DAYS(signup_date) - TO_DAYS('2024-01-01') FROM users WHERE user_id = 4", [(59,)])
    q.expect("SELECT AVG(TIMESTAMPDIFF(HOUR, DATE(created_at), created_at)) FROM transactions WHERE tx_id IN (1,2)", [(11.5,)])
    q.expect("SELECT created_at - INTERVAL HOUR(created_at) HOUR FROM transactions WHERE tx_id = 4", [("2024-02-15 00:30:00",)])
    q.expect("SELECT DATE_FORMAT(FROM_UNIXTIME(UNIX_TIMESTAMP(created_at) + 60), '%Y-%m-%d %H:%i:%s') FROM transactions WHERE tx_id = 2",
             [("2024-02-01 00:00:59",)])
    q.expect("SELECT STR_TO_DATE(DATE_FORMAT(created_at, '%d/%m/%Y %H:%i'), '%d/%m/%Y %H:%i') FROM transactions WHERE tx_id = 4",
             [("2024-02-15 12:30:00",)])
    q.expect("SELECT STR_TO_DATE(DATE_FORMAT(signup_date, '%d %M %Y'), '%d %M %Y') FROM users WHERE user_id = 4",
             [("2024-02-29",)])
    q.expect("SELECT STR_TO_DATE(name, '%Y-%m-%d') FROM users WHERE user_id = 1", [(N,)])


def conditional_checks(q):
    q.expect("SELECT user_id, SUM(status = 'paid'), SUM(status <> 'paid'), COUNT(CASE WHEN status='paid' THEN 1 END) "
             "FROM transactions WHERE user_id <= 3 GROUP BY user_id ORDER BY 1", [(1, 2, 1, 2), (2, 2, 0, 2), (3, 1, 1, 1)])
    q.expect("SELECT SUM(amount > 100), SUM(amount IS NULL), SUM(category IN ('food','toys')), SUM(category IS NOT NULL) FROM transactions",
             [(2, 1, 8, 11)])
    q.expect("SELECT SUM(created_at >= '2024-03-01'), SUM(MONTH(created_at) = 2) FROM transactions", [(7, 3)])
    q.expect("SELECT SUM(created_at BETWEEN '2024-01-01' AND '2024-01-31') FROM transactions", [(1,)])
    q.expect("SELECT SUM(status='paid' AND amount > 50), SUM(NOT status='paid') FROM transactions", [(7, 3)])
    q.expect("SELECT SUM((status='paid') * amount) FROM transactions", [(930.75,)])
    q.expect("SELECT SUM(status='paid') / COUNT(*) * 100 FROM transactions", [(75.0,)])
    q.expect("SELECT COUNT(status = 'paid') FROM transactions", [(12,)])
    q.expect("SELECT SUM(status='paid') + SUM(status='failed') FROM transactions", [(11,)])
    q.expect("SELECT user_id, SUM(status='paid') > 1 FROM transactions WHERE user_id <= 3 GROUP BY user_id ORDER BY 1",
             [(1, 1), (2, 1), (3, 0)])
    q.expect("SELECT user_id FROM transactions GROUP BY user_id HAVING SUM(status = 'paid') >= 2 ORDER BY 1", [(1,), (2,)])
    q.expect("SELECT user_id FROM transactions GROUP BY user_id HAVING SUM(category = 'books') ORDER BY 1", [(2,), (3,), (7,)])
    q.expect("SELECT SUM(status='paid') OVER () FROM transactions WHERE tx_id = 1", [(1,)])
    q.expect("SELECT tx_id, SUM(status='paid') OVER (ORDER BY tx_id) FROM transactions WHERE tx_id <= 4 ORDER BY tx_id",
             [(1, 1), (2, 2), (3, 2), (4, 3)])
    q.expect("SELECT AVG(IF(status='paid', 1, 0)) FROM transactions", [(0.75,)])
    q.expect("SELECT AVG(CASE WHEN status='paid' THEN amount END) FROM transactions", [(116.3438,)])
    q.expect("SELECT AVG(amount), ROUND(AVG(amount), 2), COUNT(amount), SUM(amount) FROM transactions",
             [(90.2045, 90.2, 11, 992.25)])
    q.expect("SELECT MAX(status = 'refunded'), MIN(status = 'paid') FROM transactions", [(1, 0)])
    q.expect("SELECT IF(SUM(status='failed') > 0, 'yes', 'no') FROM transactions", [("yes",)])
    q.expect("SELECT IF(amount > 100, 'big', amount) FROM transactions WHERE tx_id IN (1,4,5) ORDER BY tx_id",
             [("100.00",), ("big",), (N,)])
    q.expect("SELECT IF(category, 1, 2) FROM transactions WHERE tx_id = 8", [(2,)])
    q.expect("SELECT IF(user_id, 'y', 'n') FROM transactions WHERE tx_id IN (1, 12) ORDER BY tx_id", [("y",), ("n",)])
    q.expect("SELECT IF(COUNT(*), 'y', 'n') FROM transactions", [("y",)])
    q.expect("SELECT IFNULL(amount, 0) FROM transactions WHERE tx_id IN (4,5) ORDER BY tx_id", [(200,), (0,)])
    q.expect("SELECT IFNULL(amount, 'n/a') FROM transactions WHERE tx_id IN (4,5) ORDER BY tx_id", [("200.00",), ("n/a",)])
    q.expect("SELECT COALESCE(amount, 'n/a') FROM transactions WHERE tx_id IN (4,5) ORDER BY tx_id", [("200.00",), ("n/a",)])
    q.expect("SELECT COALESCE(referrer_id, 'none') FROM users WHERE user_id IN (1,2) ORDER BY user_id", [("none",), (1,)])
    q.expect("SELECT IFNULL(referrer_id, 'none') FROM users WHERE user_id IN (1,2) ORDER BY user_id", [("none",), (1,)])
    q.expect("SELECT COALESCE(category, user_id, 'x') FROM transactions WHERE tx_id IN (8,12) ORDER BY tx_id", [(4,), ("food",)])
    q.expect("SELECT IFNULL(signup_date, '') FROM users WHERE user_id = 1", [("2024-01-01",)])
    q.expect("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE user_id = 1000", [(0,)])
    q.expect("SELECT IFNULL(SUM(amount), 'no sales') FROM transactions WHERE user_id = 2", [(200,)])
    q.expect("SELECT NULLIF(status, 'paid') FROM transactions WHERE tx_id IN (1,2,3) ORDER BY tx_id", [(N,), (N,), ("failed",)])
    q.expect("SELECT ROUND(SUM(amount) / NULLIF(SUM(status='nothing'), 0), 2) FROM transactions", [(N,)])
    q.expect("SELECT 100 / NULLIF(COUNT(*), 0) FROM transactions WHERE user_id = 1000", [(N,)])
    q.expect("SELECT SUM(amount) / 0 FROM transactions", [(N,)])
    q.expect("SELECT amount / (tx_id - 1) FROM transactions WHERE tx_id = 1", [(N,)])
    q.expect("SELECT MOD(tx_id, 0), tx_id % 0, tx_id DIV 0 FROM transactions WHERE tx_id = 1", [(N, N, N)])
    q.expect("SELECT CASE status WHEN 'paid' THEN 1 ELSE 0 END FROM transactions WHERE tx_id IN (1,2,3,4) ORDER BY tx_id",
             [(1,), (1,), (0,), (1,)])
    q.expect("SELECT CASE WHEN amount > 100 THEN 'high' WHEN amount > 50 THEN 'mid' END FROM transactions WHERE tx_id IN (1,2,5,6) ORDER BY tx_id",
             [("mid",), ("mid",), (N,), (N,)])
    q.expect("SELECT CASE WHEN amount > 100 THEN amount ELSE 'low' END FROM transactions WHERE tx_id IN (1,4) ORDER BY tx_id",
             [("low",), ("200.00",)])
    q.expect("SELECT CASE WHEN user_id = 1 THEN 'first' ELSE user_id END FROM users WHERE user_id <= 2 ORDER BY user_id",
             [("first",), (2,)])
    q.expect("SELECT CASE WHEN signup_date < '2024-02-01' THEN 'early' ELSE signup_date END FROM users WHERE user_id IN (1,4) ORDER BY user_id",
             [("early",), ("2024-02-29",)])
    q.expect("SELECT CASE WHEN COUNT(*) > 100 THEN COUNT(*) ELSE 'few' END FROM transactions", [("few",)])
    q.expect("SELECT GREATEST(amount, 100), LEAST(amount, 100) FROM transactions WHERE tx_id IN (4,5,6) ORDER BY tx_id",
             [(200, 100), (N, N), (100, 10)])
    q.expect("SELECT GREATEST(signup_date, '2024-02-01'), LEAST(signup_date, '2024-02-01') FROM users WHERE user_id = 1",
             [("2024-02-01", "2024-01-01")])
    q.expect("SELECT ISNULL(amount), amount <=> NULL FROM transactions WHERE tx_id IN (4,5) ORDER BY tx_id", [(0, 0), (1, 1)])


def aggregate_checks(q):
    q.expect("SELECT COUNT(DISTINCT user_id, status) FROM transactions", [(9,)])
    q.expect("SELECT COUNT(DISTINCT user_id, category) FROM transactions", [(9,)])
    q.expect("SELECT user_id, COUNT(DISTINCT DATE_FORMAT(created_at, '%Y-%m'), status) FROM transactions "
             "WHERE user_id <= 3 GROUP BY user_id ORDER BY 1", [(1, 2), (2, 2), (3, 2)])
    q.expect("SELECT COUNT(DISTINCT LOWER(plan)), COUNT(DISTINCT country) FROM users", [(2, 3)])
    q.expect("SELECT COUNT(DISTINCT plan) FROM users", [(2,)])
    q.expect("SELECT COUNT(*) FROM (SELECT DISTINCT country FROM users) x", [(4,)])
    q.expect("SELECT COUNT(*) FROM users GROUP BY country ORDER BY 1", [(1,), (1,), (2,), (3,)])
    q.expect("SELECT COUNT(*) FROM users WHERE country = 'il'", [(3,)])
    q.expect("SELECT COUNT(*) FROM users WHERE country IN ('il', 'us')", [(5,)])
    q.expect("SELECT COUNT(*) FROM users WHERE plan <> 'PRO'", [(3,)])
    q.expect("SELECT COUNT(*) FROM users a JOIN users b ON a.country = b.country AND a.user_id < b.user_id", [(4,)])
    q.expect("SELECT GROUP_CONCAT(tx_id ORDER BY tx_id) FROM transactions WHERE user_id = 1", [("1,2,3",)])
    q.expect("SELECT GROUP_CONCAT(tx_id ORDER BY tx_id DESC SEPARATOR ' | ') FROM transactions WHERE user_id = 1", [("3 | 2 | 1",)])
    q.expect("SELECT GROUP_CONCAT(DISTINCT category ORDER BY category SEPARATOR ';') FROM transactions", [("books;food;toys",)])
    q.expect("SELECT GROUP_CONCAT(DISTINCT category ORDER BY category DESC) FROM transactions", [("toys,food,books",)])
    q.expect("SELECT user_id, GROUP_CONCAT(amount ORDER BY created_at) FROM transactions WHERE user_id <= 3 GROUP BY user_id ORDER BY 1",
             [(1, "100.00,50.50,50.50"), (2, "200.00"), (3, "10.00,300.25")])
    q.expect("SELECT GROUP_CONCAT(DISTINCT amount ORDER BY amount SEPARATOR '/') FROM transactions WHERE user_id = 1", [("50.50/100.00",)])
    q.expect("SELECT GROUP_CONCAT(signup_date ORDER BY signup_date) FROM users WHERE user_id <= 2", [("2024-01-01,2024-01-15",)])
    q.expect("SELECT GROUP_CONCAT(created_at ORDER BY created_at) FROM transactions WHERE tx_id <= 2",
             [("2024-01-01 00:00:00,2024-01-31 23:59:59",)])
    q.expect("SELECT GROUP_CONCAT(DATE_FORMAT(event_date, '%d/%m') ORDER BY event_date SEPARATOR ', ') FROM events WHERE user_id = 2",
             [("15/01, 16/01, 15/02",)])
    q.expect("SELECT GROUP_CONCAT(name ORDER BY user_id) FROM users WHERE user_id > 100", [(N,)])
    q.expect("SELECT GROUP_CONCAT(plan ORDER BY user_id) FROM users", [("free,Pro,pro,free,free,Pro",)])
    q.expect("SELECT GROUP_CONCAT(name ORDER BY name) FROM users WHERE user_id IN (1,2,3)", [("Alice,bob,Carol",)])
    q.expect("SELECT name FROM users WHERE user_id IN (1,2,3) ORDER BY name", [("Alice",), ("bob",), ("Carol",)])
    q.expect("SELECT MIN(name), MAX(name) FROM users WHERE user_id IN (1,2,3)", [("Alice",  "Carol")])
    q.expect("SELECT GROUP_CONCAT(name, ':', country ORDER BY user_id SEPARATOR ';') FROM users WHERE user_id IN (1,5,7)",
             [("Alice:IL;Gil:DE",)])
    q.expect("SELECT GROUP_CONCAT(CONCAT(category, '=', amount) ORDER BY tx_id) FROM transactions WHERE tx_id IN (1,5,8)",
             [("food=100.00",)])
    q.expect("SELECT GROUP_CONCAT(DISTINCT user_id ORDER BY user_id) FROM transactions", [("1,2,3,4,6,7,99",)])
    q.expect("SELECT GROUP_CONCAT(DISTINCT status ORDER BY status) FROM transactions WHERE tx_id IN (3,6)", [("failed,refunded",)])
    q.expect("SELECT STDDEV(amount) FROM transactions WHERE tx_id IN (1,4)", [(50,)])
    q.expect("SELECT VARIANCE(amount) FROM transactions WHERE tx_id IN (1,4)", [(2500,)])
    q.expect("SELECT STD(amount), STDDEV_SAMP(amount), VAR_SAMP(amount) FROM transactions WHERE tx_id IN (1,4)", [(50, 70.7107, 5000)])
    q.expect("SELECT SUM(DISTINCT amount) FROM transactions WHERE user_id = 1", [(150.5,)])
    q.expect("SELECT user_id, SUM(amount) / SUM(SUM(amount)) OVER () * 100 FROM transactions WHERE user_id IN (1, 2) GROUP BY user_id ORDER BY 1",
             [(1, 50.1247), (2, 49.8753)])
    q.expect("SELECT user_id, ROUND(SUM(amount) / COUNT(*), 2), FLOOR(SUM(amount)), CEIL(AVG(amount)) FROM transactions "
             "WHERE user_id <= 3 GROUP BY user_id ORDER BY 1", [(1, 67.0, 201, 67), (2, 100, 200, 200), (3, 155.13, 310, 156)])
    q.expect("SELECT SUM(amount) DIV 7, MOD(SUM(amount), 7), SUM(amount) % 7 FROM transactions WHERE user_id = 1", [(28, 5, 5)])
    q.expect("SELECT ABS(SUM(amount)) / 2, SUM(amount) * 2 - 1 FROM transactions WHERE user_id = 1", [(100.5, 401)])
    q.expect("SELECT ANY_VALUE(user_id), BIT_OR(tx_id) FROM transactions WHERE user_id = 1", [(1, 3)])


def string_checks(q):
    def one(expr, want, where="user_id = 1", table="users"):
        q.expect(f"SELECT {expr} FROM {table} WHERE {where}", [(want,)])

    one("CONCAT(name, ' (', country, ')')", "Alice (IL)")
    one("CONCAT(name, country)", N, "user_id = 5")
    one("CONCAT(name, '-', user_id)", "Alice-1")
    one("CONCAT(user_id, user_id + 1)", "x") if False else one("CONCAT('#', user_id, user_id + 1)", "#12")
    one("CONCAT(referrer_id, 'a')", N)
    one("CONCAT('r', referrer_id)", "r1", "user_id = 2")
    one("CONCAT('$', amount)", "$100.00", "tx_id = 1", "transactions")
    one("CONCAT('$', ROUND(amount))", "$100", "tx_id = 1", "transactions")
    one("CONCAT('$', ROUND(amount, 1))", "$50.5", "tx_id = 2", "transactions")
    q.expect("SELECT CONCAT('$', SUM(amount)) FROM transactions WHERE user_id = 1", [("$201.00",)])
    q.expect("SELECT CONCAT(ROUND(100 * SUM(status='paid') / COUNT(*), 1), '%') FROM transactions", [("75.0%",)])
    q.expect("SELECT CONCAT(ROUND(100 * SUM(status='paid') / COUNT(*), 2), '%') FROM transactions WHERE user_id = 1", [("66.67%",)])
    q.expect("SELECT CONCAT('n=', COUNT(*)), CONCAT('s=', SUM(status='paid')) FROM transactions", [("n=12", "s=9")])
    q.expect("SELECT CONCAT('v', amount > 50) FROM transactions WHERE tx_id = 1", [("v1",)])
    q.expect("SELECT CONCAT('Q', QUARTER(created_at), '-', YEAR(created_at)) FROM transactions WHERE tx_id = 4", [("Q1-2024",)])
    q.expect("SELECT CONCAT(YEAR(created_at), '-', LPAD(MONTH(created_at), 2, '0')) FROM transactions WHERE tx_id = 4", [("2024-02",)])
    one("CONCAT_WS(', ', name, country, plan)", "Eve", "user_id = 5")
    one("CONCAT_WS('-', name, referrer_id, signup_date)", "bob-1-2024-01-15", "user_id = 2")
    one("CONCAT_WS(NULL, name, country)", N)
    one("CONCAT_WS('|', amount, category, created_at)", "100.00|2024-03-01 09:00:00", "tx_id = 8", "transactions")
    one("SUBSTRING(name, -3)", "ice")
    one("SUBSTRING(name, -3, 2)", "ic")
    one("SUBSTRING(name, 0)", "")
    one("SUBSTRING(name, 0, 3)", "")
    one("SUBSTRING(name, 2)", "lice")
    one("SUBSTRING(name, 2, 100)", "lice")
    one("SUBSTRING(name, -100)", "")
    one("SUBSTRING(name, 2, -1)", "")
    one("SUBSTR(name FROM 2 FOR 3)", "lic")
    one("MID(name, 2, 2)", "li")
    one("SUBSTRING(name, user_id, user_id + 1)", "bo" if False else "Al")
    one("SUBSTRING(name, -2)", "נה", "user_id = 4")
    one("LEFT(name, 2)", "דנ", "user_id = 4")
    one("RIGHT(name, 2)", "נה", "user_id = 4")
    one("RIGHT(name, 100)", "Alice")
    one("LEFT(name, 0)", "")
    one("SUBSTRING_INDEX(signup_date, '-', 2)", "2024-01")
    one("SUBSTRING_INDEX(signup_date, '-', -1)", 1)
    one("SUBSTRING_INDEX(created_at, ' ', 1)", "2024-01-01", "tx_id = 1", "transactions")
    one("SUBSTRING_INDEX(name, 'l', 1)", "A")
    one("SUBSTRING_INDEX(name, 'L', 1)", "Alice")   # SUBSTRING_INDEX is case-sensitive
    one("SUBSTRING_INDEX(name, 'zz', 1)", "Alice")
    one("SUBSTRING_INDEX(name, 'l', 0)", "")
    one("LOCATE('l', name)", 2)
    one("LOCATE('L', name)", 2)
    one("LOCATE('a', name)", 1)
    one("LOCATE('z', name)", 0)
    one("LOCATE('נ', name)", 2, "user_id = 4")
    one("LOCATE('-', signup_date, 6)", 8)
    one("INSTR(name, 'LI')", 2)
    one("POSITION('c' IN name)", 4)
    one("LOCATE('a', country)", N, "user_id = 5")
    one("LENGTH(name)", 6, "user_id = 4")
    one("CHAR_LENGTH(name)", 3, "user_id = 4")
    one("CHARACTER_LENGTH(name)", 3, "user_id = 4")
    one("LENGTH(amount)", 6, "tx_id = 1", "transactions")
    one("LENGTH(created_at)", 19, "tx_id = 1", "transactions")
    one("LENGTH(user_id)", 1)
    q.expect("SELECT MAX(LENGTH(name)), MAX(CHAR_LENGTH(name)) FROM users", [(6, 5)])
    one("UPPER(name)", "ALICE")
    one("LOWER(name)", "דנה", "user_id = 4")
    one("UCASE(country)", "IL", "user_id = 2")
    q.expect("SELECT CONCAT(UPPER(LEFT(name, 1)), LOWER(SUBSTRING(name, 2))) FROM users WHERE user_id IN (1,2) ORDER BY user_id",
             [("Alice",), ("Bob",)])
    one("TRIM(CONCAT('  ', name, '  '))", "Alice")
    one("TRIM(BOTH 'A' FROM name)", "lice")
    one("TRIM(LEADING 'Al' FROM name)", "ice")
    one("TRIM(TRAILING 'ce' FROM name)", "Ali")
    one("CONCAT('[', LTRIM(CONCAT(' ', name, ' ')), ']')", "[Alice ]")
    one("CONCAT('[', RTRIM(CONCAT(' ', name, ' ')), ']')", "[ Alice]")
    one("REPLACE(name, 'a', 'x')", "Alice")        # REPLACE is case-sensitive
    one("REPLACE(name, 'A', 'x')", "xlice")
    one("REPLACE(signup_date, '-', '/')", "2024/01/01")
    one("REPLACE(amount, '.', ',')", "100,00", "tx_id = 1", "transactions")
    one("CONCAT('x', LPAD(user_id, 4, '0'))", "x0001")
    one("CONCAT('x', RPAD(user_id, 3, '*'))", "x1**")
    one("LPAD(name, 3, '*')", "Ali")
    one("LPAD(name, 5, '*')", "**דנה", "user_id = 4")
    one("REVERSE(name)", "הנד", "user_id = 4")
    one("REPEAT('*', user_id)", "***", "user_id = 3")
    one("ASCII(name)", 65)
    one("STRCMP(name, 'alice')", 0)
    one("FIELD(plan, 'pro', 'free')", 1, "user_id = 2")
    one("FIND_IN_SET(country, 'us,il,de')", 2)
    one("ELT(user_id, 'a', 'b')", "a")
    one("INSERT(name, 1, 1, 'a')", "alice")
    one("name = 'ALICE'", 1)
    one("LEFT(name, 1) = 'a'", 1)
    one("SUBSTRING(country, 1, 1) IN ('i')", 1)
    q.expect("SELECT user_id FROM users WHERE name LIKE 'a%' ORDER BY 1", [(1,)])
    q.expect("SELECT user_id FROM users WHERE name LIKE '%O%' ORDER BY 1", [(2,), (3,)])
    q.expect("SELECT user_id FROM users WHERE name NOT LIKE '%a%' ORDER BY 1", [(2,), (4,), (5,), (7,)])
    q.expect("SELECT user_id FROM users WHERE name LIKE '_ob' ORDER BY 1", [(2,)])
    q.expect("SELECT user_id FROM users WHERE name LIKE 'ד%' ORDER BY 1", [(4,)])
    q.expect("SELECT user_id FROM users WHERE LOWER(name) LIKE 'AL%' ORDER BY 1", [(1,)])
    q.expect("SELECT user_id FROM users WHERE CONCAT(name, '_x') LIKE '%\\_x' ORDER BY 1 LIMIT 2", [(1,), (2,)])
    q.expect("SELECT COUNT(*) FROM users WHERE name LIKE '%\\_%'", [(0,)])
    q.expect("SELECT COUNT(*) FROM users WHERE CONCAT(name, '%') LIKE '%\\%'", [(7,)])
    q.expect("SELECT COUNT(*) FROM users WHERE CONCAT(name, '_') LIKE '%!_' ESCAPE '!'", [(7,)])
    q.expect("SELECT COUNT(*) FROM users WHERE name LIKE CONCAT('%', 'LI', '%')", [(1,)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE amount LIKE '100%'", [(3,)])
    q.expect("SELECT user_id FROM users WHERE name REGEXP '^a' ORDER BY 1", [(1,)])
    q.expect("SELECT user_id FROM users WHERE name RLIKE 'OL$' ORDER BY 1", [(3,)])
    q.expect("SELECT user_id FROM users WHERE name NOT REGEXP '[aeiou]' ORDER BY 1", [(4,)])
    q.expect("SELECT COUNT(*) FROM users WHERE REGEXP_LIKE(name, '^A')", [(1,)])
    q.expect("SELECT COUNT(*) FROM users WHERE REGEXP_LIKE(name, '^a', 'c')", [(0,)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE created_at REGEXP '^2024-0[12]'", [(5,)])
    q.expect("SELECT SUM(name REGEXP '^[a-c]') FROM users", [(3,)])
    one("REGEXP_REPLACE(name, '[aeiou]', '')", "lc")
    one("REGEXP_REPLACE(name, '^a', 'X')", "Xlice")
    one("REGEXP_REPLACE(signup_date, '-', '')", "20240101")
    one("REGEXP_REPLACE(name, '(l)(i)', '$2$1')", "Ailce")
    one("REGEXP_SUBSTR(signup_date, '[0-9]+')", 2024)
    one("REGEXP_SUBSTR(name, 'z+')", N)
    one("REGEXP_INSTR(name, 'i')", 3)


def numeric_cast_checks(q):
    def one(expr, want, where="tx_id = 7"):
        q.expect(f"SELECT {expr} FROM transactions WHERE {where}", [(want,)])

    one("ROUND(amount)", 300)
    one("ROUND(amount, 1)", 300.3)
    one("ROUND(amount, -1)", 300)
    one("ROUND(amount, -2)", 300)
    one("ROUND(amount * 10, -2)", 3000)
    one("ROUND(-amount, 1)", -300.3)
    one("ROUND(amount / 2, 2)", 150.13)
    one("ROUND(amount, user_id - 2)", 300.3)
    one("ROUND(amount - 0.75)", 300)
    one("ROUND(amount + 0.25)", 301)
    one("TRUNCATE(amount, 1)", 300.2)
    one("TRUNCATE(-amount, 0)", -300)
    one("TRUNCATE(amount, -2)", 300)
    one("TRUNCATE(amount * 100, 0)", 30025)
    one("FLOOR(amount)", 300)
    one("FLOOR(-amount)", -301)
    one("CEIL(amount)", 301)
    one("CEILING(-amount)", -300)
    one("MOD(amount, 7)", 6.25)
    one("-amount % 7", -6.25)
    one("amount DIV 7", 42)
    one("-amount DIV 7", -42)
    one("tx_id DIV 2", 3)
    one("FORMAT(amount, 1)", "300.3")
    one("FORMAT(amount * 10000, 2)", "3,002,500.00")
    one("FORMAT(amount, 0)", 300)
    one("CAST(amount AS SIGNED)", 300)
    one("CAST(amount + 0.5 AS SIGNED)", 301)
    one("CAST(amount AS UNSIGNED)", 300)
    one("CONVERT(amount, SIGNED)", 300)
    one("CONVERT(amount, UNSIGNED INTEGER)", 300)
    one("CAST(amount AS CHAR)", "300.25")
    one("CONVERT(amount, CHAR)", "300.25")
    one("CAST(amount AS CHAR(3))", 300)
    one("CAST(tx_id AS CHAR)", 7)
    one("CAST(amount AS DECIMAL(10,1))", 300.3)
    one("CAST(amount AS DECIMAL)", 300)
    one("CONVERT(amount, DECIMAL(10,2))", 300.25)
    one("CONVERT(created_at, CHAR)", "2024-03-31 18:45:10")
    one("CAST(created_at AS TIME)", "18:45:10")
    one("CONVERT(status USING utf8mb4)", "paid")
    one("SIGN(amount - 500)", -1)
    one("POW(tx_id, 2)", 49)
    one("SQRT(tx_id + 2)", 3)
    one("tx_id / 2", 3.5)
    one("tx_id / 2 * 2", 7)
    one("FLOOR(tx_id / 2)", 3)
    one("ROUND(tx_id / 2)", 4)
    one("CAST(tx_id / 2 AS SIGNED)", 4)
    q.expect("SELECT CAST(AVG(amount) AS DECIMAL(10,2)) FROM transactions", [(90.2,)])
    q.expect("SELECT CAST(SUM(amount) AS SIGNED), CAST(COUNT(*) AS CHAR) FROM transactions", [(992, 12)])
    q.expect("SELECT FORMAT(SUM(amount) * 100, 2), FORMAT(AVG(amount), 3), FORMAT(COUNT(*) * 1000, 0) FROM transactions",
             [("99,225.00", "90.205", "12,000")])
    q.expect("SELECT CAST(signup_date AS DATETIME) FROM users WHERE user_id = 1", [("2024-01-01 00:00:00",)])
    q.expect("SELECT CAST(CONCAT(YEAR(signup_date), '-', MONTH(signup_date), '-', DAY(signup_date)) AS DATE) FROM users WHERE user_id = 2",
             [("2024-01-15",)])
    q.expect("SELECT CONVERT(DATE_FORMAT(created_at, '%Y%m'), UNSIGNED) FROM transactions WHERE tx_id = 4", [(202402,)])
    q.expect("SELECT CAST(DATE_FORMAT(created_at, '%m') AS SIGNED) + 1 FROM transactions WHERE tx_id = 4", [(3,)])
    q.expect("SELECT CAST(DATE_FORMAT(created_at, '%Y%m') AS UNSIGNED) - 1 FROM transactions WHERE tx_id = 4", [(202401,)])
    q.expect("SELECT CAST(NULLIF(category, 'food') AS CHAR) FROM transactions WHERE tx_id = 1", [(N,)])
    q.expect("SELECT CAST(SUM(status='paid') AS DECIMAL(10,4)) / COUNT(*) FROM transactions", [(0.75,)])
    q.expect("SELECT ROUND(SUM(amount), -2), ROUND(COUNT(*), -1) FROM transactions", [(1000, 10)])
    q.expect("SELECT ROUND(2.5 * COUNT(*) / COUNT(*)), ROUND(MIN(amount) / 4, 0) FROM transactions", [(3, 0)])


def extra_checks(q):
    def ids(where, want, table="users", key="user_id"):
        q.expect(f"SELECT {key} FROM {table} WHERE {where} ORDER BY {key}", [(i,) for i in want])

    # DATE column against datetime values: MySQL compares as DATETIME
    ids("signup_date = '2024-01-15 12:00:00'", [])
    ids("signup_date >= '2024-01-15 12:00:00' AND signup_date < '2024-02-01'", [3])
    ids("signup_date BETWEEN '2024-01-01 00:00:01' AND '2024-01-31'", [2, 3])
    q.expect("SELECT COUNT(*) FROM events WHERE event_date < '2024-01-02 23:59:59'", [(2,)])
    q.expect("SELECT e.event_id FROM events e JOIN transactions t ON t.user_id = e.user_id "
             "AND t.created_at = e.event_date WHERE t.tx_id = 1", [(1,)])
    q.expect("SELECT COUNT(*) FROM users u JOIN transactions t USING (user_id) WHERE t.created_at < u.signup_date", [(0,)])
    q.expect("SELECT COUNT(*) FROM users u JOIN transactions t USING (user_id) WHERE t.created_at > u.signup_date", [(9,)])
    ids("signup_date < NOW()", [1, 2, 3, 4, 5, 6, 7])
    ids("DATE_ADD(signup_date, INTERVAL 1 MONTH) = '2024-02-29'", [3])
    ids("DATE_FORMAT(signup_date, '%Y-%m') BETWEEN '2024-02' AND '2024-03'", [4, 5, 6])
    ids("LAST_DAY(signup_date) = signup_date", [3, 4, 6])
    ids("YEARWEEK(signup_date, 1) = 202501", [7])
    ids("MONTH(signup_date) IN ('1', '3')", [1, 2, 3, 5, 6])
    ids("YEAR(signup_date) = '2024' AND DAYNAME(signup_date) = 'monday'", [1, 2, 7])

    # case-insensitive collation survives functions / grouping
    q.expect("SELECT LOWER(status), COUNT(*) FROM transactions GROUP BY status",
             [("paid", 9), ("failed", 2), ("refunded", 1)], ordered=False)
    q.expect("SELECT COUNT(DISTINCT CONCAT(status, '')) FROM transactions", [(3,)])
    q.expect("SELECT COUNT(DISTINCT IFNULL(country, '?')) FROM users", [(4,)])
    q.expect("SELECT COUNT(DISTINCT SUBSTRING(country, 1, 2)) FROM users", [(3,)])
    q.expect("SELECT COUNT(*) FROM (SELECT LEFT(status, 4) s FROM transactions GROUP BY s) x", [(3,)])
    q.expect("SELECT COUNT(*) FROM (SELECT DISTINCT TRIM(status) FROM transactions) x", [(3,)])
    q.expect("SELECT tx_id, COUNT(*) OVER (PARTITION BY status) FROM transactions WHERE tx_id <= 3 ORDER BY tx_id",
             [(1, 2), (2, 2), (3, 1)])
    q.expect("WITH c AS (SELECT UPPER(name) n, country FROM users) SELECT COUNT(*) FROM c WHERE n = 'alice'", [(1,)])
    q.expect("SELECT COUNT(*) FROM users WHERE CONCAT(name, '-', country) = 'BOB-IL'", [(1,)])
    q.expect("SELECT COUNT(*) FROM users WHERE IFNULL(plan, 'none') = 'PRO'", [(3,)])
    q.expect("SELECT COUNT(*) FROM users WHERE COALESCE(plan, 'none') IN ('PRO', 'NONE')", [(4,)])
    q.expect("SELECT SUM(IF(LEFT(plan, 1) = 'p', 1, 0)) FROM users", [(3,)])
    q.expect("SELECT SUM(CASE LOWER(status) WHEN 'PAID' THEN 1 END), SUM(CASE status WHEN 'PAID' THEN 1 END) FROM transactions", [(9, 9)])
    q.expect("SELECT NULLIF(plan, 'PRO') FROM users WHERE user_id = 3", [(N,)])
    q.expect("SELECT STRCMP(plan, 'PRO') FROM users WHERE user_id = 3", [(0,)])

    # exact (DECIMAL) arithmetic rounds half away from zero
    q.expect("SELECT ROUND(COUNT(*) / 8, 2) FROM transactions WHERE tx_id <= 9", [(1.13,)])
    q.expect("SELECT ROUND(SUM(status = 'paid') / 8, 2) FROM transactions WHERE tx_id <= 5", [(0.5,)])
    q.expect("SELECT ROUND(tx_id / 8, 2) FROM transactions WHERE tx_id IN (1, 5) ORDER BY tx_id", [(0.13,), (0.63,)])
    q.expect("SELECT ROUND(tx_id / 2) FROM transactions WHERE tx_id IN (1, 5, 9) ORDER BY tx_id", [(1,), (3,), (5,)])
    q.expect("SELECT ROUND(AVG(tx_id)) FROM transactions WHERE tx_id IN (2, 3)", [(3,)])
    q.expect("SELECT ROUND(AVG(amount), 2) FROM transactions WHERE tx_id IN (2, 6)", [(30.25,)])
    q.expect("SELECT ROUND(AVG(amount), 1) FROM transactions WHERE tx_id IN (2, 6)", [(30.3,)])
    q.expect("SELECT ROUND(amount * 0.1, 2) FROM transactions WHERE tx_id = 7", [(30.03,)])
    q.expect("SELECT ROUND(amount * 0.5, 2) FROM transactions WHERE tx_id = 7", [(150.13,)])
    q.expect("SELECT CAST(amount / 2 AS DECIMAL(10,2)) FROM transactions WHERE tx_id = 7", [(150.13,)])
    q.expect("SELECT FORMAT(amount / 2, 2) FROM transactions WHERE tx_id = 7", [("150.13",)])
    q.expect("SELECT TRUNCATE(amount / 2, 2) FROM transactions WHERE tx_id = 7", [(150.12,)])
    q.expect("SELECT ROUND(100.0 * COUNT(*) / 32, 2) FROM transactions WHERE tx_id <= 1", [(3.13,)])

    # NULL propagation
    q.expect("SELECT GREATEST(referrer_id, 2) FROM users WHERE user_id = 1", [(N,)])
    q.expect("SELECT LEAST(signup_date, NULL) FROM users WHERE user_id = 1", [(N,)])
    q.expect("SELECT GREATEST(country, 'AA') FROM users WHERE user_id = 5", [(N,)])
    q.expect("SELECT CONCAT(UPPER(country), 'x'), LENGTH(country), CHAR_LENGTH(country) FROM users WHERE user_id = 5", [(N, N, N)])
    q.expect("SELECT SUBSTRING(country, 1), REPLACE(country, 'a', 'b'), TRIM(country), LPAD(country, 3, 'x'), "
             "LEFT(country, 1) FROM users WHERE user_id = 5", [(N, N, N, N, N)])
    q.expect("SELECT DATE_FORMAT(NULLIF(signup_date, signup_date), '%Y'), DATEDIFF(signup_date, NULL), "
             "DATE_ADD(signup_date, INTERVAL referrer_id DAY) FROM users WHERE user_id = 1", [(N, N, N)])

    # date columns in numeric context
    q.expect_error("SELECT signup_date + 0 FROM users WHERE user_id = 1")  # MySQL gives date-as-number: refused on purpose
    q.expect_error("SELECT signup_date + 1 FROM users WHERE user_id = 1")  # MySQL gives date-as-number: refused on purpose
    q.expect_error("SELECT MAX(signup_date) - MIN(signup_date) FROM users WHERE user_id <= 4")  # MySQL gives date-as-number: refused on purpose
    q.expect("SELECT FLOOR(DATEDIFF(signup_date, '2024-01-01') / 7), DATEDIFF(signup_date, '2024-01-01') DIV 7, "
             "MOD(DATEDIFF('2024-01-01', signup_date), 7) FROM users WHERE user_id = 4", [(8, 8, -3)])
    q.expect("SELECT AVG(DATEDIFF(signup_date, '2024-01-01')) FROM users WHERE user_id <= 3", [(14.6667,)])

    # more composed date idioms
    q.expect("SELECT DATE_FORMAT(DATE_SUB(MAX(created_at), INTERVAL 1 MONTH), '%Y-%m') FROM transactions", [("2024-12",)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE created_at >= (SELECT DATE_SUB(MAX(created_at), INTERVAL 8 MONTH) FROM transactions)", [(3,)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE created_at >= (SELECT MAX(created_at) FROM transactions) - INTERVAL 7 MONTH", [(2,)])
    q.expect("SELECT DATE_ADD(DATE(created_at), INTERVAL 1 DAY), DATE(created_at) - INTERVAL 1 MONTH FROM transactions WHERE tx_id = 7",
             [("2024-04-01", "2024-02-29")])
    q.expect("SELECT DATE_ADD(DATE_ADD(signup_date, INTERVAL 1 MONTH), INTERVAL 1 MONTH) FROM users WHERE user_id = 3", [("2024-03-29",)])
    q.expect("SELECT signup_date + INTERVAL 1 MONTH - INTERVAL 1 DAY FROM users WHERE user_id = 3", [("2024-02-28",)])
    q.expect("SELECT DATE_ADD(signup_date, INTERVAL 1 YEAR) FROM users WHERE user_id = 4", [("2025-02-28",)])
    q.expect("SELECT DATE_ADD(created_at, INTERVAL 1 MICROSECOND) FROM transactions WHERE tx_id = 1", [("2024-01-01 00:00:00.000001",)])
    q.expect("SELECT DATE_ADD(created_at, INTERVAL '1 02:03:04' DAY_SECOND) FROM transactions WHERE tx_id = 1", [("2024-01-02 02:03:04",)])
    q.expect("SELECT DATE_SUB(signup_date, INTERVAL '1:30' HOUR_MINUTE) FROM users WHERE user_id = 1", [("2023-12-31 22:30:00",)])
    q.expect("SELECT STR_TO_DATE(CONCAT('01/', MONTH(created_at), '/', YEAR(created_at)), '%d/%m/%Y') FROM transactions WHERE tx_id = 4", [("2024-02-01",)])
    q.expect("SELECT DATE(CONCAT(DATE_FORMAT(created_at, '%Y-%m'), '-01')) + INTERVAL 1 MONTH FROM transactions WHERE tx_id = 4", [("2024-03-01",)])
    q.expect("SELECT MAKEDATE(YEAR(created_at), DAYOFYEAR(created_at)) FROM transactions WHERE tx_id = 4", [("2024-02-15",)])
    q.expect("SELECT QUARTER(MIN(signup_date)), WEEKDAY(MAX(signup_date)), DAYNAME(MIN(created_at)) FROM users JOIN transactions USING (user_id)",
             [(1, 0, "Monday")])
    q.expect("SELECT DATE_FORMAT(signup_date, '%b %Y') k, COUNT(*) FROM users GROUP BY k ORDER BY MIN(signup_date)",
             [("Jan 2024", 3), ("Feb 2024", 1), ("Mar 2024", 2), ("Dec 2024", 1)])
    q.expect("SELECT DATE_FORMAT(signup_date, '%Y-%m') ym, SUM(COUNT(*)) OVER (ORDER BY DATE_FORMAT(signup_date, '%Y-%m')) "
             "FROM users GROUP BY ym ORDER BY ym", [("2024-01", 3), ("2024-02", 4), ("2024-03", 6), ("2024-12", 7)])
    q.expect("SELECT COUNT(*) OVER (ORDER BY event_date RANGE BETWEEN INTERVAL 1 DAY PRECEDING AND CURRENT ROW) "
             "FROM events WHERE user_id = 2 ORDER BY event_date", [(1,), (2,), (1,)])
    q.expect("SELECT TIMESTAMPDIFF(MONTH, LAG(signup_date) OVER (ORDER BY user_id), signup_date) FROM users ORDER BY user_id",
             [(N,), (0,), (0,), (0,), (0,), (0,), (8,)])
    q.expect("SELECT DATEDIFF(LEAD(signup_date, 1, CAST('2025-01-01' AS DATE)) OVER (ORDER BY user_id), signup_date) FROM users ORDER BY user_id",
             [(14,), (16,), (29,), (1,), (30,), (274,), (2,)])
    q.expect("SELECT COALESCE(LEAD(signup_date) OVER (ORDER BY user_id), CURDATE()) FROM users WHERE user_id <= 2 ORDER BY user_id",
             [("2024-01-15",), (dt.date.today(),)])
    q.expect("SELECT event_date, COUNT(*) FROM events WHERE event_date BETWEEN '2024-01-01' AND '2024-01-01' + INTERVAL 2 DAY "
             "GROUP BY event_date ORDER BY 1", [("2024-01-01", 1), ("2024-01-02", 1), ("2024-01-03", 2)])
    q.expect("SELECT '2024-01-01' + INTERVAL user_id DAY FROM users WHERE user_id = 2", [("2024-01-03",)])
    q.expect("SELECT DATE_FORMAT('2024-01-31' + INTERVAL user_id MONTH, '%Y-%m-%d') FROM users WHERE user_id = 1", [("2024-02-29",)])


def run(q):
    date_checks(q)
    comparison_checks(q)
    agg_window_cte_checks(q)
    time_checks(q)
    conditional_checks(q)
    aggregate_checks(q)
    string_checks(q)
    numeric_cast_checks(q)
    extra_checks(q)


main(run)
