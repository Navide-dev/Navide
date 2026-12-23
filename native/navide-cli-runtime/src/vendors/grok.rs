//! Grok Build (SpaceXAI).
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "grok",
    label: "Grok Build (SpaceXAI)",
    kind: Kind::Cli,
    order: Order { menu: 40, registry: 100 },
    // `reasoning_effort` exists only in grok's API payload, not as a flag.
    // No unattended flag: this CLI does have `--always-approve` and
    // `--permission-mode` (verified in `grok --help`, 1.0.30), but wiring
    // either one in is a change to how panes run, not part of reading its
    // logs, so the permission surface stays unwired until that is decided on
    // its own. `--sandbox` / `--no-sandbox` pre-answer the per-workspace
    // host-vs-sandbox question (stored in ~/.grok/workspace-trust.json); a
    // sandbox choice, not a permission bypass.
    launch: Launch {
        model: Some(&["--model", "{}"]),
        // The two child markers are the community grok-cli's, stamped on its
        // own subprocesses: the same inheritance hazard as claude's
        // child-session marker. Kept for the official CLI: a string scan of its
        // binary finds neither, but that scan also misses GROK_SANDBOX, which
        // `grok --help` states outright. Stripping a marker that does exist
        // matters; carrying one that does not costs nothing.
        env_strip: &["GROK_HOME", "GROK_BACKGROUND_CHILD", "GROK_DAEMON_CHILD"],
        ..Launch::of("grok")
    },
    resume: Resume {
        // `-r` resumes; `-s`/`--session-id` NAMES A NEW session and errors on
        // an existing id, so the two are not interchangeable. Ids are UUIDv7.
        args: Some(&["-r", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["grok"],
            tokens: Tokens::Literal,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["-r", "--resume"],
            separator: Separator::SpaceOrEquals(ValueShape::Uuid),
            pick: Pick::First,
            // grok also accepts titles. Only a UUID identifies the transcript
            // for attribution and duplicate-PTY reaping without asking the CLI.
            value: ValueShape::Uuid,
        }),
    },
    interrupt: b"\x03",
};
