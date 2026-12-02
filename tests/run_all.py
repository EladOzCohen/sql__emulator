"""Run every QA suite, each in its own process with a timeout (a bad macro can hang DuckDB).

    python tests/run_all.py

compat/  : examples from the official manuals; values on aggregate / window arguments.
mysql_qa/: what a data analyst writes, checked against SQLite or MySQL 8 behaviour.
A few failures are known and listed in KNOWN: the run fails only if a suite gets worse.
"""

from __future__ import annotations

import glob
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# suite -> number of failures that are understood and documented (see CLAUDE.md)
KNOWN = {
    # CSV typing (all-NULL / true-false columns, DOUBLE text), huge ROUND, date > 20240115
    "test_adversarial.py": 3,
    "test_analytics.py": 1,     # GROUP BY <primary key> selecting other columns
    "test_syntax.py": 39,       # user variables, most ALTER TABLE forms, a few accepted-invalid
}


def run(args: list[str]) -> tuple[int, str]:
    try:
        done = subprocess.run([sys.executable, "-B", "-u", *args], cwd=ROOT, capture_output=True,
                              timeout=240, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired:
        return -1, "TIMEOUT"
    return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")


def main() -> int:
    bad = 0
    for name, args in [("regressions", ["tests/compat/regressions.py"]),
                       ("differential", ["tests/compat/differential.py"]),
                       ("manual: mysql", ["tests/compat/run_compat.py", "--dialect", "mysql"])]:
        code, out = run(args)
        summary = [ln for ln in out.splitlines() if re.search(r"regressions:|differential:|cases ", ln)]
        print(f"{'ok  ' if code == 0 else 'FAIL'} {name:20} {summary[-1] if summary else out[-300:]}")
        bad += code != 0
    for path in sorted(glob.glob(os.path.join(ROOT, "tests", "mysql_qa", "test_*.py"))):
        name = os.path.basename(path)
        code, out = run([path])
        totals = list(re.finditer(r"checks=(\d+) failures=(\d+)", out))
        found = totals[-1] if totals else None      # the last line is the file's total
        worse = not found or int(found.group(2)) > KNOWN.get(name, 0)
        print(f"{'FAIL' if worse else 'ok  '} {name:20} {found.group(0) if found else out[-300:]}"
              + (f"  (known: {KNOWN[name]})" if name in KNOWN else ""))
        bad += worse
    print("ALL OK" if not bad else f"{bad} suite(s) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
