//! Droid CLI (Factory).
use crate::decl::*;

pub static CLI: Cli = Cli {
    key: "droid",
    label: "Droid CLI (Factory)",
    kind: Kind::Cli,
    order: Order { menu: 140, registry: 80 },
    // The interactive command accepts an unknown `--model` and ignores it.
    launch: Launch {
        yolo_args: &["--auto", "high"],
        // FACTORY_HOME_OVERRIDE relocates the whole ~/.factory tree;
        // FACTORY_RUNTIME_SETTINGS_PATH points droid at a settings file for one
        // process (--settings); droid stamps its own children with
        // DROID_PARENT_SESSION_ID, and a pane that inherits it becomes a child
        // of the parent's session instead of starting its own.
        env_strip: &["FACTORY_HOME_OVERRIDE", "FACTORY_RUNTIME_SETTINGS_PATH", "DROID_PARENT_SESSION_ID"],
        ..Launch::of("droid")
    },
    resume: Resume {
        args: Some(&["--resume", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["droid"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--resume", "-r"],
            separator: Separator::Space,
            pick: Pick::Last,
            value: ValueShape::Any,
        }),
    },
    interrupt: b"\x03",
};

crate::unobserved!(CLI);
