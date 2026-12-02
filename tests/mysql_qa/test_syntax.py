"""Syntax acceptance / rejection in MySQL mode, plus the IDE statement splitter."""

from harness import main

from sqlpad import render


def split(q, script, want):
    """The IDE splitter must cut `script` into exactly `want`."""
    q.total += 1
    got = render.split_statements(script)
    if got != want:
        q._fail("SPLIT", repr(script), f"got  {got!r}\n      want {want!r}")


def script(q, text, last_rows):
    """Split like the IDE does, run every piece, compare the last result."""
    q.total += 1
    res = None
    for stmt in render.split_statements(text):
        res = q.run_sql(stmt)
        if not res.ok:
            q._fail("SCRIPT-ERROR", repr(text), f"piece {stmt!r}: {res.error}".replace("\n", " "), res)
            return
    q._compare(repr(text), res, last_rows, True)


def quoting(q):
    q.expect("SELECT `user_id` FROM `users` WHERE `user_id` = 1", [(1,)])
    q.expect("SELECT user_id AS `my id` FROM users WHERE user_id = 1", [(1,)])
    q.expect("SELECT `my id` FROM (SELECT 1 AS `my id`) `my table`", [(1,)])
    q.expect("SELECT `u`.`name` FROM `users` AS `u` WHERE `u`.`user_id` = 1", [("Alice",)])
    q.expect("SELECT 1 AS `a-b.c`", [(1,)])
    q.expect("SELECT 1 AS `a``b`", [(1,)])
    q.expect("SELECT 1 AS `he said \"hi\"`", [(1,)])
    q.expect('SELECT name FROM users WHERE name = "Alice"', [("Alice",)])
    q.expect('SELECT "it\'s"', [("it's",)])
    q.expect("SELECT 'say \"hi\"'", [('say "hi"',)])
    q.expect('SELECT "a""b"', [('a"b',)])
    q.expect("SELECT 'it''s'", [("it's",)])
    q.expect("SELECT 'it\\'s'", [("it's",)])
    q.expect('SELECT "say \\"hi\\""', [('say "hi"',)])
    q.expect("SELECT 'a\\\\b'", [("a\\b",)])
    q.expect("SELECT LENGTH('a\\nb')", [(3,)])
    q.expect("SELECT 'a' 'b'", [("ab",)])
    q.expect_ok("SELECT user_id AS 'the id' FROM users")
    q.expect_ok('SELECT user_id AS "the id" FROM users')
    q.expect_ok("SELECT user_id 'the id' FROM users")
    q.expect_ok('SELECT user_id "the id" FROM users')
    q.expect_ok("SELECT COUNT(*) 'n' FROM users")
    q.expect_ok("SELECT COUNT(*) \"n\" FROM users")
    q.expect("SELECT user_id AS 'uid' FROM users ORDER BY uid LIMIT 1", [(1,)])
    q.expect("SELECT x.`total sum` FROM (SELECT SUM(user_id) AS 'total sum' FROM users) x", [(28,)])
    q.expect("SELECT _utf8mb4'abc'", [("abc",)])
    q.expect("SELECT N'abc'", [("abc",)])


def identifiers(q):
    q.expect("SELECT USER_ID FROM USERS WHERE User_Id = 1", [(1,)])
    q.expect("SELECT U.NAME FROM users u WHERE u.user_id = 1", [("Alice",)])
    q.expect("SELECT `NAME` FROM `Users` WHERE `USER_ID` = 1", [("Alice",)])
    q.expect("SELECT user_id AS MyCol FROM users ORDER BY mycol LIMIT 1", [(1,)])
    q.expect("WITH Cte AS (SELECT 1 AS Val) SELECT val FROM cte", [(1,)])
    q.expect("select Count(*) from users", [(7,)])
    q.expect("SELECT COUNT (*) FROM users", [(7,)]) if False else None  # IGNORE_SPACE dependent


WORDS = ("date time timestamp year month day hour quarter week status type name value level count sum "
         "user data text comment action position offset first last end begin language share view "
         "temporary any some do format mode no open close source target public current role names "
         "result number rank_ new next prev work zone domain checkpoint summary pivot unpivot lambda "
         "sample describe_ show_ anti semi asof positional map struct isnull notnull freeze verbose "
         "authorization binary_ concurrently collation_ tablesample overlaps similar initially "
         "deferrable placing variadic only returning ilike offset symmetric asymmetric "
         "array do analyse").split()
# DuckDB-ish words that are non-reserved (or not keywords at all) in MySQL 8
WORDS = [w for w in dict.fromkeys(WORDS) if not w.endswith("_")]


def words(q):
    for w in WORDS:
        q.expect(f"SELECT user_id AS {w} FROM users WHERE user_id = 1", [(1,)])
    for w in "date year month status type value level count user rank_ offset first end position pivot anti semi sample".split():
        if w.endswith("_"):
            continue
        q.expect(f"WITH {w} AS (SELECT 1 AS x) SELECT x FROM {w}", [(1,)])
        q.expect(f"SELECT {w} FROM (SELECT 1 AS {w}) t", [(1,)])
    for w in "do anti semi asof pivot sample offset".split():
        q.expect(f"SELECT {w}.user_id FROM users {w} WHERE {w}.user_id = 1", [(1,)])
    for w in "total day_ month year".split():
        q.expect_ok(f"SELECT user_id {w} FROM users")


