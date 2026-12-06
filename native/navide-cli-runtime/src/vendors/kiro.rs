//! Kiro CLI (AWS). No reader names a session Navide started.
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "kiro",
    label: "Kiro CLI (AWS)",
    kind: Kind::Cli,
    order: Order { menu: 180, registry: 140 },
    launch: Launch {
        // `kiro` alone opens the IDE.
        base_args: &["chat", "--v3"],
        yolo_args: &["--trust-all-tools"],
        // `--model <MODEL>` and `--effort <LEVEL>` are flags of `chat`, spaced
        // form (kiro.dev/docs/reference/cli-commands and /docs/models/effort,
        // read 2026-11-25). From the docs, not a live install: what Kiro does
        // with an unknown model id, or a level the model lacks, is unverified.
        model: Some(&["--model", "{}"]),
        effort: Some(&["--effort", "{}"]),
        efforts: &["low", "medium", "high", "xhigh", "max"],
        env_strip: &["KIRO_HOME"],
        ..Launch::of("kiro-cli")
    },
    resume: Resume::NONE,
    interrupt: b"\x03",
};

crate::unobserved!(CLI);
