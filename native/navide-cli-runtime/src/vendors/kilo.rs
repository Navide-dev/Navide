//! Kilo Code CLI: an OpenCode fork.
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "kilo",
    label: "Kilo Code CLI",
    kind: Kind::Cli,
    order: Order { menu: 80, registry: 120 },
    // No effort flag: `--variant` (its effort equivalent) exists only on
    // `kilo run`; the root command's option list has no such entry, and even
    // `--mini` hardcodes `variant: undefined` (cli/cmd/run.ts:1225).
    launch: Launch {
        // "auto-approve permissions that are not explicitly denied
        // (dangerous!)", listed on both the root TUI command and `kilo run`
        // (verified on 7.4.21).
        yolo_args: &["--auto"],
        // A fork of opencode, confirmed in its source (Kilo-Org/kilocode,
        // MIT): the root command declares `-m, --model` itself
        // (cli/cmd/tui.ts:148) and the value reaches the TUI (tui.ts:503),
        // which parses and applies it (tui/src/app.tsx:501-510). kilo goes
        // further than upstream: it writes the CLI value into `override`, the
        // highest-priority slot (context/local.tsx:202-206, :285-296), so the
        // flag beats a model pinned in agent config, where opencode's only
        // lands in `fallbackModel`. Values must be `provider/model`; a string
        // without a slash, or a model outside a configured provider, is
        // reported in a three-second toast and then IGNORED, and the run
        // continues on the default. A wrong id degrades quietly at the CLI's
        // end, beyond what refusing an unsupported CLI can protect against.
        model: Some(&["--model", "{}"]),
        // Only the env vars Kilo actually documents (kilo-config.md defines
        // KILO_CONFIG, KILO_CONFIG_DIR, KILO_CONFIG_CONTENT and
        // KILO_DISABLE_PROJECT_CONFIG; there is no KILO_DB, so listing it
        // stripped a variable no Kilo build reads):
        // https://github.com/Kilo-Org/kilocode/blob/main/packages/opencode/src/kilocode/skills/kilo-config.md
        // Unverified, from the documentation only: neither of these relocates
        // kilo.db / auth.json. KILO_CONFIG_DIR only APPENDS to the config
        // search list, so it is not an isolation lever; the real lever is
        // XDG_DATA_HOME, a general-purpose variable that cannot be stripped.
        // `kilo debug paths` on a machine with kilo installed confirms them.
        env_strip: &["KILO_CONFIG_DIR", "KILO_CONFIG"],
        ..Launch::of("kilo")
    },
    resume: Resume {
        // The id is `ses_`-prefixed (OpenCode fork).
        args: Some(&["--session", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["kilo"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--session", "-s"],
            separator: Separator::Space,
            pick: Pick::Last,
            // OpenCode's resume flags, kept: never a following flag as the id.
            value: ValueShape::NoDash,
        }),
    },
    interrupt: b"\x03",
};
