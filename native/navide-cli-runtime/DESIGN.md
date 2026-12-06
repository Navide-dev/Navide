# navide-cli-runtime: one declaration per CLI

## Shape

The crate reads what an agent CLI writes about its own session (token usage,
activity, per-turn usage) from a declaration of that CLI, and answers the
Python backend's reader calls with it. A CLI is one file,
`src/vendors/<key>.rs`. On this branch there is one: **qwen**. Every other
CLI is read by main's Python reader, as before.

| What | Where | State |
|------|-------|-------|
| observe | `observe/`, `decl::Observe`, `vendors/qwen.rs` | **Live behind a switch** (`rustCliRuntime`, off by default): token usage, activity events and per-turn usage for qwen. |

Launch and resume are not here: the frontend and the backend keep their own
specs for every CLI, unchanged. The crate has no database backend and no PTY
code.

`build.rs` lists `src/vendors/` and generates the module list and one macro
(`each_vendor!`); `registry.rs` expands that into everything keyed by name.
Adding a CLI is its file: no registry edit, no second declaration site.
`tests/extensibility.rs` declares a CLI the crate has never seen, outside
`src/`, and runs its lifecycle.

## A vendor is a type (`decl::Vendor`)

```rust
pub struct V;
impl Vendor for V {
    type Slot = Slot;        // slots! { Cwd = "cwd", Reply = "reply" }
    type Ext = Ext;          // what only this CLI extracts
    type Backend = Jsonl;    // how its records are stored
    const KEY: Str = "key";
    const OBSERVE: Option<&'static Observe<Self>> = Some(&OBSERVE);
    fn text(ext: Ext, scope: &Scope<'_, Self>) -> String { … }   // optional
}
```

The core is generic over that type: `Observer<V>`, `Walk<'_, V>`,
`Backend<V>`. Each vendor is compiled into its own copy of the engine
(monomorphised), so there is no `dyn`, no table lookup and no comparison of a
vendor's name anywhere in a read, and `src/` holds no `dyn` at all. The one
dispatch by key is `AnyObserver`, an enum over the compiled observers, at the
wire where a request names its CLI.

What this buys, as the compiler checks it:

- **Slots are typed.** `slots!` makes an enum; `Text::Slot(Slot::Reply)` with
  a misspelt slot does not compile, and a slot lookup is an array index.
- **A backend has its own declaration type** (`Backend::Spec`:
  `JsonlRecords`). A mode the backend does not run cannot be written down.
  Every mode it runs is one qwen reaches, so `LineCursor`, `Restore`,
  `FileMode` and `observe::file::Decode` hold one variant each today, and
  `Turns::None` is declared by no CLI, only by a test: each enum is where the
  next CLI's mode goes.

## What is shared data, and what is a vendor's own

Rules, cursors, checkpoints, the seen-keys bag and the inferred-turn tracker
are declared data that the core runs. So is a small record-access language,
evaluated by `expr.rs` with Python's semantics where main depends on them
(`str(x or "")`, `max(0, int(x))`, `str.strip()`, truthiness):

- `Pred`: equality, membership, presence, truthiness, shape, a test on
  computed text, any-item, slot set, all / any / not.
- `Text`: literal, field, slot, first-of, concat, content blocks, joins over a
  list, tag values, user-prompt normalisation, strip, cap, conditional, a
  number as text, the walk's line and offset, the running totals.
- `Num`: zero, a Python int at a path, a sum.

The rule for that vocabulary: **a variant is there because it reads a record
the way more than one CLI's reader does, or because it is plainly generic**
(the constants and combinators `True`, `Lit`, `Zero`, `All`, `Any`, `Not`,
`FirstOf`, `Concat`, `If`, `Sum`, and the walk's own facts `Line`, `Offset`,
`TotalIn`, `TotalOut`). With one CLI declared, some shared variants have no
user yet; they stay as vocabulary, constructible and unit-tested, for the
CLIs that follow.

