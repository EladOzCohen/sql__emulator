-- A: auto_increment after failed inserts
CREATE TABLE ai (id INT PRIMARY KEY AUTO_INCREMENT, name VARCHAR(5) NOT NULL, q INT);
INSERT INTO ai (name) VALUES ('a');
INSERT INTO ai (name) VALUES (NULL);
INSERT INTO ai (q) VALUES (3);
INSERT INTO ai (name) VALUES ('toolongvalue');
INSERT INTO ai (name, q) VALUES ('b', 'abc');
INSERT INTO ai (name) VALUES ('c');
SELECT id, name FROM ai ORDER BY id;
INSERT INTO ai (id, name) VALUES (1, 'dup');
INSERT INTO ai (name) VALUES ('d');
SELECT id, name FROM ai ORDER BY id;
INSERT IGNORE INTO ai (id, name) VALUES (1, 'dup'), (20, 'x');
INSERT INTO ai (name) VALUES ('e');
SELECT id, name FROM ai ORDER BY id;
DELETE FROM ai WHERE id > 3;
INSERT INTO ai (name) VALUES ('f');
SELECT id, name FROM ai ORDER BY id;
-- H: int column assigned a division
CREATE TABLE dv (id INT, c INT);
INSERT INTO dv VALUES (1,77),(2,1),(3,5),(4,3),(5,-5),(6,7);
UPDATE dv SET c = c / 2;
SELECT * FROM dv ORDER BY id;
CREATE TABLE dv2 (id INT, c INT);
INSERT INTO dv2 SELECT id, c * 1.0 / 2 FROM dv;
INSERT INTO dv2 VALUES (10, 2.5), (11, 3.5), (12, -2.5), (13, 0.5), (14, '2.5'), (15, 7/2);
SELECT * FROM dv2 ORDER BY id;
-- D: bool into varchar; enum case
CREATE TABLE bv (v VARCHAR(10), n INT, e ENUM('new','done'));
INSERT INTO bv VALUES (TRUE, TRUE, 'new');
INSERT INTO bv VALUES (FALSE, FALSE, 'DONE');
INSERT INTO bv VALUES (1 = 1, 1 = 2, 'Done');
SELECT * FROM bv ORDER BY n;
-- CTAS keeps defaults
CREATE TABLE src (id INT, q INT DEFAULT 5);
CREATE TABLE cc AS SELECT id, q FROM src;
INSERT INTO cc (id) VALUES (1);
SELECT * FROM cc;
-- views frozen columns
CREATE TABLE vb (id INT, a INT);
INSERT INTO vb VALUES (1, 1);
CREATE VIEW vw AS SELECT * FROM vb;
ALTER TABLE vb ADD COLUMN b INT;
SELECT * FROM vw;
INSERT INTO vw VALUES (2, 2);
SELECT * FROM vb ORDER BY id;
UPDATE vw SET a = 9 WHERE id = 1;
SELECT * FROM vb ORDER BY id;
DELETE FROM vw WHERE id = 2;
SELECT * FROM vb ORDER BY id;
-- I: replace with PK+unique
CREATE TABLE rp (id INT PRIMARY KEY, name VARCHAR(5) UNIQUE, c INT);
INSERT INTO rp VALUES (1,'a',1);
REPLACE INTO rp VALUES (1,'b',2);
SELECT * FROM rp;
INSERT INTO rp VALUES (1,'z',3) ON DUPLICATE KEY UPDATE c = c + 1;
SELECT * FROM rp;
-- J
CREATE TABLE al (id INT);
INSERT INTO al VALUES (1);
ALTER TABLE al ADD COLUMN d DATE NOT NULL DEFAULT '2024-01-01';
SELECT * FROM al;
ALTER TABLE al ADD COLUMN e INT NOT NULL;
ALTER TABLE al ADD COLUMN f INT DEFAULT 0 NOT NULL;
ALTER TABLE al ADD COLUMN g VARCHAR(5) NULL;
SELECT * FROM al;
ALTER TABLE al ALTER COLUMN g SET DEFAULT 'q';
INSERT INTO al (id) VALUES (2);
SELECT * FROM al ORDER BY id;
ALTER TABLE al ADD UNIQUE (id);
CREATE INDEX i1 ON al (id);
DROP VIEW IF EXISTS nv1, nv2;
-- 1093
CREATE TABLE sq (id INT, v INT);
INSERT INTO sq VALUES (1,1),(2,2),(3,3);
DELETE FROM sq WHERE id = (SELECT MAX(id) FROM sq);
SELECT * FROM sq ORDER BY id;
UPDATE sq SET v = (SELECT MAX(v) FROM sq);
SELECT * FROM sq ORDER BY id;
-- INSERT IGNORE conversions
CREATE TABLE ig (a INT NOT NULL, b VARCHAR(3), c DECIMAL(3,1), d INT CHECK (d > 0));
INSERT IGNORE INTO ig VALUES (NULL, 'abcdef', 99999, 1);
INSERT IGNORE INTO ig VALUES ('x', 'a', 'zzz', 1);
INSERT IGNORE INTO ig VALUES (1, 'a', 1, -1);
SELECT * FROM ig ORDER BY a, b;
-- dates into DATE
CREATE TABLE dd (d DATE);
INSERT INTO dd VALUES ('20240105');
INSERT INTO dd VALUES (20240105);
INSERT INTO dd VALUES ('2024-1-5');
INSERT INTO dd VALUES ('2024-01-05 13:14:15');
INSERT INTO dd VALUES ('2024/01/05');
INSERT INTO dd VALUES ('');
SELECT * FROM dd ORDER BY d;
-- show
CREATE TABLE sh (id INT PRIMARY KEY, v VARCHAR(20) NOT NULL DEFAULT 'x', n DECIMAL(5,2));
DESCRIBE sh;
SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'sh';
SELECT data_type, column_type FROM information_schema.columns WHERE table_name = 'sh' ORDER BY ordinal_position;
CREATE TABLE ch (e CHAR(5), v VARCHAR(5));
INSERT INTO ch VALUES ('ab ', 'ab ');
SELECT LENGTH(e), LENGTH(v), CONCAT(e,'|'), e = 'ab', v = 'ab' FROM ch;
-- FK
CREATE TABLE fp (id INT PRIMARY KEY);
CREATE TABLE fc (id INT, pid INT, FOREIGN KEY (pid) REFERENCES fp(id));
INSERT INTO fc VALUES (1, 99);
-- unique case
CREATE TABLE uq (c VARCHAR(3) UNIQUE);
INSERT INTO uq VALUES ('a'),('b');
INSERT INTO uq VALUES ('A');
UPDATE uq SET c = 'A' WHERE c = 'b';
SELECT * FROM uq ORDER BY c;
