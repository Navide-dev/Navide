# Vendored pywinpty build

The backend's Windows terminals run on pywinpty, whose ConPTY code is the
winpty-rs crate. The wheels in `backend/vendor/wheels/` are pywinpty 3.1.0
built against winpty-rs 1.0.6 with four patches that fix handle leaks. The
backend pins them through `[tool.uv.sources]` in `backend/pyproject.toml` and
`uv.lock` (sha256).

## Why

winpty-rs 1.0.6 leaked six handles per ConPTY opened and closed (VM long run,
300 rounds: backend handles 750 → 2564, paged pool +15.6 MB), and every PTY it
created replaced the backend's stdin/stdout/stderr with console handles. The
newest upstream release (pywinpty 3.1.2 / winpty-rs 1.0.8, 2026-10-28) fixes
one of the six and the std handle swap, but still leaks the other five and
brings a thread-join hang (andfoy/winpty-rs#152; backend/pyproject.toml keeps
`<3.1.1` for it).

## What is in the wheel

| Part | Source | Pinned by |
|---|---|---|
| pywinpty (Python package, Rust extension glue) | github.com/andfoy/pywinpty tag `v3.1.0` | commit `1186861642921fb15f403abe8d2d00958e6c3ad2` |
| winpty-rs (ConPTY implementation) | crates.io `winpty-rs` 1.0.6 + `patches/` | crate sha256 `2fee3f8c627d3419a6dcdb39441a9c5274c24785009a84b72d84bd1ce3e9b958` |
| `conpty.dll`, `OpenConsole.exe`, `conpty.lib` (link only) | NuGet `Microsoft.Windows.Console.ConPTY` 1.25.260930003 | nupkg sha256 `02b07b349af66d801159bdf9e440d4a1ce78bb951f37fc8609731665afdae7ee` |
| Toolchain | Python 3.12, Rust 1.99.0, maturin 1.16.0 | `sources.json`, `build-requirements.txt` (hashes) |

`conpty.dll` and `OpenConsole.exe` are byte-identical to the ones in the
official pywinpty 3.1.0 wheels; `build.py` refuses to build otherwise, and
checks the finished wheel again. Unlike the official x64 wheel, this one does
not carry the WinPTY backend (`winpty.dll`, `winpty-agent.exe`): the backend
uses ConPTY only, and the official arm64 wheel has never had it.

The wheels are built for CPython 3.12, the version CI and the release build use.

## Patches (`patches/`, against the winpty-rs 1.0.6 crate)

| Patch | Fixes | Test that fails without it |
|---|---|---|
| `0001-close-pseudoconsole-pipe-handles.patch` | `client_pipe` and its two duplicates were never closed (3 pipe handles per PTY). They are closed once `CreatePseudoConsole` holds its own copies. | `test_pipe_handles_do_not_accumulate` |
| `0002-stop-replacing-std-handles.patch` | `CONOUT$`/`CONIN$` were opened, installed with `SetStdHandle` and never closed (2 console handles per PTY, and the backend's NUL stdin replaced). They are closed after setting the console mode; the child gets `STARTF_USESTDHANDLES` with NULL handles, as upstream 1.0.7 does. | `test_console_handles_do_not_accumulate`, `test_spawn_leaves_std_handles_alone` |
| `0003-close-write-overlapped-event.patch` | The writer's OVERLAPPED event was never closed (1 event per PTY). | `test_event_handles_do_not_accumulate` |
| `0004-close-process-handle-after-threads.patch` | `ConPTY::drop` closed `hProcess` while `PTYProcess`'s alive thread could still be about to wait on it, so the wait could land on a handle value Windows had reused. `PTYProcess` now owns the handle and closes it after joining that thread. | `test_process_handle_outlives_reader_threads` |

The tests are `backend/tests/test_winpty_handles.py` (Windows only; skipped
elsewhere). `expectations.json` maps each patch to them.

## Build

On Windows x64 or arm64, with Python 3.12, git and Rust 1.99.0:

```
python -m pip install --require-hashes -r backend/vendor/pywinpty/build-requirements.txt
python -I backend/vendor/pywinpty/build.py --arch x64 --work %TEMP%\pywinpty-build --out dist
```

`--arch arm64` on an arm64 machine. `--omit <patch>` leaves one patch out
(for the mutation check only). The `pywinpty vendor build` workflow
(`.github/workflows/pywinpty-vendor.yml`) runs exactly this for both
architectures, tests the wheels, and runs the four `--omit` builds, each of
which must turn its patch's tests red. It runs when anything here, the wheels,
the handle tests or the workflow changes.

The build is byte-reproducible on the same runner image: `build.py` links with
`/Brepro`, remaps the build and cargo directories, and sets
`SOURCE_DATE_EPOCH`. The workflow's build job therefore requires every file of
the committed wheel to match its fresh build (`verify_wheels.py --built`), which
ties the committed binaries to the sources and patches in the same commit.

Reproducible means the same toolchain, though. When the GitHub runner image or
its MSVC changes, the extension module changes with it and that check goes red
without anything here having changed: rebuild the wheels from the workflow's
artifacts and commit them again (see Updating).

## Committed wheels

Built by `pywinpty vendor build` run 50979756801 (at commit bbd51db9f, linked
with `/EMITTOOLVERSIONINFO:NO`), both tested there with all four mutation builds
red as expected. Their code sections match the previous wheels (run 47688353172)
byte for byte; only the Rich header, now gone, and the /Brepro-derived hash,
PDB GUID and timestamps differ. The PE header still records the MSVC linker's
major.minor (14.52): a runner image with 14.53 will fail the reproducibility
check again until the wheels are rebuilt.

| Wheel | sha256 | Size |
|---|---|---|
| `pywinpty-3.1.0+navide.1-cp312-cp312-win_amd64.whl` | `bfbb29662fb30bd7d16b773fc9ada4d5a3dd1ce6b78ba76265462a7d12564df2` | 872,701 bytes |
| `pywinpty-3.1.0+navide.1-cp312-cp312-win_arm64.whl` | `394fe663e23a09a2de9992aac929edb49ffc4730ee5ffd468c5739635a1b61f6` | 831,064 bytes |

`python -I backend/vendor/pywinpty/verify_wheels.py` checks these against the
table, `sources.json` and the official ConPTY binaries.

## Updating

To change a patch: edit it, push, take the wheels from the workflow run's
artifacts, replace the files in `backend/vendor/wheels/`, update the table
above and run `uv lock --upgrade-package pywinpty --no-cache` in `backend/`
(plain `uv lock` keeps the old hashes of a replaced local wheel). When upstream ships the fixes, return to
the PyPI wheel and delete this directory and `backend/vendor/wheels/`.