def operators(q):
    q.expect("SELECT NULL <=> NULL, 1 <=> NULL, 1 <=> 1", [(1, 0, 1)])
    q.expect("SELECT COUNT(*) FROM users WHERE referrer_id <=> NULL", [(2,)])
    q.expect("SELECT COUNT(*) FROM users WHERE NOT (referrer_id <=> 1)", [(5,)])
    q.expect("SELECT 1 != 2, 1 <> 1", [(1, 0)])
    q.expect("SELECT 1 && 0, 1 && 1", [(0, 1)])
    q.expect("SELECT 1 || 0, 0 || 0", [(1, 0)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id = 1 || user_id = 2", [(2,)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id > 1 && user_id < 4", [(2,)])
    q.expect("SELECT !1, !0", [(0, 1)])
    q.expect("SELECT COUNT(*) FROM users WHERE !(user_id = 1)", [(6,)])
    q.expect("SELECT 1 XOR 0, 1 XOR 1", [(1, 0)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id < 3 XOR user_id < 2", [(1,)])
    q.expect("SELECT NOT 0, 1 AND NULL, 1 OR NULL", [(1, None, 1)])
    q.expect("SELECT COUNT(*) FROM users WHERE name NOT LIKE 'a%'", [(6,)])
    q.expect("SELECT COUNT(*) FROM users WHERE name LIKE 'A%'", [(1,)])
    q.expect("SELECT COUNT(*) FROM users WHERE name REGEXP '^a'", [(1,)])
    q.expect("SELECT COUNT(*) FROM users WHERE name RLIKE 'ob$'", [(1,)])
    q.expect("SELECT COUNT(*) FROM users WHERE name NOT REGEXP 'a'", [(4,)])
    q.expect("SELECT COUNT(*) FROM users WHERE name NOT RLIKE 'a'", [(4,)])
    q.expect("SELECT REGEXP_LIKE('Abc', '^a')", [(1,)])
    q.expect("SELECT (1=1) IS TRUE, NULL IS TRUE, NULL IS NOT TRUE, 0 IS FALSE, NULL IS UNKNOWN",
             [(1, 0, 1, 1, 1)])
    q.expect("SELECT 5 IS TRUE", [(1,)])
    q.expect("SELECT 7 DIV 2, 7 MOD 2, 7 % 2", [(3, 1, 1)])
    q.expect("SELECT -7 DIV 2", [(-3,)])
    q.expect("SELECT 7 / 2", [(3.5,)])
    q.expect("SELECT 1 / 0", [(None,)])
    q.expect("SELECT MOD(5, 0)", [(None,)])
    q.expect("SELECT 5 & 3, 5 | 3, 5 ^ 3, 1 << 3, 16 >> 2", [(1, 7, 6, 8, 4)])
    q.expect("SELECT 2 BETWEEN 1 AND 3, 2 NOT BETWEEN 1 AND 3", [(1, 0)])
    q.expect("SELECT 'abc' = 'ABC'", [(1,)])
    q.expect("SELECT COUNT(*) FROM users WHERE name IN ('ALICE', 'BOB')", [(2,)])
    q.expect("SELECT COUNT(*) FROM users WHERE (user_id, country) IN ((1, 'IL'), (3, 'US'))", [(2,)])
    q.expect("SELECT 'a_b' LIKE 'a\\_b', 'axb' LIKE 'a\\_b'", [(1, 0)])
    q.expect("SELECT '50%' LIKE '50!%' ESCAPE '!'", [(1,)])
    q.expect("SELECT BINARY 'a' = 'A'", [(0,)])
    q.expect("SELECT 'a' = 'A' COLLATE utf8mb4_bin", [(0,)])


def clauses(q):
    q.expect("SELECT COUNT(*) FROM users u INNER JOIN events e ON u.user_id = e.user_id", [(14,)])
    q.expect("SELECT COUNT(*) FROM users u JOIN events e USING (user_id)", [(14,)])
    q.expect("SELECT COUNT(*) FROM users u LEFT OUTER JOIN events e ON u.user_id = e.user_id", [(16,)])
    q.expect("SELECT COUNT(*) FROM events e RIGHT OUTER JOIN users u ON u.user_id = e.user_id", [(16,)])
    q.expect("SELECT COUNT(*) FROM users CROSS JOIN events", [(98,)])
    q.expect("SELECT COUNT(*) FROM users u CROSS JOIN events e ON u.user_id = e.user_id", [(14,)])
    q.expect("SELECT COUNT(*) FROM users u JOIN events e", [(98,)])
    q.expect("SELECT COUNT(*) FROM users, events", [(98,)])
    q.expect("SELECT COUNT(*) FROM users NATURAL JOIN events", [(14,)])
    q.expect("SELECT COUNT(*) FROM users u STRAIGHT_JOIN events e ON u.user_id = e.user_id", [(14,)])
    q.expect("SELECT STRAIGHT_JOIN COUNT(*) FROM users", [(7,)])
    q.expect("SELECT COUNT(*) FROM users USE INDEX (PRIMARY)", [(7,)])
    q.expect("SELECT COUNT(*) FROM users u FORCE INDEX (idx_a) WHERE user_id > 0", [(7,)])
    q.expect("SELECT COUNT(*) FROM users u IGNORE INDEX (idx_a, idx_b)", [(7,)])
    q.expect("SELECT SQL_NO_CACHE COUNT(*) FROM users", [(7,)])
    q.expect("SELECT HIGH_PRIORITY COUNT(*) FROM users", [(7,)])
    q.expect("SELECT SQL_CALC_FOUND_ROWS user_id FROM users ORDER BY 1 LIMIT 1", [(1,)])
    q.expect("SELECT SQL_SMALL_RESULT DISTINCT country FROM users WHERE country = 'DE'", [("DE",)])
    q.expect("SELECT ALL user_id FROM users WHERE user_id = 1", [(1,)])
    q.expect("SELECT DISTINCTROW status FROM transactions WHERE status = 'failed'", [("failed",)])
    q.expect("SELECT /*+ MAX_EXECUTION_TIME(1000) */ COUNT(*) FROM users", [(7,)])
    q.expect("SELECT user_id FROM users ORDER BY user_id LIMIT 2", [(1,), (2,)])
    q.expect("SELECT user_id FROM users ORDER BY user_id LIMIT 2, 3", [(3,), (4,), (5,)])
    q.expect("SELECT user_id FROM users ORDER BY user_id LIMIT 3 OFFSET 2", [(3,), (4,), (5,)])
    q.expect("SELECT user_id FROM users ORDER BY user_id LIMIT 0", [])
    q.expect("SELECT user_id FROM users ORDER BY user_id LIMIT 5, 18446744073709551615", [(6,), (7,)])
    q.expect("(SELECT 1) UNION ALL (SELECT 2) ORDER BY 1", [(1,), (2,)])
    q.expect("(SELECT user_id FROM users ORDER BY user_id LIMIT 1) UNION (SELECT user_id FROM users "
             "ORDER BY user_id DESC LIMIT 1)", [(1,), (7,)], ordered=False)
    q.expect("SELECT 1 UNION DISTINCT SELECT 1", [(1,)])
    q.expect("SELECT 1 FROM DUAL", [(1,)])
    q.expect("SELECT 1 FROM DUAL WHERE 1 = 0", [])
    q.expect("SELECT user_id FROM users WHERE user_id = 1 FOR UPDATE", [(1,)])
    q.expect("SELECT user_id FROM users WHERE user_id = 1 FOR SHARE", [(1,)])
    q.expect("SELECT user_id FROM users WHERE user_id = 1 FOR UPDATE SKIP LOCKED", [(1,)])
    q.expect("SELECT user_id FROM users WHERE user_id = 1 LOCK IN SHARE MODE", [(1,)])
    q.expect_ok("SELECT country, COUNT(*) FROM users GROUP BY country WITH ROLLUP")
    q.expect_ok("SELECT country, COUNT(*) FROM users GROUP BY 1 ORDER BY COUNT(*) DESC")
    # `users` has no primary key, so MySQL 8 rejects these (ONLY_FULL_GROUP_BY; checked on
    # a real server). GROUP BY <primary key> is covered with pk_users in test_analytics.
    q.expect_error("SELECT user_id, name FROM users GROUP BY user_id ORDER BY user_id LIMIT 1")
    q.expect_error("SELECT u.name, COUNT(*) FROM users u JOIN events e ON e.user_id = u.user_id "
                   "GROUP BY u.user_id ORDER BY u.user_id LIMIT 1")
    # valid MySQL: POSITIONAL is read as the alias of users (then a plain cross join)
    q.expect("SELECT COUNT(*) FROM users POSITIONAL JOIN events", [(98,)])
    # text compared with a number: MySQL compares as DOUBLE ('abc' -> 0, '02134' -> 2134)
    q.expect("SELECT COUNT(*) FROM users WHERE name = 0", [(7,)])
    q.expect("SELECT COUNT(*) FROM users WHERE plan IN (0, 5)", [(6,)])
    q.expect("SELECT '02134' = 2134, '0.01' = 0, '10' > 9.5, 'abc' < 1, NULL = 0", [(1, 0, 1, 1, None)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id = 3 AND country <> 0", [(0,)])
    # deep QA against MySQL 8.0.46 (2026-12-02): every value below was checked on the server
    q.expect("SELECT '10' + '5', '5 apples' + 5, 'abc' + 1, '10' / '4', 1 + '1' * '2'", [(15, 10, 1, 2.5, 3)])
    q.expect("SELECT SUM(name), MAX(ABS(country)) FROM users WHERE user_id = 1", [(0, 0)])
    q.expect("SELECT 'a' || 'b', '1' || 0, '2' AND '3'", [(0, 1, 1)])
    q.expect("SELECT CONCAT(2/3, '|', 1.25/3, '|', 10/4, '|', (2/3)*100, '|', 2/3/3)",
             [("0.6667|0.416667|2.5000|66.6667|0.22222222",)])
    q.expect("SELECT CONCAT(AVG(user_id), '|', COUNT(*)/3) FROM users", [("4.0000|2.3333",)])
    q.expect("SELECT CONCAT('x', 1e0), CONCAT(CAST(0 AS DOUBLE), '!'), CONCAT(1e20, '')",
             [("x1", "0!", "1e20")])
    q.expect("SELECT DATE '2024-01-31' + INTERVAL 1 MONTH, TIMESTAMP '2024-01-31 10:00:00' - INTERVAL 1 DAY",
             [("2024-02-29", "2024-01-30 10:00:00")])
    q.expect("SELECT DATE('20240131'), DATE('2024-02-30'), CAST(20240131 AS DATE), CAST('20240131123456' AS DATETIME)",
             [("2024-01-31", None, "2024-01-31", "2024-01-31 12:34:56")])
    q.expect("SELECT CAST('12abc' AS SIGNED), CAST('abc' AS SIGNED), CAST('1.9' AS SIGNED), CAST(1.9 AS SIGNED), "
             "CAST('1.5x' AS DECIMAL(10,2)), CAST('1e2' AS DECIMAL(10,2)), CAST('9999999999' AS DECIMAL(5,0)), "
             "CAST(123456.7 AS DECIMAL(5,1))", [(12, 0, 1, 2, 1.5, 100, 99999, 9999.9)])
    q.expect("SELECT LEAST('a','B'), GREATEST('a','B'), LEAST('b','A','c'), 'a' = 'á'", [("a", "B", "A", 1)])
    q.expect("SELECT LPAD('abc', 5, ''), LPAD('Hello', 5, '')", [("", "Hello")])
    q.expect("SELECT 123456789 * 1000, 2147483647 + 1, ROUND(1234.567, -2)", [(123456789000, 2147483648, 1200)])
    q.expect("WITH RECURSIVE f(n, fact) AS (SELECT 1, 1 UNION ALL SELECT n + 1, fact * (n + 1) FROM f WHERE n < 15) "
             "SELECT MAX(fact) FROM f", [(1307674368000,)])
    q.expect_error("SELECT user_id * 2 AS d FROM users WHERE d > 4")
    q.expect("SELECT CAST(5 / 2 AS SIGNED), CAST(1/2 AS SIGNED), CAST(2.5e0 AS SIGNED), CAST(-2.5 AS SIGNED)",
             [(3, 1, 2, -3)])
    q.expect("SELECT TRUE + TRUE, 1 + TRUE, TRUE * 5, IF('a', 1, 2), IF('1', 1, 2)", [(2, 2, 5, 2, 1)])
    q.expect("SELECT CONCAT(AVG(amount) OVER (), '') FROM transactions WHERE tx_id = 1", [("100.000000",)])
    q.expect("SELECT COUNT(*) AS `rank`, 1 status, 2 AS name, 3 month FROM users", [(7, 1, 2, 3)])
    q.expect_error("SELECT COUNT(*) lines FROM users")
    q.expect_error("SELECT 1 AS rank")
    q.expect_error("SELECT 1 member")
    q.expect_error("WITH a AS (SELECT 1 n UNION ALL SELECT n + 1 FROM a WHERE n < 3) SELECT n FROM a")
    q.expect("WITH users AS (SELECT * FROM users WHERE country = 'il') SELECT COUNT(*) FROM users", [(3,)])
    q.expect_error("SELECT DISTINCT user_id FROM transactions ORDER BY created_at")
    q.expect("SELECT DISTINCT t.user_id AS u FROM transactions t WHERE t.user_id < 3 ORDER BY u", [(1,), (2,)])
    # MySQL error 1093: a subquery reading the table being changed (checked on 8.0.46)
    q.expect_error("DELETE FROM users WHERE user_id = (SELECT MAX(user_id) FROM users)")
    q.expect_error("UPDATE users SET plan = 'x' WHERE user_id IN (SELECT user_id FROM users WHERE user_id > 100)")
    q.expect_ok("UPDATE users SET plan = plan WHERE user_id IN (SELECT user_id FROM (SELECT user_id FROM users) x)")
    q.expect("SELECT user_id FROM users ORDER BY FIELD(user_id, 3, 1) DESC, user_id LIMIT 2", [(1,), (3,)])
    q.expect("SELECT referrer_id FROM users ORDER BY referrer_id LIMIT 1", [(None,)])
    q.expect("SELECT referrer_id FROM users ORDER BY referrer_id DESC LIMIT 1", [(3,)])
    q.expect("SELECT SUM(n) FROM (VALUES ROW(1), ROW(2)) AS v(n)", [(3,)])
    q.expect("WITH a(x) AS (SELECT 1), b AS (SELECT x + 1 AS y FROM a) SELECT y FROM b", [(2,)])
    q.expect("SELECT (SELECT COUNT(*) FROM events e WHERE e.user_id = u.user_id) FROM users u WHERE user_id = 1", [(6,)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id > ALL (SELECT 5)", [(2,)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id = ANY (SELECT user_id FROM events)", [(5,)])
    q.expect("TABLE users ORDER BY user_id LIMIT 0", [])
    q.expect_ok("SELECT u.*, 1 AS one FROM users u")
    q.expect_ok("SELECT SUM(amount) OVER (ORDER BY tx_id ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) FROM transactions")
    q.expect_ok("SELECT COUNT(*) OVER (ORDER BY created_at RANGE BETWEEN INTERVAL 7 DAY PRECEDING AND CURRENT ROW) FROM transactions")


def variables(q):
    q.expect_ok("SET @x = 5")
    q.expect("SELECT @x + 1", [(6,)])
    q.expect_ok("SET @a := 2, @b := 3")
    q.expect("SELECT @a * @b", [(6,)])
    q.expect_ok("SET @start = '2024-02-01'")
    q.expect("SELECT COUNT(*) FROM transactions WHERE created_at >= @start", [(10,)])
    q.expect_ok("SET @total := (SELECT COUNT(*) FROM users)")
    q.expect("SELECT @total", [(7,)])
    q.expect_ok("SELECT @n := 10")
    q.expect_ok("SELECT @rn := @rn + 1 FROM users, (SELECT @rn := 0) r")
    q.expect_ok("SET SESSION group_concat_max_len = 100000")
    q.expect_ok("SET sql_mode = ''")
    q.expect_ok("SET NAMES utf8mb4")
    q.expect_ok("SET FOREIGN_KEY_CHECKS = 0")


def ddl(q):
    ok = q.expect_ok
    ok("DROP TABLE IF EXISTS s1")
    ok("CREATE TABLE s1 (id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(50) NOT NULL, qty INT DEFAULT 5)")
    ok("INSERT INTO s1 (name) VALUES ('a'), ('b')")
    q.expect("SELECT id, name, qty FROM s1 ORDER BY id", [(1, "a", 5), (2, "b", 5)])
    ok("INSERT INTO s1 VALUES (NULL, 'c', 1)")
    ok("INSERT INTO s1 VALUES (DEFAULT, 'd', DEFAULT)")
    ok("INSERT s1 (name) VALUES ('e')")
    ok("INSERT INTO s1 SET name = 'f', qty = 2")
    ok("INSERT INTO s1 (name) VALUE ('g')")
    q.expect("SELECT COUNT(*), COUNT(DISTINCT id) FROM s1", [(7, 7)])
    ok("CREATE TABLE s2 (id INT PRIMARY KEY AUTO_INCREMENT, v INT)")
    ok("INSERT INTO s2 (id, v) VALUES (10, 1)")
    ok("INSERT INTO s2 (v) VALUES (2)")
    q.expect("SELECT id FROM s2 ORDER BY id", [(10,), (11,)])
    ok("CREATE TABLE s3 (id INT NOT NULL AUTO_INCREMENT, st ENUM('new','done') NOT NULL DEFAULT 'new', "
       "email VARCHAR(100), created TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (id), "
       "UNIQUE KEY uq_email (email), KEY idx_st (st)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
    ok("INSERT INTO s3 (email) VALUES ('a@x')")
    q.expect("SELECT st, created IS NOT NULL FROM s3", [("new", 1)])
    q.expect_error("INSERT INTO s3 (email) VALUES ('a@x')")
    q.expect_error("INSERT INTO s3 (email, st) VALUES ('b@x', 'bogus')")
    ok("CREATE TABLE s4 (id INT, s1_id INT, INDEX (s1_id), FOREIGN KEY (s1_id) REFERENCES s1(id) ON DELETE CASCADE)")
    ok("CREATE TABLE s5 (id INT UNSIGNED, a TINYINT(1), b BIGINT(20), c INT(11) ZEROFILL, d DOUBLE(10,2), "
       "e DATETIME(6), f TEXT, g LONGTEXT, h MEDIUMINT, i JSON, j BOOLEAN, k DECIMAL(10,2) UNSIGNED)")
    ok("CREATE TABLE s6 (id INT, name VARCHAR(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci COMMENT 'the name') "
       "COMMENT='people' COLLATE=utf8mb4_general_ci")
    ok("CREATE TABLE s7 (id INT, upd DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP)")
    ok("CREATE TABLE s8 (id INT, d DATE DEFAULT (CURRENT_DATE), n INT NULL DEFAULT NULL)")
    ok("CREATE TABLE `s 9` (`the id` INT, `order` INT) AUTO_INCREMENT=100")
    ok("CREATE TABLE IF NOT EXISTS s1 (id INT)")
    q.expect_error("CREATE TABLE s1 (id INT)")
    ok("CREATE TABLE s10 LIKE s1")
    ok("CREATE TABLE s11 AS SELECT user_id, name FROM users")
    ok("CREATE TABLE s12 SELECT user_id FROM users")
    ok("CREATE TEMPORARY TABLE tmp1 AS SELECT * FROM users WHERE country = 'IL'")
    q.expect("SELECT COUNT(*) FROM tmp1", [(3,)])
    ok("CREATE TEMPORARY TABLE IF NOT EXISTS tmp2 (id INT)")
    ok("DROP TEMPORARY TABLE IF EXISTS tmp2")

    ok("CREATE TABLE k (id INT PRIMARY KEY, name VARCHAR(20), n INT DEFAULT 0)")
    ok("INSERT INTO k VALUES (1,'a',1),(2,'b',2),(3,'c',3)")
    ok("INSERT INTO k (id, n) VALUES (1, 10) ON DUPLICATE KEY UPDATE n = n + VALUES(n)")
    q.expect("SELECT n, name FROM k WHERE id = 1", [(11, "a")])
    ok("INSERT INTO k (id, n) VALUES (2, 10) AS new ON DUPLICATE KEY UPDATE n = new.n")
    q.expect("SELECT n FROM k WHERE id = 2", [(10,)])
    ok("INSERT IGNORE INTO k (id, name) VALUES (1, 'zz')")
    q.expect("SELECT name FROM k WHERE id = 1", [("a",)])
    ok("REPLACE INTO k (id, name) VALUES (3, 'C')")
    q.expect("SELECT name, n FROM k WHERE id = 3", [("C", 0)])
    ok("INSERT INTO k (id, name) SELECT user_id + 100, name FROM users WHERE user_id < 3")
    q.expect("SELECT COUNT(*) FROM k", [(5,)])
    q.expect_error("INSERT INTO k (id) VALUES (1)")
    q.expect_error("INSERT INTO k (id, nope) VALUES (50, 1)")
    q.expect_error("INSERT INTO k (id, name) VALUES (51)")

    ok("CREATE TABLE j (id INT, bonus INT)")
    ok("INSERT INTO j VALUES (1, 100), (2, 200)")
    ok("UPDATE k JOIN j ON k.id = j.id SET k.n = j.bonus")
    q.expect("SELECT n FROM k WHERE id IN (1,2) ORDER BY id", [(100,), (200,)])
    ok("UPDATE k AS a INNER JOIN j AS b ON a.id = b.id SET a.n = a.n + 1 WHERE b.id = 1")
    q.expect("SELECT n FROM k WHERE id = 1", [(101,)])
    ok("UPDATE k, j SET k.n = j.bonus + 5 WHERE k.id = j.id")
    q.expect("SELECT n FROM k WHERE id = 1", [(105,)])
    ok("UPDATE k LEFT JOIN j ON k.id = j.id SET k.n = -1 WHERE j.id IS NULL")
    q.expect("SELECT COUNT(*) FROM k WHERE n = -1", [(3,)])
    ok("UPDATE k x SET x.n = 7 WHERE x.id = 3")
    ok("UPDATE k SET n = 8 ORDER BY id LIMIT 1")
    q.expect("SELECT COUNT(*) FROM k WHERE n = 8", [(1,)])
    ok("UPDATE k SET n = 1, name = CONCAT(name, '!') WHERE id = 2")
    ok("DELETE FROM k WHERE id = 101")
    ok("DELETE a FROM k a WHERE a.id = 102")
    q.expect("SELECT COUNT(*) FROM k", [(3,)])
    ok("DELETE k FROM k JOIN j ON k.id = j.id WHERE j.bonus = 200")
    q.expect("SELECT id FROM k ORDER BY id", [(1,), (3,)])
    ok("DELETE FROM k AS a WHERE a.id = 3")
    ok("DELETE FROM j USING j JOIN k ON j.id = k.id")
    q.expect("SELECT id FROM j", [(2,)])
    ok("DELETE FROM j ORDER BY id LIMIT 1")
    ok("TRUNCATE TABLE k")
    ok("TRUNCATE j")
    q.expect("SELECT (SELECT COUNT(*) FROM k) + (SELECT COUNT(*) FROM j)", [(0,)])

    ok("CREATE VIEW v1 AS SELECT user_id, name FROM users WHERE country = 'IL'")
    q.expect("SELECT COUNT(*) FROM v1", [(3,)])
    ok("CREATE OR REPLACE VIEW v1 AS SELECT user_id FROM users")
    ok("ALTER VIEW v1 AS SELECT 1 AS a")
    ok("DROP VIEW IF EXISTS v1")

    ok("CREATE TABLE al (id INT, old_name VARCHAR(10))")
    ok("ALTER TABLE al ADD COLUMN c INT")
    ok("ALTER TABLE al ADD d VARCHAR(20) DEFAULT 'x' AFTER id")
    ok("ALTER TABLE al ADD COLUMN e INT, ADD COLUMN f INT")
    ok("ALTER TABLE al DROP COLUMN e")
    ok("ALTER TABLE al DROP f")
    ok("ALTER TABLE al MODIFY COLUMN c BIGINT")
    ok("ALTER TABLE al MODIFY c VARCHAR(30) NOT NULL")
    ok("ALTER TABLE al CHANGE old_name new_name VARCHAR(40)")
    ok("ALTER TABLE al RENAME COLUMN new_name TO nm")
    ok("ALTER TABLE al ADD PRIMARY KEY (id)")
    ok("ALTER TABLE al ADD INDEX idx_nm (nm)")
    ok("CREATE INDEX idx_c ON al (c)")
    ok("DROP INDEX idx_c ON al")
    ok("ALTER TABLE al RENAME TO al2")
    ok("RENAME TABLE al2 TO al3")
    ok("DROP TABLE IF EXISTS al3, s10, nothing_here")

    # isolated, so an earlier failing ALTER cannot cascade into these
    ok("CREATE TABLE al5 (id INT, e INT, f INT, old_name INT)")
    ok("ALTER TABLE al5 DROP COLUMN e")
    ok("ALTER TABLE al5 DROP f")
    ok("ALTER TABLE al5 RENAME COLUMN old_name TO nm")
    ok("ALTER TABLE al5 RENAME TO al6")
    ok("CREATE TABLE al7 (id INT)")
    ok("DROP TABLE IF EXISTS al6, al7")
    ok("CREATE TABLE d1 (id INT)")
    ok("CREATE TABLE d2 (id INT)")
    ok("INSERT INTO d1 VALUES (1), (2)")
    ok("INSERT INTO d2 VALUES (1)")
    ok("DELETE FROM d1 USING d1 JOIN d2 ON d1.id = d2.id")
    q.expect("SELECT id FROM d1", [(2,)])

    ok("EXPLAIN SELECT * FROM users WHERE user_id = 1")
    ok("EXPLAIN ANALYZE SELECT COUNT(*) FROM users")
    ok("EXPLAIN FORMAT=JSON SELECT 1")
    ok("DESCRIBE users")
    ok("DESC users")
    ok("EXPLAIN users")
    ok("SHOW TABLES")
    ok("SHOW COLUMNS FROM users")
    ok("SHOW CREATE TABLE users")
    ok("SHOW INDEX FROM users")
    ok("START TRANSACTION")
    ok("ROLLBACK")
    ok("BEGIN")
    ok("COMMIT")
    ok("USE information_schema") if False else None


INVALID = [
    "SELECT user_id, name, FROM users",
    "SELECT user_id FROM users,",
    "SELECT user_id FROM users WHERE user_id IN (1, 2,)",
    "SELECT COALESCE(1, 2,)",
    "SELECT country, COUNT(*) FROM users GROUP BY country,",
    "SELECT * FROM users u FULL OUTER JOIN events e ON u.user_id = e.user_id",
    "SELECT * FROM users u FULL JOIN events e ON u.user_id = e.user_id",
    "SELECT user_id FROM events QUALIFY ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY event_date) = 1",
    "SELECT * FROM users WHERE name ILIKE 'a%'",
    "SELECT user_id::VARCHAR FROM users",
    "SELECT '1'::INT",
    "SELECT country, COUNT(*) FROM users GROUP BY ALL",
    "SELECT * EXCLUDE (name) FROM users",
    "SELECT * EXCLUDE name FROM users",
    "SELECT * REPLACE (1 AS name) FROM users",
    "SELECT * RENAME (name AS n) FROM users",
    "SELECT COLUMNS('user.*') FROM users",
    "SELECT * FROM users ORDER BY ALL",
    "FROM users SELECT name",
    "FROM users",
    "SELECT * FROM users u ANTI JOIN events e ON u.user_id = e.user_id",
    "SELECT * FROM users u SEMI JOIN events e ON u.user_id = e.user_id",
    "SELECT * FROM events e ASOF JOIN users u ON e.user_id = u.user_id AND e.event_date >= u.signup_date",
    "SELECT [1, 2, 3]",
    "SELECT {'a': 1}",
    "SELECT LIST(user_id) FROM users",
    "SELECT ARRAY_AGG(user_id) FROM users",
    "SELECT STRING_AGG(name, ',') FROM users",
    "SELECT MEDIAN(amount) FROM transactions",
    "SELECT MODE(status) FROM transactions",
    "SELECT QUANTILE_CONT(amount, 0.5) FROM transactions",
    "SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY amount) FROM transactions",
    "SELECT COUNT(*) FILTER (WHERE status = 'paid') FROM transactions",
    "SELECT COUNT_IF(status = 'paid') FROM transactions",
    "SELECT ARG_MAX(user_id, amount) FROM transactions",
    "SELECT BOOL_AND(user_id > 0) FROM users",
    "SELECT PRODUCT(user_id) FROM users",
    "SELECT FIRST(name) FROM users",
    "SELECT ANY_VALUE(name, 1) FROM users",
    "SELECT APPROX_COUNT_DISTINCT(user_id) FROM users",
    "SELECT DATE_TRUNC('month', created_at) FROM transactions",
    "SELECT DATE_PART('year', created_at) FROM transactions",
    "SELECT STRFTIME(created_at, '%Y') FROM transactions",
    "SELECT STRPTIME('2024-01-01', '%Y-%m-%d')",
    "SELECT TO_CHAR(created_at, 'YYYY') FROM transactions",
    "SELECT TO_DATE('2024-01-01', 'YYYY-MM-DD')",
    "SELECT NVL(NULL, 1)",
    "SELECT IFF(1 = 1, 2, 3)",
    "SELECT LEN(name) FROM users",
    "SELECT STRPOS(name, 'a') FROM users",
    "SELECT SPLIT_PART(name, 'i', 1) FROM users",
    "SELECT STARTS_WITH(name, 'A') FROM users",
    "SELECT CONTAINS(name, 'a') FROM users",
    "SELECT REGEXP_MATCHES(name, 'a') FROM users",
    "SELECT INITCAP(name) FROM users",
    "SELECT LIST_VALUE(1, 2)",
    "SELECT UNNEST([1, 2])",
    "SELECT * FROM RANGE(5)",
    "SELECT * FROM GENERATE_SERIES(1, 5)",
    "SELECT DATE_ADD('2024-01-01', 1, 2)",
    "SELECT DATEDIFF('day', DATE '2024-01-01', DATE '2024-01-05')",
    "SELECT DATE_DIFF('day', DATE '2024-01-01', DATE '2024-01-05')",
    "SELECT AGE(signup_date) FROM users",
    "SELECT TRY_CAST('a' AS SIGNED)",
    "SELECT CAST(user_id AS VARCHAR) FROM users",
    "SELECT CAST(user_id AS TEXT) FROM users",
    "SELECT CAST(user_id AS INT) FROM users",
    "SELECT CAST(user_id AS BIGINT) FROM users",
    "SELECT CAST('2024-01-01' AS TIMESTAMP)",
    "SELECT name FROM users WHERE name ~ '^A'",
    "SELECT name FROM users WHERE name !~ '^A'",
    "SELECT name FROM users WHERE name GLOB 'A*'",
    "SELECT name FROM users WHERE name SIMILAR TO 'A.*'",
    "SELECT signup_date + INTERVAL '1 day' FROM users",
    "SELECT signup_date + INTERVAL 1 DAYS FROM users",
    "SELECT INTERVAL 1 DAY",
    "SELECT 2 ** 3",
    "SELECT 7 // 2",
    "SELECT 1 == 1",
    "SELECT user_id FROM users LIMIT 10%",
    "SELECT user_id FROM users LIMIT 1 + 1",
    "SELECT user_id FROM users LIMIT -1",
    "SELECT user_id FROM users LIMIT ALL",
    "SELECT user_id FROM users OFFSET 2",
    "SELECT user_id FROM users FETCH FIRST 2 ROWS ONLY",
    "SELECT TOP 2 user_id FROM users",
    "SELECT user_id FROM users ORDER BY user_id NULLS LAST",
    "SELECT DISTINCT ON (country) country, name FROM users",
    "SELECT * FROM users USING SAMPLE 2",
    "SELECT * FROM (VALUES (1), (2)) v(n)",
    "SELECT 1 EXCEPT ALL BY NAME SELECT 1",
    "SELECT 1 AS a UNION BY NAME SELECT 2 AS a",
    "SELECT SUM(DISTINCT amount) OVER () FROM transactions",
    "SELECT COUNT(DISTINCT user_id) OVER () FROM transactions",
    "SELECT nope FROM users",
    "SELECT u.nope FROM users u",
    "SELECT x.user_id FROM users u",
    "SELECT users.user_id FROM users u",
    "SELECT user_id FROM users u JOIN events e ON u.user_id = e.user_id",
    "SELECT COUNT(*) FROM users u JOIN events e ON user_id = e.user_id",
    "SELECT * FROM users WHERE COUNT(*) > 1",
    "SELECT user_id FROM transactions WHERE SUM(amount) > 1 GROUP BY user_id",
    "SELECT * FROM transactions WHERE ROW_NUMBER() OVER (ORDER BY tx_id) = 1",
    "SELECT user_id FROM transactions GROUP BY user_id HAVING ROW_NUMBER() OVER (ORDER BY user_id) = 1",
    "SELECT country, name, COUNT(*) FROM users GROUP BY country",
    "SELECT name, COUNT(*) FROM users",
    "SELECT user_id, amount FROM transactions GROUP BY user_id",
    "SELECT country FROM users GROUP BY country ORDER BY name",
    "SELECT SUM(COUNT(*)) FROM users",
    "SELECT user_id FROM transactions GROUP BY SUM(amount)",
    "SELECT * FROM (SELECT 1)",
    "SELECT * FROM users JOIN events USING (nope)",
    "SELECT * FROM users u LEFT JOIN events e",
    "SELECT * FROM (SELECT * FROM users u JOIN events e ON u.user_id = e.user_id) t",
    "SELECT 1 UNION SELECT 1, 2",
    "SELECT * FROM users WHERE user_id IN (SELECT user_id, event_id FROM events)",
    "SELECT (SELECT user_id FROM users)",
    "WITH a AS (SELECT 1), a AS (SELECT 2) SELECT * FROM a",
    "SELECT * FROM users u, events u",
    "SELECT ROUND(1, 2, 3)",
    "SELECT UPPER('a', 'b')",
    "SELECT LENGTH()",
    "SELECT SUBSTRING('abc')",
    "SELECT IFNULL(1)",
    "SELECT IFNULL(1, 2, 3)",
    "SELECT IF(1, 2)",
    "SELECT NULLIF(1)",
    "SELECT COUNT() FROM users",
    "SELECT SUM(1, 2)",
    "SELECT MAX(user_id, referrer_id) FROM users",
    "SELECT MIN(1, 2)",
    "SELECT LOG(1, 2, 3)",
    "SELECT TRIM('a', 'b')",
    "SELECT LTRIM('xxa', 'x')",
    "SELECT REPLACE('a', 'b')",
    "SELECT LEFT('abc')",
    "SELECT LPAD('a', 3)",
    "SELECT YEAR('2024-01-01', 2)",
    "SELECT DATE_FORMAT('2024-01-01')",
    "SELECT DATEDIFF('2024-01-01')",
    "SELECT NOW(1, 2)",
    "SELECT CONCAT()",
    "SELECT ABS(1, 2)",
    "SELECT FLOOR(1.5, 1)",
    "SELECT TRUNCATE(1.55)",
    "SELECT GREATEST(1)",
    "SELECT LAG() OVER () FROM users",
    "SELECT ROW_NUMBER() FROM users",
    "SELECT RANK(user_id) OVER (ORDER BY user_id) FROM users",
    "SELECT 'abc' FROM users WHERE",
    "SELECT * FROM users ORDER BY user_id WHERE user_id = 1",
    "SELECT * FROM users LIMIT 1 ORDER BY user_id",
    "SELECT user_id FROM users ORDER BY 5",
    "SELECT user_id AS order FROM users",
    "SELECT user_id AS rank FROM users",
    "SELECT 1 AS groups",
    "SELECT user_id FROM users AS key",
    "UPDATE users SET nope = 1",
    "DELETE FROM users WHERE nope = 1",
    "DROP TABLE no_such_table",
    "CREATE TABLE bad1 (id INT,)",
    "CREATE TABLE bad2 (id INT, id INT)",
    "CREATE TABLE bad3 (id INT PRIMARY KEY, b INT PRIMARY KEY)",
    "CREATE TABLE bad4 (name STRUCT(a INT))",
    "CREATE TABLE bad5 (a INT[])",
    "CREATE OR REPLACE TABLE bad6 (a INT)",
    "SUMMARIZE users",
    "PRAGMA database_list",
]


def splitter(q):
    split(q, "SELECT 1; SELECT 2;", ["SELECT 1", "SELECT 2"])
    split(q, "SELECT ';'; SELECT 2", ["SELECT ';'", "SELECT 2"])
    split(q, 'SELECT ";"; SELECT 2', ['SELECT ";"', "SELECT 2"])
    split(q, "SELECT 1 AS `a;b`; SELECT 2", ["SELECT 1 AS `a;b`", "SELECT 2"])
    split(q, "SELECT 'a'';b'; SELECT 2", ["SELECT 'a'';b'", "SELECT 2"])
    split(q, "SELECT 'it\\'s; ok'; SELECT 2", ["SELECT 'it\\'s; ok'", "SELECT 2"])
    split(q, 'SELECT "a\\";b"; SELECT 2', ['SELECT "a\\";b"', "SELECT 2"])
    split(q, "SELECT 'a\\\\'; SELECT 2", ["SELECT 'a\\\\'", "SELECT 2"])
    split(q, "SELECT 'it\\'s'; SELECT 2", ["SELECT 'it\\'s'", "SELECT 2"])
    split(q, "SELECT 1 -- a;b\n; SELECT 2", ["SELECT 1 -- a;b", "SELECT 2"])
    split(q, "SELECT 1 /* a;b */; SELECT 2", ["SELECT 1 /* a;b */", "SELECT 2"])
    q.total += 1
    got = render.split_statements("SELECT 1 # a;b\n; SELECT 2")
    if len(got) != 2:
        q._fail("SPLIT", "'SELECT 1 # a;b\\n; SELECT 2'", f"got {got!r}")
    q.total += 1
    got = render.split_statements("# don't\nSELECT 1; SELECT 2")
    if len(got) != 2:
        q._fail("SPLIT", "\"# don't\\nSELECT 1; SELECT 2\"", f"got {got!r}")

    script(q, "SELECT 1; -- trailing comment", [(1,)])
    script(q, "SELECT 1; /* trailing block */", [(1,)])
    script(q, "-- don't stop; here\nSELECT 2", [(2,)])
    script(q, "/* it's; \"x\" ` */ SELECT 3", [(3,)])
    script(q, "SELECT 4 -- it's", [(4,)])
    script(q, "SELECT 5 /* unbalanced ' */ ; SELECT 6", [(6,)])
    script(q, "/*! SELECT */ 7", [(7,)])
    script(q, "/*!40101 SET NAMES utf8 */; SELECT 8", [(8,)])
    script(q, "SELECT /*!40001 SQL_NO_CACHE */ 9", [(9,)])
    script(q, "SELECT 10 /*! + 1 */", [(11,)])
    script(q, "SELECT '-- not a comment'", [("-- not a comment",)])
    script(q, "SELECT '/* not */'", [("/* not */",)])
    script(q, "SELECT '# not'", [("# not",)])
    script(q, "SELECT 1--1", [(2,)])
    script(q, "SELECT 1--1; SELECT 12", [(12,)])
    script(q, "SELECT 'it\\'s -- x; y'", [("it's -- x; y",)])
    script(q, "SELECT 'a\\'b'; -- c'd\nSELECT 13", [(13,)])
    q.total += 1
    text = "SELECT 'it\\'s';\nSELECT 2;"
    got = render.statement_at(text, len(text) - 3)
    if got != "SELECT 2":
        q._fail("SPLIT", "statement_at(%r, near end)" % text, f"got {got!r}")


def run(q):
    for part in (quoting, identifiers, words, operators, clauses, variables, splitter):
        part(q)
    for sql in INVALID:
        q.expect_error(sql)
    ddl(q)


main(run)
