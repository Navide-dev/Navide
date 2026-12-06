"""Check the committed wheels in backend/vendor/wheels against this directory.

For each wheel the README lists: the file's sha256 matches the README, its
ConPTY binaries are the official ones (sources.json), it carries no WinPTY
backend, and its version is sources.json's. Runs anywhere (no Windows needed).

    python -I verify_wheels.py
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WHEELS = HERE.parent / "wheels"
ARCH = {"win_amd64": "x64", "win_arm64": "arm64"}


def main() -> int:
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
    for line in problems:
        print(line)
    print("ok" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
