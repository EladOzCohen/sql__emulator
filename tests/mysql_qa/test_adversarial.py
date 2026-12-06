"""Adversarial QA of MySQL mode: accidental rule hits, take-home queries, CSV data.

The first three sections should pass. `bugs()` holds valid MySQL 8 with the rows
MySQL returns; each failure there is a product bug.
"""

from __future__ import annotations

import os
import tempfile

from harness import QA, main


def rule_guards(q: QA) -> None:
    """Valid SQL that comes close to a new rewrite / rejection rule."""
    q.expect("SELECT u.last, u.first FROM (SELECT name AS last, name AS first FROM users WHERE user_id = 1) u",
             [("Alice", "Alice")])
    q.expect("WITH median (x) AS (SELECT 1) SELECT x FROM median", [(1,)])
    q.expect("SELECT * FROM ((SELECT 1 AS a) UNION ALL (SELECT 2)) u ORDER BY a", [(1,), (2,)])
    q.expect("SELECT * FROM (SELECT 1 AS a) AS `where`", [(1,)])
    q.expect("SELECT EXTRACT(YEAR FROM (SELECT MAX(event_date) FROM events))", [(2024,)])
    q.expect_error("SELECT * FROM (SELECT user_id FROM users) WHERE user_id = 1")
    q.expect_error("SELECT user_id, FROM users")
    q.expect_error("SELECT amount AS amt FROM transactions WHERE amt > 1")
    q.expect_error("SELECT amount * 2 AS dbl, dbl + 1 FROM transactions")
    q.expect_error("SELECT median(amount) FROM transactions")
    q.expect("SELECT amount AS value FROM transactions WHERE amount > 150 ORDER BY value", [(200,), (300.25,)])
    q.expect("SELECT COUNT(*) AS paid_count, SUM(amount) AS amount FROM transactions "
             "WHERE status = 'paid' AND amount > 10", [(7, 925.75)])
    q.expect("SELECT user_id offset FROM users ORDER BY offset LIMIT 2 OFFSET 1", [(2,), (3,)])
    q.expect("SELECT CASE WHEN user_id > 1 THEN CASE WHEN user_id > 2 THEN 1 ELSE 2 END ELSE 3 END end "
             "FROM users ORDER BY user_id LIMIT 3", [(3,), (2,), (1,)])
    q.expect("SELECT SUM(amount) OVER (ORDER BY tx_id ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) value "
             "FROM transactions ORDER BY tx_id LIMIT 3", [(100,), (150.5,), (201,)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id = SOME (SELECT user_id FROM transactions)", [(6,)])
    q.expect("SELECT CASE WHEN country = 'IL' THEN 'Israel' ELSE 'Other' END 'Region', COUNT(*) 'Total' "
             "FROM users GROUP BY 1 ORDER BY 1", [("Israel", 3), ("Other", 4)])
    # a string alias without AS right before ORDER BY / LIMIT (no FROM in between)
    q.expect("SELECT 3 AS c,\n 7 'pct of total'\nORDER BY 1 DESC", [(3, 7)])
    q.expect("SELECT 1/2 'x' LIMIT 1", [(0.5,)])
    q.expect("SELECT name FROM users WHERE country IN ('DE') AND name LIKE 'g%'", [("Gil",)])
    q.expect("SELECT TRIM(BOTH 'x' FROM 'xxaxx'), SUBSTRING('hello' FROM 2 FOR 3)", [("a", "ell")])
    q.run_sql("CREATE TABLE bt (a INT, b INT, flag BOOLEAN)")
    q.expect_ok("INSERT INTO bt VALUES (1+1, 2, TRUE), (3, (1=1) + 1, FALSE)")
    q.expect("SELECT a, b, flag + 1 FROM bt ORDER BY a", [(2, 2, 2), (3, 2, 1)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE created_at BETWEEN '2024-01-01' AND '2024-01-31 23:59:59'",
             [(2,)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE created_at BETWEEN '2024-01-01' AND '2024-01-31'", [(1,)])
    q.expect("SELECT COUNT(*) FROM users WHERE signup_date >= '2024-01-15 00:00:00'", [(6,)])
    q.expect("SELECT ROUND(2.5), ROUND(-2.5), ROUND(5/8, 2), ROUND(NULL, 2), ROUND(1234.567, -2), ROUND('12.345', 2)",
             [(3, -3, 0.63, None, 1200, 12.34)])   # text is a DOUBLE: rint() (checked on MySQL 8.0.46)
    q.expect("SELECT ROUND(amount, -2) b, COUNT(*) FROM transactions WHERE amount >= 75 GROUP BY ROUND(amount, -2) "
             "ORDER BY b", [(100, 4), (200, 1), (300, 1)])
    q.expect("SELECT user_id, ROUND(AVG(amount), 2) FROM transactions GROUP BY user_id "
             "HAVING ROUND(AVG(amount), 2) > 150 ORDER BY ROUND(AVG(amount), 2)", [(3, 155.13), (2, 200)])
    q.expect("SELECT ROUND(AVG(amount), 2) / 4 FROM transactions WHERE user_id = 2", [(50,)])
    q.expect("SELECT IFNULL(SUM(amount), 'none') FROM transactions WHERE tx_id = 5", [("none",)])
    q.expect("SELECT COALESCE(country, 'TOTAL') c, COUNT(*) FROM users WHERE country IS NOT NULL "
             "GROUP BY country WITH ROLLUP", [("DE", 1), ("IL", 3), ("US", 2), ("TOTAL", 6)])
    q.expect("SELECT SUM(CASE WHEN status = 'paid' THEN amount ELSE '0' END) FROM transactions", [(930.75,)])
    q.expect("SELECT 10 = '10.0', '1' = '01', 5 > '40', '5' > '40', 100 < '99'", [(1, 0, 0, 1, 0)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id BETWEEN '2' AND '10'", [(6,)])


def take_home(q: QA) -> None:
    o = q.oracle
    ym = "DATE_FORMAT(created_at, '%Y-%m')"
    sym = "strftime('%Y-%m', created_at)"

    def both(sql, *pairs):
        lite = sql
        for my, sq in pairs:
            lite = lite.replace(my, sq)
        o(sql, sqlite_sql=lite)

    # growth, running and moving figures
    for frame in ("ROWS BETWEEN 2 PRECEDING AND CURRENT ROW", "ROWS UNBOUNDED PRECEDING",
                  "ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING"):
        for agg in ("SUM", "AVG", "MAX"):
            both(f"WITH m AS (SELECT {ym} AS ym, SUM(amount) AS rev FROM transactions GROUP BY {ym}) "
                 f"SELECT ym, rev, {agg}(rev) OVER (ORDER BY ym {frame}) AS w FROM m ORDER BY ym", (ym, sym))
    both(f"WITH m AS (SELECT {ym} AS ym, SUM(amount) AS rev FROM transactions GROUP BY 1), "
         "g AS (SELECT ym, rev, LAG(rev) OVER (ORDER BY ym) AS prev FROM m) "
         "SELECT ym, rev, prev, ROUND((rev - prev) * 100.0 / NULLIF(prev, 0), 2) AS mom FROM g ORDER BY ym",
         (ym, sym))
    o("WITH m AS (SELECT YEAR(created_at) y, MONTH(created_at) mo, SUM(amount) rev FROM transactions GROUP BY y, mo) "
      "SELECT cur.y, cur.mo, cur.rev, prev.rev AS prev_year, ROUND((cur.rev - prev.rev) / prev.rev * 100, 2) AS yoy "
      "FROM m cur LEFT JOIN m prev ON prev.mo = cur.mo AND prev.y = cur.y - 1 ORDER BY 1, 2",
      sqlite_sql="WITH m AS (SELECT CAST(strftime('%Y', created_at) AS INT) y, CAST(strftime('%m', created_at) AS INT) mo,"
      " SUM(amount) rev FROM transactions GROUP BY 1, 2) SELECT cur.y, cur.mo, cur.rev, prev.rev, "
      "ROUND((cur.rev - prev.rev) / prev.rev * 100, 2) FROM m cur LEFT JOIN m prev ON prev.mo = cur.mo "
      "AND prev.y = cur.y - 1 ORDER BY 1, 2")
    both(f"SELECT {ym} ym, SUM(amount) rev, SUM(SUM(amount)) OVER (ORDER BY {ym}) running FROM transactions "
         f"GROUP BY {ym} ORDER BY ym", (ym, sym))
    both(f"SELECT {ym} ym, SUM(amount) rev, LAG(SUM(amount)) OVER (ORDER BY {ym}) prev FROM transactions "
         "GROUP BY ym ORDER BY ym", (ym, sym))

    # top-N per group, all ranking flavours
    for fn in ("ROW_NUMBER", "RANK", "DENSE_RANK"):
        for n in (1, 2):
            o("WITH t AS (SELECT category, user_id, SUM(amount) s FROM transactions WHERE category IS NOT NULL "
              f"GROUP BY category, user_id), r AS (SELECT t.*, {fn}() OVER (PARTITION BY category "
              "ORDER BY s DESC, user_id) AS rk FROM t) "
              f"SELECT category, user_id, s, rk FROM r WHERE rk <= {n} ORDER BY category, rk, user_id")
    o("SELECT u.name, t.amount FROM users u JOIN transactions t ON t.user_id = u.user_id WHERE t.amount = "
      "(SELECT MAX(amount) FROM transactions x WHERE x.user_id = u.user_id) ORDER BY u.user_id, t.tx_id")
    o("SELECT name, (SELECT SUM(amount) FROM transactions t WHERE t.user_id = u.user_id) total FROM users u "
      "ORDER BY total DESC, name LIMIT 2, 3")

    # median
    for cond in ("rn IN (FLOOR((cnt + 1) / 2), CEIL((cnt + 1) / 2))",
                 "rn IN ((cnt + 1) DIV 2, (cnt + 2) DIV 2)",
                 "rn BETWEEN cnt / 2 AND cnt / 2 + 1"):
        q.expect("WITH r AS (SELECT amount, ROW_NUMBER() OVER (ORDER BY amount) rn, COUNT(*) OVER () cnt "
                 f"FROM transactions WHERE amount IS NOT NULL) SELECT AVG(amount) AS median FROM r WHERE {cond}",
                 [(75,)])
    q.expect("WITH r AS (SELECT status, amount, ROW_NUMBER() OVER (PARTITION BY status ORDER BY amount) rn, "
             "COUNT(*) OVER (PARTITION BY status) c FROM transactions WHERE amount IS NOT NULL) "
             "SELECT LOWER(status) s, ROUND(AVG(amount), 2) FROM r WHERE rn IN (FLOOR((c+1)/2), CEIL((c+1)/2)) "
             "GROUP BY status ORDER BY s", [("failed", 25.75), ("paid", 100), ("refunded", 10)])

    # sessionization, gaps and islands
    for gap in (1, 3, 10):
        both("WITH p AS (SELECT user_id, event_id, event_date, LAG(event_date) OVER (PARTITION BY user_id "
             "ORDER BY event_date, event_id) AS prev FROM events), f AS (SELECT user_id, event_id, event_date, "
             f"CASE WHEN prev IS NULL OR DATEDIFF(event_date, prev) > {gap} THEN 1 ELSE 0 END AS is_new FROM p) "
             "SELECT user_id, event_id, SUM(is_new) OVER (PARTITION BY user_id ORDER BY event_date, event_id) sid "
             "FROM f ORDER BY user_id, event_id",
             ("DATEDIFF(event_date, prev)", "julianday(event_date) - julianday(prev)"))
    islands = [(1, "2024-01-01", "2024-01-03", 3), (1, "2024-01-05", "2024-01-05", 1),
               (2, "2024-01-15", "2024-01-16", 2), (2, "2024-02-15", "2024-02-15", 1),
               (3, "2024-02-01", "2024-02-01", 1), (4, "2024-02-29", "2024-03-01", 2)]
    for grp in ("DATE_SUB(event_date, INTERVAL ROW_NUMBER() OVER w DAY)",
                "event_date - INTERVAL ROW_NUMBER() OVER w DAY",
                "TO_DAYS(event_date) - ROW_NUMBER() OVER w",
                "DATEDIFF(event_date, '2020-01-01') - ROW_NUMBER() OVER w"):
        q.expect("WITH d AS (SELECT DISTINCT user_id, event_date FROM events WHERE event_type = 'login'), "
                 f"g AS (SELECT user_id, event_date, {grp} AS grp FROM d "
                 "WINDOW w AS (PARTITION BY user_id ORDER BY event_date)) "
                 "SELECT user_id, MIN(event_date) AS start_d, MAX(event_date) AS end_d, COUNT(*) AS len FROM g "
                 "GROUP BY user_id, grp ORDER BY user_id, start_d", islands)

    # cohorts and retention
    q.expect("WITH c AS (SELECT user_id, DATE_FORMAT(MIN(event_date), '%Y-%m-01') AS cm FROM events GROUP BY user_id), "
             "a AS (SELECT DISTINCT user_id, DATE_FORMAT(event_date, '%Y-%m-01') AS am FROM events) "
             "SELECT cm, TIMESTAMPDIFF(MONTH, cm, am) AS n, COUNT(DISTINCT a.user_id) FROM c JOIN a USING (user_id) "
             "GROUP BY cm, n ORDER BY 1, 2",
             [("2024-01-01", 0, 3), ("2024-01-01", 1, 2), ("2024-02-01", 0, 1), ("2024-02-01", 1, 1),
              ("2024-04-01", 0, 1)])
    q.expect("WITH c AS (SELECT user_id, MIN(event_date) fd FROM events GROUP BY user_id) "
             "SELECT DATE_FORMAT(fd, '%Y-%m') cohort, COUNT(DISTINCT c.user_id) AS size, "
             "COUNT(DISTINCT CASE WHEN DATEDIFF(e.event_date, c.fd) = 1 THEN c.user_id END) AS d1 "
             "FROM c JOIN events e ON e.user_id = c.user_id GROUP BY 1 ORDER BY 1",
             [("2024-01", 3, 3), ("2024-02", 1, 1), ("2024-04", 1, 0)])
    q.expect("WITH c AS (SELECT user_id, MIN(event_date) fd FROM events GROUP BY user_id) "
             "SELECT c.user_id, MAX(e.event_date = c.fd + INTERVAL 1 DAY) AS r1 FROM c JOIN events e USING (user_id) "
             "GROUP BY c.user_id ORDER BY 1", [(1, 1), (2, 1), (3, 1), (4, 1), (6, 0)])
    for days, expected in ((1, 4), (7, 4), (45, 4)):
        q.expect("WITH c AS (SELECT user_id, MIN(event_date) fd FROM events GROUP BY user_id) "
                 "SELECT COUNT(DISTINCT e.user_id) FROM c JOIN events e ON e.user_id = c.user_id "
                 f"AND e.event_date > c.fd AND e.event_date <= DATE_ADD(c.fd, INTERVAL {days} DAY)", [(expected,)])

    # funnels
    o("WITH f AS (SELECT user_id, MIN(CASE WHEN event_type = 'login' THEN event_date END) AS login_at, "
      "MIN(CASE WHEN event_type = 'purchase' THEN event_date END) AS buy_at FROM events GROUP BY user_id) "
      "SELECT COUNT(*) AS n_users, COUNT(login_at) AS n_login, SUM(buy_at >= login_at) AS converted, "
      "ROUND(100.0 * SUM(buy_at >= login_at) / COUNT(login_at), 2) AS rate FROM f")
    q.expect("SELECT COUNT(DISTINCT CASE WHEN event_type = 'login' THEN user_id END) s1, "
             "COUNT(DISTINCT CASE WHEN event_type = 'purchase' THEN user_id END) s2, "
             "CONCAT(ROUND(COUNT(DISTINCT CASE WHEN event_type = 'purchase' THEN user_id END) / "
             "COUNT(DISTINCT CASE WHEN event_type = 'login' THEN user_id END) * 100, 1), '%') rate FROM events",
             [(4, 2, "50.0%")])
    o("WITH s1 AS (SELECT DISTINCT user_id FROM users), s2 AS (SELECT DISTINCT user_id FROM events), "
      "s3 AS (SELECT DISTINCT user_id FROM transactions WHERE status = 'paid') "
      "SELECT COUNT(s1.user_id), COUNT(s2.user_id), COUNT(s3.user_id) FROM s1 "
      "LEFT JOIN s2 ON s2.user_id = s1.user_id LEFT JOIN s3 ON s3.user_id = s2.user_id")
    o("WITH f AS (SELECT user_id, MAX(event_type = 'login') AS did_login, MAX(event_type = 'purchase') AS did_buy "
      "FROM events GROUP BY user_id) SELECT SUM(did_login), SUM(did_buy), SUM(did_login AND did_buy), "
      "AVG(did_buy) FROM f")

    # pivots
    for expr in ("SUM(CASE WHEN category = 'food' THEN amount ELSE 0 END)",
                 "COUNT(CASE WHEN category = 'toys' THEN 1 END)",
                 "SUM(status = 'paid')", "SUM(IFNULL(amount, 0) * (status = 'paid'))",
                 "AVG(CASE WHEN status = 'paid' THEN amount END)", "SUM(amount BETWEEN 50 AND 100)",
                 "COUNT(DISTINCT CASE WHEN status = 'paid' THEN category END)"):
        o(f"SELECT user_id, {expr} AS v, COUNT(*) AS n FROM transactions GROUP BY user_id ORDER BY user_id")

    # joins, anti-joins, segments, set operators
    o("SELECT u.name FROM users u WHERE NOT EXISTS (SELECT 1 FROM transactions t WHERE t.user_id = u.user_id) "
      "ORDER BY u.name")
    o("SELECT u.name FROM users u LEFT JOIN transactions t ON t.user_id = u.user_id WHERE t.tx_id IS NULL ORDER BY 1")
    o("SELECT u.country, COUNT(DISTINCT u.user_id) n_users, COUNT(t.tx_id) txs, "
      "ROUND(IFNULL(SUM(t.amount), 0) / NULLIF(COUNT(DISTINCT u.user_id), 0), 2) arpu FROM users u "
      "LEFT JOIN transactions t ON t.user_id = u.user_id AND t.status = 'paid' GROUP BY u.country "
      "ORDER BY arpu DESC, u.country")
    o("WITH s AS (SELECT user_id, COALESCE(SUM(amount), 0) total FROM transactions GROUP BY user_id) "
      "SELECT CASE WHEN total >= 300 THEN 'high' WHEN total >= 100 THEN 'mid' ELSE 'low' END AS segment, "
      "COUNT(*) n, ROUND(AVG(total), 2) a FROM s GROUP BY segment ORDER BY segment")
    o("SELECT user_id, amount FROM transactions WHERE (user_id, amount) IN "
      "(SELECT user_id, MAX(amount) FROM transactions GROUP BY user_id) ORDER BY 1, 2")
    o("SELECT user_id FROM users EXCEPT SELECT user_id FROM transactions ORDER BY 1")
    o("SELECT user_id FROM users INTERSECT SELECT user_id FROM events ORDER BY 1")
    o("SELECT user_id, SUM(amount) total, ROUND(SUM(amount) * 100 / SUM(SUM(amount)) OVER (), 2) pct "
      "FROM transactions GROUP BY user_id ORDER BY total DESC, user_id")
    o("SELECT u.referrer_id, r.name, COUNT(*) n FROM users u JOIN users r ON r.user_id = u.referrer_id "
      "GROUP BY u.referrer_id, r.name HAVING n >= 2 ORDER BY n DESC, 1")
    o("SELECT user_id, COUNT(*) FROM transactions GROUP BY user_id HAVING COUNT(*) > 1 "
      "AND SUM(status = 'paid') >= 1 ORDER BY 1")
    o("SELECT user_id, NTILE(3) OVER (ORDER BY user_id) q, LAG(user_id, 1, 0) OVER (ORDER BY user_id) p, "
      "PERCENT_RANK() OVER (ORDER BY user_id) pr, CUME_DIST() OVER (ORDER BY user_id) cd FROM users ORDER BY user_id")
    o("WITH RECURSIVE r(id, lvl) AS (SELECT user_id, 0 FROM users WHERE referrer_id IS NULL UNION ALL "
      "SELECT u.user_id, r.lvl + 1 FROM users u JOIN r ON u.referrer_id = r.id) SELECT * FROM r ORDER BY id")
    q.expect("WITH RECURSIVE d AS (SELECT DATE('2024-01-01') AS day UNION ALL SELECT day + INTERVAL 1 DAY FROM d "
             "WHERE day < '2024-01-05') SELECT d.day, COUNT(e.event_id) FROM d LEFT JOIN events e "
             "ON e.event_date = d.day GROUP BY d.day ORDER BY d.day",
             [("2024-01-01", 1), ("2024-01-02", 1), ("2024-01-03", 2), ("2024-01-04", 0), ("2024-01-05", 2)])
    q.expect("SELECT a.event_date, COUNT(DISTINCT b.user_id) FROM (SELECT DISTINCT event_date FROM events) a "
             "JOIN events b ON b.event_date BETWEEN a.event_date - INTERVAL 15 DAY AND a.event_date "
             "WHERE a.event_date < '2024-02-01' GROUP BY a.event_date ORDER BY 1",
             [("2024-01-01", 1), ("2024-01-02", 1), ("2024-01-03", 1), ("2024-01-05", 1), ("2024-01-15", 2),
              ("2024-01-16", 2), ("2024-01-31", 2)])
    months = [("2024-01-01", 9), ("2024-02-01", 3), ("2024-03-01", 1), ("2024-04-01", 1)]
    for expr in ("DATE_SUB(event_date, INTERVAL DAYOFMONTH(event_date) - 1 DAY)",
                 "STR_TO_DATE(CONCAT(YEAR(event_date), '-', MONTH(event_date), '-01'), '%Y-%m-%d')",
                 "DATE_FORMAT(event_date, '%Y-%m-01')"):
        q.expect(f"SELECT {expr} AS m, COUNT(*) FROM events GROUP BY m ORDER BY m", months)


def csv_data(q: QA) -> None:
    """CSV loaded the way users do it: DuckDB infers DOUBLE, TIMESTAMP, DATE, BOOLEAN."""
    text = ("order_id,customer_id,amount,status,created_at,order_date,coupon,discount,zip,is_new\n"
            "1,1,10.5,paid,2024-01-05 10:00:00,2024-01-05,,,00123,true\n"
            "2,1,20,PAID,2024-01-31 23:59:59,2024-01-31,,,90210,false\n"
            "3,2,30.25,refunded,2024-02-01 00:00:00,2024-02-01,,,10001,true\n"
            "4,2,,paid,2024-03-15 12:00:00,2024-03-15,,,10001,false\n"
            "5,3,100.125,paid,2024-03-31 08:00:00,2024-03-31,,,02134,true\n")
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "orders.csv")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        q.con.execute("CREATE TABLE orders AS SELECT * FROM system.main.read_csv_auto(?, header=true, "
                      "sample_size=-1)", [path])
    q.expect("SELECT SUM(amount), AVG(amount), ROUND(SUM(amount), 2), ROUND(AVG(amount), 2) FROM orders",
             [(160.875, 40.21875, 160.88, 40.22)])
    q.expect("SELECT DATE_FORMAT(created_at, '%Y-%m') m, COUNT(*), ROUND(SUM(amount), 2) FROM orders "
             "GROUP BY m ORDER BY m", [("2024-01", 2, 30.5), ("2024-02", 1, 30.25), ("2024-03", 2, 100.13)])
    q.expect("SELECT COUNT(*) FROM orders WHERE created_at BETWEEN '2024-01-01' AND '2024-01-31 23:59:59'", [(2,)])
    q.expect("SELECT COUNT(*) FROM orders WHERE order_date >= '2024-02-01'", [(3,)])
    q.expect("SELECT zip, COUNT(*) FROM orders WHERE zip = '02134' GROUP BY zip", [("02134", 1)])
    q.expect("SELECT COUNT(*) FROM orders WHERE is_new = 1", [(3,)])
    q.expect("SELECT SUM(is_new), AVG(is_new) FROM orders", [(3, 0.6)])
    q.expect("SELECT customer_id, TIMESTAMPDIFF(MINUTE, LAG(created_at) OVER (PARTITION BY customer_id "
             "ORDER BY created_at), created_at) FROM orders ORDER BY order_id",
             [(1, None), (1, 38279), (2, None), (2, 62640), (3, None)])
    q.expect("SELECT created_at + INTERVAL 30 MINUTE, order_date + INTERVAL 1 MONTH FROM orders WHERE order_id = 2",
             [("2024-02-01 00:29:59", "2024-02-29")])
    q.expect("WITH m AS (SELECT DATE_FORMAT(order_date, '%Y-%m-01') AS ms, SUM(amount) rev FROM orders GROUP BY 1) "
             "SELECT a.ms, a.rev, b.rev FROM m a LEFT JOIN m b ON b.ms = DATE_SUB(a.ms, INTERVAL 1 MONTH) ORDER BY 1",
             [("2024-01-01", 30.5, None), ("2024-02-01", 30.25, 30.5), ("2024-03-01", 100.125, 30.25)])
    q.expect("SELECT COUNT(*), COUNT(coupon), COUNT(*) - COUNT(discount) FROM orders", [(5, 0, 5)])


def bugs(q: QA) -> None:
    """All valid MySQL 8; expected rows are MySQL's."""
    # 1. words DuckDB will not take as a bare alias
    for word in ("start", "days", "new", "logged", "nulls", "percent", "source", "event", "session", "version"):
        q.expect(f"SELECT COUNT(*) {word} FROM users", [(7,)])
    # 2. bare alias equal to an interval unit, right after INTERVAL
    q.expect("SELECT signup_date + INTERVAL 30 DAY day FROM users WHERE user_id = 1", [("2024-01-31",)])
    q.expect("SELECT signup_date - INTERVAL 1 MONTH month FROM users WHERE user_id = 1", [("2023-12-01",)])
    # 3. conditions are 1/0 outside a plain parenthesis
    q.expect("SELECT SUM(is_paid * amount) FROM (SELECT amount, status = 'paid' AS is_paid FROM transactions) x",
             [(930.75,)])
    q.expect("WITH f AS (SELECT user_id, MAX(event_type = 'login') AS a, MAX(event_type = 'purchase') AS b "
             "FROM events GROUP BY user_id) SELECT user_id, a + b FROM f WHERE user_id < 3 ORDER BY 1",
             [(1, 2), (2, 1)])
    q.expect("SELECT MAX(event_type = 'login') + MAX(event_type = 'purchase') FROM events WHERE user_id = 1", [(2,)])
    q.expect("SELECT MAX(event_type = 'login') * 10 FROM events", [(10,)])
    q.expect("SELECT EXISTS (SELECT 1 FROM users) + 1", [(2,)])
    q.expect("SELECT SUM(amount * is_new) FROM orders", [(140.875,)])        # CSV BOOLEAN column
    # 4. alias-in-WHERE lint fires on a keyword spelled like the alias
    q.expect("SELECT signup_date AS date FROM users WHERE signup_date >= DATE '2024-12-01'", [("2024-12-30",)])
    q.expect("SELECT created_at AS timestamp FROM transactions WHERE created_at >= TIMESTAMP '2025-01-01 00:00:00'",
             [("2025-01-01 00:00:01",)])
    q.expect("SELECT name AS current, SUM(user_id) OVER (ORDER BY user_id ROWS BETWEEN UNBOUNDED PRECEDING "
             "AND CURRENT ROW) FROM users WHERE user_id = 1", [("Alice", 1)])
    q.expect("SELECT user_id AS `interval` FROM users WHERE signup_date > CURDATE() - INTERVAL 50000 DAY "
             "AND user_id = 1", [(1,)])
    # 5. date +/- lint: an unrelated table has a DATE column with the same name
    q.con.execute("CREATE TABLE calendar_dim (month DATE)")
    q.expect("WITH m AS (SELECT MONTH(created_at) AS month, SUM(amount) rev FROM transactions "
             "WHERE created_at < '2024-03-01' GROUP BY MONTH(created_at)) SELECT cur.month, cur.rev, prev.rev "
             "FROM m cur LEFT JOIN m prev ON prev.month = cur.month - 1 ORDER BY 1",
             [(1, 150.5, None), (2, 260.5, 150.5)])
    q.con.execute("DROP TABLE calendar_dim")
    # 6. a declared name followed by "(" taken for a function
    q.expect("WITH a AS (SELECT 1 x), quantile (v) AS (SELECT 2) SELECT x, v FROM a, quantile", [(1, 2)])
    q.expect_ok("CREATE TABLE IF NOT EXISTS mode (id INT)")
    # 7. DISTINCT inside GROUP_CONCAT ignores the case-insensitive collation
    q.expect("SELECT UPPER(GROUP_CONCAT(DISTINCT country ORDER BY country)) FROM users", [("DE,IL,US",)])
    # 8. all-NULL CSV column is VARCHAR
    q.expect("SELECT SUM(amount * (1 - COALESCE(discount, 0))) FROM orders", [(160.875,)])
    q.expect("SELECT SUM(discount) FROM orders", [(None,)])
    # 9. DOUBLE to text keeps '.0' (MySQL prints 20)
    q.expect("SELECT CONCAT(amount, ' usd') FROM orders WHERE order_id = 2", [("20 usd",)])
    q.expect("SELECT CONCAT(FLOOR(amount), '%') FROM orders WHERE order_id = 1", [("10%",)])
    # 10. ROUND goes through DECIMAL(38,12)
    q.expect_ok("SELECT ROUND(1e27, 2)")
    q.expect_ok("SELECT ROUND(AVG(amount), 12) * ROUND(AVG(amount), 12) * ROUND(AVG(amount), 12) "
                "* ROUND(AVG(amount), 12) FROM transactions")
    # 11. rarer false rejections
    q.expect("SELECT full.name FROM users full JOIN users u2 ON full.user_id = u2.user_id WHERE u2.user_id = 1",
             [("Alice",)])
    q.expect("SELECT TRIM(BOTH 'e' FROM (SELECT name FROM users WHERE user_id = 1))", [("Alic",)])
    q.expect("SELECT COUNT(*) FROM users WHERE signup_date > 20240115", [(5,)])


def run(q: QA) -> None:
    for section in (rule_guards, take_home, csv_data, bugs):
        before_total, before_fail = q.total, len(q.failures)
        section(q)
        print(f"-- {section.__name__}: checks={q.total - before_total} failures={len(q.failures) - before_fail}")


if __name__ == "__main__":
    main(run)
