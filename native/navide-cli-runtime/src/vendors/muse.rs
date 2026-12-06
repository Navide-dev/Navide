//! Muse Code (Meta).
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "muse",
    label: "Muse Code (Meta)",
    kind: Kind::Cli,
    order: Order { menu: 130, registry: 160 },
    launch: Launch {
        yolo_args: &["--disable-approval"],
        model: Some(&["--model", "{}"]),
        effort: Some(&["--reasoning-effort", "{}"]),
        efforts: &["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"],
        ..Launch::of("muse")
    },
    resume: Resume {
        args: Some(&["resume", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["muse"],
            tokens: Tokens::Whitespace,
            subcommand: &["resume"],
            id_after_subcommand: true,
            flags: &[],
            separator: Separator::Space,
            pick: Pick::First,
            value: ValueShape::Any,
        }),
    },
    interrupt: b"\x03",
};

crate::unobserved!(CLI);
