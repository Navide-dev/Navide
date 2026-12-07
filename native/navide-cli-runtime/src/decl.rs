//! The declaration schema: everything one CLI is, as typed static data.
//!
//! A file under `src/vendors/` declares one CLI. Every file declares how it
//! is launched and resumed, as a `pub static CLI: Cli` (`registry::ALL` lists
//! every one). What differs between CLIs only in syntax (a flag's name, the
//! `=` or the spaced form, which occurrence of a repeated flag wins) is a
//! value here, read by one shared scan (the backend's
//! `cli_vendors/_declared.py`).
//!
//! A file whose records are read also implements `Vendor` for one marker
//! type, keyed by its `CLI`. The core is generic over that type
//! (`Observer<V>`), so a vendor is compiled into its own copy of the engine:
//! no vendor is looked up by name and no call goes through a table.
//!
//! What is shared lives here as data the core runs: rules, slots, the
//! inferred-turn tracker's operations, and a small record-access language
//! (`Pred`, `Text`, `Num`) holding only what two or more CLIs use, or what is
//! plainly generic (constants, slots, boolean and first-of combinators, the
//! walk's line and offset). A value only one CLI reads its own way is an
//! `Ext` of that CLI: a typed id, evaluated by the vendor's pure function
//! (`Vendor::text`, `num`, `pred`), with the record and the slots as input.
//!
//! How records are *stored* (the file format, its cursor, the checkpoint a
//! usage read keeps) is a `Backend`, and a new store shape is a change to the
//! core by design: that is where tailing, state and checkpoints live. Each
//! backend has its own declaration type, so a combination the core cannot
//! run cannot be written down.
use crate::expr::Scope;
use crate::observe::Backend;
use serde::Serialize;
use std::fmt::Debug;

pub type Str = &'static str;

/// One CLI: its key and (when its records are declared) how they are
/// observed.
pub trait Vendor: Sized + Debug + 'static {
    /// The per-file values its rules keep (`slots!`).
    type Slot: SlotKey;
    /// The values only this CLI extracts.
    type Ext: Copy + Debug + Serialize + Send + Sync + 'static;
    /// How its records are stored.
    type Backend: Backend<Self>;

    /// The name the backend asks for this CLI by. A file under `src/vendors/`
    /// takes it from its own declaration (`CLI.key`), so the key is written
    /// once; `tests/declarations.rs` holds every observed key to a `Cli`.
    const KEY: Str;
    /// `None`: not declared (no transcript, or its records are not described
    /// yet); the backend keeps main's Python reader for it.
    const OBSERVE: Option<&'static Observe<Self>>;

    /// This CLI's own text extraction. Pure: the record, the slots and the
    /// walk's facts in, the value out.
    fn text(_ext: Self::Ext, _scope: &Scope<'_, Self>) -> String {
        String::new()
    }
    /// Its own number (`None`: this record carries no reading).
    fn num(_ext: Self::Ext, _scope: &Scope<'_, Self>) -> Option<i64> {
        None
    }
    /// Its own test.
    fn pred(_ext: Self::Ext, _scope: &Scope<'_, Self>) -> bool {
        false
    }
    /// Its own slot initialiser, from the transcript's path. The one place a
    /// vendor function may touch the file system, and each use says why; a
    /// file it reads whole goes through `observe::file::whole_file`, whose
    /// cap is the error this may return.
    fn init(_ext: Self::Ext, _path: &std::path::Path) -> Result<String, crate::observe::Error> {
        Ok(String::new())
    }
    /// Narrows `Observe::file_name`: is this file one of its transcripts?
    fn accepts(_path: &std::path::Path) -> bool {
        true
    }
}

/// A typed slot handle: a misspelt slot does not compile, and a lookup is an
/// array index.
pub trait SlotKey: Copy + Eq + Debug + Serialize + Send + Sync + 'static {
    const ALL: &'static [Self];
    fn index(self) -> usize;
    /// The key a persisted slot has in a checkpoint.
    fn name(self) -> Str;
}

