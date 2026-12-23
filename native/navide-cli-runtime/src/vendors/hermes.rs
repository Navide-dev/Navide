//! Hermes Agent.
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "hermes",
    label: "Hermes Agent",
    kind: Kind::Agent,
    order: Order { menu: 200, registry: 110 },
    // No model or effort flag: every pane launches through `--continue`, and
    // Hermes v0.23.1 refuses `-m` / `--reasoning` on any `--continue` launch,
    // creation included (exit 2, "creation overrides are unsupported on
    // resume"). Its `/model` and `/reasoning` slash commands work only when
    // typed raw into the PTY, which no launch path does yet.
    launch: Launch {
        // The same interactive chat a bare `hermes` opens (it honours
        // display.interface too), on Windows as well. The subcommand, because
        // `--create-if-missing`, what lets Navide name the session, only
        // exists there (`hermes chat --help`).
        base_args: &["chat"],
        // Skips the dangerous-command approval prompt.
        yolo_args: &["--yolo"],
        ..Launch::of("hermes")
    },
    resume: Resume {
        // Resumes the latest session in that name's lineage (Hermes titles a
        // continuation `<name> #2`).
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
