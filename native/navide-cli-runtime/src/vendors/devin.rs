//! Devin CLI (Cognition).
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "devin",
    label: "Devin CLI (Cognition)",
    kind: Kind::Cli,
    order: Order { menu: 170, registry: 70 },
    // No model flag: `--model` is documented but could not be checked against
    // an invalid value without an install.
    launch: Launch {
        // Aliases yolo / bypass; auto-approves every tool call, though admin
        // deny and ask rules still apply (docs/cli/reference/commands). From
        // the docs, not a live install.
        yolo_args: &["--permission-mode", "dangerous"],
        // A bare `devin` in the project directory opens the interactive TUI,
        // on Windows too (docs.devin.ai/cli, read 2026-11-07).
        ..Launch::of("devin")
    },
    // `-r <id>` exists, but no reader can name the id of a session Navide
    // started (see cli_vendors/devin.py).
    resume: Resume::NONE,
    interrupt: b"\x03",
};
