//! Goose (AAIF).
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "goose",
    label: "Goose (AAIF)",
    kind: Kind::Cli,
    order: Order { menu: 160, registry: 90 },
    // Approval is the GOOSE_MODE setting, not a flag.
    launch: Launch::of("goose"),
    resume: Resume {
        args: Some(&["session", "-r", "--session-id", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["goose"],
            tokens: Tokens::Whitespace,
            subcommand: &["session", "s"],
            id_after_subcommand: false,
            flags: &["--session-id"],
            // `--session-id = x` and `--session-id==x` name `x` too.
            separator: Separator::Run,
            pick: Pick::First,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};

crate::unobserved!(CLI);
