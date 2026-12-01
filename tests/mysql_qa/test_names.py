"""Every word DuckDB reserves but MySQL does not must work as a name."""

from harness import main

MYSQL_RESERVED = set("""
add all alter analyze and as asc before between both by call cascade case change check
collate column condition constraint continue convert create cross cube cume_dist
current_date current_time current_timestamp current_user cursor database databases
declare default delete dense_rank desc describe distinct div double drop dual each else
elseif empty except exists exit explain false fetch first_value float for force foreign
from fulltext function generated get grant group grouping groups having if ignore in
index infile inner inout insert int integer intersect interval into is iterate join
json_table key keys kill lag last_value lateral lead leading leave left like limit lines
load localtime localtimestamp lock long loop match mod natural not nth_value ntile null
numeric of on optimize option optionally or order out outer outfile over partition
percent_rank precision primary procedure purge range rank read reads real recursive
references regexp release rename repeat replace require restrict return revoke right
rlike row rows row_number schema schemas select separator set show signal spatial
specific sql ssl starting stored straight_join system table terminated then to trailing
trigger true undo union unique unlock unsigned update usage use using values varchar
varying virtual when where while window with write xor zerofill
bigint binary blob char character dec decimal int1 int2 int3 int4 int8 mediumint smallint tinyint varbinary float4 float8 numeric
""".split())

EXTRA = """share at pivot unpivot qualify summarize lambda anti semi asof positional offset
end user level month year day hour minute second week quarter microsecond date time type
value name status data count total amount rate first last next position""".split()

SHAPES = [
    ("SELECT 1 AS {w}", [(1,)]),
    ("SELECT 1 {w}", [(1,)]),
    ("SELECT 1 AS {w} ORDER BY {w}", [(1,)]),
    ("WITH {w} AS (SELECT 1 AS a) SELECT a FROM {w}", [(1,)]),
    ("SELECT {w}.a FROM (SELECT 1 AS a) {w} WHERE {w}.a = 1", [(1,)]),
    ("SELECT {w} FROM (SELECT 1 AS {w}) q", [(1,)]),
    ("SELECT q.{w} FROM (SELECT 1 AS {w}) q WHERE q.{w} = 1", [(1,)]),
    ("SELECT {w} + 1, SUM({w}) FROM (SELECT 1 AS {w}) q GROUP BY {w} ORDER BY {w}", [(2, 1)]),
]


def run(q):
    reserved_by_duckdb = {k for k, category in q.con.execute(
        "select keyword_name, keyword_category from duckdb_keywords()").fetchall()
        if category != "unreserved"}
    for word in sorted((reserved_by_duckdb | set(EXTRA)) - MYSQL_RESERVED):
        for template, rows in SHAPES:
            q.expect(template.format(w=word), rows)
    # the same words must keep their syntax meaning
    q.expect("SELECT CASE WHEN 1 THEN 2 END", [(2,)])
    q.expect("SELECT CASE WHEN 1 THEN CASE WHEN 0 THEN 1 ELSE 3 END END AS end", [(3,)])
    q.expect("SELECT CASE end WHEN 1 THEN end END FROM (SELECT 1 AS end) t", [(1,)])
    q.expect("SELECT user_id FROM users ORDER BY user_id LIMIT 2 OFFSET 1", [(2,), (3,)])
    q.expect("SELECT COUNT(*) FROM users WHERE user_id = ANY (SELECT user_id FROM events)", [(5,)])
    q.expect("SELECT DATE('2024-01-01') + INTERVAL 1 DAY", [("2024-01-02",)])
    q.expect("SELECT EXTRACT(YEAR FROM '2024-05-01') year, 2 month", [(2024, 2)])
    for bad in ("SELECT * FROM users QUALIFY ROW_NUMBER() OVER (ORDER BY user_id) = 1",
                "SELECT * FROM users WHERE name ILIKE 'a%'"):
        q.expect_error(bad)
    column_names = q.run_sql("SELECT t.offset, offset FROM (SELECT 1 AS offset) t")
    if column_names.columns != ["offset", "offset"]:
        q._fail("WRONG", "column names of t.offset, offset", str(column_names.columns))


main(run)
