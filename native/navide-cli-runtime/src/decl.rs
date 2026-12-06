//! The declaration schema: how one CLI is launched and resumed, as typed
//! static data.
//!
//! A file under `src/vendors/` declares one CLI as a `pub static CLI: Cli`
//! and a marker type `V` implementing `Vendor`. The registry is generic over
//! that type, so a vendor is reached through its type, never through a table
//! of trait objects. What differs between CLIs only in syntax (a flag's
//! name, the `=` or the spaced form, which occurrence of a repeated flag
//! wins) is a value here, read by one shared scan (the backend's
//! `cli_vendors/_declared.py`).
use serde::Serialize;

pub type Str = &'static str;

/// One declared CLI.
pub trait Vendor: 'static {
    const CLI: &'static Cli;
}

/// Declares `pub struct V` for a CLI whose declaration is its `CLI` static
/// alone: launched and resumed, with nothing else of it described here.
#[macro_export]
macro_rules! unobserved {
    ($cli:ident) => {
        pub struct V;
        impl $crate::decl::Vendor for V {
            const CLI: &'static $crate::decl::Cli = &$cli;
        }
    };
}

#[derive(Debug, Serialize)]
pub struct Cli {
    pub key: Str,
    pub label: Str,
    pub kind: Kind,
    pub order: Order,
    pub launch: Launch,
    pub resume: Resume,
    /// Byte(s) that interrupt the CLI in its PTY.
    pub interrupt: &'static [u8],
}

/// Where a CLI sits in the two lists the app builds from the declarations,
/// ascending. No two CLIs share a number (`tests/declarations.rs`), and the
/// numbers leave gaps, so a new CLI takes a free one and no other file
/// changes.
#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub struct Order {
    /// The frontend's agent specs: the spawn menus and the settings lists.
    pub menu: u16,
    /// The backend's vendor registry. Its order reaches callers that iterate
    /// it (install detection, capability maps), so it is declared, not
    /// derived from the key.
    pub registry: u16,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Cli,
    Agent,
}

// ---- launch -----------------------------------------------------------------

#[derive(Debug, Serialize)]
pub struct Launch {
    pub program: Str,
    pub base_args: &'static [Str],
    /// Appended when the pane runs unattended (YOLO). Empty: the CLI has none.
    pub yolo_args: &'static [Str],
    /// Arguments that name the model; `{}` is the value. `None`: refused.
    pub model: Option<&'static [Str]>,
    /// Arguments that name the reasoning effort; `{}` is the value.
    pub effort: Option<&'static [Str]>,
    /// Closed effort vocabulary; empty = any value is passed through.
    pub efforts: &'static [Str],
    /// Added only when neither the request nor the inherited env has the name.
    pub env_defaults: &'static [(Str, Str)],
    /// Names that relocate the CLI's home: stripped from inherited env.
    pub env_strip: &'static [Str],
}

impl Launch {
    /// `program` alone: no arguments, no model or effort flag, no env.
    pub const fn of(program: Str) -> Launch {
        Launch { program, base_args: &[], yolo_args: &[], model: None, effort: None, efforts: &[], env_defaults: &[], env_strip: &[] }
    }
}

// ---- resume -----------------------------------------------------------------

#[derive(Debug, Serialize)]
pub struct Resume {
    /// Resume arguments after the program; `{id}` is the session id.
    pub args: Option<&'static [Str]>,
    /// How a saved command names the session it resumes.
    pub parse: Option<ResumeParse>,
}

impl Resume {
    /// The CLI cannot resume by id.
    pub const NONE: Resume = Resume { args: None, parse: None };
}

#[derive(Debug, Serialize)]
pub struct ResumeParse {
    /// Accepted first tokens.
    pub programs: &'static [Str],
    pub tokens: Tokens,
    /// Token 1 must be one of these (a subcommand); empty = no subcommand.
    pub subcommand: &'static [Str],
    /// The id follows the subcommand directly (`codex resume <id>`).
    pub id_after_subcommand: bool,
    pub flags: &'static [Str],
    /// What stands between a flag and its value.
    pub separator: Separator,
    /// Which occurrence wins when a flag repeats. `Whitespace` picks among
    /// the occurrences whose value has the right shape (main's regexes
    /// backtrack past a bad one); `Literal` lets the first occurrence decide.
    pub pick: Pick,
    pub value: ValueShape,
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum Tokens {
    /// Whitespace split of the command's last element (a shell wrapper's script).
    Whitespace,
    /// A literal invocation only: known shell wrappers unwrapped, no shell
    /// metacharacters, shell-quoted split, scanning stops at `--`.
    Literal,
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum Separator {
    /// The value is the token after the flag.
    Space,
    /// The token after the flag, or, for a `--` flag, `--flag=value` with a
    /// value of this shape.
    SpaceOrEquals(ValueShape),
    /// Any run of whitespace and `=` (a `[\s=]+` regex): the value is the
    /// word after the run, or, when that word does not have the value's
    /// shape, the run's last `=` that starts a word of that shape (the
    /// regex backtracking into the run).
    Run,
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum Pick {
    First,
    Last,
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum ValueShape {
    Any,
    /// Must not start with `-`.
    NoDash,
    /// A canonical hyphenated UUID in any case; the id is its lowercase form.
    Uuid,
    /// Starts with this prefix.
    Prefix(Str),
    /// Starts with this prefix and has no surrounding whitespace.
    TrimmedPrefix(Str),
}
