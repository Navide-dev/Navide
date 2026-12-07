//! GitHub Copilot CLI.
use crate::decl::*;

no_reader!();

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
        // The `=` form: 1.0.78 `--help` gives `--resume` an optional value
        // ("optionally specify existing session ID, task ID, ID prefix, or
        // name"), and `=` keeps the id attached to the flag. For what a
        // missing id does, see the note above `_session_path` in
        // `backend/agent_team_backend/cli_vendors/copilot.py`.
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
