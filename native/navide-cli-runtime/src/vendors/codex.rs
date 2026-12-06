//! Codex CLI (OpenAI).
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "codex",
    label: "Codex CLI (OpenAI)",
    kind: Kind::Cli,
    order: Order { menu: 20, registry: 40 },
    launch: Launch {
        yolo_args: &["--dangerously-bypass-approvals-and-sandbox"],
        // Effort is a config override (`-c model_reasoning_effort=…`), not a flag.
        model: Some(&["--model", "{}"]),
        env_strip: &["CODEX_HOME"],
        ..Launch::of("codex")
    },
    resume: Resume {
        args: Some(&["resume", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["codex"],
            tokens: Tokens::Whitespace,
            subcommand: &["resume"],
            id_after_subcommand: true,
            flags: &[],
            separator: Separator::Space,
            pick: Pick::First,
            value: ValueShape::Any,
        }),
    },
    interrupt: b"\x1b",
};

crate::unobserved!(CLI);