A value only one CLI reads its own way is that CLI's `Ext`: a typed id in the
declaration, evaluated by the vendor's function (`Vendor::text`, `num`,
`pred`, `init`). Those functions are pure: the record, the slots and the
walk's facts in, the value out. They never keep state, emit an event or
move a cursor; the core does all of that. `Vendor::init` (a slot's first
value, from the transcript's path) is the one that may touch the file
system, and a file it reads whole goes through the read cap below.

qwen's `Ext`: the id a tool result says it launched in the background, and a
notification's status.

## How records are stored: the core's job

The promise is: **a CLI whose records fit a store shape the core already has
is one declaration file.** How records are stored is where tailing, state and
checkpoints live, and that is the core's job (`Backend`):

- `Jsonl`: a JSON object per line. Usage reads a byte tail with identity,
  shrink and anchor checks (`FileUsage`: one event per record, with a
  recent-key window). Activity walks lines from a dense mark
  (`LineCursor::Lines`), from a resume point the observer keeps between
  calls.

qwen uses `Jsonl`, and it is the only store and the only mode on this branch.
A CLI whose store this does not describe needs a new variant there, with its
checkpoint format, and that is a reviewed change to `observe/`, not a vendor
file.

The byte tail splits on `\n` only, as main's binary `readline` does. A naive
ISO timestamp is local time, as Python's
`fromisoformat().timestamp()` reads it: `time.rs` follows CPython's algorithm
over `libc::localtime_r`.

## The wire and the seam

`navide-cli-runtime serve` reads one JSON request per stdin line and writes
one JSON answer per stdout line (`wire.rs`). The operations:

- `observes`: the CLIs it observes, each with the form its cwd is handed on
  in (`{"qwen": {"cwd": "written"}}`), and `_runtime: {"version"}`, the
  crate's version. Off Unix (no file identity, so checkpoints could never
  match Python's) it lists no CLI and the backend routes nothing.
- `usage` (path, checkpoint), `activity` (path, seen-keys bag, clock, image
  cache directory), `turns` (path, session id, clock).
- `ping`.

Four worker lanes; the reads of one file always go to the same lane, so they
stay in order and the reader memory for that file lives in one place, while
different files are read side by side. A failed answer carries a `kind`:
`unsupported` (the declared "this one is the Python reader's"), `python` (the
call holds a record only Python's `json` is sure to read, or one the runtime
would show otherwise than main), `io`, `decode`, `request`, `panic`.

The two sides keep one state format, so the switch can flip mid-session:
usage checkpoints are main's JSON, and the activity state is the watcher's
seen-keys bag in the key formats main's readers use (`observe/bag.rs`). A cwd
is handed on as the transcript wrote it; where main normalises it the
declaration says so and the seam applies it, so the crate needs no Unicode
tables.

### The fallback

The backend seam (`backend/agent_team_backend/cli_runtime.py`) routes three
reader calls (`parse_incremental`, `parse_activity`, `turns_for_session`)
when the switch is on, and only for the CLIs the handshake lists. Every
failure goes back to the Python reader for that call:

- **Off, missing, or another build.** The switch off (the default) means
  main's behaviour: no process is started. No binary, or a binary whose
  `observes` answer names another version than the seam's
  `RUNTIME_VERSION`, counts as no binary: every reader stays on Python.
- **A call that fails.** A writer thread and a reader thread own the pipes; a
  caller queues its request and waits for its answer with a timeout, holding
  no lock while the process works. A call that times out kills the process
  and is answered by Python. An error answer, or one the seam cannot read, is
  answered by Python. An error the process answers on every poll is logged
  once per CLI and kind.
- **A process that keeps failing** is restarted after a growing delay, and
  after five failures in a row the runtime stays on Python until the switch
  is flipped again, and says so once. A failure is a process, not a caller:
  the callers that were all waiting on one process when it died report one
  failure between them.
- **Turning the switch off** sets a flag and kills the process without taking
  any lock a call holds. After the backend's shutdown has stopped the
  process, no late reader call starts it again.

Every call's outcome is counted per CLI (`rust`, `unsupported`,
`unreadable`, `python`, `deferred`, `fallback`) and reported by `/health`
(`diagnostics.cli_runtime`).

