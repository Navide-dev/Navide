//! OpenCode (Anomaly).
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "opencode",
    label: "OpenCode (Anomaly)",
    kind: Kind::Cli,
    order: Order { menu: 60, registry: 170 },
    // Only `opencode run` has a permission bypass; the TUI has none.
    launch: Launch { model: Some(&["--model", "{}"]), env_strip: &["OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG"], ..Launch::of("opencode") },
    resume: Resume {
        args: Some(&["--session", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["opencode"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--session", "-s"],
            separator: Separator::Space,
            pick: Pick::Last,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};

crate::unobserved!(CLI);
