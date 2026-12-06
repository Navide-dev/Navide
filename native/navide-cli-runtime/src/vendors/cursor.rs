//! Cursor CLI. Its binary is `agent` (legacy installs: `cursor-agent`).
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "cursor",
    label: "Cursor CLI",
    kind: Kind::Cli,
    order: Order { menu: 110, registry: 60 },
    // Effort is part of the model id (`gpt-5.3-codex-high`).
    launch: Launch { yolo_args: &["--force"], model: Some(&["--model", "{}"]), ..Launch::of("agent") },
    resume: Resume {
        args: Some(&["--resume={id}"]),
        parse: Some(ResumeParse {
            programs: &["agent", "cursor-agent"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--resume"],
            separator: Separator::SpaceOrEquals(ValueShape::Any),
            pick: Pick::Last,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};

crate::unobserved!(CLI);
