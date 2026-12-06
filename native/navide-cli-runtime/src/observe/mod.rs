//! Observe: read a CLI's records and turn them into main's three outputs —
//! token usage (with a resumable checkpoint), activity events (with a
//! resumable walk state) and per-turn usage. Everything here is generic; a
//! vendor contributes only its `Observe` declaration and its `Ext` functions.
pub mod activity;
pub mod bag;
pub mod entries;
pub mod file;
pub mod trace;
pub mod turns;
pub mod usage;

use crate::decl::{Observe, OtherFiles, Seed, SlotInit, Turns, Undecodable, UsageRule, Vendor};
use crate::expr::{self, py_str, truthy, Scope, Slots};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::HashMap;
use std::fmt::Debug;
use std::path::{Path, PathBuf};

pub use activity::{ActivityState, TurnState, Walk};
pub use file::{Jsonl, TextLog, HAS_FILE_IDENTITY};

#[derive(Debug)]
pub enum Error {
    Io(std::io::Error),
    /// A line that is not UTF-8 ended the walk (main raises there too).
    Decode { line: usize },
    /// A store this declaration does not describe (another store of the same
    /// CLI, a read past the cap): the caller's own reader takes the call.
    Unsupported(String),
    /// A record this parser rejects and Python's `json` may read (`pyjson`:
    /// a lone surrogate escape, `NaN` and `Infinity`, a number out of range,
    /// nesting past 128 levels), or reads otherwise than Python (an integer
    /// it would hold as a float). Stepping over it would lose its tokens and
    /// events for good, and answering from it would answer otherwise than
    /// main, so nothing is committed past it and the caller's own reader
    /// takes the whole call. That reader moves its checkpoint past the
    /// record, as main does (also if it turns out that Python rejects it:
    /// it then steps over it exactly as main does), so the next call starts
    /// after it and nothing loops. A record Python rejects too is not this
    /// error: main skips it, and so does the runtime. A call that declined
    /// (`expr::decline`: `str()` of a dict or a list) ends the same way.
    PythonReads(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Io(err) => write!(f, "io: {err}"),
            Error::Decode { line } => write!(f, "line {line} is not UTF-8"),
            Error::Unsupported(why) => write!(f, "unsupported store: {why}"),
            Error::PythonReads(why) => write!(f, "left to the Python reader: {why}"),
        }
    }
}

/// The most bytes one read holds at once: one line of a transcript, its line
/// end included (`file::next_line`), or a whole file main's reader also reads
/// whole (`file::whole_file`: a sidecar document). main's readers
/// read a line whole whatever its length, and a pasted image is a legitimate
/// multi-megabyte line: this leaves room for four images at main's own
/// largest (`rich_images.IMAGE_MAX_BYTES`, 10 MiB, which is 13.3 MiB as
/// base64) and their text. A read past it is declined (`Error::over_cap`),
/// never cut short, so the cap never changes an answer: main's reader reads
/// that call.
pub const HELD_MAX_BYTES: usize = 64 << 20;

impl Error {
    /// A record at `where_` that this parser rejects (see `PythonReads`).
    pub(crate) fn unparsed(where_: impl std::fmt::Display) -> Self {
        Error::PythonReads(format!("{where_} is JSON this parser does not read"))
    }

    /// A call that declined (`expr::decline`): the same hand-over.
    pub(crate) fn declined() -> Self {
        Error::PythonReads("a value in the call would be shown otherwise than main shows it".to_owned())
    }

    /// A read that would hold more than `HELD_MAX_BYTES` at once. The reason
    /// names what was too long, never what it holds.
    pub(crate) fn over_cap(what: &'static str) -> Self {
        Error::Unsupported(format!("{what} is longer than the runtime's {} MiB read cap", HELD_MAX_BYTES >> 20))
    }

    /// An error that hands the call to the caller's own reader: it says
    /// nothing about the store, and the caller reads the same bytes itself.
    pub fn is_handed_over(&self) -> bool {
        matches!(self, Error::Io(_) | Error::Unsupported(_) | Error::PythonReads(_))
    }
}

impl From<std::io::Error> for Error {
    fn from(err: std::io::Error) -> Self {
        Error::Io(err)
    }
}

