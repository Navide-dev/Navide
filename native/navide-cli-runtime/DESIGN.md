# navide-cli-runtime: design

This crate is where each CLI Navide runs is declared once. Today it holds the
launch and resume part of every declaration and prints it; the backend and the
renderer read the printed copies, and nothing in the app runs this crate.

## What a declaration holds

`src/vendors/<key>.rs` declares one CLI as `pub static CLI: Cli`
(`src/decl.rs`):

| Field | Meaning | Read by |
|---|---|---|
| `key`, `label`, `kind` | identity, display name, CLI or Agent (the ＋ menu block) | both sides |
| `order.menu`, `order.registry` | place in the renderer's agent specs and in the backend's vendor registry; unique, with gaps | both sides |
| `launch.program`, `base_args`, `yolo_args` | the default command and the permission-bypass arguments | renderer |
| `launch.model`, `effort`, `efforts` | argument templates (`{}` is the value) and the closed effort vocabulary | both sides |
| `launch.env_defaults`, `env_strip` | environment a spawn adds when unset, and home relocators it strips | backend |
| `interrupt` | the byte(s) that interrupt the CLI in its PTY | backend |
| `resume.args` | resume arguments after the program (`{id}` is the session id) | both sides |
| `resume.parse` | how a saved launch command names the session it resumes | both sides |

`resume.parse` is data, not code: accepted programs, a tokenizer
(`Whitespace` for a shell wrapper's script, `Literal` for a literal
invocation with known wrappers unwrapped), an optional subcommand, the flags,
whether `--flag=value` is accepted and with which value shape, which
occurrence of a repeated flag wins, and the value shape (`Any`, `NoDash`,
`Uuid`, `Prefix`). What differs between CLIs only in syntax is one of these
values; `src/resume.rs` is the one reader of them.

## Shape

- `build.rs` lists `src/vendors/` and generates the module list and an
  `each_vendor!` macro over the marker types. Adding a CLI edits no shared
  Rust file.
- Each vendor file ends with `crate::unobserved!(CLI);`, which declares
  `pub struct V` and implements `Vendor` (`const CLI: &'static Cli`) for it.
- `src/registry.rs` builds `ALL` and visits every vendor through
  `Visit::vendor::<V: Vendor>`: static dispatch, no trait objects.
- `src/main.rs` has one command, `declarations launch`, which prints `ALL` as
  pretty JSON in field order.

A later part (reading each CLI's own records) is meant to be added beside
`CLI` in the same vendor file, as a second associated item of `Vendor` that
`unobserved!` fills with "none". Neither the vendor files nor the trait's
existing item change for it.

## The checked-in copies

The printed JSON is checked in twice:

- `backend/agent_team_backend/cli_declarations.json`, read by
  `cli_vendors/_declared.py` (`declared(key)` gives the `VendorSpec` fields;
  `resume_id` mirrors `src/resume.rs`);
- `src/renderer/src/platform/plugin-shell/agents/_cli_declarations.ts`, the
  same JSON as a typed constant, read by `agents/_declared.ts`.

`tests/checked_in.rs` fails when either copy is not what the source prints;
`NAVIDE_DECLARATIONS_WRITE=1 cargo test --test checked_in` rewrites both.
Neither the backend's nor the renderer's tests run cargo.

## How it is held to main

- `backend/tests/record_main.py` recorded, on main before any fact moved,
  every label, the registry order, each CLI's launch fields, and the session
  id main's own parser read out of a fixed corpus of saved commands
  (`backend/tests/cli_declarations_main.json`), plus the instruction-file
  table. `test_main_recording.py` re-renders it in process and requires the
  same bytes. `agents/__tests__/mainRecording.test.ts` does the same for every
  renderer agent spec, whole.
- The two resume-id readers share that recorded file: the Python reader is
  held to the whole corpus by `test_main_recording.py`, and `tests/resume.rs`
  holds `src/resume.rs` to every command that names a session and to a sample
  of the ones that do not.

## Tests

| Test | Holds |
|---|---|
| `tests/checked_in.rs` | both copies equal what the source prints |
| `tests/declarations.rs` | the key is the file name and declared once; orders unique; launch declarations complete |
| `tests/resume.rs` | `resume.rs` names the sessions main named |
| `tests/extensibility.rs` | a CLI declared in one file is exported and resumed without a shared edit |
