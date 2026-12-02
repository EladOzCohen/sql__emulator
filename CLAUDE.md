# CLAUDE.md — SQLPad project notes

Context for continuing work on this project. **Read this whole file first.** It is the
only memory that travels between computers (personal Claude memory, user skills and
conversations do not). Last full update: 2026-12-01.

**Starting on a new computer:** (1) "Setting up a computer", (2) "Current state",
(3) "MySQL (real server) mode" and "Verifying the emulator against a real MySQL 8".

## Setting up a computer

- Verified versions: Python 3.13 (Anaconda) and **DuckDB 1.5.5**. Keep that DuckDB
  version: the dialect layer relies on its behaviour (macro overload resolution,
  `old_implicit_casting`, `cast_to_type`).
- Also used: `PyQt5` (IDE), `prompt_toolkit`, `pygments`, `pandas`, `openpyxl`;
  tests use stdlib `sqlite3`. `duckdb` may not be preinstalled.
- Check what is installed first and ask before installing, e.g.
  `<python> -m pip install duckdb==1.5.5`.
- Python may not be on PATH. Typical location:
  `%USERPROFILE%\AppData\Local\anaconda3\python.exe` or `%USERPROFILE%\anaconda3\python.exe`.
- Then run `<python> tests/run_all.py` (a few minutes). Expected end: `ALL OK`.
  (Also verified with DuckDB 1.5.6: same results.)
- Only where MySQL Server 8 is installed: `pymysql` (ask first) plus the settings files
  described in "MySQL (real server) mode"; never commit them.

## What this is

**SQLPad** (GitHub repo `EladOzCohen/sql__emulator`) is a local SQL-practice tool: write
plain SQL, see formatted results, no server needed.

- **Engine:** DuckDB. The default database persists to `practice.duckdb` (gitignored);
  folder-backed databases live in `databases/` (gitignored).
- **Three interfaces:** native PyQt5 IDE, live `.sql` file watcher, prompt_toolkit REPL.
- **Databases:** every subfolder of `data/` is a database, every CSV in it a table.
- **Dialects:** `standard` (DuckDB), `mysql`, `bigquery` (GoogleSQL), and
  `mysql_server` (a real MySQL 8 server, only where one is installed).
- `mysql`/`bigquery` are **emulators**: SQL text is translated to DuckDB. NOT a real
  MySQL/BigQuery. `mysql_server` is the real thing.

## Current state (2026-12-01)

**The user's priority is MySQL mode, and they must be able to trust it.** They practise
data-analyst SQL: KPIs, ratios and conversion rates, window functions, JOINs, CTEs,
dates. In their words: if there is an ERROR it has to be a real error, not a bug in
the tool; wrong numbers are even worse.

`python tests/run_all.py` result (also verified on a fresh clone, same computer):

| Suite | Result |
|---|---|
| `compat/regressions.py` | all OK |
| `compat/differential.py` (values on aggregate/window arguments, every macro) | wrong=0 errors=0 |
| MySQL manual examples | 518: 477 pass, 0 fail, 41 documented skips |
| `mysql_qa/test_adversarial.py` | 145 checks, 7 known failures |
| `mysql_qa/test_analytics.py` | 311 checks, 1 known failure |
| `mysql_qa/test_ddl.py` | 407, 0 |
| `mysql_qa/test_functions.py` | 578, 0 |
| `mysql_qa/test_names.py` | 801, 0 |
| `mysql_qa/test_smoke.py` | 21, 0 |
| `mysql_qa/test_syntax.py` | 588 checks, 42 known failures |
| BigQuery manual examples (not part of run_all) | 786: 620 pass, 6 fail, 2 errors, 158 skips |

**No expected value was ever checked on a real MySQL server.** Ground truth was SQLite
(relational queries), the examples in the MySQL manual, and knowledge of MySQL 8.

## Open problems

### MySQL: valid SQL that fails
- `GROUP BY <primary key>` selecting the table's other columns (MySQL allows it, DuckDB
  does not). 3 known test failures. The error carries a `[SQLPad note]`.