/// Declares a vendor's `Slot` enum: `slots! { Cwd = "cwd", Reply = "reply" }`.
#[macro_export]
macro_rules! slots {
    ($($variant:ident = $name:literal),* $(,)?) => {
        #[derive(Debug, Clone, Copy, PartialEq, Eq)]
        pub enum Slot { $($variant),* }
        impl $crate::decl::SlotKey for Slot {
            const ALL: &'static [Self] = &[$(Slot::$variant),*];
            fn index(self) -> usize {
                self as usize
            }
            fn name(self) -> &'static str {
                match self { $(Slot::$variant => $name),* }
            }
        }
        impl $crate::serde::Serialize for Slot {
            fn serialize<S: $crate::serde::Serializer>(&self, out: S) -> Result<S::Ok, S::Error> {
                out.serialize_str($crate::decl::SlotKey::name(*self))
            }
        }
    };
}

pub use crate::slots;

/// States that this crate reads this vendor file's records: its `pub struct V`
/// implements `Vendor` with an `OBSERVE` of `Some`. Every file under
/// `src/vendors/` holds exactly one line that is `reader!();` or
/// `no_reader!();` and nothing else, and `build.rs` fails on a file with
/// neither. A `V` that is missing, not a `Vendor`, or whose `OBSERVE` is
/// `None` does not compile.
macro_rules! reader {
    () => {
        const _: () = assert!(
            <V as $crate::decl::Vendor>::OBSERVE.is_some(),
            "this file states `reader!();` but its `OBSERVE` is `None`: declare its records with `Some(&OBSERVE)`, or state `no_reader!();`"
        );
    };
}

/// States that this vendor file is a declaration only: this crate does not
/// read its records. It defines the file's `pub struct V`, so a file that writes its own
/// `V` does not compile, and the module list `build.rs` generates asserts that
/// this `V` is not a `Vendor` (`NotVendor`).
macro_rules! no_reader {
    () => {
        pub struct V;
    };
}

pub(crate) use {no_reader, reader};

/// Holds for every type, and a second time for a `Vendor`, so
/// `<T as NotVendor<_>>::HOLDS` compiles only when `T` is not a `Vendor` (the
/// `_` is ambiguous otherwise).
pub(crate) trait NotVendor<Which> {
    const HOLDS: () = ();
}
impl<T> NotVendor<()> for T {}
impl<T: Vendor> NotVendor<bool> for T {}

// ---- launch and resume ------------------------------------------------------

/// One declared CLI: how it is launched and resumed.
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
#[derive(Debug, Serialize)]
pub struct Order {
    /// The frontend's agent specs: the spawn menus and the settings lists.
    pub menu: u16,
    /// The backend's vendor registry. Its order reaches callers that iterate
    /// it (install detection, capability maps), so it is declared, not
    /// derived from the key.
    pub registry: u16,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Cli,
    Agent,
}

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
    /// the occurrences whose value has the right shape, skipping past a bad
    /// one; `Literal` lets the first occurrence decide.
    pub pick: Pick,
    pub value: ValueShape,
}

#[derive(Debug, Serialize)]
pub enum Tokens {
    /// Whitespace split of the command's last element (a shell wrapper's script).
    Whitespace,
    /// A literal invocation only: known shell wrappers unwrapped, no shell
    /// metacharacters, shell-quoted split, scanning stops at `--`.
    Literal,
}

#[derive(Debug, Serialize)]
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

#[derive(Debug, Serialize)]
pub enum Pick {
    First,
    Last,
}

#[derive(Debug, Serialize)]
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

