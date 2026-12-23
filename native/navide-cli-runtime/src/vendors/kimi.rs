//! Kimi Code CLI (Moonshot AI).
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "kimi",
    label: "Kimi Code CLI (Moonshot AI)",
    kind: Kind::Cli,
    order: Order { menu: 50, registry: 130 },
    // No effort flag: effort lives in ~/.kimi-code/config.toml ([thinking]
    // effort), and an invalid value is silently clamped there.
    launch: Launch {
        yolo_args: &["--yolo"],
        model: Some(&["--model", "{}"]),
        // pi-tui otherwise treats a split ESC prefix as Escape after 10 ms; pane
        // input crosses the renderer, a WebSocket and the PTY, so Kimi gets the
        // reassembly window pi-tui already uses for remote terminals.
        env_defaults: &[("PI_TUI_ESC_TIMEOUT", "100")],
        env_strip: &["KIMI_CODE_HOME"],
        ..Launch::of("kimi")
    },
    resume: Resume {
        // The id is the `session_<uuid>` dir name.
        args: Some(&["--session", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["kimi"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--session", "-S"],
            separator: Separator::Space,
            pick: Pick::Last,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};
