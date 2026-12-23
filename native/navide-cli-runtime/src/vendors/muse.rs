//! Muse Code (Meta).
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "muse",
    label: "Muse Code (Meta)",
    kind: Kind::Cli,
    order: Order { menu: 130, registry: 160 },
    launch: Launch {
        // Two documented ways to stop the prompting: `--yolo` drops BOTH the
        // approval layer and the OS sandbox (Meta scopes it to "CI containers
        // only"), while `--disable-approval` drops only the approval prompts
        // and keeps the sandbox confining writes to the workspace. YOLO mode
        // here means "don't stop to ask", not "remove OS containment", so the
        // narrower flag is the match; `--yolo` remains available to type as a
        // custom command.
        yolo_args: &["--disable-approval"],
        model: Some(&["--model", "{}"]),
        effort: Some(&["--reasoning-effort", "{}"]),
        // From the binary's --help, which lists one more (`max`) than the
        // published configuration docs. Meta-hosted models reject `none`.
        efforts: &["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"],
        // Keeps META_API_KEY out of the commands the agent runs (1.4.21+;
        // https://dev.meta.ai/docs/muse-code/changelog). A default only: a
        // value the user set wins.
        env_defaults: &[("MUSE_SHELL_DROP_META_API_KEY", "1")],
        ..Launch::of("muse")
    },
    resume: Resume {
        // A subcommand, NOT a --flag. `muse resume --help` (0.1.0) states
        // `muse resume <session-uuid>`, and the reader verified that uuid
        // against real session files: it is the session DIRECTORY's name,
        // which equals the `stream.id` every record carries, NOT the internal
        // command id that also appears in the log under `owner.session_id` /
        // `command_id`.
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
