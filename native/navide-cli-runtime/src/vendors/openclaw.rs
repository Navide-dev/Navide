//! OpenClaw.
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "openclaw",
    label: "OpenClaw",
    kind: Kind::Agent,
    order: Order { menu: 190, registry: 180 },
    // The TUI on the local embedded runtime (a bare `openclaw` attaches to a gateway).
    launch: Launch { base_args: &["tui", "--local"], ..Launch::of("openclaw") },
    resume: Resume {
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

crate::unobserved!(CLI);
