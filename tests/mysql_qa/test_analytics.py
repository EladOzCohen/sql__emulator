"""Analyst take-home style QA: joins, CTEs, subqueries, windows, set ops, KPIs.

Set QA_TRACE=1 to print every statement before it runs (to locate a hang).
"""

import os

from harness import main

TX = "transactions"
PAID = "status = 'paid'"


def joins(q):
    q.oracle("SELECT u.user_id, t.tx_id FROM users u INNER JOIN transactions t ON u.user_id = t.user_id ORDER BY 1, 2")
    q.oracle("SELECT u.user_id, t.tx_id FROM users u JOIN transactions t USING (user_id) ORDER BY 1, 2")
    q.oracle("SELECT user_id, tx_id, amount FROM users JOIN transactions USING (user_id) ORDER BY tx_id")
    q.oracle("SELECT * FROM users JOIN transactions USING (user_id) ORDER BY tx_id")
    # SELECT * with USING: the join column first, then the left table's, then the right's
    q.oracle("SELECT * FROM transactions JOIN users USING (user_id) ORDER BY tx_id",
             "SELECT user_id, tx_id, amount, status, created_at, category, name, country, signup_date, "
             "referrer_id, plan FROM transactions JOIN users USING (user_id) ORDER BY tx_id")
    q.oracle("SELECT * FROM users u RIGHT JOIN transactions t USING (user_id) ORDER BY tx_id",
             "SELECT t.user_id, tx_id, amount, status, created_at, category, name, country, signup_date, "
             "referrer_id, plan FROM transactions t LEFT JOIN users u ON u.user_id = t.user_id ORDER BY tx_id")
    q.oracle("SELECT * FROM users u LEFT JOIN transactions t ON u.user_id = t.user_id ORDER BY u.user_id, t.tx_id")
    q.oracle("SELECT t.tx_id, u.name FROM users u RIGHT JOIN transactions t ON u.user_id = t.user_id ORDER BY t.tx_id")
    q.oracle("SELECT t.tx_id, u.name FROM users u RIGHT OUTER JOIN transactions t USING (user_id) ORDER BY t.tx_id")
    q.oracle("SELECT user_id, name, tx_id FROM users RIGHT JOIN transactions USING (user_id) ORDER BY tx_id")
    q.oracle("SELECT u.user_id, e.event_id FROM users u LEFT OUTER JOIN events e ON e.user_id = u.user_id AND e.event_type = 'LOGIN' ORDER BY 1, 2")
    q.oracle("SELECT u.user_id FROM users u LEFT JOIN transactions t ON t.user_id = u.user_id WHERE t.tx_id IS NULL ORDER BY 1")
    q.oracle("SELECT t.tx_id FROM transactions t LEFT JOIN users u USING (user_id) WHERE u.user_id IS NULL ORDER BY 1")
    q.oracle("SELECT u.user_id, t.tx_id FROM users u LEFT JOIN transactions t ON u.user_id = t.user_id AND t.status = 'paid' AND t.amount > 60 ORDER BY 1, 2")
    q.oracle("SELECT c.name, p.name AS referrer FROM users c LEFT JOIN users p ON c.referrer_id = p.user_id ORDER BY c.user_id")
    q.oracle("SELECT p.user_id, COUNT(c.user_id) AS n FROM users p LEFT JOIN users c ON c.referrer_id = p.user_id GROUP BY p.user_id ORDER BY n DESC, p.user_id")
    q.oracle("SELECT a.user_id, b.user_id FROM users a JOIN users b ON a.country = b.country AND a.user_id < b.user_id ORDER BY 1, 2")
    q.oracle("SELECT u.user_id, t.tx_id FROM users u, transactions t WHERE u.user_id = t.user_id AND t.amount >= 100 ORDER BY 1, 2")
    q.oracle("SELECT COUNT(*) FROM users, events")
    q.oracle("SELECT COUNT(*) FROM users CROSS JOIN events")
    q.oracle("SELECT COUNT(*) FROM users u JOIN events e")
    q.oracle("SELECT COUNT(*) FROM users u INNER JOIN events e ON 1")
    q.oracle("SELECT u.user_id, t.tx_id, e.event_id FROM users u JOIN transactions t ON t.user_id = u.user_id JOIN events e ON e.user_id = u.user_id AND e.event_date = DATE(t.created_at) ORDER BY 1, 2, 3")
    q.oracle("SELECT t.tx_id, e.event_id FROM transactions t JOIN events e ON e.user_id = t.user_id AND e.event_date <= t.created_at ORDER BY 1, 2")
    q.oracle("SELECT u.user_id, COUNT(DISTINCT t.tx_id) a, COUNT(DISTINCT e.event_id) b FROM users u LEFT JOIN transactions t USING (user_id) LEFT JOIN events e USING (user_id) GROUP BY u.user_id ORDER BY 1")
    q.oracle("SELECT user_id, COUNT(tx_id) FROM users NATURAL LEFT JOIN transactions GROUP BY user_id ORDER BY 1")
    q.expect("SELECT u.user_id, t.tx_id FROM users u STRAIGHT_JOIN transactions t ON u.user_id = t.user_id WHERE u.user_id = 3 ORDER BY 2", [(3, 6), (3, 7)])
    q.expect_error("SELECT * FROM users u FULL OUTER JOIN transactions t ON u.user_id = t.user_id")
    q.expect_error("SELECT user_id FROM users u JOIN transactions t ON u.user_id = t.user_id")
    q.oracle("SELECT LOWER(u.country), COUNT(*), SUM(t.amount) FROM users u JOIN transactions t USING (user_id) WHERE t.status = 'paid' GROUP BY u.country ORDER BY 2 DESC, 1")
    q.oracle("SELECT a.tx_id, b.tx_id FROM transactions a JOIN transactions b ON a.status = b.status AND a.amount = b.amount AND a.tx_id < b.tx_id ORDER BY 1, 2")