- `@user` variables (`SET @x`, `@rn := @rn + 1`): rejected as "SQLPad limitation".
- DDL/admin not translated: `ALTER VIEW`; `ALTER TABLE` with `AFTER`, `MODIFY`, `CHANGE`,
  several actions in one statement, `ADD INDEX`; renaming a table that has an index;
  `RENAME TABLE`; `DROP INDEX .. ON`; `EXPLAIN FORMAT=..`; `EXPLAIN <table>`;
  `SHOW INDEX`. `CREATE DATABASE`, zero dates `0000-00-00`.
- DML refused on purpose (clear error, nothing changed): multi-target DELETE/UPDATE,
  WITH + DML, UPDATE IGNORE, ambiguous join matches, and other cases listed in `ddl.py`.
- `SUM(is_flag * amount)` where the flag is a real BOOLEAN column (e.g. a CSV
  true/false column): "No function matches *(.., BOOLEAN)".
- CSV typing: an all-empty column loads as VARCHAR, so `SUM(col)` or
  `1 - COALESCE(col, 0)` fails.
- Edge cases: `date_col > 20240115`; `ROUND(1e27, 2)`; multiplying several
  `ROUND(x, 12)` results overflows the DECIMAL scale.
- Mixed types such as `IFNULL(text_col, 0)`; text in arithmetic (`'1' + 1`) and text
  passed to ABS / FLOOR / CEIL / SIGN; `CAST .. AS YEAR`.

### MySQL: differences in the result
- `/` and `AVG` show full precision (MySQL shows 4 extra decimals). Use `ROUND`.
- `CONCAT` of a DOUBLE column can show `20.0 usd` (CSV decimals load as DOUBLE).
- TIME values are text. CTAS names an unaliased `COUNT(*)` column `count_star()`.
- FOREIGN KEY is dropped, including `ON DELETE CASCADE`: later data silently differs.
- UPDATE skips the case-insensitive unique check.

### MySQL: invalid SQL that is still accepted (known)
`COLUMNS(..)`, `POSITIONAL JOIN`, a bare `SELECT INTERVAL 1 DAY`, `LIMIT 10%`,
`LIMIT 1 + 1`, `FROM (VALUES (1),(2)) v(n)`, a derived table with duplicate column names,
`TRIM('a','b')`. There are surely others that no test has found.

### Refused on purpose
`date + 1` and `date - date`: MySQL runs them but returns date-as-number nonsense. The
message says to use DATEDIFF / INTERVAL. `COUNT(DISTINCT x) OVER ()` is also refused.

### BigQuery (much less QA than MySQL)
8 manual examples fail or error (some ARRAY_CONCAT_AGG ones vary in row order between
runs): ARRAY_CONCAT_AGG order, `STRUCT<..>` typed struct, struct comparison with NULL,
COLLATE, `LENGTH(bytes)`, TO_BASE64 with octal escapes. Also earlier noted:
`UNNEST(..) AS x` alias binding, `FORMAT('%T')`, `CAST AS BYTES`.
`audit_functions.py --dialect bigquery` lists 23 documented names that do not resolve
(AGG, APPROX_TOP_*, several JSON_*_ARRAY, LAX_* ...). The BigQuery cheat-sheet text in
`dialects.py` is outdated.

`audit_functions.py --dialect mysql` lists JSON_ARRAYAGG, JSON_OBJECTAGG, LOAD_FILE,
MATCH as missing; the first two are rewritten by a rule in `mysql/aggregate.py`, which
the audit cannot see.

## History: what was reported and what was done

1. **2026-11 — user reports:** `SELECT DATE_SUB('2024-05-30', INTERVAL 10 DAY)` fails;
   Tab on selected lines deleted them; no text zoom. Asked for serious syntax QA.
   Done: MySQL and BigQuery rebuilt as translation layers; QA against manual examples;
   Tab indents; zoom (A−/A+, Ctrl+wheel, remembered); "SQL" button shows the
   translation. Earlier idea "macros only, never rewrite SQL" was replaced by this.
2. **User reports a wrong KPI:** `COUNT(DISTINCT a) / COUNT(DISTINCT b)` returned
   `1.0000` instead of `0.3873`. Cause: DuckDB picks the wrong overload of a *typed*
   macro for aggregate/window arguments: `SUM(x)/2` gave 0.5, `ABS(SUM(x))` gave 1,
   silently. All typed overloads removed; `differential.py` added. It slipped through
   because the regression test checked only that queries ran, not their values.