### Caps

- **What one read holds.** One cap, `HELD_MAX_BYTES` (64 MiB,
  `observe/mod.rs`): every line is read one at a time (`file::next_line`) and
  every file main also reads whole goes through `file::whole_file`. Past the
  cap the call is declined (`unsupported`) and Python reads it; an answer is
  never cut. No `read_to_end`, `read_to_string` or `fs::read` is left in
  `src/` outside `whole_file` and a test.
- **An answer line.** `wire::ANSWER_MAX_BYTES` (64 MiB, the line end
  included): the runtime serialises an answer into a buffer that refuses to
  grow past it and, past it, writes an `unsupported` decline for that call
  instead. Only that call goes to Python; the process keeps serving. The seam
  reads an answer line with a bounded read of the same number
  (`cli_runtime.ANSWER_MAX_BYTES`; a backend test holds the two equal) and
  stops a process past it, as a backstop.
  `NAVIDE_CLI_RUNTIME_ANSWER_MAX_BYTES` lowers the runtime's cap for tests
  only (never below 1024 bytes, so a decline fits within it); the backend
  never sets it.
- **A request line.** `serve` reads each request line with a bounded read
  that stops one byte past `HELD_MAX_BYTES`; a longer line, blank or not, is
  skipped to its line end and answered with a `request` error, and the next
  request is served.
- **A stderr line.** The seam reads the process's stderr a bounded piece at a
  time (`STDERR_LINE_CHARS * 4` bytes), keeps the first piece of a line and
  drops the rest of it, and keeps at most `STDERR_LINE_CHARS` (200)
  characters of a line in its tail; an error text an answer carries is cut
  to the same length before it is logged.

### Panics

Each request runs under `catch_unwind`. A panic answers `kind: "panic"` with
its place (`at`, `file:line` in this crate) and `"panic at <place>"`, never
the payload, which can quote a transcript. The observer of the request's CLI
is replaced (what it remembered is only an optimisation) and the process
keeps serving. `serve` runs under the hook `wire::on_panic`, which prints the
same place to stderr; the seam keeps a bounded stderr tail for its log when
the process fails, and logs a panic answer by its kind and place only.

## Tests are the contract

- **Parity fixtures** (`tests/parity/qwen_0_25.json`, `qwen_steps.json`) are
  recorded from main's Python reader only (the scenarios of
  `backend/tests/test_cli_runtime_parity.py`, written by
  `backend/tests/record_parity.py`), built from the vendor tests' own record
  builders. `tests/parity.rs` replays each through the Rust observer: usage
  events, checkpoints, activity events, the bag and turns. The Python test
  replays each through the seam and requires that Rust answered every call
  the fixture does not name as Python's (`python_reads`).
- **Every declared rule has a record.** While it replays, the parity test
  traces which activity and usage rules matched (`observe/trace.rs`, off
  outside tests: one relaxed atomic load per matched rule) and fails for a
  rule no fixture reaches. A rule counts as reached when its condition
  matched; what its effects extract is held by the fixtures' recorded
  events, not by the trace. Not traced: the effects inside a rule.
- **Python's half of the dialect.** `tests/json_dialect.json`,
  `tests/python_text_cases.json` and `tests/base64_cases.json` record what
  Python answers; `backend/tests/test_cli_runtime_json.py` holds the
  recordings to Python, the crate's tests hold the runtime to them.
- **`pytest -p tests.cli_runtime_on`** runs any backend suite with the switch
  on, prints who answered each routed call per CLI, and fails on a fallback
  or on a declined store.