def ctes_and_subqueries(q):
    q.oracle("WITH s AS (SELECT user_id, SUM(amount) total FROM transactions WHERE status='paid' GROUP BY user_id), r AS (SELECT user_id, total FROM s WHERE total > 100) SELECT * FROM r ORDER BY user_id")
    q.oracle("WITH s AS (SELECT user_id, SUM(amount) total FROM transactions GROUP BY user_id) SELECT a.user_id, b.user_id FROM s a JOIN s b ON a.total > b.total ORDER BY 1, 2")
    q.oracle("WITH s AS (SELECT user_id, SUM(amount) total FROM transactions GROUP BY user_id) SELECT user_id, total FROM s WHERE total > (SELECT AVG(total) FROM s) ORDER BY user_id")
    q.oracle("WITH s (uid, n) AS (SELECT user_id, COUNT(*) FROM events GROUP BY user_id) SELECT uid, n FROM s ORDER BY n DESC, uid")
    q.oracle("SELECT * FROM (WITH a AS (SELECT 1 x) SELECT x FROM a) d")
    q.oracle("WITH users AS (SELECT * FROM users WHERE country = 'il') SELECT user_id FROM users ORDER BY 1",
             "WITH u2 AS (SELECT * FROM users WHERE country = 'il') SELECT user_id FROM u2 ORDER BY 1")
    q.oracle("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 10) SELECT i FROM n ORDER BY i")
    q.expect("WITH RECURSIVE n AS (SELECT 1 AS i UNION ALL SELECT i + 1 FROM n WHERE i < 5) SELECT SUM(i), COUNT(*) FROM n", [(15, 5)])
    q.expect("WITH RECURSIVE d AS (SELECT DATE('2024-02-27') AS day UNION ALL SELECT DATE_ADD(day, INTERVAL 1 DAY) FROM d WHERE day < '2024-03-02') SELECT DATE_FORMAT(day, '%Y-%m-%d') FROM d ORDER BY 1",
             [("2024-02-27",), ("2024-02-28",), ("2024-02-29",), ("2024-03-01",), ("2024-03-02",)])
    q.expect("WITH RECURSIVE d AS (SELECT CAST('2024-01-01' AS DATE) AS day UNION ALL SELECT day + INTERVAL 1 DAY FROM d WHERE day < '2024-01-06') "
             "SELECT DATE_FORMAT(d.day,'%m-%d') AS md, COUNT(e.event_id) FROM d LEFT JOIN events e ON e.event_date = d.day GROUP BY d.day ORDER BY d.day",
             [("01-01", 1), ("01-02", 1), ("01-03", 2), ("01-04", 0), ("01-05", 2), ("01-06", 0)])
    q.expect("WITH RECURSIVE m AS (SELECT DATE('2024-01-01') AS m UNION ALL SELECT m + INTERVAL 1 MONTH FROM m WHERE m < '2024-06-01') "
             "SELECT DATE_FORMAT(m.m, '%Y-%m') ym, IFNULL(SUM(t.amount), 0) FROM m LEFT JOIN transactions t ON DATE_FORMAT(t.created_at, '%Y-%m') = DATE_FORMAT(m.m, '%Y-%m') AND t.status = 'paid' GROUP BY ym ORDER BY ym",
             [("2024-01", 150.5), ("2024-02", 200), ("2024-03", 400.25), ("2024-04", 75), ("2024-05", 5), ("2024-06", 0)])
    q.oracle("WITH RECURSIVE h AS (SELECT user_id, referrer_id, 0 AS depth FROM users WHERE referrer_id IS NULL UNION ALL SELECT u.user_id, u.referrer_id, h.depth + 1 FROM users u JOIN h ON u.referrer_id = h.user_id) SELECT * FROM h ORDER BY user_id")
    q.expect("WITH RECURSIVE h AS (SELECT user_id, CAST(name AS CHAR(200)) AS path FROM users WHERE referrer_id IS NULL UNION ALL SELECT u.user_id, CONCAT(h.path, '>', u.name) FROM users u JOIN h ON u.referrer_id = h.user_id) SELECT path FROM h WHERE user_id IN (4,7) ORDER BY user_id",
             [("Alice>bob>דנה",), ("Alice>Carol>Gil",)])
    q.oracle("WITH RECURSIVE h AS (SELECT user_id AS root, user_id FROM users UNION ALL SELECT h.root, u.user_id FROM h JOIN users u ON u.referrer_id = h.user_id) SELECT root, COUNT(*) - 1 AS downline FROM h GROUP BY root ORDER BY root")
    q.expect("WITH RECURSIVE f(n, a, b) AS (SELECT 1, 0, 1 UNION ALL SELECT n+1, b, a+b FROM f WHERE n < 8) SELECT a FROM f ORDER BY n",
             [(0,), (1,), (1,), (2,), (3,), (5,), (8,), (13,)])
    q.oracle("WITH RECURSIVE n AS (SELECT 1 AS i UNION ALL SELECT i + 1 FROM n WHERE i < 4), w AS (SELECT i, i*i sq FROM n) SELECT * FROM w ORDER BY i")
    q.oracle("WITH a AS (SELECT 1 x), RECURSIVE_ AS (SELECT x + 1 y FROM a) SELECT * FROM RECURSIVE_")

    # correlated / EXISTS / IN
    q.oracle("SELECT u.user_id, (SELECT COUNT(*) FROM transactions t WHERE t.user_id = u.user_id) n FROM users u ORDER BY 1")
    q.oracle("SELECT u.user_id, (SELECT SUM(amount) FROM transactions t WHERE t.user_id = u.user_id) s FROM users u ORDER BY 1")
    q.oracle("SELECT u.user_id, IFNULL((SELECT SUM(amount) FROM transactions t WHERE t.user_id = u.user_id AND status='paid'), 0) s FROM users u ORDER BY 1")
    q.oracle("SELECT u.user_id, (SELECT t.amount FROM transactions t WHERE t.user_id = u.user_id ORDER BY created_at DESC LIMIT 1) last_amt FROM users u ORDER BY 1")
    q.oracle("SELECT tx_id FROM transactions t WHERE amount = (SELECT MAX(amount) FROM transactions x WHERE x.user_id = t.user_id) ORDER BY 1")
    q.oracle("SELECT tx_id FROM transactions t WHERE amount > (SELECT AVG(amount) FROM transactions x WHERE x.category = t.category) ORDER BY 1")
    q.oracle("SELECT user_id FROM users u WHERE EXISTS (SELECT 1 FROM transactions t WHERE t.user_id = u.user_id AND t.status = 'PAID') ORDER BY 1")
    q.oracle("SELECT user_id FROM users u WHERE NOT EXISTS (SELECT * FROM transactions t WHERE t.user_id = u.user_id) ORDER BY 1")
    q.oracle("SELECT user_id, EXISTS (SELECT 1 FROM events e WHERE e.user_id = u.user_id AND event_type='purchase') AS bought FROM users u ORDER BY 1")
    q.oracle("SELECT user_id FROM users WHERE user_id IN (SELECT user_id FROM transactions) ORDER BY 1")
    q.oracle("SELECT user_id FROM users WHERE user_id NOT IN (SELECT user_id FROM transactions) ORDER BY 1")
    q.oracle("SELECT user_id FROM users WHERE user_id NOT IN (SELECT user_id FROM transactions WHERE user_id IS NOT NULL) ORDER BY 1")
    q.oracle("SELECT user_id FROM users WHERE user_id NOT IN (SELECT referrer_id FROM users) ORDER BY 1")
    q.oracle("SELECT user_id, user_id IN (SELECT referrer_id FROM users) FROM users ORDER BY 1")
    q.oracle("SELECT 1 IN (1, NULL), 2 IN (1, NULL), 2 NOT IN (1, NULL), NULL IN (1)")
    q.oracle("SELECT user_id FROM users WHERE country NOT IN ('il', NULL)")
    q.oracle("SELECT user_id FROM users WHERE country IN ('il', 'de') ORDER BY 1")
    q.oracle("SELECT tx_id FROM transactions WHERE (user_id, status) IN (SELECT user_id, 'paid' FROM users WHERE country = 'IL') ORDER BY 1")
    q.oracle("SELECT tx_id FROM transactions WHERE (user_id, amount) IN (SELECT user_id, MAX(amount) FROM transactions GROUP BY user_id) ORDER BY 1")
    q.expect("SELECT tx_id FROM transactions WHERE amount > ALL (SELECT amount FROM transactions WHERE user_id = 1) ORDER BY 1", [(4,), (7,)])
    q.expect("SELECT tx_id FROM transactions WHERE amount < ANY (SELECT amount FROM transactions WHERE user_id = 3) AND user_id = 1 ORDER BY 1", [(1,), (2,), (3,)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE amount >= ALL (SELECT amount FROM transactions)", [(0,)])
    q.expect("SELECT tx_id FROM transactions WHERE amount >= ALL (SELECT amount FROM transactions WHERE amount IS NOT NULL)", [(7,)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id = SOME (SELECT user_id FROM events)", [(5,)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id > ALL (SELECT user_id FROM events WHERE event_type = 'nothing')", [(7,)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id <> ALL (SELECT user_id FROM events)", [(2,)])
    q.oracle("SELECT AVG(n), MAX(n), MIN(n) FROM (SELECT user_id, COUNT(*) AS n FROM events GROUP BY user_id) d")
    q.oracle("SELECT (SELECT COUNT(*) FROM users) a, (SELECT MAX(amount) FROM transactions) b, (SELECT amount FROM transactions WHERE tx_id = 999) c")
    q.expect_error("SELECT (SELECT user_id FROM users)")
    q.expect_error("SELECT * FROM users WHERE user_id = (SELECT user_id FROM events)")
    q.expect_error("SELECT * FROM (SELECT 1)")
    q.oracle("SELECT user_id FROM users u WHERE (SELECT COUNT(*) FROM events e WHERE e.user_id = u.user_id) >= 3 ORDER BY 1")


def windows(q):
    base = "FROM transactions WHERE user_id IS NOT NULL"
    q.oracle("SELECT tx_id, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY created_at) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, ROW_NUMBER() OVER (ORDER BY amount, tx_id) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, ROW_NUMBER() OVER (ORDER BY amount DESC, tx_id) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, RANK() OVER (ORDER BY amount DESC), DENSE_RANK() OVER (ORDER BY amount DESC) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, RANK() OVER (ORDER BY amount), DENSE_RANK() OVER (ORDER BY amount) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, PERCENT_RANK() OVER (ORDER BY amount), CUME_DIST() OVER (ORDER BY amount) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, NTILE(4) OVER (ORDER BY amount, tx_id), NTILE(5) OVER (ORDER BY amount DESC, tx_id) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, LAG(amount) OVER (ORDER BY created_at), LEAD(amount) OVER (ORDER BY created_at) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, LAG(amount, 2, 0) OVER (ORDER BY created_at), LEAD(amount, 2, -1) OVER (PARTITION BY user_id ORDER BY created_at) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, FIRST_VALUE(amount) OVER (PARTITION BY user_id ORDER BY created_at), LAST_VALUE(amount) OVER (PARTITION BY user_id ORDER BY created_at) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, LAST_VALUE(amount) OVER (PARTITION BY user_id ORDER BY created_at ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, NTH_VALUE(amount, 2) OVER (PARTITION BY user_id ORDER BY created_at) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, FIRST_VALUE(amount) OVER (ORDER BY amount), FIRST_VALUE(tx_id) OVER (ORDER BY amount DESC, tx_id) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, SUM(amount) OVER (ORDER BY created_at) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, SUM(amount) OVER (ORDER BY status) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, COUNT(*) OVER (ORDER BY amount), COUNT(amount) OVER (ORDER BY amount) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, SUM(amount) OVER (ORDER BY amount DESC), MIN(amount) OVER (ORDER BY amount DESC) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, SUM(amount) OVER (PARTITION BY user_id), AVG(amount) OVER (PARTITION BY user_id), MAX(amount) OVER () FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, SUM(amount) OVER (ORDER BY created_at ROWS UNBOUNDED PRECEDING) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, AVG(amount) OVER (ORDER BY created_at ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, SUM(amount) OVER (ORDER BY created_at ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING), COUNT(*) OVER (ORDER BY created_at ROWS BETWEEN CURRENT ROW AND 2 FOLLOWING) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, SUM(amount) OVER (ORDER BY created_at ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, SUM(amount) OVER (ORDER BY amount RANGE BETWEEN 50 PRECEDING AND 50 FOLLOWING) FROM transactions WHERE amount IS NOT NULL ORDER BY tx_id")
    q.oracle("SELECT tx_id, COUNT(*) OVER (ORDER BY amount RANGE BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) FROM transactions ORDER BY tx_id")
    q.expect("SELECT event_id, COUNT(*) OVER (PARTITION BY user_id ORDER BY event_date RANGE BETWEEN INTERVAL 2 DAY PRECEDING AND CURRENT ROW) FROM events WHERE user_id = 1 ORDER BY event_id",
             [(1, 1), (2, 2), (3, 4), (4, 4), (5, 4), (14, 4)])
    q.oracle(f"SELECT tx_id, SUM(amount) OVER w, COUNT(*) OVER w, RANK() OVER w {base} WINDOW w AS (PARTITION BY user_id ORDER BY created_at) ORDER BY tx_id")
    q.oracle(f"SELECT tx_id, SUM(amount) OVER (w ORDER BY created_at), SUM(amount) OVER w {base} WINDOW w AS (PARTITION BY user_id) ORDER BY tx_id")
    q.oracle(f"SELECT tx_id, SUM(amount) OVER w1, ROW_NUMBER() OVER w2 {base} WINDOW w1 AS (PARTITION BY user_id), w2 AS (ORDER BY tx_id DESC) ORDER BY tx_id")
    q.oracle("SELECT user_id, SUM(amount), SUM(SUM(amount)) OVER () FROM transactions GROUP BY user_id ORDER BY user_id")
    q.oracle("SELECT user_id, SUM(amount) * 100.0 / SUM(SUM(amount)) OVER () AS pct FROM transactions GROUP BY user_id ORDER BY user_id")
    q.oracle("SELECT user_id, ROUND(100 * SUM(amount) / SUM(SUM(amount)) OVER (), 2) AS pct FROM transactions GROUP BY user_id ORDER BY user_id",
             "SELECT user_id, ROUND(100.0 * SUM(amount) / SUM(SUM(amount)) OVER (), 2) AS pct FROM transactions GROUP BY user_id ORDER BY user_id")
    q.oracle("SELECT user_id, COUNT(*), ROUND(COUNT(*) / SUM(COUNT(*)) OVER (), 4) FROM transactions GROUP BY user_id ORDER BY user_id",
             "SELECT user_id, COUNT(*), ROUND(COUNT(*) * 1.0 / SUM(COUNT(*)) OVER (), 4) FROM transactions GROUP BY user_id ORDER BY user_id")
    q.oracle("SELECT user_id, RANK() OVER (ORDER BY SUM(amount) DESC) r, SUM(amount) FROM transactions GROUP BY user_id ORDER BY user_id")
    q.oracle("SELECT user_id, ROUND(SUM(SUM(amount)) OVER (ORDER BY user_id), 2) FROM transactions GROUP BY user_id ORDER BY user_id")
    q.oracle("SELECT user_id, IFNULL(LAG(SUM(amount)) OVER (ORDER BY user_id), 0) FROM transactions GROUP BY user_id ORDER BY user_id")
    q.oracle("SELECT user_id, COALESCE(SUM(amount) - LAG(SUM(amount)) OVER (ORDER BY user_id), -1) FROM transactions GROUP BY user_id ORDER BY user_id")
    q.oracle("SELECT user_id, IF(RANK() OVER (ORDER BY COUNT(*) DESC) = 1, 'top', 'rest') FROM transactions GROUP BY user_id ORDER BY user_id",
             "SELECT user_id, IIF(RANK() OVER (ORDER BY COUNT(*) DESC) = 1, 'top', 'rest') FROM transactions GROUP BY user_id ORDER BY user_id")
    q.oracle("SELECT tx_id, ROUND(AVG(amount) OVER (PARTITION BY user_id), 2), ROUND(amount - AVG(amount) OVER (), 1) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, ROUND(amount / SUM(amount) OVER (PARTITION BY user_id) * 100, 1) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, IFNULL(SUM(amount) OVER (PARTITION BY user_id), 0), COALESCE(LEAD(tx_id) OVER (ORDER BY tx_id), 0) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, ROUND(amount / NULLIF(LAG(amount) OVER (ORDER BY tx_id), 0), 3) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, GREATEST(SUM(amount) OVER (ORDER BY tx_id), 300) FROM transactions ORDER BY tx_id",
             "SELECT tx_id, MAX(SUM(amount) OVER (ORDER BY tx_id), 300) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT tx_id, CAST(SUM(amount) OVER (ORDER BY tx_id) AS SIGNED) FROM transactions ORDER BY tx_id",
             "SELECT tx_id, CAST(ROUND(SUM(amount) OVER (ORDER BY tx_id)) AS INTEGER) FROM transactions ORDER BY tx_id")
    q.expect("SELECT tx_id, CONCAT(ROW_NUMBER() OVER (ORDER BY tx_id), '/', COUNT(*) OVER ()) FROM transactions WHERE user_id = 1 ORDER BY tx_id",
             [(1, "1/3"), (2, "2/3"), (3, "3/3")])
    q.expect("SELECT tx_id, CONCAT(ROUND(100 * amount / SUM(amount) OVER (), 1), '%') FROM transactions WHERE user_id = 1 ORDER BY tx_id",
             [(1, "49.8%"), (2, "25.1%"), (3, "25.1%")])
    q.expect("SELECT tx_id, FORMAT(SUM(amount) OVER (ORDER BY tx_id) * 100, 2) FROM transactions WHERE user_id = 1 ORDER BY tx_id",
             [(1, "10,000.00"), (2, "15,050.00"), (3, "20,100.00")])
    q.expect("SELECT tx_id, DATE_FORMAT(LAG(created_at) OVER (ORDER BY tx_id), '%Y/%m/%d %H:%i'), DATE_FORMAT(MAX(created_at) OVER (), '%b %e') FROM transactions WHERE user_id = 1 ORDER BY tx_id",
             [(1, None, "Feb 1"), (2, "2024/01/01 00:00", "Feb 1"), (3, "2024/01/31 23:59", "Feb 1")])
    q.expect("SELECT DATE_FORMAT(MIN(created_at), '%Y-%m-%d'), DATE_FORMAT(MAX(created_at), '%d %M %Y'), DATEDIFF(MAX(created_at), MIN(created_at)) FROM transactions WHERE user_id = 1",
             [("2024-01-01", "01 February 2024", 31)])
    q.expect("SELECT FORMAT(SUM(amount), 1), FORMAT(AVG(amount), 3), CONCAT('$', FORMAT(MAX(amount), 0)) FROM transactions", [("992.3", "90.205", "$300")])
    q.oracle("SELECT category, SUM(amount), DENSE_RANK() OVER (ORDER BY SUM(amount) DESC) FROM transactions GROUP BY category HAVING SUM(amount) > 100 ORDER BY 3")
    q.oracle("SELECT DISTINCT user_id, COUNT(*) OVER (PARTITION BY user_id) FROM events ORDER BY user_id")
    q.oracle("SELECT LOWER(status), n, SUM(n) OVER () FROM (SELECT status, COUNT(*) n FROM transactions GROUP BY status) d ORDER BY 1")
    q.oracle("SELECT tx_id, COUNT(*) OVER (PARTITION BY status), ROW_NUMBER() OVER (PARTITION BY status ORDER BY tx_id) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT user_id, COUNT(*) OVER (PARTITION BY country), DENSE_RANK() OVER (ORDER BY country) FROM users ORDER BY user_id")
    q.oracle("SELECT tx_id, RANK() OVER (ORDER BY status) FROM transactions ORDER BY tx_id")
    q.oracle("SELECT user_id, ROW_NUMBER() OVER (ORDER BY name) FROM users ORDER BY user_id")
    q.oracle("SELECT tx_id FROM transactions ORDER BY SUM(amount) OVER (PARTITION BY user_id) DESC, tx_id")
    q.expect_error("SELECT user_id FROM transactions WHERE ROW_NUMBER() OVER (ORDER BY tx_id) = 1")
    q.expect_error("SELECT tx_id, ROW_NUMBER() OVER (ORDER BY tx_id) rn FROM transactions HAVING rn = 1 AND SUM(ROW_NUMBER() OVER ()) > 0")
    q.expect_error("SELECT tx_id, SUM(amount) OVER missing FROM transactions")
    q.expect_error("SELECT tx_id FROM transactions QUALIFY ROW_NUMBER() OVER (ORDER BY tx_id) = 1")
    q.expect_error("SELECT COUNT(DISTINCT user_id) OVER () FROM transactions")
    # offsets are unsigned integer literals; NTH_VALUE counts from 1; no GROUP_CONCAT window
    q.expect_error("SELECT tx_id, LAG(amount, -1) OVER (ORDER BY tx_id) FROM transactions")
    q.expect_error("SELECT tx_id, LEAD(amount, 1.5) OVER (ORDER BY tx_id) FROM transactions")
    q.expect_error("SELECT tx_id, LAG(amount, 1 + 1) OVER (ORDER BY tx_id) FROM transactions")
    q.expect_error("SELECT tx_id, NTH_VALUE(amount, 0) OVER (ORDER BY tx_id) FROM transactions")
    q.expect_error("SELECT tx_id, GROUP_CONCAT(status) OVER (ORDER BY tx_id) FROM transactions")
    q.expect("SELECT tx_id, LAG(amount, 0) OVER (ORDER BY tx_id) FROM transactions ORDER BY tx_id LIMIT 3",
             [(1, 100), (2, 50.5), (3, 50.5)])
    q.expect("SELECT tx_id, LAG(amount, 2, -1) OVER (ORDER BY tx_id) FROM transactions ORDER BY tx_id LIMIT 3",
             [(1, -1), (2, -1), (3, 100)])
    q.expect("SELECT tx_id, NTH_VALUE(amount, 2) OVER (ORDER BY tx_id) FROM transactions ORDER BY tx_id LIMIT 3",
             [(1, None), (2, 50.5), (3, 50.5)])
    q.expect("SELECT user_id, GROUP_CONCAT(status ORDER BY tx_id), ROW_NUMBER() OVER (ORDER BY user_id) FROM transactions GROUP BY user_id ORDER BY user_id LIMIT 3",
             [(None, "failed", 1), (1, "paid,PAID,failed", 2), (2, "Paid,paid", 3)])


def setops(q):
    q.oracle("SELECT user_id FROM transactions UNION SELECT user_id FROM events ORDER BY user_id")
    q.oracle("SELECT user_id FROM transactions UNION ALL SELECT user_id FROM events ORDER BY user_id")
    q.oracle("SELECT user_id FROM transactions UNION DISTINCT SELECT user_id FROM events ORDER BY 1",
             "SELECT user_id FROM transactions UNION SELECT user_id FROM events ORDER BY 1")
    q.oracle("SELECT user_id FROM users INTERSECT SELECT user_id FROM transactions ORDER BY 1")
    q.oracle("SELECT user_id FROM users EXCEPT SELECT user_id FROM events ORDER BY 1")
    q.oracle("SELECT user_id FROM transactions EXCEPT SELECT user_id FROM users ORDER BY 1")
    q.oracle("SELECT COUNT(*) FROM (SELECT LOWER(status) s FROM transactions UNION SELECT 'paid') d")
    q.expect("SELECT COUNT(*) FROM (SELECT status FROM transactions UNION SELECT status FROM transactions) d", [(3,)])
    q.expect("SELECT COUNT(*) FROM (SELECT country FROM users INTERSECT SELECT 'il') d", [(1,)])
    q.expect("SELECT COUNT(*) FROM (SELECT status FROM transactions EXCEPT SELECT 'paid') d", [(2,)])
    q.expect("SELECT user_id FROM events INTERSECT ALL SELECT user_id FROM transactions WHERE user_id = 1 ORDER BY 1", [(1,), (1,), (1,)])
    q.expect("SELECT COUNT(*) FROM (SELECT user_id FROM events EXCEPT ALL SELECT user_id FROM transactions) d", [(5,)])
    q.oracle("SELECT 'users' AS src, COUNT(*) n FROM users UNION ALL SELECT 'events', COUNT(*) FROM events ORDER BY n")
    q.expect("(SELECT tx_id FROM transactions ORDER BY amount DESC LIMIT 2) UNION ALL (SELECT tx_id FROM transactions ORDER BY tx_id LIMIT 1) ORDER BY tx_id", [(1,), (4,), (7,)])
    q.oracle("SELECT user_id FROM users UNION ALL SELECT user_id FROM users ORDER BY user_id DESC LIMIT 3")
    q.expect("SELECT 1 AS x UNION SELECT 2 UNION ALL SELECT 2 ORDER BY x", [(1,), (2,), (2,)])
    q.expect("SELECT 1 UNION SELECT 2 INTERSECT SELECT 2 ORDER BY 1", [(1,), (2,)])
    q.expect("SELECT 'a' UNION SELECT 'A'", [("a",)])
    q.expect_error("SELECT user_id, name FROM users UNION SELECT user_id FROM events")


def grouping(q):
    q.oracle("SELECT LOWER(status) AS s, COUNT(*) FROM transactions GROUP BY s ORDER BY s")
    q.oracle("SELECT LOWER(status), COUNT(*), SUM(amount) FROM transactions GROUP BY status ORDER BY 1")
    q.oracle("SELECT LOWER(country), COUNT(*) FROM users GROUP BY country ORDER BY 2 DESC, 1")
    q.oracle("SELECT COUNT(DISTINCT country), COUNT(DISTINCT plan) FROM users")
    q.oracle("SELECT COUNT(*) FROM (SELECT DISTINCT plan FROM users) d")
    q.oracle("SELECT COUNT(*) FROM (SELECT DISTINCT country, plan FROM users) d")
    q.oracle("SELECT user_id, COUNT(DISTINCT status), COUNT(DISTINCT category) FROM transactions GROUP BY 1 ORDER BY 1")
    q.oracle("SELECT amount > 60 AS big, COUNT(*) FROM transactions GROUP BY amount > 60 ORDER BY big")
    q.oracle("SELECT CASE WHEN amount >= 100 THEN 'high' WHEN amount >= 50 THEN 'mid' ELSE 'low' END AS bucket, COUNT(*) FROM transactions GROUP BY bucket ORDER BY bucket")
    q.oracle("SELECT SUBSTR(created_at, 1, 7) AS ym, COUNT(*) c, SUM(amount) s FROM transactions GROUP BY 1 HAVING c >= 2 AND s > 100 ORDER BY ym",
             )
    q.expect("SELECT MONTH(created_at) AS m, COUNT(*) FROM transactions WHERE YEAR(created_at) = 2024 GROUP BY MONTH(created_at) HAVING COUNT(*) > 1 ORDER BY m",
             [(1, 2), (2, 3), (3, 3)])
    q.expect("SELECT CONCAT(YEAR(created_at), '-Q', QUARTER(created_at)) AS qtr, SUM(amount) FROM transactions GROUP BY qtr ORDER BY qtr",
             [("2024-Q1", 811.25), ("2024-Q2", 81), ("2025-Q1", 100)])
    q.expect("SELECT DATE_FORMAT(created_at, '%Y-%m') ym, ROUND(SUM(IF(status='paid', amount, 0)), 2) FROM transactions GROUP BY 1 ORDER BY 1 DESC LIMIT 3",
             [("2025-01", 100), ("2024-06", 0), ("2024-05", 5)])
    q.oracle("SELECT user_id, SUM(amount) FROM transactions GROUP BY user_id HAVING COUNT(*) > 1 ORDER BY SUM(amount) DESC, user_id")
    q.oracle("SELECT user_id AS uid, MAX(amount) mx FROM transactions GROUP BY uid HAVING mx >= 100 ORDER BY mx DESC, uid")
    q.oracle("SELECT COUNT(*) FROM transactions HAVING COUNT(*) > 5")
    # functional dependency: grouping by a PRIMARY KEY allows the other columns
    q.run_sql("CREATE TABLE pk_users (user_id INTEGER PRIMARY KEY, name VARCHAR(20))")
    q.run_sql("INSERT INTO pk_users VALUES (1, 'a'), (2, 'b')")
    q.expect("SELECT u.user_id, u.name, COUNT(t.tx_id) FROM pk_users u LEFT JOIN transactions t USING (user_id) GROUP BY u.user_id ORDER BY 1",
             [(1, "a", 3), (2, "b", 2)])
    q.expect("SELECT user_id, COUNT(*) FROM transactions WHERE user_id IN (1,2) GROUP BY user_id WITH ROLLUP", [(1, 3), (2, 2), (None, 5)], ordered=False)
    q.expect("SELECT user_id, SUM(amount) AS s FROM transactions WHERE user_id IN (1,2) GROUP BY user_id WITH ROLLUP", [(1, 201), (2, 200), (None, 401)])
    q.expect("SELECT IFNULL(category, 'TOTAL') AS c, SUM(amount) FROM transactions WHERE category IS NOT NULL GROUP BY category WITH ROLLUP",
             [("books", 600.25), ("food", 226.5), ("toys", 65.5), ("TOTAL", 892.25)])
    q.expect("SELECT COALESCE(category, 'all'), user_id, COUNT(*) FROM transactions WHERE user_id IN (1,3) GROUP BY category, user_id WITH ROLLUP",
             [("books", 3, 1), ("books", None, 1), ("food", 1, 2), ("food", None, 2), ("toys", 1, 1), ("toys", 3, 1), ("toys", None, 2), ("all", None, 5)])
    q.expect("SELECT IF(GROUPING(user_id), 'total', user_id) g, COUNT(*) FROM transactions WHERE user_id IN (1,2) GROUP BY user_id WITH ROLLUP",
             [("1", 3), ("2", 2), ("total", 5)])
    q.expect("SELECT YEAR(created_at) AS y, COUNT(*) FROM transactions GROUP BY y WITH ROLLUP", [(2024, 11), (2025, 1), (None, 12)])
    q.expect("SELECT category, MAX(amount) FROM transactions WHERE category IS NOT NULL GROUP BY 1 WITH ROLLUP",
             [("books", 300.25), ("food", 100), ("toys", 50.5), (None, 300.25)])
    # ties on the user's ORDER BY keep MySQL's rollup order: the real NULL group, then the total
    q.expect("SELECT category, SUM(amount) FROM transactions GROUP BY category WITH ROLLUP ORDER BY category",
             [(None, 100), (None, 992.25), ("books", 600.25), ("food", 226.5), ("toys", 65.5)])
    q.expect("SELECT category, COUNT(*) FROM transactions GROUP BY category WITH ROLLUP ORDER BY category LIMIT 2",
             [(None, 1), (None, 12)])
    q.expect("SELECT status, COUNT(*) FROM transactions GROUP BY status WITH ROLLUP ORDER BY status DESC",
             [("refunded", 1), ("paid", 9), ("failed", 2), (None, 12)])
    q.oracle("SELECT user_id, amount, tx_id FROM transactions ORDER BY amount, tx_id")
    q.oracle("SELECT user_id, amount, tx_id FROM transactions ORDER BY amount DESC, tx_id")
    q.oracle("SELECT user_id, country FROM users ORDER BY country, user_id")
    q.oracle("SELECT user_id, country FROM users ORDER BY country DESC, user_id")
    q.oracle("SELECT user_id, plan FROM users ORDER BY plan, user_id DESC")
    q.oracle("SELECT name FROM users ORDER BY name")
    q.oracle("SELECT name FROM users ORDER BY 1 DESC")
    q.oracle("SELECT user_id FROM users ORDER BY referrer_id IS NULL, referrer_id, user_id")
    q.oracle("SELECT user_id FROM users ORDER BY IFNULL(country, 'zz'), user_id",
             "SELECT user_id FROM users ORDER BY IFNULL(country, 'zz') COLLATE NOCASE, user_id")
    q.oracle("SELECT tx_id, status FROM transactions ORDER BY status, tx_id")
    q.oracle("SELECT user_id, SUM(amount) s FROM transactions GROUP BY user_id ORDER BY s, user_id")
    q.oracle("SELECT user_id, SUM(amount) s FROM transactions GROUP BY user_id ORDER BY s DESC, user_id LIMIT 3")
    q.oracle("SELECT tx_id FROM transactions ORDER BY tx_id LIMIT 3 OFFSET 4")
    q.oracle("SELECT tx_id FROM transactions ORDER BY tx_id LIMIT 4, 3")
    q.oracle("SELECT tx_id FROM transactions ORDER BY tx_id LIMIT 0")
    q.oracle("SELECT tx_id FROM transactions ORDER BY tx_id LIMIT 10, 100")
    q.oracle("SELECT MAX(name), MIN(name) FROM users")
    q.oracle("SELECT LOWER(MAX(status)), LOWER(MIN(status)) FROM transactions")
    q.oracle("SELECT SUM(amount), AVG(amount), COUNT(amount), COUNT(*) FROM transactions WHERE tx_id = 999")
    q.expect("SELECT GROUP_CONCAT(name ORDER BY name SEPARATOR ';') FROM users WHERE user_id <= 3", [("Alice;bob;Carol",)])
    q.expect("SELECT user_id, GROUP_CONCAT(DISTINCT event_type ORDER BY event_type) FROM events WHERE user_id IN (1,3) GROUP BY user_id ORDER BY user_id",
             [(1, "login,purchase"), (3, "login,signup")])
    q.expect("SELECT CONCAT('n=', COUNT(*), ' total=', SUM(amount)) FROM transactions WHERE user_id = 1", [("n=3 total=201.00",)])
    q.expect("SELECT GREATEST(MAX(amount), 500), LEAST(MIN(amount), 0.5), NULLIF(COUNT(*), 12), CAST(AVG(amount) AS DECIMAL(10,2)) FROM transactions", [(500, 0.5, None, 90.2)])
    q.expect("SELECT CAST(SUM(amount) AS CHAR), CAST(SUM(amount) AS SIGNED), TRUNCATE(AVG(amount), 1), ROUND(SUM(amount), -1), CEIL(AVG(amount)), FLOOR(AVG(amount)) FROM transactions",
             [("992.25", 992, 90.2, 990, 91, 90)])
    q.expect_error("SELECT user_id, amount, COUNT(*) FROM transactions GROUP BY user_id")
    q.expect_error("SELECT user_id, SUM(amount) FROM transactions")
    q.expect_error("SELECT user_id FROM transactions WHERE SUM(amount) > 10 GROUP BY user_id")
    q.expect_error("SELECT SUM(SUM(amount)) FROM transactions")
    q.expect_error("SELECT user_id, COUNT(*) FROM transactions GROUP BY user_id ORDER BY amount")


def kpis(q):
    # conversion rate
    q.oracle("SELECT ROUND(COUNT(DISTINCT t.user_id) / COUNT(DISTINCT u.user_id) * 100, 2) AS conv FROM users u LEFT JOIN transactions t ON t.user_id = u.user_id AND t.status = 'paid'",
             "SELECT ROUND(COUNT(DISTINCT t.user_id) * 1.0 / COUNT(DISTINCT u.user_id) * 100, 2) FROM users u LEFT JOIN transactions t ON t.user_id = u.user_id AND t.status = 'paid'")
    q.oracle("SELECT LOWER(u.country), ROUND(COUNT(DISTINCT t.user_id) / COUNT(DISTINCT u.user_id), 4) FROM users u LEFT JOIN transactions t ON t.user_id = u.user_id AND t.status='paid' GROUP BY u.country ORDER BY 1",
             "SELECT LOWER(u.country), ROUND(COUNT(DISTINCT t.user_id) * 1.0 / COUNT(DISTINCT u.user_id), 4) FROM users u LEFT JOIN transactions t ON t.user_id = u.user_id AND t.status='paid' GROUP BY u.country ORDER BY 1")
    q.expect("SELECT COUNT(DISTINCT CASE WHEN event_type='purchase' THEN user_id END) / COUNT(DISTINCT user_id) FROM events", [(0.4,)])
    q.expect("SELECT CONCAT(ROUND(100.0 * COUNT(DISTINCT IF(event_type='purchase', user_id, NULL)) / COUNT(DISTINCT user_id), 1), '%') FROM events", [("40.0%",)])
    # ARPU
    q.oracle("SELECT ROUND(SUM(t.amount) / COUNT(DISTINCT u.user_id), 2) FROM users u LEFT JOIN transactions t ON t.user_id = u.user_id AND t.status = 'paid'")
    q.oracle("SELECT IFNULL(u.plan, 'none') = 'pro' AS is_pro, ROUND(IFNULL(SUM(t.amount),0) / COUNT(DISTINCT u.user_id), 2) FROM users u LEFT JOIN transactions t ON t.user_id = u.user_id GROUP BY is_pro ORDER BY is_pro",
             "SELECT IFNULL(u.plan, 'none') = 'pro' COLLATE NOCASE AS is_pro, ROUND(IFNULL(SUM(t.amount),0) / COUNT(DISTINCT u.user_id), 2) FROM users u LEFT JOIN transactions t ON t.user_id = u.user_id GROUP BY is_pro ORDER BY is_pro")
    q.expect("SELECT ROUND(SUM(amount) / NULLIF(COUNT(DISTINCT user_id), 0), 2), FORMAT(SUM(amount)/COUNT(DISTINCT user_id), 2) FROM transactions WHERE status='paid'", [(132.96, "132.96")])
    q.expect("SELECT SUM(amount) / NULLIF(SUM(IF(status='zzz',1,0)), 0), 10 / 0, IFNULL(SUM(amount) / 0, -1) FROM transactions", [(None, None, -1)])
    q.expect("SELECT COUNT(*) / COUNT(DISTINCT user_id) FROM events", [(2.8,)])
    q.expect("SELECT SUM(status='paid') / COUNT(*) * 100, SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END) / COUNT(*) FROM transactions", [(75, 0.75)])
    q.expect("SELECT SUM(amount > 60), COUNT(amount > 60), SUM(amount IS NULL), SUM(NOT status='paid') FROM transactions", [(6, 11, 1, 3)])
    q.expect("SELECT 7 DIV 2, 7 % 3, MOD(7, 3), 7 / 2", [(3, 1, 1, 3.5)])
    q.expect("SELECT COUNT(*) DIV 5, SUM(user_id) DIV COUNT(*) FROM events", [(2, 2)])
    # retention / cohort
    q.expect("WITH c AS (SELECT user_id, DATE_FORMAT(MIN(event_date), '%Y-%m') AS cohort, MIN(event_date) AS first_d FROM events GROUP BY user_id) "
             "SELECT c.cohort, TIMESTAMPDIFF(MONTH, DATE_FORMAT(c.first_d, '%Y-%m-01'), DATE_FORMAT(e.event_date, '%Y-%m-01')) AS m, COUNT(DISTINCT e.user_id) FROM c JOIN events e USING (user_id) GROUP BY c.cohort, m ORDER BY c.cohort, m",
             [("2024-01", 0, 3), ("2024-01", 1, 2), ("2024-02", 0, 1), ("2024-02", 1, 1), ("2024-04", 0, 1)])
    q.expect("WITH f AS (SELECT user_id, MIN(event_date) d0 FROM events GROUP BY user_id) "
             "SELECT ROUND(COUNT(DISTINCT e.user_id) / COUNT(DISTINCT f.user_id), 2) AS d1 FROM f LEFT JOIN events e ON e.user_id = f.user_id AND e.event_date = DATE_ADD(f.d0, INTERVAL 1 DAY)",
             [(0.8,)])
    q.expect("WITH f AS (SELECT user_id, MIN(event_date) d0 FROM events GROUP BY user_id) "
             "SELECT f.user_id, MAX(DATEDIFF(e.event_date, f.d0)), SUM(DATEDIFF(e.event_date, f.d0) BETWEEN 1 AND 7) FROM f JOIN events e ON e.user_id = f.user_id GROUP BY f.user_id ORDER BY 1",
             [(1, 4, 5), (2, 31, 1), (3, 1, 1), (4, 1, 1), (6, 0, 0)])
    q.expect("SELECT u.user_id, DATEDIFF(MIN(t.created_at), u.signup_date) AS days_to_first FROM users u JOIN transactions t USING (user_id) GROUP BY u.user_id, u.signup_date ORDER BY u.user_id",
             [(1, 0), (2, 31), (3, 29), (4, 1), (6, 30), (7, 2)])
    q.expect("SELECT u.user_id, TIMESTAMPDIFF(DAY, u.signup_date, MIN(t.created_at)) FROM users u JOIN transactions t USING (user_id) GROUP BY 1, u.signup_date ORDER BY 1",
             [(1, 0), (2, 31), (3, 29), (4, 1), (6, 30), (7, 2)])
    # funnel
    q.oracle("WITH f AS (SELECT user_id, MAX(event_type='login') AS l, MAX(event_type='purchase') AS p FROM events GROUP BY user_id) SELECT COUNT(*), SUM(l), SUM(p), SUM(l AND p), ROUND(SUM(l AND p) / SUM(l), 3) FROM f",
             "WITH f AS (SELECT user_id, MAX(event_type='login') AS l, MAX(event_type='purchase') AS p FROM events GROUP BY user_id) SELECT COUNT(*), SUM(l), SUM(p), SUM(l AND p), ROUND(SUM(l AND p) * 1.0 / SUM(l), 3) FROM f")
    q.oracle("SELECT 'signup' step, COUNT(*) n FROM users UNION ALL SELECT 'active', COUNT(DISTINCT user_id) FROM events UNION ALL SELECT 'paid', COUNT(DISTINCT user_id) FROM transactions WHERE status='paid' ORDER BY n DESC")
    # MoM growth
    q.expect("WITH m AS (SELECT DATE_FORMAT(created_at, '%Y-%m') AS month, SUM(amount) AS rev FROM transactions WHERE status='paid' AND created_at < '2024-06-01' GROUP BY month) "
             "SELECT month, rev, LAG(rev) OVER (ORDER BY month) AS prev, ROUND((rev - LAG(rev) OVER (ORDER BY month)) / LAG(rev) OVER (ORDER BY month) * 100, 2) AS growth FROM m ORDER BY month",
             [("2024-01", 150.5, None, None), ("2024-02", 200, 150.5, 32.89), ("2024-03", 400.25, 200, 100.13), ("2024-04", 75, 400.25, -81.26), ("2024-05", 5, 75, -93.33)])
    q.expect("SELECT DATE_FORMAT(created_at, '%Y-%m') AS month, SUM(amount) AS rev, SUM(SUM(amount)) OVER (ORDER BY DATE_FORMAT(created_at, '%Y-%m')) AS run FROM transactions WHERE created_at < '2024-04-01' GROUP BY month ORDER BY month",
             [("2024-01", 150.5, 150.5), ("2024-02", 260.5, 411), ("2024-03", 400.25, 811.25)])
    q.expect("SELECT DATE_FORMAT(created_at, '%Y-%m') AS month, ROUND(100 * (SUM(amount) / LAG(SUM(amount)) OVER (ORDER BY DATE_FORMAT(created_at, '%Y-%m')) - 1), 1) AS g FROM transactions WHERE created_at < '2024-04-01' GROUP BY month ORDER BY month",
             [("2024-01", None), ("2024-02", 73.1), ("2024-03", 53.6)])
    q.expect("SELECT EXTRACT(YEAR_MONTH FROM created_at) ym, COUNT(*) FROM transactions WHERE created_at < '2024-03-01' GROUP BY ym ORDER BY ym", [(202401, 2), (202402, 3)])
    q.expect("SELECT LAST_DAY(created_at) AS me, SUM(amount) FROM transactions WHERE created_at < '2024-03-01' GROUP BY me ORDER BY me", [("2024-01-31", 150.5), ("2024-02-29", 260.5)])
    q.expect("SELECT DATE_FORMAT(MIN(created_at), '%x-%v'), YEARWEEK(MIN(created_at), 1), WEEKDAY(MIN(created_at)), DAYOFWEEK(MIN(created_at)), DAYNAME(MIN(created_at)) FROM transactions",
             [("2024-01", 202401, 0, 2, "Monday")])
    q.expect("SELECT WEEK('2024-01-01'), WEEK('2024-12-30'), WEEK('2024-01-07'), YEARWEEK('2024-12-30', 3)", [(0, 52, 1, 202501)])
    q.expect("SELECT DAYNAME(created_at) d, COUNT(*) FROM transactions WHERE user_id = 1 GROUP BY d ORDER BY FIELD(d, 'Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday')",
             [("Monday", 1), ("Wednesday", 1), ("Thursday", 1)])
    q.expect("SELECT tx_id FROM transactions WHERE created_at BETWEEN '2024-01-01' AND '2024-01-31' ORDER BY 1", [(1,)])
    q.expect("SELECT tx_id FROM transactions WHERE DATE(created_at) BETWEEN '2024-01-01' AND '2024-01-31' ORDER BY 1", [(1,), (2,)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE created_at >= DATE_SUB('2024-03-31', INTERVAL 1 MONTH) AND created_at < '2024-03-31' + INTERVAL 1 DAY", [(4,)])
    # running total / moving avg
    q.oracle("SELECT user_id, created_at, SUM(amount) OVER (PARTITION BY user_id ORDER BY created_at) FROM transactions WHERE status='paid' ORDER BY user_id, created_at")
    q.oracle("WITH d AS (SELECT event_date, COUNT(DISTINCT user_id) dau FROM events GROUP BY event_date) SELECT event_date, dau, ROUND(AVG(dau) OVER (ORDER BY event_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 2) FROM d ORDER BY event_date")
    # top-N per group
    q.oracle("SELECT category, tx_id, amount FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY category ORDER BY amount DESC, tx_id) rn FROM transactions) x WHERE rn <= 2 ORDER BY category, rn")
    q.oracle("WITH r AS (SELECT user_id, category, SUM(amount) s, DENSE_RANK() OVER (PARTITION BY user_id ORDER BY SUM(amount) DESC) dr FROM transactions GROUP BY user_id, category) SELECT user_id, category, s FROM r WHERE dr = 1 ORDER BY user_id, category")
    q.oracle("SELECT t.user_id, t.tx_id FROM transactions t WHERE (SELECT COUNT(*) FROM transactions x WHERE x.user_id = t.user_id AND x.amount > t.amount) < 2 ORDER BY 1, 2")
    q.oracle("SELECT MAX(amount) FROM transactions WHERE amount < (SELECT MAX(amount) FROM transactions)")
    q.oracle("SELECT DISTINCT amount FROM transactions ORDER BY amount DESC LIMIT 1 OFFSET 2")
    # median
    q.oracle("WITH r AS (SELECT amount, ROW_NUMBER() OVER (ORDER BY amount) rn, COUNT(*) OVER () c FROM transactions WHERE amount IS NOT NULL) SELECT AVG(amount) FROM r WHERE rn IN (FLOOR((c+1)/2), CEIL((c+1)/2))",
             "WITH r AS (SELECT amount, ROW_NUMBER() OVER (ORDER BY amount) rn, COUNT(*) OVER () c FROM transactions WHERE amount IS NOT NULL) SELECT AVG(amount) FROM r WHERE rn IN ((c+1)/2, (c+2)/2)")
    q.expect("WITH r AS (SELECT user_id, amount, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY amount) rn, COUNT(*) OVER (PARTITION BY user_id) c FROM transactions WHERE amount IS NOT NULL AND user_id IN (1,3)) "
             "SELECT user_id, ROUND(AVG(amount), 3) FROM r WHERE rn BETWEEN c / 2 AND c / 2 + 1 GROUP BY user_id ORDER BY user_id",
             [(1, 50.5), (3, 155.125)])
    # percent of total
    q.oracle("SELECT category, ROUND(SUM(amount) * 100 / (SELECT SUM(amount) FROM transactions), 2) AS pct FROM transactions GROUP BY category ORDER BY pct DESC, category")
    q.oracle("WITH t AS (SELECT SUM(amount) total FROM transactions) SELECT category, ROUND(SUM(amount) / total * 100, 1) FROM transactions CROSS JOIN t GROUP BY category, total ORDER BY category")
    q.oracle("SELECT category, ROUND(SUM(amount) / MAX(t.total) * 100, 1) FROM transactions, (SELECT SUM(amount) total FROM transactions) t GROUP BY category ORDER BY category")
    # gaps and islands
    q.expect("WITH d AS (SELECT DISTINCT user_id, event_date FROM events WHERE event_type='login'), g AS (SELECT user_id, event_date, DATE_SUB(event_date, INTERVAL ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY event_date) DAY) AS grp FROM d) "
             "SELECT user_id, DATE_FORMAT(MIN(event_date), '%m-%d'), COUNT(*) AS streak FROM g GROUP BY user_id, grp ORDER BY user_id, MIN(event_date)",
             [(1, "01-01", 3), (1, "01-05", 1), (2, "01-15", 2), (2, "02-15", 1), (3, "02-01", 1), (4, "02-29", 2)])
    q.expect("WITH d AS (SELECT DISTINCT user_id, event_date FROM events WHERE event_type='login'), g AS (SELECT *, DATEDIFF(event_date, '2024-01-01') - DENSE_RANK() OVER (PARTITION BY user_id ORDER BY event_date) AS grp FROM d), s AS (SELECT user_id, grp, COUNT(*) n FROM g GROUP BY user_id, grp) "
             "SELECT user_id, MAX(n) FROM s GROUP BY user_id ORDER BY user_id", [(1, 3), (2, 2), (3, 1), (4, 2)])
    q.expect("WITH d AS (SELECT DISTINCT user_id, event_date FROM events), g AS (SELECT *, event_date - INTERVAL ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY event_date) DAY grp FROM d) SELECT user_id, COUNT(*) n FROM g GROUP BY user_id, grp HAVING n >= 3", [(1, 3)])
    # sessionization
    q.expect("WITH x AS (SELECT event_id, user_id, event_date, CASE WHEN DATEDIFF(event_date, LAG(event_date) OVER w) <= 1 THEN 0 ELSE 1 END AS is_new FROM events WHERE user_id IN (1,2) WINDOW w AS (PARTITION BY user_id ORDER BY event_date, event_id)) "
             "SELECT event_id, SUM(is_new) OVER (PARTITION BY user_id ORDER BY event_date, event_id) FROM x ORDER BY event_id",
             [(1, 1), (2, 1), (3, 1), (4, 1), (5, 2), (6, 1), (7, 1), (8, 2), (14, 2)])
    q.expect("SELECT tx_id, TIMESTAMPDIFF(HOUR, LAG(created_at) OVER (ORDER BY created_at), created_at), TIMESTAMPDIFF(MINUTE, LAG(created_at) OVER (ORDER BY created_at), created_at) FROM transactions WHERE user_id = 1 ORDER BY tx_id",
             [(1, None, None), (2, 743, 44639), (3, 0, 0)])
    q.expect("SELECT tx_id, UNIX_TIMESTAMP(created_at) - UNIX_TIMESTAMP(LAG(created_at) OVER (ORDER BY created_at)) FROM transactions WHERE user_id = 1 ORDER BY tx_id",
             [(1, None), (2, 2678399), (3, 1)])
    q.expect("SELECT tx_id, IF(TIMESTAMPDIFF(SECOND, LAG(created_at, 1, created_at) OVER (ORDER BY created_at), created_at) > 1800, 1, 0) FROM transactions WHERE user_id = 1 ORDER BY tx_id",
             [(1, 0), (2, 1), (3, 0)])
    q.expect("SELECT user_id, DATEDIFF(MAX(event_date), MIN(event_date)) / NULLIF(COUNT(DISTINCT event_date) - 1, 0) AS gap FROM events GROUP BY user_id ORDER BY user_id",
             [(1, 1.3333), (2, 15.5), (3, 1), (4, 1), (6, None)])
    # misc analyst idioms
    q.oracle("SELECT user_id, SUM(CASE WHEN category='food' THEN amount ELSE 0 END) food, SUM(CASE WHEN category='books' THEN amount END) books, COUNT(CASE WHEN category='toys' THEN 1 END) toys FROM transactions GROUP BY user_id ORDER BY user_id")
    q.expect("SELECT user_id, SUM(IF(category='food', amount, NULL)), IFNULL(MAX(IF(category='books', amount, NULL)), 0) FROM transactions WHERE user_id IN (1,2) GROUP BY user_id ORDER BY user_id",
             [(1, 150.5, 0), (2, None, 200)])
    q.expect("SELECT name, CASE WHEN total IS NULL THEN 'none' WHEN total > 200 THEN 'vip' ELSE 'std' END FROM users u LEFT JOIN (SELECT user_id, SUM(amount) total FROM transactions GROUP BY user_id) s USING (user_id) WHERE user_id IN (1,2,5) ORDER BY user_id",
             [("Alice", "vip"), ("bob", "std"), ("Eve", "none")])
    q.expect("SELECT COUNT(*) FROM users WHERE name LIKE 'a%'", [(1,)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE status IN ('paid') AND category <> 'FOOD'", [(5,)])
    q.expect("SELECT SUM(CASE status WHEN 'paid' THEN 1 ELSE 0 END) FROM transactions", [(9,)])
    q.expect("SELECT SUM(IF(status = 'PAID', 1, 0)), SUM(status != 'paid') FROM transactions", [(9, 3)])
    q.expect("SELECT COUNT(*) FROM transactions t JOIN (SELECT 'Paid' AS s) x ON t.status = x.s", [(9,)])
    q.expect("WITH p AS (SELECT status, COUNT(*) n FROM transactions GROUP BY status) SELECT n FROM p WHERE status = 'PAID'", [(9,)])
    q.expect("SELECT FIELD(status, 'paid', 'failed') f, COUNT(*) FROM transactions GROUP BY f ORDER BY f", [(0, 1), (1, 9), (2, 2)])
    q.expect("SELECT COUNT(DISTINCT user_id, status) FROM transactions", [(9,)])
    q.expect("SELECT ROUND(STDDEV(amount), 4), ROUND(VARIANCE(amount), 4), ROUND(STDDEV_SAMP(amount), 4) FROM transactions WHERE user_id = 1", [(23.3345, 544.5, 28.5788)])
    q.expect("SELECT BIT_OR(user_id), ANY_VALUE(name) IS NOT NULL FROM users", [(7, 1)])


def extras(q):
    # a derived table / CTE / CREATE .. AS SELECT may not repeat a column name (MySQL 1060)
    q.expect_error("SELECT * FROM (SELECT u.user_id, t.user_id FROM users u JOIN transactions t ON u.user_id = t.user_id) d")
    q.expect_error("WITH x AS (SELECT 1 AS a, 2 AS A) SELECT * FROM x")
    q.expect_error("SELECT * FROM (SELECT 1 AS a, 2 AS b) t (x, x)")
    q.expect_error("SELECT COUNT(*) FROM (SELECT status, status FROM transactions) d")
    q.expect("SELECT * FROM (SELECT 1 AS a, 2 AS a) t (x, y)", [(1, 2)])
    q.expect("WITH x (p, q) AS (SELECT 1 AS a, 2 AS a) SELECT * FROM x", [(1, 2)])
    q.expect("SELECT * FROM (SELECT u.user_id, t.user_id AS tx_user FROM users u JOIN transactions t ON u.user_id = t.user_id) d ORDER BY tx_user LIMIT 1",
             [(1, 1)])
    q.expect("SELECT COUNT(*) FROM users WHERE (user_id, user_id) IN (SELECT user_id, user_id FROM transactions)", [(6,)])
    # ROUND of an exact-decimal quotient / AVG: MySQL rounds half away from zero
    q.expect("SELECT ROUND(10 / 4), ROUND(5 / 8, 2), ROUND(100 * 1 / 32, 2), ROUND(1005 / 1000, 2)", [(3, 0.63, 3.13, 1.01)])
    q.expect("SELECT ROUND(AVG(user_id)) FROM users WHERE user_id IN (2, 3)", [(3,)])
    q.expect("SELECT ROUND(COUNT(*) / 8) FROM transactions WHERE tx_id <= 4", [(1,)])
    q.expect("SELECT ROUND(AVG(amount), 2) FROM transactions WHERE user_id = 3", [(155.13,)])
    q.expect("SELECT ROUND(SUM(amount) / COUNT(*), 2) FROM transactions WHERE user_id = 3", [(155.13,)])
    q.expect("SELECT CAST(AVG(amount) AS DECIMAL(10,2)), FORMAT(AVG(amount), 2) FROM transactions WHERE user_id = 3", [(155.13, "155.13")])
    # trailing zeros of ROUND(x, 2) when turned into text
    q.expect("SELECT CONCAT(ROUND(100 * 2 / 5, 2), '%')", [("40.00%",)])
    q.expect("SELECT CONCAT(ROUND(AVG(amount), 2), ' avg') FROM transactions", [("90.20 avg",)])
    # NULL in GREATEST / LEAST
    q.expect("SELECT GREATEST(1, NULL), LEAST(NULL, 2)", [(None, None)])
    q.expect("SELECT GREATEST(SUM(amount), 0) FROM transactions WHERE tx_id = 999", [(None,)])
    q.expect("SELECT user_id, LEAST(referrer_id, 2) FROM users WHERE user_id <= 2 ORDER BY 1", [(1, None), (2, 1)])
    # DATE / DATETIME compared with a string built by a function
    q.expect("SELECT COUNT(*) FROM users WHERE signup_date >= DATE_FORMAT('2024-03-15', '%Y-%m-01')", [(3,)])
    q.expect("SELECT COUNT(*) FROM transactions WHERE created_at >= DATE_FORMAT('2024-03-15', '%Y-%m-01')", [(7,)])
    q.expect("SELECT COUNT(*) FROM users WHERE signup_date BETWEEN DATE_FORMAT('2024-03-15', '%Y-%m-01') AND LAST_DAY('2024-03-15')", [(2,)])
    # DATE - DATE is numeric YYYYMMDD arithmetic in MySQL
    q.expect_error("SELECT DATE('2024-03-01') - DATE('2024-02-28')")  # MySQL: 73, a trap; refused on purpose
    # mixed-type conditional results
    q.expect("SELECT IFNULL(user_id, 'TOTAL') g, COUNT(*) FROM transactions WHERE user_id IN (1,2) GROUP BY user_id WITH ROLLUP",
             [("1", 3), ("2", 2), ("TOTAL", 5)])
    q.expect("SELECT IFNULL(LAG(amount) OVER (ORDER BY tx_id), 'n/a') FROM transactions WHERE tx_id <= 2 ORDER BY tx_id", [("n/a",), ("100.00",)])
    q.expect("SELECT IF(COUNT(*) > 100, 'many', COUNT(*)) FROM users", [("7",)])
    q.expect_ok("SELECT IFNULL(country, 0) FROM users")
    # syntax
    q.expect("SELECT category, COUNT(*) FROM transactions WHERE category IS NOT NULL GROUP BY category WITH ROLLUP UNION ALL SELECT 'x', 1",
             [("books", 3), ("food", 5), ("toys", 3), (None, 11), ("x", 1)], ordered=False)
    q.expect("SELECT COUNT(*) FROM pk_users FORCE INDEX (PRIMARY) WHERE user_id = 1", [(1,)])
    q.expect("SELECT * FROM (VALUES ROW(1), ROW(2)) AS v(a) ORDER BY a", [(1,), (2,)])
    # things real MySQL 8 rejects
    q.expect_error("SELECT user_id, COUNT(*) AS rank FROM events GROUP BY user_id")
    q.expect_error("SELECT user_id, amount * 2 AS d, d + 1 FROM transactions")
    q.expect_error("SELECT user_id, SUM(amount) total, total / SUM(total) OVER () FROM transactions GROUP BY user_id")
    q.expect_error("SELECT user_id, SUM(amount) s, RANK() OVER (ORDER BY s DESC) FROM transactions GROUP BY user_id")
    q.expect_error("SELECT MEDIAN(amount) FROM transactions")
    q.expect_error("SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY amount) FROM transactions")
    q.expect_error("SELECT COUNT(*) FILTER (WHERE status = 'paid') FROM transactions")
    q.expect_error("SELECT STRING_AGG(name, ',') FROM users")
    q.expect_error("SELECT COUNT_IF(status = 'paid') FROM transactions")
    q.expect_error("SELECT DATE_TRUNC('month', created_at) FROM transactions")
    q.expect_error("SELECT user_id, COUNT(*) FROM transactions GROUP BY ALL")
    q.expect_error("SELECT amount::INT FROM transactions")
    q.expect_error("SELECT name, FROM users")


def run(q):
    if os.environ.get("QA_TRACE"):
        original = q.run_sql

        def traced(sql):
            print("RUN", sql, flush=True)
            return original(sql)

        q.run_sql = traced
    for section in (joins, ctes_and_subqueries, windows, setops, grouping, kpis, extras):
        print("section", section.__name__, flush=True)
        section(q)
        print("  checks so far", q.total, "failures", len(q.failures), flush=True)


main(run)