/// main's `TokenUsage`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct UsageEvent {
    pub vendor: String,
    pub input_tokens: i64,
    pub output_tokens: i64,
    pub cwd: String,
    pub session_id: String,
    pub file_path: String,
    pub dedup_key: String,
    pub timestamp: String,
    pub model: String,
    pub checkpoint: Map<String, Value>,
    pub raw: Map<String, Value>,
    pub cache_read_tokens: i64,
    pub cache_creation_tokens: i64,
    pub cli_version: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UsageRead {
    pub events: Vec<UsageEvent>,
    pub checkpoint: Map<String, Value>,
}

impl UsageRead {
    /// Nothing read: no events, the checkpoint as it was.
    pub(crate) fn unchanged(checkpoint: &Map<String, Value>) -> Self {
        UsageRead { events: Vec::new(), checkpoint: checkpoint.clone() }
    }
}

/// main's `ActivityEvent`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ActivityEvent {
    pub vendor: String,
    pub event_type: String,
    pub cwd: String,
    pub session_id: String,
    pub file_path: String,
    pub dedup_key: String,
    pub timestamp: String,
    pub detail: String,
    pub text: String,
    /// What the record shows in the Formatted view (`[]` when nothing).
    #[serde(default)]
    pub entries: Vec<entries::Entry>,
    /// `PromptText.full` of a user-prompt `text` (the chat mirror's longer copy).
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub full: String,
}

/// main's `TurnCall`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct TurnCall {
    pub ts: Option<String>,
    pub model: String,
    pub input: i64,
    pub cache_read: i64,
    pub cache_creation: i64,
    pub output: i64,
    pub cli_version: String,
}

/// main's `TurnUsage` (without `profile_id`, which a reader never sets).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct TurnUsage {
    pub turn_index: usize,
    pub session_id: String,
    pub started_at: Option<String>,
    pub ended_at: Option<String>,
    pub prompt_excerpt: String,
    pub input: i64,
    pub cache_read: i64,
    pub cache_creation: i64,
    pub output: i64,
    pub calls: Vec<TurnCall>,
    pub model_calls: Option<i64>,
    pub cli_version: String,
}

impl TurnUsage {
    pub(crate) fn new(session_id: String, started_at: Option<String>) -> Self {
        TurnUsage {
            turn_index: 0,
            session_id,
            started_at,
            ended_at: None,
            prompt_excerpt: String::new(),
            input: 0,
            cache_read: 0,
            cache_creation: 0,
            output: 0,
            calls: Vec::new(),
            model_calls: None,
            cli_version: String::new(),
        }
    }

    pub fn total(&self) -> i64 {
        self.input + self.cache_read + self.cache_creation + self.output
    }

    pub(crate) fn add_call(&mut self, call: TurnCall) {
        self.input += call.input;
        self.cache_read += call.cache_read;
        self.cache_creation += call.cache_creation;
        self.output += call.output;
        if !call.cli_version.is_empty() {
            self.cli_version = call.cli_version.clone();
        }
        self.calls.push(call);
    }
}

