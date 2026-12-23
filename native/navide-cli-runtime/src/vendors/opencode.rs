//! OpenCode (Anomaly).
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "opencode",
    label: "OpenCode (Anomaly)",
    kind: Kind::Cli,
    order: Order { menu: 60, registry: 170 },
    // No unattended flag: the TUI has no permission bypass. Only the
    // `opencode run` subcommand does, as `--dangerously-skip-permissions`
    // (still listed under `opencode run --help` on 1.15.12). `--auto` was
    // declared once on the claim that an older build ignores an unknown root
    // flag, "verified" with `opencode --auto --version`. That probe proves
    // nothing: `--version` short-circuits inside yargs before unknown
    // arguments are ever checked. Re-measured on 1.15.12 without it, the root
    // command REJECTS the flag (`opencode --auto models` prints the help
    // banner and exits 1, while bare `opencode models` exits 0), so a
    // YOLO-mode pane spawned `opencode --auto ...` and died on startup.
    //
    // No effort flag: effort is part of the model id (`-high`, `-fast`) or a
    // config variant.
    launch: Launch {
        // The root command really does consume `--model`: it is declared
        // there, threaded into the TUI and parsed. An earlier audit recorded
        // it as silently swallowed; what it saw was opencode REJECTING the
        // value (unknown provider, or an id missing its `provider/` prefix)
        // through a three-second toast. Values must be `provider/model`
        // within a provider the user has configured; `opencode models` lists
        // what that resolves to.
        model: Some(&["--model", "{}"]),
        env_strip: &["OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG"],
        ..Launch::of("opencode")
    },
    resume: Resume {
        // The id is `ses_`-prefixed.
        args: Some(&["--session", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["opencode"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--session", "-s"],
            separator: Separator::Space,
            pick: Pick::Last,
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};
