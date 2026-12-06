//! A CLI the crate has never heard of, declared only here: its launch data is
//! exported whole and its saved commands are read by the shared resume code.
//! Nothing in `src/` changes for it; that is the extension contract.
use navide_cli_runtime::decl::*;
use navide_cli_runtime::resume::{self, Command};

static TOY: Cli = Cli {
    key: "toy",
    label: "Toy CLI",
    kind: Kind::Cli,
    order: Order { menu: 9000, registry: 9000 },
    launch: Launch {
        base_args: &["chat"],
        yolo_args: &["--yes"],
        model: Some(&["-m", "{}"]),
        effort: Some(&["--think={}"]),
        efforts: &["low", "high"],
        env_defaults: &[("TOY_COLOR", "never")],
        env_strip: &["TOY_HOME"],
        ..Launch::of("toy")
    },
    resume: Resume {
        args: Some(&["--continue", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["toy"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--continue", "-c"],
            joined: None,
            pick: Pick::Last,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};

#[test]
fn launch_and_resume_come_from_the_declaration() {
    // What the app's specs are built from (`declarations launch`): the
    // declaration as data, whole.
    let exported = serde_json::to_value(&TOY).unwrap();
    assert_eq!(exported["launch"]["program"], "toy");
    assert_eq!(exported["launch"]["model"], serde_json::json!(["-m", "{}"]));
    assert_eq!(exported["launch"]["env_defaults"], serde_json::json!([["TOY_COLOR", "never"]]));
    assert_eq!(exported["launch"]["env_strip"], serde_json::json!(["TOY_HOME"]));
    assert_eq!(exported["resume"]["args"], serde_json::json!(["--continue", "{id}"]));
    assert_eq!(exported["resume"]["parse"]["value"], "NoDash");
    assert_eq!(exported["interrupt"], serde_json::json!([3]));

    assert_eq!(resume::id_from_command(&TOY, &Command::Text("toy chat -c old --continue new")), "new");
    assert_eq!(resume::id_from_command(&TOY, &Command::Text("toy chat --continue -x")), "");
    assert_eq!(resume::id_from_command(&TOY, &Command::Text("other --continue s")), "");
    let wrapped = ["/bin/zsh".to_owned(), "-ilc".to_owned(), "toy --continue abc".to_owned()];
    assert_eq!(resume::id_from_command(&TOY, &Command::Argv(&wrapped)), "abc");
}
