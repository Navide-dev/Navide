//! GitHub Copilot CLI.
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "copilot",
    label: "GitHub Copilot CLI",
    kind: Kind::Cli,
    order: Order { menu: 100, registry: 50 },
    launch: Launch {
        // --yolo ≡ --allow-all-tools --allow-all-paths --allow-all-urls.
        yolo_args: &["--yolo"],
        model: Some(&["--model", "{}"]),
        // `--effort` is an accepted alias; the long form is declared. GitHub's
        // published CLI reference documents only the settings.json
        // `effortLevel` and omits this flag entirely: the values come from the
        // binary's own --help, which exits 1 listing them. Individual models
        // may still refuse one of them.
        effort: Some(&["--reasoning-effort", "{}"]),
        efforts: &["none", "minimal", "low", "medium", "high", "xhigh", "max"],
        env_strip: &["COPILOT_HOME"],
        ..Launch::of("copilot")
    },
    resume: Resume {
        // NOTE the `=` form. Verified against 1.0.78 `--help`: this flag is
        // scoped to an id that already exists ("optionally specify existing
        // session ID, task ID, ID prefix, or name"), while the
        // create-if-missing behaviour lives on a DIFFERENT flag, --session-id
        // ("Resume an existing session or task by ID, or set the UUID for a
        // new session"). Whether `--resume=` still creates on a miss, as an
        // older note said, cannot be settled without a live session.
        args: Some(&["--resume={id}"]),
        parse: Some(ResumeParse {
            programs: &["copilot"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--resume"],
            separator: Separator::SpaceOrEquals(ValueShape::Any),
            pick: Pick::Last,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};
