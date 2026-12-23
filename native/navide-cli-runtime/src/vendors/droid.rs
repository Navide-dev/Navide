//! Droid CLI (Factory).
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "droid",
    label: "Droid CLI (Factory)",
    kind: Kind::Cli,
    order: Order { menu: 140, registry: 80 },
    // No model or effort flag: `droid --help` (the interactive command Navide
    // spawns) declares neither, and its `-r` means --resume there while
    // meaning --reasoning-effort under `droid exec`. Passing effort through
    // would resume a session named after the level, so both are refused.
    launch: Launch {
        // No boolean "skip every prompt" flag on the INTERACTIVE command:
        // `droid --help` (0.204.0) lists only `--auto <level>` with
        // low|medium|high. `--skip-permissions-unsafe` exists, but only
        // `droid exec --help` documents it, and the interactive binary
        // silently ignores unknown flags (verified: a deliberately bogus flag
        // still starts the TUI), so "it did not error" proves nothing here.
        // `--auto high` is the documented unattended level.
        yolo_args: &["--auto", "high"],
        // FACTORY_HOME_OVERRIDE relocates the whole ~/.factory tree;
        // FACTORY_RUNTIME_SETTINGS_PATH points droid at a settings file for one
        // process (--settings); droid stamps its own children with
        // DROID_PARENT_SESSION_ID, and a pane that inherits it becomes a child
        // of the parent's session instead of starting its own.
        env_strip: &["FACTORY_HOME_OVERRIDE", "FACTORY_RUNTIME_SETTINGS_PATH", "DROID_PARENT_SESSION_ID"],
        ..Launch::of("droid")
    },
    resume: Resume {
        // `-r, --resume [sessionId]`: the id is the session file's stem.
        args: Some(&["--resume", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["droid"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            // The same option (droid --help, 0.204.0).
            flags: &["--resume", "-r"],
            separator: Separator::Space,
            pick: Pick::Last,
            value: ValueShape::Any,
        }),
    },
    interrupt: b"\x03",
};
