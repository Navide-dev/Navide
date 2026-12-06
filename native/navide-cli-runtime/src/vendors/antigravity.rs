//! Antigravity CLI (`agy`).
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "antigravity",
    label: "Antigravity CLI (Google)",
    kind: Kind::Cli,
    order: Order { menu: 30, registry: 20 },
    launch: Launch {
        yolo_args: &["--dangerously-skip-permissions"],
        // agy validates both together and exits 1 on a bad value. `agy --help`
        // (1.5.13) lists five levels; which of them a model offers is per
        // model (gemini-4-neon has no `max`), and agy names the ones it accepts.
        model: Some(&["--model", "{}"]),
        effort: Some(&["--effort", "{}"]),
        efforts: &["low", "medium", "high", "xhigh", "max"],
        ..Launch::of("agy")
    },
    resume: Resume {
        args: Some(&["--conversation", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["agy"],
            tokens: Tokens::Literal,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--conversation"],
            separator: Separator::SpaceOrEquals(ValueShape::NoDash),
            pick: Pick::First,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};

crate::unobserved!(CLI);
