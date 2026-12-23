# Contributing to Navide

Thank you for your interest in contributing!
<!-- 感謝你對 Navide 的貢獻興趣！ -->

---

## Table of Contents

- [Asking Questions](#asking-questions)
- [Reporting Bugs](#reporting-bugs)
- [Requesting Features](#requesting-features)
- [Development Setup](#development-setup)
- [Submitting a Pull Request](#submitting-a-pull-request)
- [Code Style](#code-style)
- [Commit Format](#commit-format)
- [Documentation](#documentation) (including [Build for Navide](docs/en-US/build-for-navide.md) for plugin authors)

---

## Asking Questions / 提問

Usage questions and open-ended ideas belong in [GitHub Discussions](https://github.com/Navide-dev/Navide/discussions) — use **Q&A** for help and **Ideas** for early proposals. Issues are reserved for confirmed bugs and concrete feature requests.

> 使用問題與尚未成形的想法請到 [GitHub Discussions](https://github.com/Navide-dev/Navide/discussions)（Q&A 提問、Ideas 討論構想）；Issue 保留給已確認的 bug 與具體的功能需求。

---

## Reporting Bugs / 回報 Bug

Please open a [GitHub Issue](https://github.com/Navide-dev/Navide/issues/new?template=bug_report.yml) using the bug report template.
Include a clear description, steps to reproduce, and any relevant logs or screenshots.

> 請開 [GitHub Issue](https://github.com/Navide-dev/Navide/issues/new?template=bug_report.yml) 並填寫 bug 回報模板，包含重現步驟與相關 log。

---

## Requesting Features / 功能建議

Open a [GitHub Issue](https://github.com/Navide-dev/Navide/issues/new?template=feature_request.yml) with the feature request template.
Describe the problem you are trying to solve and the solution you have in mind.

> 請開 [GitHub Issue](https://github.com/Navide-dev/Navide/issues/new?template=feature_request.yml) 並描述你想解決的問題與建議的解法。

---

## Development Setup / 開發環境設定

**Requirements:** Bun (the version pinned in `.bun-version`), Python 3.12+, uv 0.11+, Go 1.27.x
for the packaged Plans fixture, and macOS 13+ on Apple silicon, Linux x64, or Windows x64.
Node.js 22.12+ (22.x) and pnpm 10+ are still needed for `./release.sh`, `./build.sh`
and the one test that plays an external plugin author who uses pnpm. Node.js is
also needed for the `node scripts/…` helpers run directly below.
Rust 1.85+ (`rust-version` of `native/navide-cli-runtime`) is needed only to
change a CLI declaration or to build or test that crate: the app and its tests
read the checked-in copies of the declarations, and no app code calls its
reader yet.
`cargo test --locked --manifest-path native/navide-cli-runtime/Cargo.toml`
tests it.

```bash
git clone https://github.com/Navide-dev/Navide.git
cd Navide

bun install
uv --project backend sync

bun run dev
```

Daily development — install, `bun run dev`, typecheck, tests and builds — runs on
Bun. pnpm still works for all of it (`pnpm install`, `pnpm dev`, …), and the local
release scripts `./release.sh` and `./build.sh` still use pnpm and Node.js 22.
Electron downloads its binary lazily and electron-vite does not trigger that
download, so after a fresh `bun install` run `bun node_modules/electron/install.js`
once before the first `bun run dev`; otherwise it fails with `Electron uninstall`.
Do not mix `bun install` and `pnpm install` in one `node_modules`; if you did,
delete `node_modules` and reinstall with one of them.

The `bun run dev` command starts Electron, Vite dev server, and the Python FastAPI backend together.

> `bun run dev` 會同時啟動 Electron、Vite dev server 和 Python FastAPI backend。

### CLI accounts in a development backend

A backend that is not the packaged app (`bun run dev`, dev web mode, or any
backend with `AGENT_TEAM_DATA_DIR` set) shares the real `~/.navide/cli-profiles`
folder and the CLIs' real config homes with the installed app, so it keeps its
hands off them:

- It cannot read sign-in copies the installed app keeps in the OS secret store
  (macOS Keychain, Linux Secret Service), so those accounts show as signed out.
- It refuses to switch an account when the switch would rewrite a real live
  login (`~/.codex/auth.json`, `~/.kimi-code/credentials`, `~/.claude`, or
  another CLI's file under your home folder): the switch returns an error and
  writes nothing. Switch accounts in the installed app.
- It never moves codex or kimi to one config folder per account, and ignores
  that move if the installed app made it.

Known limitation (installed app): once codex or kimi accounts each have their
own config folder, a pane put on an account other than the active one runs on
that account, but the usage figures shown are the active account's; such a
pane has no usage reading of its own.

### Git hooks

Point Git at the tracked hooks once per clone:

```bash
git config core.hooksPath .githooks
```

`.githooks/pre-commit` refuses a commit whose staged `.ts`/`.vue`/`.py` files
import a relative module that is not in the index. Several sessions share one
working tree here, so a commit can carry a file that references a sibling still
unstaged or untracked; the local typecheck passes because the file is on disk,
and only CI fails. Stage the missing file too or drop the import; `--no-verify`
bypasses the check when you know what you are doing.

Both `.githooks/pre-commit` (staged changes) and `.githooks/pre-push` (every
commit about to be pushed) also run the secret scan CI runs, gitleaks with
`.gitleaks.toml`, so a finding stops you locally instead of failing the
`Secret scan` workflow after the push. Install it with `brew install gitleaks`;
without it the hooks print a warning and skip the scan. Record a false positive
by adding its fingerprint to `.gitleaksignore`, which CI reads as well.

The scan is a backstop, not the rule. The rule is that secrets never leave the
machine (see "Secrets never leave the machine" in
[Architecture](docs/en-US/architecture.md#trust-boundaries)): no real API key,
token, password or signing key goes into a commit, branch, PR, issue,
CHANGELOG, test fixture, log or screenshot, and none is uploaded to Navide
Cloud, S3 or a backup. Tests build fake values at run time (for example
`['sk', 'test', label].join('-')`) instead of writing a key-shaped literal. A
key that reached git history is compromised even after the commit is
rewritten: rotate it.

> 每個 clone 執行一次 `git config core.hooksPath .githooks`。pre-commit 會擋下
> 「staged 的檔 import 了還沒進 index 的相對模組」——本機 typecheck 看得到工作樹的檔所以會過，
> 只有 CI 會紅。pre-commit 與 pre-push 也會跑和 CI 相同的 gitleaks 密鑰掃描；誤判請把
> fingerprint 加進 `.gitleaksignore`。掃描只是最後一道防線：金鑰絕不上雲、絕不進 git 與任何歷史，
> 測試假值一律執行期拼接；金鑰一旦進過 git 歷史就視同外洩，要換掉。

---

## Submitting a Pull Request / 提交 PR

1. Fork the repository and create a feature branch:
   ```bash
   git checkout -b feat/your-feature
   ```
2. Make your changes.
3. Run the test suite:
   ```bash
   bun run test:run
   uv --project backend run pytest backend/tests
   ```
   > **`bun test` is not `bun run test:run`.** Bare `bun test` starts Bun's own
   > test runner, not Vitest, and ignores `vitest.config.ts` (projects, aliases,
   > global setup), so its results mean nothing. Always use `bun run test:run`;
   > never `bun run test` either, which starts Vitest in watch mode and hangs.
   >
   > `src/main/plugins/pluginExternalWorkspace.test.ts` plays an external plugin
   > author who uses pnpm, so it needs a real `pnpm` (10.x) on `PATH`. It is not
   > skipped without one: it fails with `Executable not found in $PATH: "pnpm"`.
   > CI installs pnpm for that test.

   The root config covers the Host and the workspace packages; the
   first-party plugins (Git, Mini-IDE, Browser, Plans) are tested in their own
   repositories, `Navide-dev/navide-<name>`.
   While iterating, run only what your change can affect, then the full suites
   above before you push (CI and the release gates always run them in full):
   ```bash
   bun run vitest run --changed origin/main        # tests importing changed files
   node scripts/changed-backend-tests.mjs           # backend tests for changed files
   node scripts/changed-backend-tests.mjs --list    # just print the selection
   scripts/isolated-pytest.sh backend/tests --lf    # re-run last failures
   ```
   `changed-backend-tests.mjs` compares against `origin/main` (pass another
   base as its first argument; pytest arguments go after `--`) and runs
   pytest through `scripts/isolated-pytest.sh`, the release gate's isolation:
   a throwaway HOME, no reach to the real keychain, and `uv run --no-sync`
   (macOS and Linux). It selects
   changed test files, the tests that import or patch a changed backend
   module directly, and the tests that name a changed non-backend file; a
   change to conftest, test helpers, `pyproject.toml` or the lock runs the
   whole suite. It does not follow indirect imports, so it can miss a
   breakage the full suite catches.

   Before pushing, one command runs what most often turns CI red, in minutes
   rather than a 20-30 minute CI round trip:
   ```bash
   git add -A                             # the fingerprint checks read the index
   node scripts/pre-push-check.mjs        # macOS and Linux
   node scripts/pre-push-check.mjs --list # just print what would run
   ```
   It always runs the repository-scanning guards `vitest --changed` cannot
   select, `tests/infrastructure` and the official plugin fingerprints; then
   what the change calls for (Python compile and ruff, lockfile parity,
   typecheck, the i18n test folder, the contract fixtures, the marketplace
   checks); then `vitest --changed` and `changed-backend-tests.mjs`. It warns
   when the branch is behind `origin/main` but never merges, waits while the
   1-minute load is 60 or above, queues behind any other run in this clone's
   worktrees, and prints each check's result and time. Any failure exits
   non-zero. It does not replace CI: other platforms, the full suites and the
   build still run only there.
4. Run type checks:
   ```bash
   bun run typecheck
   ```
5. If you touched the cross-device path (`server_link.py`, `remote_roster.py`,
   `trust_store.py`, or the Navide-Server wire protocol), run the end-to-end
   check against a local server. The in-process tests use a fake server, so they
   agree with whatever this repository believes the contract is — including
   where it is wrong. This one talks to the real thing:
   ```bash
   NAVIDE_WS=ws://localhost:8787/ws \
     uv --project backend run python backend/scripts/verify_server_link.py
   ```

   > 動到跨裝置那條路徑時必跑。in-process 測試用的是假 server，會照著我們對契約
   > 的理解回應——包含理解錯的地方；這一支打的是真的對端。
6. Commit your changes following the [commit format](#commit-format) below.
7. Push and open a pull request against `main`.

Please fill in the pull request template — include a summary of changes and how you tested them.

CI retains complete frontend and backend suites on macOS, Linux and Windows.
Static checks run once, while application builds and artifact integration tests
run separately from ordinary frontend tests. The `Lint and test` status requires
the test/build matrices, packaged Plans, marketplace contracts, deterministic
speech sidecar tests and dependency audit to succeed. On a pull request, a
change confined to the renderer, preload or e2e (frontend-only) skips the backend
jobs, and a change confined to `backend/tests/` skips the frontend and build
jobs; `scripts/ci-changed-scopes.mjs` holds the rules, runs everything when
unsure, and pushes to `main` always run everything. CI does not run Electron
UI automation; test UI changes manually. To reproduce the build check locally,
run `bun run build`. See [CI and CLI regression infrastructure](docs/en-US/ci-and-cli-regression.md)
for suite ownership, provider isolation, contract coverage and diagnostics.

CI installs, typechecks, tests and builds on Bun (`bun install --frozen-lockfile`, version pinned in `.bun-version`), and the release workflow builds and packages on Bun (electron-builder on Windows runs on Node.js). Local development can use Bun or pnpm; `./release.sh` and `./build.sh` use pnpm. Both lockfiles are kept: when you change a dependency, run `bun install` and `pnpm install` so `bun.lock` and `pnpm-lock.yaml` resolve the same versions; CI fails on a stale `bun.lock` and, via `scripts/check-lockfile-parity.mjs`, whenever the two locks resolve different packages.

> Fork 後建立 feature branch，跑測試與型別檢查無誤後，依照下方 commit 格式提交，並開 PR 至 `main`。
>
> CI 以 Bun 安裝、型別檢查、測試與建置（`bun install --frozen-lockfile`，版本固定於 `.bun-version`），release workflow 也以 Bun 建置與打包（Windows 上的 electron-builder 以 Node.js 執行）。本機開發可用 Bun 或 pnpm；`./release.sh` 與 `./build.sh` 使用 pnpm。兩份 lockfile 都保留：變更依賴時請同時執行 `bun install` 與 `pnpm install`，讓 `bun.lock` 與 `pnpm-lock.yaml` 解析出相同版本；`bun.lock` 過期、或兩份 lock 解析出不同套件時（由 `scripts/check-lockfile-parity.mjs` 檢查）CI 會失敗。
>
> **`bun test` 不等於 `bun run test:run`。** 直接執行 `bun test` 會啟動 Bun 自己的測試執行器而不是 Vitest，並忽略 `vitest.config.ts`，結果沒有意義；請一律使用 `bun run test:run`，也不要用 `bun run test`（會以 watch 模式啟動 Vitest 而卡住）。`pluginExternalWorkspace.test.ts` 模擬使用 pnpm 的外部外掛開發者，本機需要在 `PATH` 上有真正的 `pnpm`（10.x）；沒有時它不會被略過，而是以 `Executable not found in $PATH: "pnpm"` 失敗。

---

## Code Style / 程式碼風格

**TypeScript / Vue**
- Match existing style and patterns in the codebase.
- No new dependencies without prior discussion in an Issue.

**Python**
- Follow PEP 8.
- Run `uv --project backend run pytest backend/tests` before committing.

**UI text and docs**
- Follow the [glossary](docs/en-US/glossary.md): "Navide plugin" and "Navide
  Marketplace" for Navide's own packages, "CLI extension" for an AI CLI's own,
  "Agent Assets" for the Settings group of MCP, Skills, Prompts, Memory,
  Credentials & Keys and Extensions. Page names follow the Settings sidebar.
  Never write plugin, extension or marketplace bare; a locale test fails the
  build if you do.

**Adding a CLI agent**
- Follow [`docs/adding-a-cli-vendor.md`](docs/adding-a-cli-vendor.md). A CLI is
  declared once, in `native/navide-cli-runtime/src/vendors/<key>.rs` (launch,
  resume, label, order); the backend's vendor module and the frontend's agent
  spec read that declaration with `declared(...)`, and nothing is registered by
  hand — never an `if agent_key == "<yours>"` branch in a shared module.
- After changing a declaration, regenerate the checked-in copies the backend
  and frontend read, from the repository root, and commit them with it:
  `NAVIDE_DECLARATIONS_WRITE=1 cargo test --offline --manifest-path native/navide-cli-runtime/Cargo.toml --test checked_in`.
  Plain `cargo test` fails with that command when they are stale.

**Tests that have to pass on macOS, Linux and Windows**

CI runs both suites on all three. Most tests that fail on only one platform
are correct code plus a test that answered a platform question itself instead
of asking the seam the code under test asks. Two rules keep that out:

- *Do not build a platform-dependent value by a different route than the
  module under test.* If the module gets a path from `join()`, a PATH from
  `os.pathsep`, a shell from `osplat.paths.shell_command()`, or kills through
  `osplat.process_tree.kill()`, the test uses the same call — never a
  `'/tmp/…'` literal as a fake-fs key, a `.split(":")`, a bare `/bin/sh`, or a
  stub of `os.kill` under that module. The two spellings agree on the platform
  you wrote the test on and disagree on exactly one other; and a stub that
  lands under the seam does something worse than fail there — on Windows
  `os.kill` is never reached, the real call raises an equivalent error, and
  the test passes while executing none of what it claims. Stub the seam for
  *which* pids are signalled; only a test about *how* (the signal itself) may
  stub `os.kill`, gated on the capability (`skipif(not hasattr(signal,
  "SIGKILL"))` — say what you need, not which OS you think you are on). A
  literal that is a spec constant (`STATUS_CONTROL_C_EXIT`) or a value the test
  itself set is fine to assert; a value the current platform decides (an OS
  error message) is not. `backend/tests/test_cross_platform_test_hygiene.py`
  and `src/main/crossPlatformTestHygiene.test.ts` ratchet the shapes that can be
  matched statically; the rest is this paragraph.
- *Take the platform as an input; do not ask the host.* Code that computes
  another platform's paths should take the platform as a parameter and pick
  `path.win32`/`path.posix` (or the osplat layout class) from it, the way
  `resolveBackendDataDir` in `src/main/ui-settings-bootstrap.ts` does. Then a
  test can assert all three answers on any runner — the fastest one, minutes
  before the Windows job reports. `src/main/backend-ws-token-parity.test.ts`
  does exactly this: the macOS runner asserts the Linux answer by driving
  `_linux.LinuxLayout` directly and comparing with the Python side.

**Running the backend suite as Windows before pushing**

The Windows CI job takes 20+ minutes round-trip, and most of what it catches
is the first rule above. `backend/tests/osplat_win_swap.py` catches that class
on this machine in minutes: it swaps `osplat.paths` (optionally
`osplat.platform_id`) for the Windows implementation before anything imports
the feature code, so every `home_env_var()` / `config_home()` /
`shell_command()` caller computes the Windows answer and every seam-keyed
skip falls the way it falls on Windows.

```sh
# the files you touched — seconds
OSPLAT_SWAP=paths uv --project backend run pytest backend/tests/test_host_shell.py -p tests.osplat_win_swap
# the whole suite — a couple of minutes
OSPLAT_SWAP=paths,platform_id uv --project backend run pytest backend/tests -p tests.osplat_win_swap
```

The swapped run has about 300 extra skips — the tests that drive a real
`git`/`gh` through the seam,
which the Windows resolver (`PATHEXT`: `git.exe`, never `git`) cannot find
on a POSIX host. The CLI coverage gate also rejects skipped required cases;
a swapped full run can therefore fail that gate and does not qualify as a
native-platform result. Prefer focused files for this diagnostic. A new
assertion failure here can indicate a test that answered a platform question
by a different route than the code under test — fix the test the way the
rule above says, not by gating it on `sys.platform`. A test that needs a
real program says so through the seam too:
`skipif(osplat.paths.resolve_program("git") is None)` for a binary,
`osplat.paths.executable_candidates("gh") != ["gh"]` for a `#!/bin/sh` fake
found by bare name. (The run also writes
`backend/agent_team_backend/git_askpass_helper.cmd`, as Windows does; it is
gitignored.) The swapped run finishes sooner only because those skipped
tests are the subprocess-heavy ones — every `git_service` test spawns real
git several times — not because anything runs faster; it runs fewer tests,
so it is a second pass before pushing, never a replacement for the normal
run.

What it verifies: path and environment arithmetic (`APPDATA`, `USERPROFILE`,
`PATHEXT` candidate lists, `cmd.exe` argv shapes), seam-keyed skips, and the
feature code that branches on `platform_id`. What it cannot verify requires a
real Windows host (CI, or a VM): a real DPAPI round-trip (`CryptProtectData`),
real `icacls` ACLs, the `ctypes.WinDLL` prototype bindings and `_win_error`,
real `CommandLineToArgvW` parsing, Job Object kill-on-close semantics,
ConPTY I/O / EOF / resize, the `WinError 1314` symlink branch, psutil's
Windows-only `private` / `peak_wset` fields, whether the rendered PowerShell
hook scripts actually run, and the win-only `sys.platform` arms inside the
`test_osplat.py` allowlist. Do not swap `secret_files`, `terminal_backend`,
`process_tree` or `resource_probe` to get at those: their Windows
implementations reach `WinDLL`, `winpty` and `icacls` at call time, so on a
POSIX host every caller fails on the missing binding, not on anything the
test asserts (the plugin refuses them for that reason).

The native Windows suite does exercise real ConPTY output, EOF and process-tree
cleanup in `backend/tests/test_windows_conpty_real.py`; its basic resize test
checks that resizing succeeds. Those guarantees come from the Windows run,
not the swapped-platform run, and do not certify a frozen release's bundled
console host.

> 請與現有程式碼風格保持一致。Python 提交前請執行完整 backend tests。
> 新增 CLI 整合請依 `docs/adding-a-cli-vendor.md`，一家一檔，不要在共用模組加分支。
> 測試要在三個平台都過：不要繞過被測程式用的 seam 自己造路徑／平台答案
> （`join()`、`os.pathsep`、`osplat.*`——被測程式怎麼拿，測試就怎麼拿；stub 停在 seam，
> 不停在 seam 底下的 `os.kill`）；算別的平台的路徑時把 platform 當參數傳、不要問 host，
> 這樣三個平台的答案在任何 runner 都能斷言。
> 推 CI 前先用 `-p tests.osplat_win_swap` 把後端 suite 當 Windows 跑一次（改到的檔案幾秒、全套約十分鐘）；
> 它只換 `osplat.paths`／`platform_id`，換不到 DPAPI／ConPTY／Job Object 那些真實行為——那些只有 Windows CI 或 VM 驗得到。

---

## Commit Format / Commit 格式

This project follows [Conventional Commits](https://www.conventionalcommits.org/):

```
type(scope): short description

Examples:
feat: add manager coordination mode
fix(analyzer): handle empty ollama response
docs: update quick start instructions
refactor(terminal): simplify PTY write path
test: add tests for sentinel detection
chore: update electron to v44
```

| Type | Use for |
|---|---|
| `feat` | New feature |
| `fix` | Bug fix |
| `docs` | Documentation only |
| `refactor` | No behavior change |
| `test` | Tests only |
| `chore` | Build / tooling / dependencies |

---

## Code of Conduct

This project follows the [Contributor Covenant Code of Conduct](CODE_OF_CONDUCT.md).
By participating you agree to abide by its terms.

> 本專案遵循 [Contributor Covenant 行為準則](CODE_OF_CONDUCT.md)，參與即表示同意遵守。

## Documentation

User-facing behavior changes must update the relevant canonical document under [`docs/en-US/`](docs/en-US/README.md), synchronize an existing localized counterpart in the same change, and add an entry under `CHANGELOG.md`'s Unreleased section. Avoid describing configurable registries with fixed counts, document any new external data flow in `docs/en-US/privacy.md`, and keep future vision distinct from shipped capability claims.

Building a Navide plugin, as opposed to changing Navide, starts at [Build for Navide](docs/en-US/build-for-navide.md): one page from `navide-plugin init` (run from the `plugin-packages` GitHub Release; the packages are not on npm) through self-checks, Developer Mode and the Marketplace's application, Testplace, review, update and yank steps, with [the plugins we would like to see](docs/en-US/plugin-ideas.md). Open a Discussion in **Plugin ideas** before taking one up and in **Show and tell** when it ships.

A PR that changes the plugin API (`packages/plugin-sdk`, `packages/plugin-contracts`), the manifest schema (`plugin-manifest-v2.schema.json`) or the capability catalog (`capabilities-v1.json`) must update `docs/en-US/plugin-development*.md` in the same PR. Two tests enforce part of this: `tests/infrastructure/pluginDocsExamples.test.ts` typechecks every TypeScript/JavaScript example in the plugin docs against the SDK source (mark a block that cannot compile with `<!-- docs-typecheck: skip (reason) -->` on the line before its fence) and rejects `definePlugin` as an activation path, and `tests/infrastructure/pluginDocsManifest.test.ts` compares the Spec v2 manifest field, view location, error code and capability tables with the schema and catalog. Prose they cannot parse is still yours to keep current.

A release announces itself in the app: add the version's What's New entry — its highlights and, optionally, a guided tour — as described in [Release announcements](docs/en-US/release-announcements.md). `./release.sh` prints a warning when the version being released has no entry.
