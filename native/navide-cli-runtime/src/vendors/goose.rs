//! Goose (AAIF).
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "goose",
    label: "Goose (AAIF)",
    kind: Kind::Cli,
    order: Order { menu: 160, registry: 90 },
    // No unattended flag: approval is the GOOSE_MODE setting (auto, the
    // default, approve, smart_approve, chat), so a pane runs with whatever
    // mode the user configured. A bare `goose` opens a new interactive
    // session once a provider is configured, and runs `goose configure` first
    // when none is (1.55.0).
    launch: Launch::of("goose"),
    resume: Resume {
        // `--session-id` only resumes (`-r`); a new session cannot be given
        // an id at launch, so the pane binds through the kickoff marker. An
        // unknown id exits with "no such session exists", which the backend
        // preflight checks.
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