// ---- observe ----------------------------------------------------------------

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct Observe<V: Vendor> {
    /// The transcript's exact file name (`None`: any file the caller hands
    /// over; finding a CLI's transcripts stays the backend's scan).
    /// `Vendor::accepts` narrows it further.
    pub file_name: Option<Str>,
    /// What a file that is not a transcript answers.
    pub other_files: OtherFiles,
    /// Slots that start with a value (every other slot starts empty).
    pub slots: &'static [Seed<V>],
    /// The slots an event's cwd and session id are read from.
    pub cwd: Option<V::Slot>,
    pub session: Option<V::Slot>,
    /// The form the cwd reaches the application in. The runtime hands it on
    /// as written; the seam applies the form.
    pub cwd_form: Form,
    /// The backend's own declaration: the usage mode, the cursor.
    pub records: <V::Backend as Backend<V>>::Spec,
    pub activity: Activity<V>,
    pub turns: Turns,
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum OtherFiles {
    /// Nothing to read: no events, the checkpoint as it was.
    Empty,
    /// Another store of the same CLI, which this declaration does not
    /// describe: `Error::Unsupported`, so the caller's own reader reads it.
    Unsupported,
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Form {
    /// As the transcript wrote it.
    Written,
    /// Unicode NFC (a path typed on macOS may be recorded decomposed).
    Nfc,
}

/// A slot's first value.
#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct Seed<V: Vendor> {
    pub slot: V::Slot,
    pub init: SlotInit<V>,
}

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub enum SlotInit<V: Vendor> {
    Empty,
    /// File name without extension.
    FileStem,
    /// Name of the `n`-th directory above the file (1 = its own directory).
    DirName(usize),
    /// `field` of the first JSON record matching `when` within the first
    /// `lines` lines (blank and malformed lines count; 0 = no limit). With
    /// `first_line`, only the first non-blank line is considered at all.
    Header { lines: usize, when: Pred<V>, field: Text<V>, first_line: bool },
    /// A JSON object file in the `up`-th directory above the transcript
    /// (1 = its own directory); the first key with a truthy value wins.
    /// `undecodable`: what the reader makes of a file that is not UTF-8.
    SidecarJson { up: usize, file: Str, keys: &'static [Str], undecodable: Undecodable },
    /// First non-empty of several initialisers.
    FirstOf(&'static [SlotInit<V>]),
    /// The vendor's own (`Vendor::init`).
    Ext(V::Ext),
}

/// A sidecar document that is not UTF-8, as main's reader meets it in
/// `path.read_text("utf-8")`.
#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum Undecodable {
    /// The reader catches `UnicodeDecodeError`: no document.
    Empty,
    /// The reader does not catch it, so main raises: the call declines.
    Raises,
}

// ---- record access ----------------------------------------------------------

/// A path into a JSON record: object keys, read left to right.
pub type Path = &'static [Str];

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub enum Pred<V: Vendor> {
    True,
    /// The value at the path is this string.
    Eq(Path, Str),
    In(Path, &'static [Str]),
    /// The key exists (any value, `null` included).
    Has(Path),
    /// Python truthiness of the value.
    Truthy(Path),
    IsObject(Path),
    IsList(Path),
    IsString(Path),
    /// A test on computed text.
    Text(Text<V>, StrTest),
    /// Some element of the list at the path satisfies the predicate.
    AnyItem(Path, &'static Pred<V>),
    /// A slot is non-empty.
    SlotSet(V::Slot),
    All(&'static [Pred<V>]),
    Any(&'static [Pred<V>]),
    Not(&'static Pred<V>),
    /// The vendor's own (`Vendor::pred`).
    Ext(V::Ext),
}

#[derive(Debug, Serialize, Clone, Copy)]
pub enum StrTest {
    Eq(Str),
    In(&'static [Str]),
    StartsWith(Str),
    Contains(Str),
    NonEmpty,
}

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub enum Text<V: Vendor> {
    Lit(Str),
    /// Python `str(value or "")`.
    Py(Path),
    /// The value only if it is a string, else "".
    Str(Path),
    Slot(V::Slot),
    /// First non-empty.
    FirstOf(&'static [Text<V>]),
    Concat(&'static [Text<V>]),
    /// `join_text_blocks`: a string as is, else the `text` of blocks of this type.
    Blocks(Path, Str),
    /// Join `item` evaluated per element of the list at `list` (elements that
    /// fail `filter` skipped), with `sep`; empty results are kept only when
    /// `keep_empty`.
    Join { list: Path, filter: &'static Pred<V>, item: &'static Text<V>, sep: Str, keep_empty: bool },
    /// Values of `<tag>…</tag>` occurrences (non-empty, no `<`), joined by `\n`.
    TagValues(&'static Text<V>, Str),
    /// `user_prompt_text`: stripped, "" for `<`-wrappers, capped at 500 chars.
    UserPrompt(&'static Text<V>),
    /// Stripped.
    Strip(&'static Text<V>),
    /// Over `n` chars: the first and last halves around `\n…\n`.
    Cap(&'static Text<V>, usize),
    If(&'static Pred<V>, &'static Text<V>),
    /// A number rendered as decimal.
    Num(&'static Num<V>),
    /// 1-based line number of the record.
    Line,
    /// Byte offset just past the record.
    Offset,
    /// The running input and output totals a usage read is crediting
    /// (decimal; no usage mode on this branch keeps totals, so 0).
    TotalIn,
    TotalOut,
    /// The vendor's own (`Vendor::text`).
    Ext(V::Ext),
}

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub enum Num<V: Vendor> {
    Zero,
    /// Python `max(0, int(v))`, 0 when not a number.
    Of(Path),
    Sum(&'static [Num<V>]),
    /// The vendor's own (`Vendor::num`).
    Ext(V::Ext),
}

// ---- usage ------------------------------------------------------------------

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct UsageRule<V: Vendor> {
    pub when: Pred<V>,
    /// Slot updates this record makes (before any reading).
    pub effects: &'static [Effect<V>],
    pub reading: Option<Reading<V>>,
}

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct Reading<V: Vendor> {
    pub input: Num<V>,
    pub output: Num<V>,
    pub cache_read: Num<V>,
    pub cache_creation: Num<V>,
    /// Dedup key; an empty key means "not a usage record" when `key_required`.
    pub key: Text<V>,
    pub key_required: bool,
    /// Key that is never valid (a key made of separators only).
    pub key_invalid: Str,
    pub model: Text<V>,
    pub timestamp: Text<V>,
    pub cli_version: Text<V>,
    pub cwd: Text<V>,
    pub session_id: Text<V>,
}

impl<V: Vendor> Reading<V> {
    /// A reading of `input` and `output` under `key`: no cache split, no
    /// model, version, stamp, cwd or session.
    pub const fn of(input: Num<V>, output: Num<V>, key: Text<V>) -> Self {
        Reading {
            input,
            output,
            cache_read: Num::Zero,
            cache_creation: Num::Zero,
            key,
            key_required: false,
            key_invalid: "",
            model: Text::Lit(""),
            timestamp: Text::Lit(""),
            cli_version: Text::Lit(""),
            cwd: Text::Lit(""),
            session_id: Text::Lit(""),
        }
    }
}

// ---- activity ---------------------------------------------------------------

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct Activity<V: Vendor> {
    /// Slots that start a walk with another value than the file's.
    pub slots: &'static [Seed<V>],
    pub rules: &'static [Rule<V>],
    /// Close the latest inferred turn once the transcript has been quiet.
    pub idle: Option<Idle>,
    /// How the inferred-turn tracker stamps a closed turn.
    pub turn_stamp: TurnStamp,
    /// Slot holding the reply text a tracker-closed turn carries.
    pub turn_text: Option<V::Slot>,
    /// Slots kept across walks (all others are re-initialised per walk), each
    /// with the key it has in the watcher's per-file seen-keys bag. The key
    /// formats are main's readers', so the bag means the same thing whichever
    /// reader wrote it; the line mark is always main's `act_hw::N`.
    pub kept: &'static [Kept<V>],
    /// The inferred-turn tracker as one JSON key: `{idx, flushed, ts}` for a
    /// `TurnStamp::Text` tracker, `{idx, last_ms, flushed}` for `Millis`.
    pub turn_key: Option<TurnKey>,
}

impl<V: Vendor> Activity<V> {
    /// Rules only: nothing kept between walks, no inferred-turn tracker.
    pub const fn rules(rules: &'static [Rule<V>]) -> Self {
        Activity { slots: &[], rules, idle: None, turn_stamp: TurnStamp::Text, turn_text: None, kept: &[], turn_key: None }
    }
}

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct Kept<V: Vendor> {
    pub slot: V::Slot,
    pub prefix: Str,
    pub form: KeptForm,
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum KeptForm {
    /// `prefix + text`, rewritten every walk; no key while empty.
    Text,
    /// `prefix + text`, rewritten only when the walk wrote the slot (even
    /// with the same value); an empty value keeps its bare-prefix key.
    TextOnChange,
    /// `prefix + json(text)`; no key while empty.
    JsonText,
}

#[derive(Debug, Serialize)]
pub struct TurnKey {
    pub prefix: Str,
    /// `json.dumps(separators=(",", ":"))` instead of the default `", "` / `": "`.
    pub compact: bool,
    /// No tracker is stored as `prefix + "null"` (else: no key).
    pub keep_null: bool,
}

#[derive(Debug, Serialize)]
pub struct Idle {
    pub after_ms: u64,
    pub clock: Clock,
    pub detail: Str,
}

#[derive(Debug, Serialize, Clone, Copy)]
pub enum Clock {
    /// Time since the file's last write.
    FileMtime,
    /// Time since the turn's last recorded epoch-ms.
    TurnMillis,
}

#[derive(Debug, Serialize, Clone, Copy)]
pub enum TurnStamp {
    Text,
    Millis,
}

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct Rule<V: Vendor> {
    pub when: Pred<V>,
    pub effects: &'static [Effect<V>],
}

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub enum Effect<V: Vendor> {
    Emit(Emit<V>),
    Set(V::Slot, Text<V>),
    SetIfNonEmpty(V::Slot, Text<V>),
    /// Append, capped like `Text::Cap`.
    Append(V::Slot, Text<V>, usize),
    Turn(TurnOp<V>),
    When(&'static Pred<V>, &'static [Effect<V>]),
    /// Stop evaluating rules for this record.
    Stop,
}

#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct Emit<V: Vendor> {
    pub kind: EventKind,
    pub key: Text<V>,
    pub detail: Text<V>,
    pub text: Text<V>,
    pub timestamp: Text<V>,
    /// Session id override (per-record ids); `None` = the file's.
    pub session: Option<Text<V>>,
    /// The steps the event shows (main's `entries`).
    pub steps: &'static [Step<V>],
    /// What the event must carry to be emitted at all.
    pub needs: Needs,
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum Needs {
    Nothing,
    /// A non-empty `text`.
    Text,
    /// At least one step: an event that exists only to show steps (a
    /// "display-only" event), which leaves the turn state alone.
    Steps,
}

impl<V: Vendor> Emit<V> {
    pub const fn new(kind: EventKind, key: Text<V>, detail: Text<V>, text: Text<V>, timestamp: Text<V>) -> Self {
        Emit { kind, key, detail, text, timestamp, session: None, steps: &[], needs: Needs::Nothing }
    }

    /// A display-only `agent_active` event: no text, emitted only when its
    /// steps give at least one entry.
    pub const fn display(key: Text<V>, detail: Text<V>, timestamp: Text<V>, steps: &'static [Step<V>]) -> Self {
        Emit { kind: EventKind::AgentActive, key, detail, text: Text::Lit(""), timestamp, session: None, steps, needs: Needs::Steps }
    }

    /// With the steps it shows.
    pub const fn showing(self, steps: &'static [Step<V>]) -> Self {
        let Emit { kind, key, detail, text, timestamp, session, steps: _, needs } = self;
        Emit { kind, key, detail, text, timestamp, session, steps, needs }
    }

    /// An `agent_active` event.
    pub const fn active(key: Text<V>, detail: Text<V>, text: Text<V>, timestamp: Text<V>) -> Self {
        Self::new(EventKind::AgentActive, key, detail, text, timestamp)
    }

    /// A `turn_complete` event.
    pub const fn done(key: Text<V>, detail: Text<V>, text: Text<V>, timestamp: Text<V>) -> Self {
        Self::new(EventKind::TurnComplete, key, detail, text, timestamp)
    }

    /// With a per-record session id.
    pub const fn of_session(self, session: Text<V>) -> Self {
        let Emit { kind, key, detail, text, timestamp, session: _, steps, needs } = self;
        Emit { kind, key, detail, text, timestamp, session: Some(session), steps, needs }
    }

    /// Emitted only when its text is non-empty.
    pub const fn with_text(self) -> Self {
        let Emit { kind, key, detail, text, timestamp, session, steps, needs: _ } = self;
        Emit { kind, key, detail, text, timestamp, session, steps, needs: Needs::Text }
    }

    pub const fn effect(self) -> Effect<V> {
        Effect::Emit(self)
    }

    /// The event, then no further rule for the record.
    pub const fn last(self) -> [Effect<V>; 2] {
        [Effect::Emit(self), Effect::Stop]
    }
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum EventKind {
    AgentActive,
    TurnComplete,
    SubagentTurnEnd,
}

// ---- steps (main's `ActivityEvent.entries`) ---------------------------------

/// One step of what an event shows in the Formatted view. The declaration
/// names which record fields become which entry; the core builds the entry,
/// caps its text, numbers its images, renders a value as JSON and writes an
/// inline image to the cache (`observe::entries`), as main's `*_entry`
/// helpers and `rich_images` do.
#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub enum Step<V: Vendor> {
    /// `prompt_entry`: the event's prompt in full (`PromptText.full`), when
    /// the event has one.
    Prompt,
    /// `prompt_entry` called whether or not the event has a prompt: one
    /// without shows an empty prompt entry (a reader that does not guard the
    /// call with `if text`).
    PromptAlways,
    /// `text_entry`: words written mid-turn, when there are any.
    Text(Text<V>),
    /// `step` once for each element of the list at `list` that passes
    /// `when`. The element is the step's *item*: the paths and texts inside
    /// read it, not the record.
    Each { list: Path, when: Pred<V>, step: &'static Step<V> },
    /// `tool_call_entry`, its input the value at `input` (`null` when absent).
    ToolCall { id: Text<V>, name: Text<V>, input: Path },
    /// `tool_result_entry`, failed when any of `failed` holds.
    ToolResult { id: Text<V>, output: Output, failed: &'static [Failed] },
    /// `image_entry("[Image #n]", …)`, `n` counted from 1 per event.
    Image(Image<V>),
}

/// What a tool result's output is.
#[derive(Debug, Serialize)]
pub enum Output {
    /// The value at the first of these paths that is present (`null`
    /// included): a string as it is, `null` or nothing present "", anything
    /// else `json.dumps(value, ensure_ascii=False)`.
    Value(&'static [Path]),
}

/// What marks a tool result failed. A closed set in the core; each test is
/// added when the first CLI needs it.
#[derive(Debug, Serialize)]
pub enum Failed {
    /// The record's value at the path is `"error"` (`str(v or "")`), whatever
    /// item the step is built from.
    RecordStatus(Path),
    /// The item's object at the path holds an `error` key.
    ErrorKey(Path),
    /// The item's value at the path is truthy (`bool(v)`, an `isError` flag).
    Truthy(Path),
}

/// Where an image step's picture is.
#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub enum Image<V: Vendor> {
    /// Base64 `data` of media type `mime`, written once to the image cache
    /// (`rich_images.store_inline`); the step names the cached file.
    Inline { mime: Text<V>, data: Path },
}

/// Operations on the core's inferred-turn tracker (`{idx, ts, ms, flushed}`).
#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub enum TurnOp<V: Vendor> {
    /// Close the open turn (emitting `boundary`), then open the next one at this record.
    Open { boundary: Str, ts: Text<V>, ms: Num<V> },
    /// Open the next turn only when none is open.
    EnsureOpen { ts: Text<V>, ms: Num<V> },
    /// Re-stamp the open turn with this record's time (text replaces, ms takes the max).
    Touch { ts: Option<Text<V>>, ms: Option<Num<V>> },
    /// Close the open turn with `detail` (stamped with the max of its ms and the record's).
    Close { detail: Str, ms: Option<Num<V>> },
}

// ---- turns ------------------------------------------------------------------

#[derive(Debug, Serialize)]
pub enum Turns {
    /// No per-turn usage (no token records, or none a turn can be cut from).
    None,
    /// Usage cut on `turn_complete` timestamps (main's base reader).
    Inferred,
}

// ---- records: one declaration type per backend ------------------------------

pub use crate::observe::Jsonl;

/// `Jsonl`: one transcript per session, a JSON object per line.
#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct JsonlRecords<V: Vendor> {
    pub usage: Option<FileUsage<V>>,
    pub cursor: LineCursor,
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum LineCursor {
    /// Dense line high-water mark (resumable by byte offset).
    Lines,
}

/// Token usage read from a file's tail.
#[derive(Debug, Serialize)]
#[serde(bound = "")]
pub struct FileUsage<V: Vendor> {
    /// Slots that start a usage read with another value than the file's.
    pub slots: &'static [Seed<V>],
    pub rules: &'static [UsageRule<V>],
    pub mode: FileMode,
    /// Slots persisted in the checkpoint (and restored from it).
    pub persist: &'static [V::Slot],
    /// The `persist` slots stored as JSON booleans (set = `true`).
    pub flags: &'static [V::Slot],
    /// When a checkpoint's persisted slots and totals are thrown away.
    pub restore: Restore,
}

impl<V: Vendor> FileUsage<V> {
    /// One event per record, `window` dedup keys remembered across reads.
    pub const fn per_record(rules: &'static [UsageRule<V>], window: usize) -> Self {
        FileUsage {
            slots: &[],
            rules,
            mode: FileMode::PerRecord { window },
            persist: &[],
            flags: &[],
            restore: Restore::UnlessRotated,
        }
    }
}

#[derive(Debug, Serialize, Clone, Copy, PartialEq, Eq)]
pub enum Restore {
    /// Whenever the cursor restarts (rewrite, shrink, replacement).
    UnlessRotated,
}

#[derive(Debug, Serialize, Clone, Copy)]
pub enum FileMode {
    /// One event per record. `window`: dedup keys remembered across reads
    /// (`recent_keys`; 0 = none kept), dropped when the file is rewritten.
    PerRecord { window: usize },
}