3. **User asks for very deep MySQL QA.** Four QA subagents plus one for DDL/DML found:
   - silently wrong: `ROUND(5/8, 2)` = 0.62 (introduced by fix 2); GREATEST/LEAST
     with NULL; date column vs datetime text; CAST to DECIMAL / CHAR(n); `1--1`;
     `DELETE .. USING .. JOIN` emptied the whole table.
   - false errors: ~87 words usable as names in MySQL but not DuckDB; aliases without
     `AS`; `#` comments; scripts split wrongly; date vs `DATE_FORMAT()`; funnel flags
     `MAX(a = 'x')` in arithmetic; CONVERT, UNSIGNED, JOIN without ON, hints, DDL/DML.
   - accepted invalid: QUALIFY, DATE_TRUNC, MEDIAN, FULL JOIN, `::`, trailing commas,
     a SELECT alias in WHERE, DuckDB-only functions.
   All fixed except what "Open problems" lists. The last round of fixes was verified
   by the suites but not attacked again by an independent QA round.

## MySQL (real server) mode — the 100% answer where MySQL is installed (2026-12-01)

The user needs to trust every error and every number 100%. An emulator cannot promise
that, so on a computer with MySQL Server 8 the dialect **`mysql_server`** ("MySQL (real
server)" in the IDE combo; `-d server`; `ide_mysql.bat`) sends SQL untranslated to the
real server. Results, errors (`ERROR 1054: ...`), warnings and "n rows affected" are
MySQL's own (`Result.notes`). Where MySQL is missing it falls back to the emulator with
a message (IDE) or a clear error (CLI). `mysql` (the emulator) is unchanged.

- `sqlpad/server.py`: `ServerConnection` (pymysql, imported lazily) quacks like the DuckDB
  connection; `core` and `catalog` dispatch on `is_mysql_server`. Settings come from
  `~/.sqlpad_server.cnf` (`[client]` host/user/password; `$SQLPAD_SERVER_CNF` overrides),
  never from the repo. The account needs to create databases.
- Databases mirror the catalog: `data/<folder>` -> MySQL database, CSV -> table,
  `practice` for hand-made tables; same sync/reset rules, own keys in `_state.json`
  (`server_active`, `server_sources`). Other server databases (sakila, world) are listed;
  `sqlpad_*` (QA scratch) are hidden.
- CSV -> MySQL types: DuckDB sniffs; whole numbers INT/BIGINT; decimals DECIMAL sized
  from the CSV text (`320.00` -> scale 2, at least 10 integer digits); text
  VARCHAR(255)/TEXT; DATE; DATETIME(6) only with fractions; booleans TINYINT(1).
- Dates/times are shown as MySQL's own text; binary strings as `0x..` like the client.
- pymysql is needed only for this mode and for QA; the emulator still needs nothing new.

## Verifying the emulator against a real MySQL 8 (done once on 2026-12-01, 8.0.46)

`SQLPAD_MYSQL=1 python tests/mysql_qa/test_<name>.py` runs every check on SQLPad AND on a
scratch database (`~/.sqlpad_mysql.cnf`, `[client]` with `database=` of a scratch db
that gets wiped); the server is the truth. Kinds: WRONG (SQLPad value differs),
FALSE-REJECT, ACCEPTED-INVALID, BAD-TEST / BAD-EXPECT (the test was wrong), REFUSED-VALID
(deliberate refusal the server runs), MY-SETUP (not judged). Statements SQLPad refuses
are rolled back on the server; `SET sql_mode` / `SET NAMES` are undone after running.
`SQLPAD_MYSQL=1 python tests/compat/vs_server.py [-v]` does the same for manual cases.

