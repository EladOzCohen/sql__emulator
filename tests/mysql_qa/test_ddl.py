"""MySQL data setup and DML: after every statement the table CONTENTS must be what
MySQL 8 would hold, and a rejected statement must change nothing."""

from harness import main


def run(q):
    def ok(sql):
        q.expect_ok(sql)

    def rows(sql, want):
        q.expect(sql, want)

    def rejected(sql, check, want, text=None):
        """The statement is refused with an error and `check` still returns `want`."""
        q.total += 1
        res = q.run_sql(sql)
        if res.ok:
            q._fail("ACCEPTED", sql, "should have raised", res)
        elif "internal translation bug" in res.error or (text and text not in res.error):
            q._fail("WRONG-ERROR", sql, res.error.replace("\n", " "), res)
        if q.my is not None and res.ok is False and q.my_res[1] is None:
            q._fail("REFUSED-VALID", sql, "server runs it (rolled back there). SQLPad: "
                    + res.error.replace("\n", " "), res)
        q.expect(check, want)

    def silent(sql):
        """Runs without an error and without showing a result set."""
        q.total += 1
        res = q.run_sql(sql)
        if not res.ok or res.columns is not None:
            q._fail("NOT-SILENT", sql, str(res.error or (res.columns, res.rows)), res)

    # ------------------------------------------------------------- DELETE
    def reset():
        for sql in ("DROP TABLE IF EXISTS d1, d2",
                    "CREATE TABLE d1 (id INT, v VARCHAR(10))",
                    "CREATE TABLE d2 (id INT, flag INT)",
                    "INSERT INTO d1 VALUES (1,'a'),(2,'b'),(3,'c'),(4,'d')",
                    "INSERT INTO d2 VALUES (1,0),(2,1),(2,1),(9,1)"):
            ok(sql)

    all_d1 = "SELECT id FROM d1 ORDER BY id"
    full = [(1,), (2,), (3,), (4,)]
    all_d2 = "SELECT COUNT(*) FROM d2"

    reset()
    for sql in ("DELETE a FROM d1 a JOIN d2 b ON a.id = b.id WHERE b.flag = 1",
                "DELETE a.* FROM d1 AS a INNER JOIN d2 AS b ON a.id=b.id WHERE b.flag=1",
                "DELETE FROM a USING d1 AS a JOIN d2 AS b ON a.id=b.id WHERE b.flag=1",
                "DELETE FROM d1 USING d1 JOIN d2 ON d1.id=d2.id WHERE d2.flag = 1 -- note",
                "DELETE d1 FROM d1, d2 WHERE d1.id = d2.id AND d2.flag = 1;",
                "delete quick `a` from `d1` `a` join d2 on a.id = d2.id and d2.flag = 1"):
        reset()
        ok(sql)
        rows(all_d1, [(1,), (3,), (4,)])
        rows(all_d2, [(4,)])
    reset()
    ok("DELETE FROM d1 USING d1 JOIN d2 ON d1.id=d2.id")
    rows(all_d1, [(3,), (4,)])
    reset()
    ok("DELETE a FROM d1 AS a LEFT JOIN d2 u ON a.id = u.id WHERE u.id IS NULL")
    rows(all_d1, [(1,), (2,)])
    reset()
    ok("DELETE u FROM d1 a LEFT JOIN d2 u ON a.id = u.id WHERE a.id = 3")
    rows(all_d1, full)
    rows(all_d2, [(4,)])
    reset()
    ok("DELETE FROM d2 USING d1 JOIN d2 ON d1.id = d2.id WHERE d1.v = 'B'")
    rows("SELECT id FROM d2 ORDER BY id", [(1,), (9,)])
    rows(all_d1, full)
    reset()
    ok("DELETE a FROM d1 a JOIN (SELECT id FROM d2 WHERE flag = 0) x ON x.id = a.id")
    rows(all_d1, [(2,), (3,), (4,)])
    reset()
    ok("DELETE x FROM d1 x JOIN d1 y ON x.id = y.id + 1")
    rows(all_d1, [(1,)])

    reset()
    for sql in ("DELETE d1, d2 FROM d1 JOIN d2 ON d1.id = d2.id",
                "DELETE FROM d1, d2 USING d1 JOIN d2 ON d1.id = d2.id",
                "DELETE d1 FROM d1 a JOIN d2 ON a.id = d2.id",
                "DELETE z FROM d1 a JOIN d2 ON a.id = d2.id",
                "DELETE a FROM d1 a JOIN d2 ON a.id = d2.id ORDER BY a.id LIMIT 1",
                "DELETE FROM d1 USING d2 WHERE d1.id = d2.id",
                "DELETE x FROM (SELECT * FROM d1) x JOIN d2 ON x.id = d2.id",
                "DELETE FROM d1 JOIN d2 ON d1.id = d2.id",
                "DELETE FROM d1 PARTITION (p0)",
                "WITH x AS (SELECT 1 AS id) DELETE FROM d1 WHERE id IN (SELECT id FROM x)",
                "DELETE FROM d1 WHERE id = 1 RETURNING *",
                "DELETE FROM d1 LIMIT 1, 2",
                "DELETE FROM d1 WHERE",
                "EXPLAIN ANALYZE DELETE FROM d1",
                "SELECT 1; DELETE FROM d1"):
        rejected(sql, all_d1, full)
    rows(all_d2, [(4,)])
    ok("DELETE FROM d1 ORDER BY id DESC LIMIT 2")
    rows(all_d1, [(1,), (2,)])
    ok("DELETE FROM d1 WHERE id > 0 LIMIT 1")
    rows("SELECT COUNT(*) FROM d1", [(1,)])
    reset()
    ok("DELETE FROM d1 AS t WHERE t.id IN (SELECT id FROM d2)")
    rows(all_d1, [(3,), (4,)])
    ok("DELETE FROM d1 WHERE v = 'C'")
    rows(all_d1, [(4,)])
    ok("CREATE TABLE hasrow (rowid INT, k INT)")
    ok("INSERT INTO hasrow VALUES (1, 1), (1, 2)")
    rejected("DELETE a FROM hasrow a JOIN d1 ON a.k = 1", "SELECT COUNT(*) FROM hasrow",
             [(2,)])

    # ------------------------------------------------------------- UPDATE
    def reset_u():
        for sql in ("DROP TABLE IF EXISTS e, r",
                    "CREATE TABLE e (id INT PRIMARY KEY, dept INT, sal INT, note VARCHAR(20))",
                    "CREATE TABLE r (dept INT, pct INT)",
                    "INSERT INTO e VALUES (1,10,100,'x'),(2,10,200,'y'),(3,20,300,'z'),"
                    "(4,30,400,'w')",
                    "INSERT INTO r VALUES (10,5),(20,7)"):
            ok(sql)

    state = "SELECT id, sal, note FROM e ORDER BY id"
    start = [(1, 100, "x"), (2, 200, "y"), (3, 300, "z"), (4, 400, "w")]
    after_join = [(1, 105, "x"), (2, 205, "y"), (3, 307, "z"), (4, 400, "w")]
    for sql in ("UPDATE e JOIN r ON e.dept = r.dept SET e.sal = e.sal + r.pct",
                "UPDATE e AS a INNER JOIN r u ON a.dept=u.dept SET a.sal = a.sal + u.pct",
                "UPDATE e, r SET e.sal = e.sal + r.pct WHERE e.dept = r.dept",
                "UPDATE r JOIN e USING (dept) SET sal = sal + pct"):
        reset_u()
        ok(sql)
        rows(state, after_join)
        rows("SELECT SUM(pct) FROM r", [(12,)])
    reset_u()
    ok("UPDATE e LEFT JOIN r ON e.dept = r.dept SET e.note = 'none' WHERE r.dept IS NULL")
    rows(state, [(1, 100, "x"), (2, 200, "y"), (3, 300, "z"), (4, 400, "none")])
    reset_u()
    ok("UPDATE e a JOIN e b ON a.id = b.id + 1 SET a.sal = b.sal")
    rows("SELECT sal FROM e ORDER BY id", [(100,), (100,), (200,), (300,)])
    reset_u()
    ok("UPDATE e JOIN (SELECT dept, SUM(sal) AS total FROM e GROUP BY dept) s "
       "ON s.dept = e.dept SET e.sal = s.total")
    rows("SELECT sal FROM e ORDER BY id", [(300,), (300,), (300,), (400,)])
    reset_u()
    ok("UPDATE e SET e.sal = e.sal * 2, e.note = CONCAT(note, '!') WHERE e.id = 2")
    rows(state, [(1, 100, "x"), (2, 400, "y!"), (3, 300, "z"), (4, 400, "w")])
    ok("UPDATE e AS t SET t.sal = 1 WHERE t.id = 1")
    rows("SELECT sal FROM e WHERE id = 1", [(1,)])
    reset_u()
    ok("INSERT INTO r VALUES (10, 5)")      # two matches with the same value are fine
    ok("UPDATE e JOIN r ON e.dept = r.dept SET e.sal = r.pct")
    rows("SELECT sal FROM e ORDER BY id", [(5,), (5,), (7,), (400,)])
    reset_u()
    ok("INSERT INTO r VALUES (10, 6)")
    rejected("UPDATE e JOIN r ON e.dept = r.dept SET e.sal = r.pct", state, start,
             "several joined rows")
    for sql in ("UPDATE e JOIN r ON e.dept=r.dept SET e.sal = 1, r.pct = 2",
                "UPDATE e SET sal = 1 LIMIT 1, 2",
                "UPDATE e JOIN r ON e.dept=r.dept SET e.sal = 1 LIMIT 1",
                "UPDATE IGNORE e SET sal = 1",
                "UPDATE e SET sal = sal + 1, note = sal",
                "UPDATE e JOIN r ON e.dept=r.dept SET e.sal = SUM(r.pct)",
                "UPDATE e SET sal = 1 FROM r WHERE e.dept = r.dept",
                "UPDATE e a JOIN r ON a.dept=r.dept SET e.sal = 1",
                "UPDATE e JOIN r ON e.dept=r.dept SET nope = 1",
                "WITH x AS (SELECT 1) UPDATE e SET sal = 0"):
        rejected(sql, state, start)
    rows("SELECT SUM(pct) FROM r", [(18,)])
    ok("UPDATE e SET sal = 0 ORDER BY id DESC LIMIT 2")
    rows("SELECT sal FROM e ORDER BY id", [(100,), (200,), (0,), (0,)])
    ok("UPDATE e AS x SET x.sal = 1 WHERE x.dept = 10 ORDER BY x.sal LIMIT 1")
    rows("SELECT sal FROM e ORDER BY id", [(1,), (200,), (0,), (0,)])
    reset_u()

    # ------------------------------------------------------------- CREATE TABLE
    ok("""CREATE TABLE `users2` (
        `id` INT(11) UNSIGNED NOT NULL AUTO_INCREMENT COMMENT 'pk',
        `email` VARCHAR(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci NOT NULL,
        `status` ENUM('new','done') NOT NULL DEFAULT 'new',
        `active` TINYINT(1) DEFAULT '1',
        `score` DOUBLE DEFAULT NULL,
        `price` DECIMAL(8,2) NOT NULL DEFAULT 0.00,
        `qty` int unsigned DEFAULT 0,
        `created` DATETIME DEFAULT CURRENT_TIMESTAMP,
        `updated` timestamp NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
        PRIMARY KEY (`id`),
        UNIQUE KEY `uq_email` (`email`),
        KEY `idx_status` (`status`,`active`),
        INDEX (score),
        CONSTRAINT `fk_x` FOREIGN KEY (`qty`) REFERENCES `other` (`id`) ON DELETE CASCADE
    ) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
      COMMENT='the users'""")
    ok("INSERT INTO users2 (email) VALUES ('a@x'), ('b@x')")
    rows("SELECT id, email, status, active, score, price, qty, updated, "
         "created IS NOT NULL, MICROSECOND(created) FROM users2 ORDER BY id",
         [(5, "a@x", "new", 1, None, 0, 0, None, 1, 0),
          (6, "b@x", "new", 1, None, 0, 0, None, 1, 0)])
    count = "SELECT COUNT(*) FROM users2"
    rejected("INSERT INTO users2 (email, qty) VALUES ('c@x', -1)", count, [(2,)])
    rejected("INSERT INTO users2 (email, status) VALUES ('c@x', 'bad')", count, [(2,)])
    rejected("INSERT INTO users2 (email) VALUES ('a@x')", count, [(2,)])
    rejected("INSERT INTO users2 (email) VALUES ('A@X')", count, [(2,)], "letter case")
    rejected("INSERT INTO users2 (email) VALUES (REPEAT('q', 101))", count, [(2,)])
    ok("UPDATE users2 SET score = 1.5 WHERE id = 5")
    rows("SELECT id, updated IS NOT NULL FROM users2 ORDER BY id", [(5, 1), (6, 0)])
    ok("UPDATE users2 SET score = score")            # nothing changes: no new timestamp
    rows("SELECT id, updated IS NOT NULL FROM users2 ORDER BY id", [(5, 1), (6, 0)])
    ok("UPDATE users2 u JOIN d2 ON d2.id = 9 SET u.active = 0 WHERE u.id = 6")
    rows("SELECT id, active, updated IS NOT NULL FROM users2 ORDER BY id",
         [(5, 1, 1), (6, 0, 1)])

    ok("CREATE TABLE words (`key` VARCHAR(10), `index` INT, date date, time time, "
       "year year, data text, b BOOLEAN, d DECIMAL, c CHAR(3), bin VARCHAR(5) COLLATE utf8mb4_bin)")
    ok("INSERT INTO words VALUES ('k', 1, '2024-01-02', '10:00:00', 2024, 'z', TRUE, 12.6, "
       "'ab', 'Ab')")
    rows("SELECT `key`, `index`, date, year, b, d, bin = 'ab' FROM words",
         [("k", 1, "2024-01-02", 2024, 1, 13, 0)])

    # AUTO_INCREMENT: load explicit ids, then let the table number new rows
    ok("CREATE TABLE ai (id INT AUTO_INCREMENT PRIMARY KEY, v VARCHAR(5))")
    ok("INSERT INTO ai VALUES (1,'a'),(2,'b'),(10,'c')")
    ok("INSERT INTO ai (v) VALUES ('d')")
    ok("INSERT INTO ai VALUES (NULL,'e'), (0,'f'), (DEFAULT,'g')")
    ids = "SELECT id, v FROM ai ORDER BY id"
    expected = [(1, "a"), (2, "b"), (10, "c"), (11, "d"), (12, "e"), (13, "f"), (14, "g")]
    rows(ids, expected)
    rejected("INSERT INTO ai VALUES (50,'x'), (NULL,'y')", ids, expected, "explicit")
    rejected("INSERT INTO ai SELECT 0, 'z'", ids, expected)
    ok("INSERT INTO ai VALUES (100,'h')")
    ok("DELETE FROM ai WHERE id = 100")          # the counter must stay past 100
    ok("INSERT INTO ai SET v = 'i'")
    rows("SELECT MAX(id) FROM ai", [(101,)])
    ok("INSERT INTO ai VALUES (9000000,'big')")
    ok("INSERT ai (v) VALUE ('j')")
    rows("SELECT MAX(id) FROM ai", [(9000001,)])
    ok("CREATE TABLE ai_copy LIKE ai")
    rows("SELECT COUNT(*) FROM ai_copy", [(0,)])
    ok("INSERT INTO ai_copy (v) VALUES ('n')")
    rows("SELECT id, v FROM ai_copy", [(1, "n")])
    rejected("INSERT INTO ai_copy VALUES (1, 'dup')", "SELECT COUNT(*) FROM ai_copy", [(1,)])
    ok("CREATE TABLE u_like LIKE users2")
    ok("INSERT INTO u_like (email) VALUES ('héllo@x')")
    rows("SELECT id, status, qty FROM u_like", [(1, "new", 0)])
    ok("TRUNCATE TABLE ai")
    ok("INSERT INTO ai (v) VALUES ('t')")
    rows(ids, [(1, "t")])
    ok("DROP TABLE ai")
    ok("CREATE TABLE IF NOT EXISTS ai (id INT AUTO_INCREMENT, v INT, PRIMARY KEY (id))")
    ok("INSERT INTO ai (v) VALUES (7)")
    ok("CREATE TABLE IF NOT EXISTS ai (id INT AUTO_INCREMENT PRIMARY KEY)")
    ok("INSERT INTO ai (v) VALUES (8)")
    rows("SELECT id, v FROM ai ORDER BY id", [(1, 7), (2, 8)])

    ok("CREATE TABLE ct SELECT id, sal * 2 AS dbl FROM e WHERE id < 3")
    rows("SELECT * FROM ct ORDER BY id", [(1, 200), (2, 400)])
    ok("CREATE TABLE ct2 ENGINE=InnoDB AS SELECT COUNT(*), CONCAT('a','b') FROM e")
    rows("SELECT * FROM ct2", [(4, "ab")])
    ok("CREATE TEMPORARY TABLE e (id INT)")                # shadows the real table
    ok("INSERT INTO e VALUES (42)")
    rows("SELECT * FROM e", [(42,)])
    ok("DROP TEMPORARY TABLE e")
    rows("SELECT COUNT(*) FROM e", [(4,)])
    rejected("DROP TEMPORARY TABLE e", "SELECT COUNT(*) FROM e", [(4,)])
    ok("DROP TEMPORARY TABLE IF EXISTS e")
    rows("SELECT COUNT(*) FROM e", [(4,)])
    ok("CREATE TEMPORARY TABLE tmp (id INT AUTO_INCREMENT PRIMARY KEY, v INT)")
    ok("INSERT INTO tmp (v) VALUES (3)")
    rows("SELECT * FROM tmp", [(1, 3)])
    ok("DROP TEMPORARY TABLE tmp")
    rejected("DROP TABLE ct, no_such_table", "SELECT COUNT(*) FROM ct", [(2,)])
    ok("DROP TABLE IF EXISTS ct, no_such_table, ct2")
    q.expect_error("SELECT * FROM ct")
    q.expect_error("SELECT * FROM ct2")
    q.expect_error("CREATE TABLE bad (a SET('x','y'))")
    q.expect_error("CREATE TABLE bad (a STRUCT(b INT))")
    rejected("CREATE OR REPLACE TABLE e (a INT)", "SELECT COUNT(*) FROM e", [(4,)])
    q.expect_error("CREATE TABLE bad (a VARCHAR(20), UNIQUE KEY k (a(5)))")
    q.expect_error("CREATE TABLE bad (a INT) PARTITION BY HASH(a)")

    # ------------------------------------------------------------- INSERT / REPLACE
    ok("CREATE TABLE kv (k INT PRIMARY KEY, n INT DEFAULT 0, tag VARCHAR(10) DEFAULT 'def')")
    kv = "SELECT k, n, tag FROM kv ORDER BY k"
    ok("INSERT kv VALUES (1, 1, 'a')")
    ok("INSERT INTO kv SET k = 2, n = 5")
    ok("insert into kv (k) value (3)")
    rows(kv, [(1, 1, "a"), (2, 5, "def"), (3, 0, "def")])
    ok("INSERT IGNORE INTO kv VALUES (1, 99, 'zz'), (4, 4, 'd'), (4, 5, 'e')")
    rows(kv, [(1, 1, "a"), (2, 5, "def"), (3, 0, "def"), (4, 4, "d")])
    ok("INSERT INTO kv (k, n) VALUES (1, 10), (5, 50) ON DUPLICATE KEY UPDATE n = n + VALUES(n)")
    rows(kv, [(1, 11, "a"), (2, 5, "def"), (3, 0, "def"), (4, 4, "d"), (5, 50, "def")])
    ok("INSERT INTO kv (k, n) VALUES (2, 7) AS new ON DUPLICATE KEY UPDATE kv.n = new.n, "
       "tag = CONCAT('t', new.n)")
    rows("SELECT n, tag FROM kv WHERE k = 2", [(7, "t7")])
    ok("INSERT INTO kv (k, n) VALUES (2, 100) ON DUPLICATE KEY UPDATE k = k")
    ok("INSERT INTO kv (k, n) VALUES (2, 100) ON DUPLICATE KEY UPDATE k = VALUES(k), n = 8")
    rows("SELECT n, tag FROM kv WHERE k = 2", [(8, "t7")])
    ok("INSERT INTO kv (k, n) SELECT dept, pct FROM r WHERE pct = 7 "
       "ON DUPLICATE KEY UPDATE n = VALUES(n)")
    rows("SELECT n, tag FROM kv WHERE k = 20", [(7, "def")])
    ok("DELETE FROM kv WHERE k > 2")
    before = [(1, 11, "a"), (2, 8, "t7")]
    rejected("INSERT INTO kv (k,n) VALUES (7,1),(7,2) ON DUPLICATE KEY UPDATE n = n + VALUES(n)",
             kv, before, "same unique key")
    rejected("INSERT INTO kv (k,n) SELECT 7, pct FROM r ON DUPLICATE KEY UPDATE n = VALUES(n)",
             kv, before, "same unique key")
    rejected("REPLACE INTO kv VALUES (7,1,'a'),(7,2,'b')", kv, before, "same unique key")
    rejected("INSERT INTO kv (k,n) VALUES (1,1) ON DUPLICATE KEY UPDATE n = 5, tag = n",
             kv, before)
    rejected("INSERT INTO kv (k,n) VALUES (1,1) ON DUPLICATE KEY UPDATE k = 9", kv, before)
    rejected("REPLACE INTO kv (k) SELECT 1", kv, before, "every column")
    rejected("INSERT INTO kv VALUES (8,1,'a'),(1,1,'a')", kv, before)
    ok("REPLACE INTO kv (k) VALUES (1)")                  # omitted columns are reset
    rows(kv, [(1, 0, "def"), (2, 8, "t7")])
    ok("REPLACE kv (k, tag) VALUE (2, 'new'), (3, 'c')")
    rows(kv, [(1, 0, "def"), (2, 0, "new"), (3, 0, "c")])

    ok("CREATE TABLE two (id INT PRIMARY KEY, code VARCHAR(5) UNIQUE, n INT)")
    ok("INSERT INTO two VALUES (1, 'a', 1)")
    two = "SELECT * FROM two ORDER BY id"
    rejected("REPLACE INTO two VALUES (2, 'a', 2)", two, [(1, "a", 1)], "several")
    rejected("INSERT INTO two VALUES (2, 'a', 2) ON DUPLICATE KEY UPDATE n = 3",
             two, [(1, "a", 1)], "several")
    ok("INSERT IGNORE two VALUES (2, 'a', 2), (3, 'c', 3)")
    rows(two, [(1, "a", 1), (3, "c", 3)])

    ok("CREATE TABLE heap (a INT, b VARCHAR(5) DEFAULT 'q')")   # no keys: plain inserts
    ok("INSERT IGNORE INTO heap (a) VALUES (1)")
    ok("REPLACE INTO heap (a) VALUES (1)")
    ok("INSERT INTO heap (a) VALUES (1) ON DUPLICATE KEY UPDATE a = 2")
    rows("SELECT * FROM heap", [(1, "q"), (1, "q"), (1, "q")])

    # ------------------------------------------------------------- SET etc.
    for sql in ("SET NAMES utf8mb4", "SET NAMES 'utf8mb4' COLLATE 'utf8mb4_general_ci'",
                "SET sql_mode = ''", "SET SESSION sql_mode='STRICT_TRANS_TABLES,NO_ZERO_DATE'",
                "SET FOREIGN_KEY_CHECKS=0", "SET @@foreign_key_checks = 1, unique_checks = 0",
                "SET @@SESSION.sql_mode = ''", "LOCK TABLES kv WRITE", "UNLOCK TABLES"):
        silent(sql)
    rejected("SET sql_mode='ANSI_QUOTES'", all_d2, [(4,)])

    # ------------------------------------------------------------- queries untouched
    rows("SELECT id FROM e WHERE note <> 'delete' ORDER BY id LIMIT 1, 2", [(2,), (3,)])
    rows("WITH t AS (SELECT id FROM e) SELECT COUNT(*) FROM t", [(4,)])
    rows("SELECT REPLACE('abc', 'b', 'x'), INSERT('abc', 2, 1, 'z')", [("axc", "azc")])
    for sql in ("SELECT * FROM e", "WITH t AS (SELECT 1) SELECT * FROM t",
                "(SELECT 1) UNION (SELECT 2)"):
        res = q.run_sql(sql)
        q.total += 1
        if res.translated is not None:
            q._fail("CHANGED", sql, "a query was rewritten", res)


main(run)
