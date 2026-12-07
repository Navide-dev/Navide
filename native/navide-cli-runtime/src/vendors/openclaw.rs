//! OpenClaw.
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "openclaw",
    label: "OpenClaw",
    kind: Kind::Agent,
    order: Order { menu: 190, registry: 180 },
    // No permission-bypass flag. No model flag: the TUI has none (`agent
    // --model` is non-interactive; `models set` changes the global default).
    launch: Launch {
        // The TUI on the local embedded runtime. A bare `openclaw` would
        // attach to a running Gateway instead; Navide never starts the
        // Gateway, and `--local` leaves no background process behind.
        base_args: &["tui", "--local"],
        ..Launch::of("openclaw")
    },
    resume: Resume {
        // `tui --session <key>` reattaches the session with that key.
        args: Some(&["--session", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["openclaw"],
            tokens: Tokens::Literal,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--session"],
            // A session key is any value that starts `agent:`, whitespace and all.
            separator: Separator::SpaceOrEquals(ValueShape::Prefix("agent:")),
            pick: Pick::First,
            value: ValueShape::Prefix("agent:"),
        }),
    },
    interrupt: b"\x03",
};
