# navide-cli-runtime: one declaration per CLI

## Shape

This crate is where each CLI Navide runs is declared once. A CLI is one
file, `src/vendors/<key>.rs`, and it declares two things:

| What | Where | State |
|------|-------|-------|
| launch and resume | `pub static CLI: Cli` in every vendor file, `decl::Cli` | **Every CLI.** The crate's tests write the declarations as JSON; the backend's vendor registry and the renderer's agent specs read the written copies. |
| observe | `reader!();` and `impl Vendor for V` in a vendor file, `observe/`, `decl::Observe` | **qwen only**: token usage, activity events and per-turn usage, held to main's Python reader by the parity fixtures. No app code calls it. |

The crate is a library: no binary, no wire and no backend seam, and nothing
in the app runs it. Every CLI, qwen included, is read by main's Python
reader, as before. The crate has no database backend and no PTY code.

Every vendor file states, on a line that holds nothing else (no trailing
comment), whether this crate reads its records: `reader!();` (its `pub struct V` implements `Vendor`) or
`no_reader!();` (a declaration only; the macro defines the file's
`pub struct V`). `build.rs` lists `src/vendors/`, fails the build for a file
that holds neither line or both, and generates the module list and two
macros: `each_vendor!` over every file, and `each_observed!` over the files
that state `reader!();`. A mistake does not compile: `reader!();` without a
`V` that implements `Vendor`, a file stating `no_reader!();` that writes its
own `V`, and a `no_reader!();` file's `V` that implements `Vendor` in any
spelling (the generated module list asserts `decl::NotVendor` for it).
Membership is read from that one line, never from how an `impl` is written.
`registry.rs` expands the macros into
`ALL` (every `CLI`) and the observers keyed by name. Adding a CLI is its
file: no registry edit, no second declaration site. `tests/extensibility.rs`
declares a CLI the crate has never seen, outside `src/`, and runs its
lifecycle.

## What a launch and resume declaration holds

`src/vendors/<key>.rs` declares one CLI as `pub static CLI: Cli`
(`src/decl.rs`):

| Field | Meaning | Read by |
|---|---|---|
| `key`, `label` | identity, display name | both sides |
| `kind` | CLI or Agent (the ＋ menu block) | renderer |
| `order.menu`, `order.registry` | place in the renderer's agent specs and in the backend's vendor registry; unique, with gaps | both sides |
| `launch.program` | the program of the default command | both sides (the renderer, and the backend's regression guard) |
| `launch.base_args`, `yolo_args` | the rest of the default command, and the permission-bypass arguments | renderer |
| `launch.model`, `effort`, `efforts` | argument templates (`{}` is the value) and the closed effort vocabulary | both sides |
| `launch.env_defaults`, `env_strip` | environment a spawn adds when unset, and home relocators it strips | backend |
| `interrupt` | the byte(s) that interrupt the CLI in its PTY | backend |
| `resume.args` | resume arguments after the program (`{id}` is the session id) | both sides |
| `resume.parse` | how a saved launch command names the session it resumes | backend |

A comment that explains why a value is what it is sits next to that value in
`<key>.rs`.

`resume.parse` is data, not code:

- `programs`: the program names accepted;
- `tokens`: `Whitespace` for a shell wrapper's script, `Literal` for a literal
  invocation with known wrappers unwrapped;
- `subcommand` and `id_after_subcommand`: an optional subcommand, and whether
  the id follows it directly;
- `flags`: the flags that name the session;
- `separator`: what stands between a flag and its value. `Space` takes only
  `--flag value`; `SpaceOrEquals(shape)` also takes `--flag=value` when the
  value has that shape; `Run` takes any run of spaces and `=` (`--flag = x`,
  `--flag==x`), and the value may itself start with `=`;
- `pick`: which occurrence of a repeated flag wins (`First`, `Last`);
- `value`: the value shape, one of `Any`, `NoDash`, `Uuid`, `Prefix(p)`
  (starts with `p`) and `TrimmedPrefix(p)` (starts with `p`, no surrounding
  whitespace).

What differs between CLIs only in syntax is one of these values. The one
reader of them is the backend's `cli_vendors/_declared.py` (`resume_id`, its
`_scan`). A Rust reader arrives with the part of the app that calls it.

### The checked-in copies

`registry::declarations_json()` writes `ALL` as pretty JSON in field order.
The JSON is checked in twice:

- `backend/agent_team_backend/cli_declarations.json`, read by
  `cli_vendors/_declared.py` (`declared(key)` gives the `VendorSpec` fields,
  `resume_id` reads `resume.parse`);
- `src/renderer/src/platform/plugin-shell/agents/_cli_declarations.ts`, the
  same JSON as a typed constant, read by `agents/_declared.ts`.

`tests/checked_in.rs` fails when either copy is not what
`declarations_json()` returns. From the repository root,
`NAVIDE_DECLARATIONS_WRITE=1 cargo test --offline --manifest-path native/navide-cli-runtime/Cargo.toml --test checked_in`
rewrites both; it is the one way to write them. Neither the backend's nor the
renderer's tests run cargo.