First result: analytics, functions, names, smoke and 476/477 manual cases agree with the
server; no wrong value on analyst queries.
Fixed since (2026-12-01): ROUND of approximate values (text, `2.5e0`, SQRT/POW/STDDEV/...)
now uses MySQL's rint() (half to even on the double: `ROUND(2.5e0)` = 2,
`ROUND('12.345', 2)` = 12.34, `ROUND('abc', 1)` = 0) in `semantics.py`; exact values and
CSV decimal columns keep half away from zero. Tests corrected from the server: ROUND
expectation, `GROUP BY user_id` without a PK (MySQL rejects), `POSITIONAL JOIN` (valid:
an alias). KNOWN: adversarial 6, syntax 39.
Still open (server-verified):
- Text column compared with a number: `s = 0.01` / `s = 0` errors here when a value is
  not numeric ('10' to DECIMAL(3,2), 'abc'); MySQL compares as DOUBLE ('abc' = 0 is 1).
  Needs the column type at translation time (lint has the schema, translate does not).
- `DATEDIFF(..) - DENSE_RANK() OVER (..)` going negative: MySQL errors (ERROR 1690
  BIGINT UNSIGNED out of range: ROW_NUMBER/RANK/DENSE_RANK are unsigned); SQLPad returns
  a value (gaps-and-islands). DuckDB UBIGINT arithmetic is inconsistent (INTEGER - UBIGINT
  gives HUGEINT -1, literal - UBIGINT errors), so a cast alone does not emulate it.
- `'0.01' = 0` (MySQL 0, here 1); `CAST(1 - 2 AS UNSIGNED)`; derived table with
  duplicate column names; USE/FORCE INDEX of a missing index; FK to a missing table.
- `SET sql_mode = ''` is accepted but ignored (MySQL then allows loose GROUP BY).
Also fixed: text compared with a number (`zip = 2134`, `s IN (1,2)`, `'0.01' = 0`) via
`semantics.text_number_compare` (last post rule; runtime typeof; skips SET/INSERT/UPDATE).

Deep QA (in progress, 2026-12-01): `tests/mysql_qa/diff_file.py f.sql` runs every statement
on SQLPad and the server and prints only differences (neutral: both-reject = agree).
`SQLPAD_MYSQL=<cnf with an account that may create dbs> SQLPAD_MYSQL_DB=sqlpad_qa_x` gives
each parallel run its own scratch db. Plan: 3 subagents (sonnet, medium) write 200+
analyst queries each in tests/mysql_qa/deep/{aggregates,dates,windows_joins_strings}.sql
(aggregates/KPIs; dates/times; joins/windows/set ops/strings, ~15% invalid SQL), report
minimal repros by root cause; then fix, starting with WRONG. The first run was stopped
by the usage limit before reporting: restart it.
Next for the emulator: those, then the remaining open items above.
Use only synthetic or sample data for this: no data received from third parties.

## Dialect layer (how MySQL / BigQuery work)

`dialects.py` defines `Dialect`: `key`, `title`, `prompt`, `scratch`, `session` (SET
statements), `prelude` (TEMP macros), `register` (Python UDFs), `translate`, `lint`,
`explain_error`, `cheatsheet`. TEMP objects are session-only.

`core.run_statement(con, sql, dialect)`: translate → lint → execute. Errors show the
translated SQL ("ran as (DuckDB)"). **If the translator raises, nothing runs**: running
untranslated SQL once emptied a table. A rule raises `translate.UnsupportedSQL` to block
a statement with a message.

`translate.py`: tokenizer, `rewrite_calls` (function handlers), navigation helpers,
`keep_column_names`, `Translator`. Pipeline order: `name_rules` (must keep the token
count) → `pre_rules` → call handlers → `post_rules` → column naming.

MySQL session settings: `default_collation='nocase'`, `old_implicit_casting=true`,
`ieee_floating_point_ops=false` (1/0 is NULL), NULLs sort lowest.

| `sqlpad/mysql/` | Role |
|---|---|
| `names.py` | name rules: `#` comments, `1--1`, strict check, string aliases, quoting of names DuckDB reserves and of any bare alias in a SELECT list |
| `strict.py` | rejects what MySQL rejects ("Not valid in MySQL 8: ..."), with the MySQL alternative |
| `functions.py` | MySQL built-in function list (strict.py rejects other DuckDB functions) |
| `lint.py` | needs the schema: lateral aliases, date arithmetic; `[SQLPad note]` on engine errors |
| `semantics.py` | ROUND, CAST/CONVERT, GREATEST/LEAST, text branches, conditions as 1/0, datetime literals |
| `clauses.py` | joins, hints, modifiers, locks, VALUES ROW, user-variable rejection |
| `ddl.py` | CREATE TABLE as in MySQL scripts, INSERT/UPDATE/DELETE forms |
| `rules.py` | LIMIT a,b; LIKE; `<=>`, `&&`, `||`; FROM DUAL; INSERT IGNORE / REPLACE |
| `temporal.py`, `strings.py`, `numeric.py`, `control.py`, `aggregate.py`, `admin.py` | functions per area; GROUP_CONCAT, ROLLUP, aggregates; SHOW / DESCRIBE |

