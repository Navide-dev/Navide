//! Aider.
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "aider",
    label: "Aider",
    kind: Kind::Cli,
    order: Order { menu: 120, registry: 10 },
    // No model flag, deliberately: aider passes any model string straight
    // through to litellm, so a wrong value cannot be caught before launch.
    launch: Launch {
        // Auto-confirms every prompt (edits, shell commands, adds).
        yolo_args: &["--yes-always"],
        env_strip: &["AIDER_CHAT_HISTORY_FILE", "AIDER_INPUT_HISTORY_FILE"],
        ..Launch::of("aider")
    },
    // The only CLI with no session ids at all: resume is
    // `--chat-history-file <path> --restore-chat-history`, so there is nothing
    // for a caller to name. cli_open_agent refuses `session_id` on this key
    // rather than opening a pane that restores something else.
    resume: Resume::NONE,
    interrupt: b"\x03",
};
