"""Judge a run of test_winpty_handles.py against expectations.json.

    python -I check_results.py results.xml                 # every patch applied: all pass
    python -I check_results.py results.xml --omit <patch>  # that patch's tests must fail

A skipped test counts as a failure of this check: on Windows nothing here may
skip, and a run that skipped would prove nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent


def outcomes(junit: Path) -> dict[str, str]:
    result = {}
    for case in ET.parse(junit).iter("testcase"):
        state = "passed"
        for child in case:
            if child.tag in ("failure", "error"):
                state = "failed"
            elif child.tag == "skipped":
                state = "skipped"
        result[case.get("name")] = state
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("junit", type=Path)
    ap.add_argument("--omit")
    args = ap.parse_args()

    expectations = json.loads((HERE / "expectations.json").read_text())
    seen = outcomes(args.junit)
    for name, state in sorted(seen.items()):
        print(f"{state:8} {name}")
    if not seen:
        print("no test results")
        return 1
    if "skipped" in seen.values():
        print("a test was skipped")
        return 1
    if args.omit is None:
        failed = [n for n, s in seen.items() if s != "passed"]
        if failed:
            print(f"with every patch applied these must pass: {failed}")
            return 1
        return 0
    expected = expectations[args.omit]
    missing = [n for n in expected if n not in seen]
    still_green = [n for n in expected if seen.get(n) == "passed"]
    if missing or still_green:
        print(f"without {args.omit} these must fail: still passing {still_green}, not run {missing}")
        return 1
    print(f"without {args.omit}: {expected} fail as expected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
