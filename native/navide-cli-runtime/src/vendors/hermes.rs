//! Hermes Agent.
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "hermes",
    label: "Hermes Agent",
    kind: Kind::Agent,
    order: Order { menu: 200, registry: 110 },
    // Every pane launches through `--continue`, which refuses `-m` / `--reasoning`.
    launch: Launch { base_args: &["chat"], yolo_args: &["--yolo"], ..Launch::of("hermes") },
    resume: Resume {
        args: Some(&["--continue", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["hermes"],
            tokens: Tokens::Literal,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["-c", "--continue"],
            // Only a Navide-started session name. A continuation's name
            // (`<name> #<n>`) never gets here: `#` is a shell metacharacter,
            // so such a command is not a literal invocation.
            separator: Separator::SpaceOrEquals(ValueShape::TrimmedPrefix("navide-")),
            pick: Pick::First,
            value: ValueShape::TrimmedPrefix("navide-"),
        }),
    },
    interrupt: b"\x03",
};

crate::unobserved!(CLI);
