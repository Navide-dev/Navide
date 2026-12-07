//! Claude Code.
use crate::decl::*;

no_reader!();

pub static CLI: Cli = Cli {
    key: "claude",
    label: "Claude Code (Anthropic)",
    kind: Kind::Cli,
    order: Order { menu: 10, registry: 30 },
    launch: Launch {
        yolo_args: &["--dangerously-skip-permissions"],
        model: Some(&["--model", "{}"]),
        effort: Some(&["--effort", "{}"]),
        // Listed because `--effort` warns and falls back to the default on an
        // unknown value (exit 0), so an unchecked typo would run at the wrong
        // effort and look like it worked. `ultracode` is deliberately absent:
        // it is a Claude Code orchestration mode, not a model effort level.
        efforts: &["low", "medium", "high", "xhigh", "max"],
        // Claude Code gives the first MCP connect 30s (MCP_TIMEOUT) and stops
        // after three retries; a mass restore slowed /plan-mcp past that and left
        // panes without Navide tools until a manual /mcp (2026-11-12). Verified on
        // 2.1.325 that HTTP servers honor it.
        env_defaults: &[("MCP_TIMEOUT", "120000")],
        // Claude Code stamps its own subprocesses with CLAUDE_CODE_CHILD_SESSION;
        // inherited, a spawned pane silently skips transcript saving (blank pane
        // after restart, root-caused live 2026-08-07).
        env_strip: &["CLAUDE_CONFIG_DIR", "CLAUDE_CODE_CHILD_SESSION"],
        ..Launch::of("claude")
    },
    resume: Resume {
        args: Some(&["--resume", "{id}"]),
        parse: Some(ResumeParse {
            programs: &["claude"],
            tokens: Tokens::Whitespace,
            subcommand: &[],
            id_after_subcommand: false,
            flags: &["--resume"],
            separator: Separator::Space,
            pick: Pick::Last,
            value: ValueShape::Any,
        }),
    },
    interrupt: b"\x03",
};