/// How records are stored: the format, its cursor and the checkpoint a usage
/// read keeps. The mechanics live in the implementation (`Jsonl`,
/// `TextLog`); a declaration picks one with `Vendor::Backend` and fills that
/// backend's own `Spec`, so the observer is compiled against exactly one
/// backend and no combination has to be ruled out at run time.
pub trait Backend<V: Vendor>: Sized + 'static {
    /// The backend's declaration: usage mode, cursor.
    type Spec: Debug + Serialize + Sync + 'static;

    /// Usage after `checkpoint`. `full`: main's `parse_session_file` pass
    /// (every record from the top, an unbounded dedup set, no rewrite
    /// bookkeeping), used by inferred turns.
    fn usage(file: &File<'_, V>, checkpoint: &Map<String, Value>, full: bool, memo: &mut Memo) -> Result<UsageRead, Error>;

    /// Whether the declaration reads usage at all (inferred turns need it).
    fn has_usage(spec: &Self::Spec) -> bool;

    /// Every usage rule the declaration holds, whatever variant it is in.
    fn usage_rules(spec: &'static Self::Spec) -> Vec<&'static UsageRule<V>>;

    /// Feed the records past the cursor to the walk and move the cursor.
    fn walk(walk: &mut Walk<'_, V>, state: &mut ActivityState, memo: &mut Memo) -> Result<(), Error>;

    /// The cursor's part of the watcher's seen-keys bag.
    fn load(spec: &'static Self::Spec, bag: &[String], state: &mut ActivityState);
    fn store(spec: &'static Self::Spec, state: &ActivityState, bag: &mut Vec<String>);

    /// Whether `exact_turns` is implemented.
    const EXACT_TURNS: bool = false;

    /// Turns the transcript names itself; only a line transcript has them.
    fn exact_turns(_file: &File<'_, V>, _turns: &'static crate::decl::ExactTurns<V>, _session_id: &str) -> Result<Vec<TurnUsage>, Error> {
        Err(Error::Unsupported("exact turns need a line transcript".to_owned()))
    }
}

/// One transcript being read, with its declaration.
pub struct File<'a, V: Vendor> {
    pub path: &'a Path,
    pub spec: &'static Observe<V>,
}

impl<'a, V: Vendor> File<'a, V> {
    pub fn vendor(&self) -> &'static str {
        V::KEY
    }

    pub fn records(&self) -> &'static <V::Backend as Backend<V>>::Spec {
        &self.spec.records
    }

    pub fn path_text(&self) -> String {
        self.path.to_string_lossy().into_owned()
    }

    /// The file's slots before any record: the declared initial values, with
    /// the section's own in place of the file's.
    pub fn slots(&self, section: &'static [Seed<V>]) -> Result<Slots<V>, Error> {
        let mut slots = Slots::default();
        for slot in self.spec.slots.iter().filter(|s| !section.iter().any(|o| o.slot == s.slot)).chain(section) {
            slots.set(slot.slot, init(&slot.init, self.path)?);
        }
        Ok(slots)
    }
}

/// What an observer keeps in memory between calls, as main's reader objects
/// do: where each file's last line walk stopped.
#[derive(Default)]
pub struct Memo {
    pub(crate) resume: HashMap<PathBuf, file::ResumePoints>,
}

/// One CLI's observer.
pub struct Observer<V: Vendor> {
    spec: &'static Observe<V>,
    memo: Memo,
    clock: Option<f64>,
    images: Option<PathBuf>,
    /// A walk since the last take wrote a new image into the cache. Set by
    /// the write itself, so a call that panics after it still has it.
    wrote: std::cell::Cell<bool>,
}

impl<V: Vendor> Observer<V> {
    /// `None` when the CLI declares no observable records.
    pub fn new() -> Option<Self> {
        Some(Observer { spec: V::OBSERVE?, memo: Memo::default(), clock: None, images: None, wrote: std::cell::Cell::new(false) })
    }

    pub fn key(&self) -> &'static str {
        V::KEY
    }

    pub fn spec(&self) -> &'static Observe<V> {
        self.spec
    }

    /// Pin "now" (seconds since the epoch) for idle flushes; `None` = the
    /// system clock. The backend passes its own clock so both readers agree.
    pub fn set_clock(&mut self, now: Option<f64>) {
        self.clock = now;
    }

    /// The image cache directory activity walks write inline images into
    /// (`rich_images._cache_dir()`, named by the backend on each call);
    /// `None`: none is written, and an inline image shows its label only.
    pub fn set_images(&mut self, dir: Option<PathBuf>) {
        self.images = dir;
    }

    /// Whether the walks since the last take wrote a new image into the
    /// cache (the backend then keeps it within its size).
    pub fn take_wrote(&mut self) -> bool {
        self.wrote.take()
    }

    fn now(&self) -> f64 {
        self.clock.unwrap_or_else(|| {
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0.0, |d| d.as_secs_f64())
        })
    }

    /// Whether the observer remembers where a walk stopped (what a panic in
    /// its CLI's request costs).
    #[cfg(test)]
    pub(crate) fn remembers(&self) -> bool {
        !self.memo.resume.is_empty()
    }

    fn named(&self, path: &Path) -> bool {
        self.spec.file_name.is_none_or(|name| path.file_name().and_then(|n| n.to_str()) == Some(name))
    }

    /// `Ok(false)`: not a transcript, nothing to read.
    fn accepts(&self, path: &Path) -> Result<bool, Error> {
        if self.named(path) && V::accepts(path) {
            return Ok(true);
        }
        match self.spec.other_files {
            OtherFiles::Empty => Ok(false),
            OtherFiles::Unsupported => Err(Error::Unsupported(format!("{} is not the declared store", path.display()))),
        }
    }

    /// A call the caller's own reader takes over (it could not be read, or
    /// is not this declaration's) is handed over as it is. A decode error
    /// still answers. A call that declined (`expr::decline`: a value it would
    /// show otherwise than main) is taken over whatever it found.
    fn settled<T>(&mut self, result: Result<T, Error>) -> Result<T, Error> {
        let declined = expr::take_declined();
        match result {
            Err(error) if error.is_handed_over() => Err(error),
            _ if declined => Err(Error::declined()),
            other => other,
        }
    }

    /// The one frame every entry point runs in: what an earlier call left
    /// declined is cleared, the call runs, and it is settled. An entry point
    /// cannot do one half without the other.
    fn call<T>(&mut self, run: impl FnOnce(&mut Self) -> Result<T, Error>) -> Result<T, Error> {
        expr::take_declined();
        let result = run(self);
        self.settled(result)
    }

    pub fn usage(&mut self, path: &Path, checkpoint: &Map<String, Value>) -> Result<UsageRead, Error> {
        self.call(|this| {
            if !this.accepts(path)? {
                return Ok(UsageRead::unchanged(checkpoint));
            }
            V::Backend::usage(&File { path, spec: this.spec }, checkpoint, false, &mut this.memo)
        })
    }

    pub fn activity(&mut self, path: &Path, state: &mut ActivityState) -> Result<Vec<ActivityEvent>, Error> {
        self.call(|this| this.walk_activity(path, state))
    }

    /// The activity walk itself, inside a call's frame.
    fn walk_activity(&mut self, path: &Path, state: &mut ActivityState) -> Result<Vec<ActivityEvent>, Error> {
        if !self.accepts(path)? {
            return Ok(Vec::new());
        }
        let now = self.now();
        let store = entries::Store::new(self.images.as_deref(), &self.wrote).beside(path);
        activity::walk(&File { path, spec: self.spec }, state, &mut self.memo, now, Some(store))
    }

    /// `activity` over the watcher's seen-keys bag: the state is read from it
    /// (inside the call: a bag value can decline) and written back to it
    /// (also when a decode error ends the walk, as main's `finally` does; not
    /// when the call is handed over).
    pub fn activity_bag(&mut self, path: &Path, bag: &mut Vec<String>) -> Result<Vec<ActivityEvent>, Error> {
        let mut state = ActivityState::default();
        let result = self.call(|this| {
            state = bag::load(this.spec, bag);
            this.walk_activity(path, &mut state)
        });
        if !result.as_ref().is_err_and(Error::is_handed_over) {
            bag::store(self.spec, &state, bag);
        }
        result
    }

    /// Per-turn usage. The file's name is checked as everywhere; main's
    /// whole-file usage pass behind an inferred cut does not apply the
    /// narrower `Vendor::accepts`, its activity pass does.
    pub fn turns(&mut self, path: &Path, session_id: &str) -> Result<Vec<TurnUsage>, Error> {
        self.call(|this| {
            if !this.named(path) {
                return match this.spec.other_files {
                    OtherFiles::Empty => Ok(Vec::new()),
                    OtherFiles::Unsupported => Err(Error::Unsupported(format!("{} is not the declared store", path.display()))),
                };
            }
            let file = File { path, spec: this.spec };
            match &this.spec.turns {
                Turns::None => Ok(Vec::new()),
                Turns::Exact(exact) => V::Backend::exact_turns(&file, exact, session_id),
                Turns::Inferred => this.inferred_turns(&file, session_id),
            }
        })
    }

    fn inferred_turns(&mut self, file: &File<'_, V>, session_id: &str) -> Result<Vec<TurnUsage>, Error> {
        let usage = V::Backend::usage(file, &Map::new(), true, &mut self.memo)?.events;
        let activity = if V::accepts(file.path) {
            let now = self.now();
            // A scratch walk: nothing it learns is kept. It builds the steps
            // main's does with no cache named, so an image main's store would
            // write or touch declines the call.
            let mut scratch = Memo::default();
            let store = entries::Store::new(None, &self.wrote).beside(file.path);
            activity::walk(file, &mut ActivityState::default(), &mut scratch, now, Some(store))?
        } else {
            Vec::new()
        };
        Ok(turns::inferred(&usage, &activity, session_id))
    }
}

