# navide-cli-runtime: design

This crate is where each CLI Navide runs is declared once. It holds the launch
and resume part of every declaration, and its tests write that part as JSON;
the backend and the renderer read the written copies, and nothing in the app
runs this crate.

## What a declaration holds

`src/vendors/<key>.rs` declares one CLI as `pub static CLI: Cli`
(`src/decl.rs`), and nothing else:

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

## Shape

- `src/decl.rs`: the declaration types above, and `Launch::of(program)` for a
  launch with nothing but its program.
- `build.rs` lists `src/vendors/` and generates the module list and an
  `each_vendor!` macro over it. Adding a CLI edits no shared Rust file.
- `src/registry.rs`: `ALL`, every declared CLI sorted by key, and
  `declarations_json()`, `ALL` as pretty JSON in field order.
- `src/lib.rs`: the modules, nothing else.

## The checked-in copies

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

## How it is held to the recordings

- `backend/tests/record_main.py` recorded, at `3f38ece98`, every label, the
  registry order, each CLI's launch fields, and the session id each CLI's
  hand-written parser read out of a fixed corpus of saved commands (19,102
  per CLI, 28,650 for cursor, which has two program names), into
  `backend/tests/cli_declarations_main.json`, plus the instruction-file table.
  The corpus spells each flag with every separator the declarations
  distinguish (`flag value`, `flag=value`, `flag = value`, `flag =value`,
  `flag==value`, `flag= value`) and with quoted values that carry outer
  whitespace. The recorder fails when a CLI with a resume parser names no
  session in the corpus. `test_main_recording.py` re-renders the recording in
  process and requires the same bytes, so `_declared.resume_id` is held to the
  whole corpus.
- `agents/__tests__/mainRecording.test.ts` does the same for every renderer
  agent spec field, recording the three argument builders (`modelArgs`,
  `effortArgs`, `resumeArgs`) by their output and other functions by a
  placeholder.

## Tests

| Test | Holds |
|---|---|
| `tests/checked_in.rs` | both copies equal `declarations_json()` |
| `tests/declarations.rs` | each `src/vendors/<key>.rs` declares the CLI it is named after, once; orders unique; launch declarations complete |
