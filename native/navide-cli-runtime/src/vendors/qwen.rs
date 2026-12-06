//! Qwen Code (Alibaba Cloud).
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "qwen",
    label: "Qwen Code (Alibaba Cloud)",
    kind: Kind::Cli,
    order: Order { menu: 70, registry: 200 },
    // No effort flag: effort is settings-only (model.reasoningEffort) plus the
    // in-session /effort command.
    launch: Launch { yolo_args: &["--yolo"], model: Some(&["--model", "{}"]), env_strip: &["QWEN_HOME", "QWEN_RUNTIME_DIR"], ..Launch::of("qwen") },
    resume: Resume {
        args: Some(&["--resume", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["qwen"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--resume", "-r"],
            separator: Separator::Space,
            pick: Pick::Last,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};
