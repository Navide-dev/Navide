//! Pi.
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "pi",
    label: "Pi",
    kind: Kind::Cli,
    order: Order { menu: 90, registry: 190 },
    launch: Launch {
        // pi has no permission system to bypass.
        model: Some(&["--model", "{}"]),
        effort: Some(&["--thinking", "{}"]),
        efforts: &["off", "minimal", "low", "medium", "high", "xhigh", "max"],
        env_strip: &["PI_CODING_AGENT_DIR", "PI_CODING_AGENT_SESSION_DIR", "PI_PACKAGE_DIR"],
        ..Launch::of("pi")
    },
    resume: Resume {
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

crate::unobserved!(CLI);