### How it is held to the recording

`backend/tests/record_main.py` recorded, at `3f38ece98`, every label, the
registry order, each CLI's launch fields, and the session id each CLI's
hand-written parser read out of a fixed corpus of saved commands (19,102 per
CLI, 28,650 for cursor, which has two program names), into
`backend/tests/cli_declarations_main.json`. The corpus spells each flag with
every separator the declarations distinguish (`flag value`, `flag=value`,
`flag = value`, `flag =value`, `flag==value`, `flag= value`) and with quoted
values that carry outer whitespace. The recorder fails when a CLI with a
resume parser names no session in the corpus. `test_main_recording.py`
re-renders the recording in process and requires the same bytes, so
`_declared.resume_id` is held to the whole corpus.

## A vendor whose records are read is a type (`decl::Vendor`)

```rust
pub struct V;
reader!();                   // in place of `no_reader!();`
impl Vendor for V {
    type Slot = Slot;        // slots! { Cwd = "cwd", Reply = "reply" }
    type Ext = Ext;          // what only this CLI extracts
    type Backend = Jsonl;    // how its records are stored
    const KEY: Str = CLI.key; // the file's own launch declaration names it
    const OBSERVE: Option<&'static Observe<Self>> = Some(&OBSERVE);
    fn text(ext: Ext, scope: &Scope<'_, Self>) -> String { … }   // optional
}
```

The core is generic over that type: `Observer<V>`, `Walk<'_, V>`,
`Backend<V>`. Each vendor is compiled into its own copy of the engine
(monomorphised), so there is no `dyn`, no table lookup and no comparison of a
vendor's name anywhere in a read, and `src/` holds no `dyn` at all. The one
dispatch by key is `AnyObserver`, an enum over the compiled observers.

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

The reader keeps main's state formats: usage checkpoints are main's JSON, and
the activity state is the watcher's seen-keys bag in the key formats main's
readers use (`observe/bag.rs`). A cwd is handed on as the transcript wrote
it; where main normalises it the declaration says so, so the crate needs no
Unicode tables.

### What one read holds

One cap, `HELD_MAX_BYTES` (64 MiB, `observe/mod.rs`): every line is read one
at a time (`file::next_line`) and every file main also reads whole goes
through `file::whole_file`. Past the cap the call is declined and Python
reads it; an answer is never cut. No `read_to_end`, `read_to_string` or
`fs::read` is left in `src/` outside `whole_file` and a test.
`tests/bounded_reads.rs` measures it.

## Tests are the contract

- **Parity fixtures** (`tests/parity/qwen_0_25.json`, `qwen_steps.json`) are
  recorded from main's Python reader only (the scenarios of
  `backend/tests/test_cli_runtime_parity.py`, written by
  `backend/tests/record_parity.py`), built from the vendor tests' own record
  builders. `tests/parity.rs` replays each through the Rust observer: usage
  events, checkpoints, activity events, the bag and turns. The Python test
  fails when a checked-in fixture is not, byte for byte, what main's readers
  return now.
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
- **The launch and resume declarations.** `tests/checked_in.rs`: both
  checked-in copies equal `declarations_json()`. `tests/declarations.rs`:
  each `src/vendors/<key>.rs` declares the CLI it is named after, once; every
  observed CLI is a declared one; orders are unique; launch declarations are
  complete.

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
- **A fixture step named in `python_reads`**: the crate's replay checks that
  the runtime declined it, not which rule declined, so a decline for another
  reason passes. That is a limit of the tests, not an answer.

Some declines are wider than they need to be (`str()` of a dict where main
only compares it, a text outside ASCII that Python would also refuse as a
number, and a `turns` call for a session holding an inline image, which goes
to Python because main's turns pass writes the image to the cache and the
runtime's turns walk writes nothing); they cost a Python read, never an
answer. A declining record in a
file's first line keeps that file on Python, because the header slot is read
from the start on every call.

## What comes next

- **The seam**: a `serve` binary that answers the backend's reader calls, the
  backend wiring behind a switch, off by default, and its packaging. That is
  its own pull request, on top of this one.
- **One CLI's reader per pull request**, each an `impl Vendor for V` added
  to its declaration file, whose `no_reader!();` becomes `reader!();`, with its parity scenarios and fixtures recorded
  from main's reader.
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

## Decisions recorded

- Declarations are Rust statics, not JSON or TOML: typed at compile time, no
  parse cost.
- No regex dependency: main's patterns are hand-written matchers in the
  vendor file, unit-tested against main's cases. BLAKE2b (checkpoint anchors)
  and SHA-256 (the image cache's names) are hand-written too, to keep the
  dependencies at serde, serde_json and libc.
- Resume memory (where a line walk stopped) lives in the process, as it does
  in main's reader objects; it is an optimisation and never changes results.