The backend tests that run the runtime never use a binary older than its
source: where cargo is on `PATH`, `backend/tests/cli_runtime_build.py` has
cargo bring the release build up to date first; with no cargo, a release build
is used only when it is newer than every source of the crate, and the tests
that need it skip otherwise. Where cargo is expected
(`NAVIDE_CLI_RUNTIME_REQUIRED=1`: CI's `cli-runtime` job) a runtime that
cannot be built fails the test; a job that compiles no Rust says so (`=0`)
and those tests skip there.

## Known differences from the Python reader, not fixed

The rule is that the runtime answers exactly as main's reader does or
declines the call. Four places fall short of it, and are not fixed because
normal use does not produce them:

- **A turn-state bag the readers did not write** (no `idx`, a non-numeric
  `idx` or `last_ms`, extra keys): main raises (`KeyError`, `ValueError`) or
  keeps the extra keys, while the runtime reads the number as 0, answers, and
  writes the bag back without them (`observe/bag.rs`). The watcher writes
  every bag itself.
- **A transcript line that is JSON but not an object** (`null`, a list, a
  number, a string): main's whole-file pass behind `turns` calls `.get` on it
  and raises, so the session reads as an error; the runtime skips the line
  and answers. qwen writes one JSON object per line.
- **A lone `\r` in a transcript**: the whole-file pass behind `turns` ends a
  line at `\n` only, while main's text-mode read (`open(encoding="utf-8")`)
  also ends one at a lone `\r`. A JSON string cannot hold a raw `\r` (both
  parsers refuse an unescaped control character), so one could only sit
  between a record's tokens or before its `\n`; qwen writes each record as a
  JSON object followed by `\n`, and a `\r\n` line end reads the same in both.
- **A fixture step named in `python_reads`**: the crate's replay and the
  parity tests check that the runtime declined it, not which rule declined,
  so a decline for another reason passes. That is a limit of the tests, not
  an answer.

Some declines are wider than they need to be (`str()` of a dict where main
only compares it, a text outside ASCII that Python would also refuse as a
number, and a `turns` call for a session holding an inline image, which goes
to Python because main's turns pass writes the image to the cache and the
runtime's turns walk writes nothing); they cost a Python read, never an
answer. A declining record in a
file's first line keeps that file on Python, because the header slot is read
from the start on every call.

No limit is stated in place of a cap: every read and every answer above is
capped.

## Not built

- **Windows.** No Windows package carries the binary and no Windows job
  builds it (`scripts/build-cli-runtime.mjs` does nothing there).
- **A Settings toggle.** The switch is a key of the UI settings document.
- Packaging is wired but not yet exercised: `scripts/build-cli-runtime.mjs`
  stages the release binary in `build/cli-runtime/`, the macOS and Linux
  packages copy it to `<resources>/bin` (where the seam looks,
  `frozen_env.packaged_bin_dir()`), and `release.yml` builds it best-effort.
  No release or release dry run has been run with it.

## What comes next

- **One CLI per pull request**, each with its declaration file, its parity
  scenarios and fixtures recorded from main's reader, and its counter row
  under `-p tests.cli_runtime_on` as its evidence.
- **The database backend** (SQLite stores, their usage and walk modes, the
  read-problem reports a reader keeps) comes with the first CLI that stores
  its records in a database.
- **The other file stores and modes** come back each with the first CLI that
  needs it: a plain-text transcript backend (its whole-file replay walk and
  text-mode line reading); a byte cursor for the activity walk; usage read
  as running totals differenced, or from a sidecar snapshot document (with
  main's legacy seen-set checkpoint); a per-record key window kept across a
  rewrite, or a credited count replayed silently after one; turns the transcript names itself
  (exact turns); an image named by a URL (a blob beside the transcript or a
  data URL); a cancelled turn in the tracker; and extra values for the cost
  ledger (`raw`).
- **The launch and resume declarations** (one declaration per CLI for how it
  is launched and resumed, exported to the backend and the frontend) come
  after, as their own refactor.

## Decisions recorded

- Declarations are Rust statics, not JSON or TOML: typed at compile time, no
  parse cost.
- No regex dependency: main's patterns are hand-written matchers in the
  vendor file, unit-tested against main's cases. BLAKE2b (checkpoint anchors)
  and SHA-256 (the image cache's names) are hand-written too, to keep the
  dependencies at serde, serde_json and libc.
- Resume memory (where a line walk stopped) lives in the process, as it does
  in main's reader objects; it is an optimisation and never changes results.