pub(crate) fn file_name(path: &Path) -> String {
    path.file_name().and_then(|n| n.to_str()).unwrap_or_default().to_owned()
}

/// The `n`-th directory above the file (1 = its own directory).
pub fn nth_dir(path: &Path, n: usize) -> Option<&Path> {
    path.ancestors().nth(n)
}

/// The name of the `n`-th directory above the file ("" when there is none).
pub fn dir_name(path: &Path, n: usize) -> String {
    nth_dir(path, n).map(file_name).unwrap_or_default()
}

/// A slot's value before any record. Only a header line or a sidecar document
/// this parser rejects and Python may read (`PythonReads`), or a line or
/// document past the read cap (also one a vendor's own initialiser reads), is
/// an error; a header or document that cannot be read is empty.
fn init<V: Vendor>(init_spec: &SlotInit<V>, path: &Path) -> Result<String, Error> {
    Ok(match init_spec {
        SlotInit::Empty => String::new(),
        SlotInit::FileStem => path.file_stem().and_then(|s| s.to_str()).unwrap_or_default().to_owned(),
        SlotInit::DirName(n) => dir_name(path, *n),
        SlotInit::Header { lines, when, field, first_line } => {
            let empty = Slots::<V>::default();
            let mut found = String::new();
            let read = file::all_lines(path, *lines, false, |line, stripped, value| {
                if stripped.is_empty() {
                    return true;
                }
                match value.filter(|v| v.is_object()) {
                    Some(record) => {
                        let scope = Scope { line, ..Scope::of(record, &empty) };
                        if expr::pred(when, &scope) {
                            found = expr::text(field, &scope);
                            return false;
                        }
                        !first_line
                    }
                    None => !first_line,
                }
            });
            // The lines are read one at a time, so the only `Unsupported` is a line past the cap.
            if let Err(err @ (Error::PythonReads(_) | Error::Unsupported(_))) = read {
                return Err(err);
            }
            found
        }
        SlotInit::SidecarJson { up, file, keys, undecodable } => {
            // main reads it with `json.loads(path.read_text("utf-8"))`.
            let bytes = nth_dir(path, *up).map(|dir| file::whole_file(&dir.join(file), "a sidecar document")).transpose()?.flatten();
            let text = match bytes.map(String::from_utf8) {
                Some(Err(_)) if *undecodable == Undecodable::Raises => return Err(Error::unparsed("a sidecar document that is not UTF-8")),
                other => other.and_then(Result::ok),
            };
            match text.as_deref().map(crate::pyjson::parse) {
                Some(crate::pyjson::Parsed::Python) => return Err(Error::unparsed("a sidecar document")),
                Some(crate::pyjson::Parsed::Value(Value::Object(object))) => {
                    keys.iter().filter_map(|k| object.get(*k)).find(|v| truthy(v)).map(py_str).unwrap_or_default()
                }
                _ => String::new(),
            }
        }
        SlotInit::FirstOf(options) => {
            let mut first = String::new();
            for option in *options {
                first = init(option, path)?;
                if !first.is_empty() {
                    break;
                }
            }
            first
        }
        SlotInit::Ext(ext) => V::init(*ext, path)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::vendors::qwen;
    use serde_json::json;

    /// A directory of its own, removed afterwards.
    struct Dir(PathBuf);

    impl Drop for Dir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    /// A qwen chat of a prompt and its reply with usage, the reply stamped
    /// `timestamp`, then the next prompt (which closes that turn).
    fn chat(dir: &Path, name: &str, timestamp: Value) -> PathBuf {
        let prompt = |uuid: &str, at: &str| json!({
            "uuid": uuid, "parentUuid": null, "sessionId": "s1", "timestamp": at, "type": "user",
            "cwd": "/work", "version": "0.21.0", "message": {"role": "user", "parts": [{"text": "go"}]},
        });
        let reply = json!({
            "uuid": "a1", "parentUuid": "u1", "sessionId": "s1", "timestamp": timestamp, "type": "assistant",
            "cwd": "/work", "version": "0.21.0", "model": "m",
            "message": {"role": "model", "parts": [{"text": "hi"}]},
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2},
        });
        let path = dir.join(name);
        let (first, next) = (prompt("u1", "2026-07-27T10:00:00.000Z"), prompt("u2", "2026-07-27T10:01:00.000Z"));
        std::fs::write(&path, format!("{first}\n{reply}\n{next}\n")).unwrap();
        path
    }

    /// A sidecar document is read as main's `json.loads` reads it, or the call
    /// is declined: a document only Python reads (`NaN`, a number past a
    /// double, a lone surrogate, an integer `serde_json` bends) must not read
    /// as no document. What neither reads, or what is not an object, is none.
    #[test]
    fn a_sidecar_document_only_python_reads_is_declined() {
        static CWD: SlotInit<qwen::V> = SlotInit::SidecarJson { up: 1, file: "meta.json", keys: &["cwd"], undecodable: Undecodable::Empty };
        let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let dir = Dir(std::env::temp_dir().join(format!("navide-sidecar-{}-{nanos}", std::process::id())));
        std::fs::create_dir_all(&dir.0).unwrap();
        let store = dir.0.join("store.db");
        let read = |document: &[u8]| {
            std::fs::write(dir.0.join("meta.json"), document).unwrap();
            init(&CWD, &store)
        };
        for python_only in [
            &br#"{"cwd": "/w", "updatedAtMs": NaN}"#[..],
            br#"{"cwd": "/w", "updatedAtMs": 1e400}"#,
            br#"{"cwd": "/w\ud800"}"#,
            br#"{"cwd": "/w", "updatedAtMs": 123456789012345678901234567890}"#,
        ] {
            let answer = read(python_only);
            assert!(matches!(answer, Err(Error::PythonReads(_))), "{}: {answer:?}", String::from_utf8_lossy(python_only));
        }
        for (document, cwd) in [(&br#"{"cwd": "/w"}"#[..], "/w"), (b"not json", ""), (br#"["/w"]"#, ""), (b"{\"cwd\": \"/w\xff\"}", "")] {
            assert_eq!(read(document).unwrap(), cwd, "{}", String::from_utf8_lossy(document));
        }
    }

    /// The P4 review's finding 2: a sidecar document that is not UTF-8 is what
    /// each reader makes of it. A reader that catches the decode error reads
    /// an empty document (cwd ""); one that does not makes main raise, so the
    /// call declines.
    #[test]
    fn an_undecodable_sidecar_is_empty_or_declined_as_each_reader_has_it() {
        static CAUGHT: SlotInit<qwen::V> = SlotInit::SidecarJson { up: 1, file: "meta.json", keys: &["cwd"], undecodable: Undecodable::Empty };
        static RAISES: SlotInit<qwen::V> = SlotInit::SidecarJson { up: 1, file: "meta.json", keys: &["cwd"], undecodable: Undecodable::Raises };
        let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let dir = Dir(std::env::temp_dir().join(format!("navide-undecodable-{}-{nanos}", std::process::id())));
        std::fs::create_dir_all(&dir.0).unwrap();
        std::fs::write(dir.0.join("meta.json"), b"{\"cwd\": \"/w\xff\"}").unwrap();
        let transcript = dir.0.join("chat.jsonl");
        assert!(matches!(init(&RAISES, &transcript), Err(Error::PythonReads(_))), "a reader that does not catch it: main raises");
        assert_eq!(init(&CAUGHT, &transcript).unwrap(), "", "a reader that catches it: no document");
    }

    /// The review's L4: each entry point clears a decline an earlier call
    /// left (a stale flag does not hand over a call that declined nothing),
    /// and settles its own (a value it would show otherwise is handed over),
    /// so a declined call is followed by an answered one.
    #[test]
    fn every_entry_point_clears_and_settles_what_its_call_declined() {
        let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let dir = Dir(std::env::temp_dir().join(format!("navide-observe-calls-{}-{nanos}", std::process::id())));
        std::fs::create_dir_all(&dir.0).unwrap();
        // main writes str() of the stamp: a dict's repr, which the runtime declines.
        let declining = chat(&dir.0, "declining.jsonl", json!({"a": 1}));
        let plain = chat(&dir.0, "plain.jsonl", json!("2026-07-27T10:00:00.000Z"));
        type Call = fn(&mut Observer<qwen::V>, &Path) -> Result<usize, Error>;
        let calls: [(&str, Call); 4] = [
            ("usage", |o, path| o.usage(path, &Map::new()).map(|read| read.events.len())),
            ("activity", |o, path| o.activity(path, &mut ActivityState::default()).map(|events| events.len())),
            ("activity_bag", |o, path| o.activity_bag(path, &mut Vec::new()).map(|events| events.len())),
            ("turns", |o, path| o.turns(path, "").map(|turns| turns.len())),
        ];
        for (name, call) in calls {
            let mut observer = Observer::<qwen::V>::new().unwrap();
            observer.set_clock(Some(0.0));
            expr::decline(); // left by an earlier call that was never settled
            let cleared = call(&mut observer, &plain);
            assert!(matches!(cleared, Ok(n) if n > 0), "{name}: a stale decline is cleared: {cleared:?}");
            let settled = call(&mut observer, &declining);
            assert!(matches!(settled, Err(Error::PythonReads(_))), "{name}: its own decline is settled: {settled:?}");
            let next = call(&mut observer, &plain);
            assert!(matches!(next, Ok(n) if n > 0), "{name}: the next call is answered: {next:?}");
        }
    }
}
