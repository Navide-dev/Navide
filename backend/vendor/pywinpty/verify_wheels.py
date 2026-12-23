"""Check the committed wheels in backend/vendor/wheels against this directory.

For each wheel the README lists: the file's sha256 matches the README, its
ConPTY binaries are the official ones (sources.json), it carries no WinPTY
backend, and its version is sources.json's. Runs anywhere (no Windows needed).

    python -I verify_wheels.py
    python -I verify_wheels.py --built DIR   # also: a fresh build reproduces them

With --built, every wheel in DIR must match the committed wheel of the same
name file by file: the build is byte-reproducible (see build.py), so this ties
the committed binaries to the sources and patches here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WHEELS = HERE.parent / "wheels"
ARCH = {"win_amd64": "x64", "win_arm64": "arm64"}


def contents(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as zf:
        return {n: hashlib.sha256(zf.read(n)).hexdigest() for n in zf.namelist()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--built", type=Path)
    args = ap.parse_args()
    src = json.loads((HERE / "sources.json").read_text())
    listed = dict(re.findall(r"\| `(pywinpty-[^`]+\.whl)` \| `([0-9a-f]{64})` \|", (HERE / "README.md").read_text()))
    present = {p.name for p in WHEELS.glob("*.whl")}
    problems = []
    if set(listed) != present:
        problems.append(f"README lists {sorted(listed)}, directory holds {sorted(present)}")
    for name in sorted(present & set(listed)):
        path = WHEELS / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != listed[name]:
            problems.append(f"{name}: sha256 differs from the README")
        if not name.startswith(f"pywinpty-{src['version']}-"):
            problems.append(f"{name}: version is not {src['version']}")
        arch = next((a for tag, a in ARCH.items() if name.endswith(f"-{tag}.whl")), None)
        if arch is None:
            problems.append(f"{name}: unknown platform tag")
            continue
        official = src["official_binaries"][arch]
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            for key in ("winpty/conpty.dll", "winpty/OpenConsole.exe"):
                if key not in names or hashlib.sha256(zf.read(key)).hexdigest() != official[key]:
                    problems.append(f"{name}: {key} is not the official binary")
            if any(n.endswith(("winpty.dll", "winpty-agent.exe")) for n in names):
                problems.append(f"{name}: carries the WinPTY backend")
    if args.built is not None:
        built = sorted(args.built.glob("*.whl"))
        if not built:
            problems.append(f"no wheel in {args.built}")
        for wheel in built:
            if wheel.name not in present:
                problems.append(f"{wheel.name}: no committed wheel of that name")
                continue
            ours, theirs = contents(wheel), contents(WHEELS / wheel.name)
            for name in sorted(ours.keys() | theirs.keys()):
                if ours.get(name) != theirs.get(name):
                    problems.append(f"{wheel.name}: {name} differs from a fresh build")
    for line in problems:
        print(line)
    print("ok" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
