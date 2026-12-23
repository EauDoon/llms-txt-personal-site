#!/usr/bin/env python3
"""Run the Python test suite with one process per CPU core.

    python scripts/run_tests.py
    python scripts/run_tests.py --jobs 1

Each tests/test_*.py file runs in its own Python process, so files cannot
affect each other. The result is the same as
"python -m unittest discover -s tests": every file must run at least one test
and every test must pass. Output is printed for files that fail, and the
slowest files are listed at the end.
"""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from console_output import configure
from version import __version__

ROOT = Path(__file__).resolve().parents[1]
RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
SKIPPED = re.compile(r"^OK \(.*?skipped=(\d+)", re.MULTILINE)


def run_file(path):
    """Return (name, passed, tests run, skipped, seconds, output) for one test file."""
    started = time.monotonic()
    environment = dict(os.environ, PYTHONIOENCODING="utf-8")
    done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(path.parent), "-p", path.name],
                          cwd=path.parent.parent, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace", check=False)
    ran, skipped = RAN.findall(done.stdout), SKIPPED.findall(done.stdout)
    count = int(ran[-1]) if ran else 0
    # An import error or an empty file must not read as a pass.
    return (path.name, done.returncode == 0 and count > 0, count, int(skipped[-1]) if skipped else 0,
            time.monotonic() - started, done.stdout)


def main(argv=None):
    configure()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1, help="processes to run at once")
    parser.add_argument("--tests", type=Path, default=ROOT / "tests", help="directory that holds test_*.py")
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    # Start the largest files first, so a slow one does not run alone at the end.
    files = sorted(args.tests.resolve().glob("test_*.py"), key=lambda path: (-path.stat().st_size, path.name))
    if not files:
        print("no test files in %s" % args.tests, file=sys.stderr)
        return 1
    results = []
    started = time.monotonic()
    with ThreadPoolExecutor(args.jobs) as pool:
        for future in as_completed([pool.submit(run_file, path) for path in files]):
            result = future.result()
            results.append(result)
            name, passed, count, skipped, seconds, output = result
            if passed:
                print("ok    %-34s %3d tests%s in %.1fs" % (name, count, ", %d skipped" % skipped if skipped else "",
                                                            seconds), flush=True)
            else:
                print("FAIL  %s\n%s" % (name, output), flush=True)
    failed = sorted(result[0] for result in results if not result[1])
    print("\n%d tests in %d files, %d skipped, %.1fs with %d processes"
          % (sum(result[2] for result in results), len(results), sum(result[3] for result in results),
             time.monotonic() - started, args.jobs))
    print("slowest: %s" % ", ".join("%s %.1fs" % (result[0], result[4])
                                    for result in sorted(results, key=lambda item: -item[4])[:5]))
    if failed:
        print("FAILED: %s" % ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
