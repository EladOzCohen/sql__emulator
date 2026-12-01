CREATE TABLE e (id INT, sal INT);
CREATE TABLE o (d INT);
INSERT INTO e VALUES (1,100),(2,200);
SELECT id, sal * 2 AS d FROM e WHERE d > 100;
SELECT id, sal * 2 AS d, d + 1 AS x FROM e;
