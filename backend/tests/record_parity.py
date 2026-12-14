"""Record the Rust CLI runtime's parity fixtures from main's Python readers.

    uv --project backend run python backend/tests/record_parity.py [--out DIR] [NAME ...]

Each fixture (``native/navide-cli-runtime/tests/parity/<NAME>.json``) is a
scenario of ``backend/tests/test_cli_runtime_parity.py`` and what the Python
readers return for it, read the way the log watcher reads. This writes every
fixture, or the ones named, into ``--out`` (default: the checked-in directory),
verbatim. A fixture is re-recorded in the stage that ports its CLI, so that its
diff is that CLI's evidence; recording into another directory measures what a
re-recording would change without touching the checked-in ones.

The recording runs inside pytest (``test_record_parity_fixture``), so the
suite's isolation applies: a fake home, no real CLI, no developer data.
``test_python_readers_match_the_parity_fixtures`` fails when a checked-in
fixture is not, byte for byte, what this writes now.

The output is deterministic: the scenarios use a fixed clock and fixed paths,
and a run twice in a row writes the same bytes.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "native" / "navide-cli-runtime" / "tests" / "parity"
TEST = "backend/tests/test_cli_runtime_parity.py::test_record_parity_fixture"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=FIXTURES, help="where to write (default: the checked-in fixtures)")
    parser.add_argument("names", nargs="*", help="fixtures to record (default: every one)")
    args = parser.parse_args(argv)
    env = {**os.environ, "NAVIDE_PARITY_RECORD_DIR": str(args.out.resolve())}
    # A pane mark from the shell that runs this would reach the readers.
    env.pop("NAVIDE_PANE_MARK", None)
    tests = [f"{TEST}[{name}]" for name in args.names] or [TEST]
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests]
    return subprocess.run(command, cwd=REPO, env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
