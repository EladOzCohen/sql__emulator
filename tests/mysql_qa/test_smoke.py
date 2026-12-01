"""First probes of the things a data analyst writes all day."""

from harness import main


def run(q):
    q.oracle("SELECT u.user_id, COUNT(t.tx_id) c, SUM(t.amount) s FROM users u "
             "LEFT JOIN transactions t ON u.user_id = t.user_id GROUP BY u.user_id ORDER BY u.user_id")
    q.oracle("SELECT status, COUNT(*) FROM transactions GROUP BY status ORDER BY COUNT(*) DESC, status",
             ordered=False) if False else None
    q.expect("SELECT SUM(status = 'paid'), COUNT(*) FROM transactions", [(9, 12)])
    q.expect("SELECT ROUND(100 * SUM(status = 'paid') / COUNT(*), 2) FROM transactions", [(75.0,)])
    q.expect("SELECT AVG(status = 'failed') FROM transactions", [(0.1667,)])
    q.expect("SELECT SUM(IF(status='paid', amount, 0)) FROM transactions", [(930.75,)])
    q.expect("SELECT COUNT(IF(status='paid', 1, NULL)) FROM transactions", [(9,)])
    q.expect_ok("SELECT COUNT(*) AS share FROM users")
    q.expect_ok("SELECT COUNT(*) AS 'Total Users' FROM users")
    q.expect("SELECT \"abc\"", [("abc",)])
    q.expect_ok("SELECT DATE_FORMAT(created_at, '%Y-%m') AS month, SUM(amount) FROM transactions GROUP BY month ORDER BY month")
    q.expect_ok("SELECT DATE_FORMAT(created_at, '%Y-%m'), SUM(amount) FROM transactions "
                "GROUP BY DATE_FORMAT(created_at, '%Y-%m') ORDER BY 1")
    q.expect_ok("SELECT YEAR(created_at) y, MONTH(created_at) m, COUNT(*) FROM transactions GROUP BY y, m "
                "HAVING COUNT(*) > 1 ORDER BY y, m")
    q.expect_ok("SELECT user_id, SUM(amount) AS total FROM transactions GROUP BY user_id HAVING total > 100")
    q.expect_ok("# monthly KPI - user's comment\nSELECT 1")
    q.expect_ok("WITH RECURSIVE d AS (SELECT DATE('2024-01-01') AS day UNION ALL "
                "SELECT day + INTERVAL 1 DAY FROM d WHERE day < '2024-01-05') SELECT * FROM d")
    q.expect_ok("SELECT user_id, SUM(amount) OVER w, RANK() OVER w FROM transactions "
                "WINDOW w AS (PARTITION BY user_id ORDER BY created_at)")
    q.expect_error("SELECT user_id + 1 AS nxt FROM users WHERE nxt > 3")
    q.expect_error("SELECT name, COUNT(*) FROM users GROUP BY country")
    q.expect_error("SELECT * FROM no_such_table")
    q.expect("SELECT COUNT(DISTINCT status) FROM transactions", [(3,)])
    q.expect("SELECT COUNT(*) FROM (SELECT status FROM transactions GROUP BY status) x", [(3,)])


main(run)