`sqlpad/bigquery/`: `temporal`, `strings`, `arrays`, `mathconv`, `aggregate`, `rules`,
`helpers`. `standard` dialect: no translation.

Error messages the user sees: `Not valid in MySQL 8` (real MySQL rejects it too),
`Not what you expect in MySQL 8` (date arithmetic), `SQLPad limitation` (valid MySQL),
`[SQLPad note]` (engine error that may be the tool's fault).

## QA rules and commands

```bash
python tests/run_all.py                       # run after ANY change
python tests/compat/run_compat.py --dialect mysql|bigquery [--file X] [-v]
python tests/compat/differential.py           # after touching any macro
python tests/compat/audit_functions.py --dialect mysql|bigquery
python tests/mysql_qa/test_<name>.py          # one analyst suite
```

- **Compare values, never only "it ran".**
- **Test every new rejection rule both ways.** A false rejection of valid SQL is as
  bad as a wrong value for this user.
- `tests/mysql_qa/harness.py`: `oracle` (vs SQLite), `expect`, `expect_ok`,
  `expect_error`; fixtures `TABLES`. `SQLPAD_SRC=<dir>` tests a frozen copy of
  `sqlpad/` (use it so QA subagents are not disturbed by parallel edits).
- `run_all.py` has `KNOWN` failure counts and reads each suite's **last** `checks=`
  line (reading the first once hid 7 failures). Lower KNOWN when you fix something.
- Manual cases: `tests/compat/cases/*.json`; principled skips with reasons in
  `tests/compat/known_skips*.json`.

## Gotchas learned (dialect layer)

- **Never give a macro typed overloads** (`(x VARCHAR) AS .., (x) AS ..`): with an
  aggregate/window argument DuckDB picks the wrong one and returns silently wrong
  numbers. Dispatch with `typeof()` + `cast_to_type()` in one body.
- Never define macros named like operators or core aggregates/window functions
  (they break `SUM(x)+1` and windows).
- DuckDB rejects aggregates and windows inside `TRY()`; use CASE guards.
- A TEMP macro named like a builtin shadows it; inside macros call the real one as
  `system.main.<fn>()`; some builtins call others (`round_even` calls `round`).
- A recursive macro hangs DuckDB instead of failing: run suites with a timeout and
  use `python -u` when debugging.
- DuckDB's `/` and AVG return DOUBLE, so ROUND goes through DECIMAL (semantics.py)
  to round half away from zero as MySQL does.
- Generated text may be tokenized again by a later handler (`tokenize_plain` keeps
  `E'..'` literals whole).
- When patching files from a shell, heredocs can collapse backslashes: write scripts
  to a file with an editor tool. Keep the files' CRLF endings.

## Environment & constraints

- Windows; the user's shell is PowerShell; `.bat` launchers wrap the Anaconda path.
- **The app takes no dependencies beyond what Anaconda ships** (plus DuckDB): it must
  work where nothing else can be installed, with no network.
- Keep computer-specific details (user names, personal paths, anything about where
  the user works) out of committed files.

## Git

- Own repo, branch `main`, remote `origin` = https://github.com/EladOzCohen/sql__emulator.git.
- On one computer this folder also sits inside an unrelated git repo rooted at the
  home directory: always commit to the sqlpad repo.
- The user moves between computers through GitHub: `git pull` when starting; when
  finishing offer to update this file, commit and push. Push only when they ask.
- Never commit the user's own data: a new `data/<folder>/` may hold private files
  (check `git status` before `git add`; never `git add -A` blindly).
- Do not push old local backup branches: history was rewritten once on purpose.
- `sql_cookbook_tables.zip` (untracked) is the user's original download; leave it.

## How to run

```bash
ide.bat          # native PyQt5 IDE (optional arg: a dialect)
watch.bat        # menu -> live .sql watcher
repl.bat         # menu -> interactive REPL
bigquery.bat     # watcher straight in BigQuery mode
ide_mysql.bat    # IDE straight on the real MySQL server (falls back to the emulator)

python -m sqlpad [-d standard|mysql|bigquery|mysql_server] [--db FILE] <command>
#   ide | watch [file.sql] | repl | run "<sql>" | tables | databases | sync
#   import <file> <table> [--sheet N]     CSV or Excel
#   reset <db> [-y]                       rebuild a database from its CSVs
```

`--db` / `$SQLPAD_DB` override the default database file; `$SQLPAD_DATA` overrides
`data/` (`databases/` is its sibling). `-d` aliases: `bq`, `duckdb`, `my`, `google`.

A copy of the project downloaded as a ZIP does not update with `git pull`. A user who
runs the IDE from such a copy needs the code copied over (ask first; never overwrite
`data/`, `databases/`, `*.duckdb`, `query*.sql` or `ide_settings.ini`).

## Architecture / file map (core)

```
sqlpad/
  __main__.py   CLI dispatch; --dialect flag + interactive entry menu
  core.py       connect()/connect_ex(), run_statement -> Result, import_file, list_tables
  catalog.py    folder->database mapping, ATTACH, CSV sync, reset, active-db memory
  server.py     real MySQL server backend (mysql_server dialect), CSV -> MySQL tables
  dialects.py   Dialect dataclass + registry, resolve(), cheat-sheets
  translate.py  SQL text translation toolkit
  render.py     statement splitting (dialect-aware quotes/comments), table output
  watch.py      poll the scratch file, re-run it, print results
  repl.py       prompt_toolkit prompt; .help .databases .use .sync .reset .tables
                .schema .import .read .dialect .width .quit
  ide.py        PyQt5 IDE: editor (Tab indents, zoom), highlighter, results grid,
                database tree, dialect combo, Sync, open/save, CSV export,
                "SQL" button (translation). Ctrl+Enter = statement at cursor or
                selection, Ctrl+Shift+Enter = all
query.sql, query_mysql.sql, query_bigquery.sql    scratch files
data/shop/                 customers (8 rows: customer_id,name,city,signup_date),
                           orders (15 rows: order_id,customer_id,product,category,
                           amount,order_date)
data/sql_cookbook_csv/     the 21 tables of the SQL Cookbook (emp, dept, t1..t500 ..)
tests/                     run_all.py, compat/, mysql_qa/
```

## Databases (catalog) — design and rules

- **Folder = database, CSV = table.** `catalog.ident()` turns other characters into
  `_`, prefixes a leading digit with `_`, suffixes reserved/colliding names `_2`.
  Folders starting with `.` or `_` are ignored. Only `.csv`/`.tsv` are loaded.
- One DuckDB file per database (`databases/<name>.duckdb`), ATTACHed on connect.
  The default database is named after the `--db` file stem (`practice`).
- Strict like MSSQL: unqualified names resolve only in the active database
  (`USE name;`); `db.table` works across databases (user confirmed this model).
- Active database is remembered in `databases/_state.json` (not by the watcher).
- A CSV is (re)loaded only if new or its mtime/size changed, so dropped tables are
  not resurrected and DML survives restarts. `reset` rebuilds from the CSVs and
  destroys changes (confirmation required).
- User decisions: changes persist plus a Reset button.

## Gotchas learned (app)

- A loose file in `data/` is not a table; only files in `data/<folder>/` load.
- DuckDB locks database files: while the IDE is open, CLI commands on them fail.
  Test in a temp workspace (`$SQLPAD_DATA`, temp `--db`), or attach READ_ONLY.
- Headless GUI check: `win.setAttribute(Qt.WA_DontShowOnScreen)`, `win.show()`,
  `win.grab().save("x.png")`.
- CSV/TSV import uses DuckDB `read_csv_auto`; Excel uses pandas + openpyxl.
- `USE x` returns one `Success` column; `run_statement` treats it as no result.
- `LF will be replaced by CRLF` on commit is harmless.

## Backlog (nothing committed to)

- Per-folder column type overrides (all-empty and true/false CSV columns).
- Load `.xlsx` files placed inside `data/<folder>/`.
- CLI `--use <db>`; REPL `.export`; watcher header with the active database.
- Update the BigQuery cheat-sheet; BigQuery open items above; README is not updated
  for the dialect layer.

## Working with this user

- **Reply in Hebrew**, short and direct. Code, comments and identifiers in English.
- Windows + PowerShell. Ask before deleting or moving data files; ask rather than
  guess. Step-by-step guidance for setup tasks.
- They rely on the results, so report plainly what was verified, what was not, and
  your own mistakes. Do not claim "it works" beyond what a test showed.
- **"משטר צנע" (token-frugal mode)**, when they ask for it (their skill `tzena-mode`
  may be missing on this computer, so the rules are here): save tokens as long as
  quality does not suffer; where you are highly confident saving would hurt, spend
  what is needed and say so. You lead, decide and review. Delegate only technical,
  well-specified work that would pull much output into your context, with explicit
  cheap settings: haiku/low for running tests and searching; sonnet/low for precise
  mechanical edits and routine tests; sonnet/medium for bounded work needing
  judgment; keep design, root-cause analysis, safety and final review yourself.
  Fresh agents with short self-contained briefs and short reports; parallel writers
  get separate files; verify their claims by comparing actual results to expected.

## RESUME HERE (2026-12-01, stopped mid-work)
Deep QA ran (3 agents, ~1170 queries; files and minimal repros in tests/mysql_qa/deep/).
WIP commit (NOT pushed, NOT copied to the main folder, full suite NOT yet run on it):
DATE '..' + INTERVAL; DATE()/CAST AS DATE/DATETIME via _my_date/_my_timestamp ('20240131',
invalid -> NULL); CAST text AS SIGNED/DECIMAL by leading number; collation
nocase.noaccent; LEAST/GREATEST by collation; DOUBLE -> text without '.0' (CONCAT,
GROUP_CONCAT); integer literals next to + - * (and SELECT-list items in WITH RECURSIVE)
-> BIGINT. Each was checked against the server by hand.
Next: run tests/run_all.py and diff_file.py on the deep/*.sql files; fix regressions;
then commit, copy changed sqlpad/ files to the main folder, push. Still to fix:
DATE_ADD(NULL, ..) (cast_to_type error), DATE_FORMAT(x, NULL / '') -> NULL, ROLLUP tie
order with a user ORDER BY (append GROUPING keys), GROUP_CONCAT() OVER and bad INTERVAL /
EXTRACT units (DAYS, dow) should be rejected, JOIN USING column order for SELECT *,
lateral-alias lint uses all tables' columns, TIME + INTERVAL -> NULL, DATETIME(3) text.

## RESUME HERE (2026-12-02, usage limit)
Branch claude/mysql-project-setup-673866 has today's verified work (run_all ALL OK; NOT yet
pushed, NOT copied to the main folder): schema hook (semantics.prepare/SCHEMA/TABLES), text
as numbers, precision.py (/ and AVG scale), CSV decimals -> DECIMAL (catalog), ROLLUP order /
USING * order / window + duplicate-column rejections (merged agent branch), reserved-word
aliases (names.reserved_aliases, 262 words from the server), CTE without RECURSIVE,
DISTINCT + ORDER BY (3065), CAST(5/2 AS SIGNED) = 3, TRUE + TRUE, IF('a',..), DECIMAL clamp.
Two fix agents were STOPPED mid-work; their worktree branches may hold partial commits:
  worktree-agent-ab7e72679b293a242 (dates; must also fix: d + INTERVAL 30 DAY and
  + INTERVAL 1 MONTH in ONE query return the same value - DuckDB merges the calls)
  worktree-agent-ac6767341592ec84a (DDL/DML: INT column rounding of c/2, AUTO_INCREMENT burnt
  by failed inserts, transactions after an error / implicit commits, error 1093, ...)
Next: inspect both branches (git log), merge what passes run_all, finish the rest, run the
deep/*.sql differentials, then copy changed sqlpad/ files to the main folder and push.
