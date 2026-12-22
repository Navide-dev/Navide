"""Build the patched pywinpty wheel from pinned, hash-checked sources.

Runs on Windows (x64 or arm64) with Python 3.12, Rust (sources.json's
toolchain), git and maturin (build-requirements.txt) on PATH. Nothing is
fetched that is not pinned: pywinpty by commit, winpty-rs and the ConPTY NuGet
package by sha256. The ConPTY binaries are placed where both build scripts look
for them first, so neither calls nuget.exe.

    python -I build.py --arch x64 --work C:\\b --out dist
    python -I build.py --arch x64 --work C:\\b --out dist --omit 0004-close-process-handle-after-threads.patch

`--omit` leaves a patch out; the vendor workflow uses it to show that each
patch's test fails without it. Wheels built with --omit are for that check only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(url: str, dest: Path, expected: str) -> Path:
    with urllib.request.urlopen(url) as resp, dest.open("wb") as fh:
        shutil.copyfileobj(resp, fh)
    actual = sha256(dest)
    if actual != expected:
        raise SystemExit(f"sha256 mismatch for {url}: got {actual}, want {expected}")
    return dest


def run(*cmd: str, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True, env=env)


def reproducible_env(work: Path) -> dict[str, str]:
    """The build environment: no winpty-agent or nuget, and inputs that make the
    extension module byte-reproducible on a machine with the same toolchain,
    so a committed wheel can be checked against a fresh build of its sources.

    `/Brepro` drops the MSVC linker's timestamps; the path remaps take the
    build and cargo directories out of the binary. `/EMITTOOLVERSIONINFO:NO`
    leaves out the Rich header, which records the exact compiler and linker
    builds: a runner image that moved MSVC 14.52.37029 to 14.52.37032 changed
    only that header and the /Brepro hash derived from it, and failed the check.
    The PE header still records the linker's major.minor (14.52), so a move to
    14.53 will change the build once more.
    """
    env = env_without_probed_tools()
    cargo_home = Path(env.get("CARGO_HOME") or Path.home() / ".cargo").resolve()
    env["RUSTFLAGS"] = " ".join([
        "-C link-arg=/Brepro",
        "-C link-arg=/EMITTOOLVERSIONINFO:NO",
        f"--remap-path-prefix={work}=/build",
        f"--remap-path-prefix={cargo_home}=/cargo",
    ])
    env["SOURCE_DATE_EPOCH"] = "315532800"
    return env


#: Tools the two build scripts go looking for on PATH. winpty-rs compiles the
#: WinPTY backend in when it finds winpty-agent (Git for Windows ships one);
#: both scripts run `nuget install` for an unpinned ConPTY package when the
#: binaries main() places are missing. Neither may happen here.
PROBED_TOOLS = ("winpty-agent", "nuget")


def env_without_probed_tools() -> dict[str, str]:
    """This environment with every PATH directory holding a probed tool dropped."""
    env = dict(os.environ)
    kept = []
    for entry in env.get("PATH", "").split(os.pathsep):
        held = [t for t in PROBED_TOOLS if entry and any((Path(entry) / n).is_file() for n in (f"{t}.exe", t))]
        if held:
            print(f"dropping {entry} from PATH (it holds {', '.join(held)})", flush=True)
            continue
        kept.append(entry)
    env["PATH"] = os.pathsep.join(kept)
    for tool in PROBED_TOOLS:
        if shutil.which(tool, path=env["PATH"]):
            raise SystemExit(f"{tool} is still on PATH")
    return env


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", choices=["x64", "arm64"], required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--omit", action="append", default=[])
    args = ap.parse_args()

    src = json.loads((HERE / "sources.json").read_text())
    unknown = set(args.omit) - set(src["patches"])
    if unknown:
        raise SystemExit(f"--omit names no patch: {sorted(unknown)}")

    work = args.work.resolve()
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    args.out.mkdir(parents=True, exist_ok=True)

    # pywinpty at the pinned commit.
    py_dir = work / "pywinpty"
    run("git", "init", "-q", str(py_dir))
    run("git", "fetch", "-q", "--depth", "1", src["pywinpty"]["repository"], src["pywinpty"]["commit"], cwd=py_dir)
    run("git", "checkout", "-q", "FETCH_HEAD", cwd=py_dir)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=py_dir, check=True, capture_output=True, text=True).stdout.strip()
    if head != src["pywinpty"]["commit"]:
        raise SystemExit(f"pywinpty checkout is {head}, want {src['pywinpty']['commit']}")

    # winpty-rs crate, hash-checked, then patched.
    crate = fetch(src["winpty_rs"]["url"], work / "winpty-rs.crate", src["winpty_rs"]["sha256"])
    with tarfile.open(crate) as tar:
        tar.extractall(work, filter="data")
    rs_dir = work / f"winpty-rs-{src['winpty_rs']['version']}"
    for name in src["patches"]:
        if name in args.omit:
            print(f"omitting {name}", flush=True)
            continue
        run("git", "apply", "--verbose", str(HERE / "patches" / name), cwd=rs_dir)

    # ConPTY binaries from the pinned NuGet package. pywinpty's build.rs skips
    # NuGet when winpty/ already holds them; winpty-rs's does the same for
    # target/<profile>/ next to its manifest.
    nupkg = fetch(src["conpty_nuget"]["url"], work / "conpty.nupkg", src["conpty_nuget"]["sha256"])
    nuget_dir = work / "conpty-nuget"
    with zipfile.ZipFile(nupkg) as zf:
        zf.extractall(nuget_dir)
    arch = args.arch
    dll = nuget_dir / "runtimes" / f"win-{arch}" / "native" / "conpty.dll"
    lib = nuget_dir / "runtimes" / f"win-{arch}" / "lib" / "uap10.0" / "conpty.lib"
    exe = nuget_dir / "build" / "native" / "runtimes" / arch / "OpenConsole.exe"
    official = src["official_binaries"][arch]
    for path, key in ((dll, "winpty/conpty.dll"), (exe, "winpty/OpenConsole.exe")):
        if sha256(path) != official[key]:
            raise SystemExit(f"{path.name} differs from the one in the official pywinpty 3.1.0 wheel")
    for dest in (py_dir / "winpty", rs_dir / "target" / "release"):
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dll, dest / "conpty.dll")
        shutil.copy2(exe, dest / "OpenConsole.exe")
    shutil.copy2(lib, rs_dir / "target" / "release" / "conpty.lib")

    # maturin leaves out what .gitignore lists, and pywinpty's ignores every
    # .exe and .dll; its own release workflow deletes those two lines first.
    gitignore = py_dir / ".gitignore"
    lines = gitignore.read_text().splitlines(keepends=True)
    kept = [line for line in lines if line.strip() not in ("*.exe", "*.dll")]
    if len(lines) - len(kept) != 2:
        raise SystemExit("pywinpty .gitignore does not list *.exe and *.dll once each")
    gitignore.write_text("".join(kept))

    # Point pywinpty at the patched crate and give the wheel its own version.
    cargo = py_dir / "Cargo.toml"
    text = cargo.read_text()
    old_version = 'version = "3.1.0"'
    if text.count(old_version) != 1:
        raise SystemExit("pywinpty Cargo.toml does not carry version 3.1.0 once")
    text = text.replace(old_version, f'version = "{src["version"]}"')
    text += f'\n[patch.crates-io]\nwinpty-rs = {{ path = "{rs_dir.as_posix()}" }}\n'
    cargo.write_text(text)

    dist = work / "dist"
    run(
        sys.executable, "-m", "maturin", "build", "--release", "--interpreter", sys.executable,
        "--out", str(dist), cwd=py_dir, env=reproducible_env(work),
    )
    wheels = list(dist.glob("*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"expected one wheel, got {wheels}")
    wheel = wheels[0]

    with zipfile.ZipFile(wheel) as zf:
        names = set(zf.namelist())
        for key in ("winpty/conpty.dll", "winpty/OpenConsole.exe"):
            if hashlib.sha256(zf.read(key)).hexdigest() != official[key]:
                raise SystemExit(f"{key} in the built wheel differs from the official one")
        if any(n.endswith(("winpty.dll", "winpty-agent.exe")) for n in names):
            raise SystemExit("the built wheel carries the WinPTY backend")
    final = args.out / wheel.name
    shutil.copy2(wheel, final)
    print(f"{final.name} sha256={sha256(final)}", flush=True)


if __name__ == "__main__":
    main()
