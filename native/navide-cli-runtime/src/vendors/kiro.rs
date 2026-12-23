//! Kiro CLI (AWS).
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "kiro",
    label: "Kiro CLI (AWS)",
    kind: Kind::Cli,
    order: Order { menu: 180, registry: 140 },
    launch: Launch {
        // `kiro-cli chat` opens the interactive chat (`kiro` alone opens the
        // IDE). `--v3` pins the V3 agent harness, the one Navide's turn-end
        // hook is written for (kiro.dev/docs/reference/cli-commands, read
        // 2026-11-12).
        base_args: &["chat", "--v3"],
        // Trusts every tool; interactive V3 shows a confirmation warning
        // first. From the docs, not a live install.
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
    // `--resume-id <ID>` exists, but nothing can name the id of a session
    // Navide started (see cli_vendors/kiro.py).
    resume: Resume::NONE,
    interrupt: b"\x03",
};
