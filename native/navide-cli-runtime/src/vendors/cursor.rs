//! Cursor CLI. Its binary is `agent` (legacy installs: `cursor-agent`).
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "cursor",
    label: "Cursor CLI",
    kind: Kind::Cli,
    order: Order { menu: 110, registry: 60 },
    // Effort is encoded in the model id (`gpt-5.3-codex-high`), so there is no
    // separate flag and asking for one is refused. The bracket form
    // `model[effort=high]` that --help mentions has no official documentation
    // and is reported to fail; it is not offered here.
    launch: Launch {
        // --force (official alias --yolo) auto-approves all commands.
        yolo_args: &["--force"],
        model: Some(&["--model", "{}"]),
        // Official docs and the install script both use `agent`;
        // `cursor-agent` is the legacy symlink the installer still creates.
        // Users can override the command. (Not installed locally: sourced from
        // https://cursor.com/docs/cli/reference/parameters and
        // https://cursor.com/install.)
        ..Launch::of("agent")
    },
    resume: Resume {
        args: Some(&["--resume={id}"]),
        parse: Some(ResumeParse {
            programs: &["agent", "cursor-agent"],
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
