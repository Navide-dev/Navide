//! Pi.
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "pi",
    label: "Pi",
    kind: Kind::Cli,
    order: Order { menu: 90, registry: 190 },
    // No unattended flag: pi has no permission system at all (bash/edit tools
    // execute directly, nothing to bypass).
    launch: Launch {
        model: Some(&["--model", "{}"]),
        // pi also accepts `provider/id:<thinking>` in --model; the flag is
        // used instead so the two arguments stay independent.
        effort: Some(&["--thinking", "{}"]),
        // Like claude, pi warns and continues on an unknown level rather than
        // failing, so the vocabulary is declared and checked before launch.
        efforts: &["off", "minimal", "low", "medium", "high", "xhigh", "max"],
        env_strip: &["PI_CODING_AGENT_DIR", "PI_CODING_AGENT_SESSION_DIR", "PI_PACKAGE_DIR"],
        ..Launch::of("pi")
    },
    resume: Resume {
        // Creates a NEW session when the id doesn't exist, resumes when it
        // does.
        args: Some(&["--session-id", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["pi"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--session-id"],
            separator: Separator::Space,
            pick: Pick::Last,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};
