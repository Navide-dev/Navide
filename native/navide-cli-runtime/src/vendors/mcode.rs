//! MiniMax Code.
//!
//! Every optional flag is deliberately absent, verified against mcode 0.4.12
//! rather than inferred from the docs: the published reference lists
//! `--model`, `--effort`, `--permission` and `--resume` together with the
//! interactive flags, but each of those belongs to `mcode exec`, which Navide
//! never spawns. `mcode --help` gives the interactive command exactly five
//! options: `--lane <lane>`, `--session [id]`, `-c/--continue`,
//! `--tui-mode <mode>`, `-V`.
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "mcode",
    label: "MiniMax Code",
    kind: Kind::Cli,
    order: Order { menu: 150, registry: 150 },
    // No model or effort flag: unlike the CLIs that quietly ignore an unknown
    // flag, mcode is strict. `mcode --bogus-flag-xyz` answers
    // `error: unknown option '--bogus-flag-xyz'` and exits, so declaring
    // either one would stop the pane from ever opening. No unattended flag
    // either: mcode's equivalent is a setting, `permissionMode` in
    // <data-dir>/config.yaml, or Alt+M in the TUI.
    launch: Launch {
        // MINIMAX_DATA_DIR relocates the entire data root (config, auth,
        // session SQLite), and the CLI also honours MAVIS_DATA_DIR as a legacy
        // fallback. Navide strips rather than injects these variables, so both
        // names must be guarded or the fallback can redirect a pane to a
        // different account and session store.
        env_strip: &["MINIMAX_DATA_DIR", "MAVIS_DATA_DIR"],
        ..Launch::of("mcode")
    },
    // `--session <id>` exists on the interactive command, but resume also
    // needs something able to NAME the id of a session Navide started, and
    // that is the log reader mcode does not have yet: its history is in
    // SQLite (<data-dir>/v2/sqlite/runtime-state.sqlite), not per-session
    // JSONL, and the docstring of cli_vendors/mcode.py records the schema a
    // reader would read. Unlike aider, this is a missing reader, not a
    // missing concept.
    resume: Resume::NONE,
    interrupt: b"\x03",
};
