//! The file backends. `Jsonl`: a byte-offset tail with identity, shrink and
//! anchor checks (main's `read_jsonl_tail`), and the dense line walk activity
//! uses (main's `ActivityLines` plus the readers' shared walk loop).
//! `TextLog`: the same tail over plain text, and a walk that replays the
//! whole file.
use super::activity::{At, Walk};
use super::{bag, usage, ActivityState, Backend, Error, File, Memo, TurnUsage, UsageRead, HELD_MAX_BYTES};
use crate::blake2b;
use crate::decl::{ExactTurns, JsonlRecords, LineCursor, TextRecords, UsageRule, Vendor};
use crate::expr::{py_int, py_str_opt, py_strip};
use crate::pyjson::{self, Parsed};
use crate::text::ignore_invalid;
use serde_json::{Map, Value};
use std::fs::{File as FsFile, Metadata};
use std::io::{self, BufRead, BufReader, Read, Seek, SeekFrom};
use std::path::Path;

/// One transcript per session, a JSON object per line.
#[derive(Debug)]
pub struct Jsonl;

/// One plain-text transcript per session.
#[derive(Debug)]
pub struct TextLog;

impl<V: Vendor<Backend = Jsonl>> Backend<V> for Jsonl {
    type Spec = JsonlRecords<V>;

    fn usage(file: &File<'_, V>, checkpoint: &Map<String, Value>, full: bool, _memo: &mut Memo) -> Result<UsageRead, Error> {
        match &file.records().usage {
            // main's whole-file pass opens the file in strict text mode: every
            // line counts, the unterminated last one included.
            Some(spec) if full => usage::from_file(file, spec, checkpoint, true, |_| whole_json(file.path)),
            Some(spec) => usage::from_file(file, spec, checkpoint, false, |from| read_tail(file.path, from)),
            None => Ok(UsageRead::unchanged(checkpoint)),
        }
    }

    fn has_usage(spec: &Self::Spec) -> bool {
        spec.usage.is_some()
    }

    fn usage_rules(spec: &'static Self::Spec) -> Vec<&'static UsageRule<V>> {
        spec.usage.iter().flat_map(|usage| usage.rules).collect()
    }

    fn walk(walk: &mut Walk<'_, V>, state: &mut ActivityState, memo: &mut Memo) -> Result<(), Error> {
        let path = walk.file.path;
        match walk.file.records().cursor {
            LineCursor::Lines => {
                walk.restore(state);
                // main's readers test `high_water > 0` for "the header was read on an earlier poll".
                walk.resumed = state.hw > 0;
                let resume = memo.resume.get(path).and_then(|points| points.at(state.hw));
                let end = walk_lines(path, state.hw, resume, |line| walk.record(line.value, At::line(line.number, line.end)))?;
                state.hw = state.hw.max(end.last_line);
                // A walk that ends without a point leaves the others (main's `ActivityLines.save`).
                if let Some(point) = end.resume {
                    memo.resume.entry(path.to_owned()).or_default().remember(point);
                }
                walk.decode_error = end.decode_error;
            }
            LineCursor::Bytes { .. } => {
                let tail = read_tail(path, &state.cursor)?;
                if !tail.rotated {
                    walk.restore(state);
                }
                state.cursor = tail.each(|end, record| {
                    if let Some(record) = record {
                        walk.record(record, At::line(0, end));
                    }
                })?;
            }
        }
        Ok(())
    }

    fn load(spec: &'static Self::Spec, bag: &[String], state: &mut ActivityState) {
        if let LineCursor::Bytes { key } = spec.cursor {
            if let Some(Value::Object(cursor)) = bag::find(bag, key).and_then(|raw| serde_json::from_str::<Value>(raw).ok()) {
                state.cursor = cursor;
            }
        }
    }

    fn store(spec: &'static Self::Spec, state: &ActivityState, bag: &mut Vec<String>) {
        if let LineCursor::Bytes { key } = spec.cursor {
            let cursor = (!state.cursor.is_empty()).then(|| bag::py_json(&Value::Object(state.cursor.clone()), false, true));
            bag::replace(bag, key, cursor);
        }
    }

    const EXACT_TURNS: bool = true;

    fn exact_turns(file: &File<'_, V>, turns: &'static ExactTurns<V>, session_id: &str) -> Result<Vec<TurnUsage>, Error> {
        super::turns::exact(file, turns, session_id)
    }
}

impl<V: Vendor<Backend = TextLog>> Backend<V> for TextLog {
    type Spec = TextRecords<V>;

    fn usage(file: &File<'_, V>, checkpoint: &Map<String, Value>, full: bool, _memo: &mut Memo) -> Result<UsageRead, Error> {
        let records = file.records();
        match &records.usage {
            // main's whole-file pass opens the file in text mode: every line
            // counts, the unterminated last one included.
            Some(spec) if full => usage::from_file(file, spec, checkpoint, true, |_| whole_text(file.path, records.kind)),
            Some(spec) => usage::from_file(file, spec, checkpoint, false, |from| read_text_tail(file.path, from, records.kind)),
            None => Ok(UsageRead::unchanged(checkpoint)),
        }
    }

    fn has_usage(spec: &Self::Spec) -> bool {
        spec.usage.is_some()
    }

    fn usage_rules(spec: &'static Self::Spec) -> Vec<&'static UsageRule<V>> {
        spec.usage.iter().flat_map(|usage| usage.rules).collect()
    }

    fn walk(walk: &mut Walk<'_, V>, state: &mut ActivityState, _memo: &mut Memo) -> Result<(), Error> {
        walk.restore(state);
        let last = walk_text(walk.file.path, state.hw, |line, record, fresh| walk.record(record, At { fresh, ..At::line(line, 0) }))?;
        state.hw = state.hw.max(last);
        Ok(())
    }

    fn load(_spec: &'static Self::Spec, _bag: &[String], _state: &mut ActivityState) {}

    fn store(_spec: &'static Self::Spec, _state: &ActivityState, _bag: &mut Vec<String>) {}
}

const ANCHOR_BYTES: u64 = 512;

/// `st_dev:st_ino`, the identity main's checkpoints carry. `None` where the
/// platform gives none through `std` (Windows): a checkpoint shared with the
/// Python reader would then never match, so nothing is observed there
/// (`wire`'s `observes` answers an empty list).
#[cfg(unix)]
pub fn identity(meta: &Metadata) -> String {
    use std::os::unix::fs::MetadataExt;
    format!("{}:{}", meta.dev(), meta.ino())
}

#[cfg(not(unix))]
pub fn identity(_meta: &Metadata) -> String {
    String::from("0:0")
}

/// Whether this build can tell one file from its replacement.
pub const HAS_FILE_IDENTITY: bool = cfg!(unix);

#[cfg(unix)]
pub fn inode(meta: &Metadata) -> u64 {
    use std::os::unix::fs::MetadataExt;
    meta.ino()
}

#[cfg(not(unix))]
pub fn inode(_meta: &Metadata) -> u64 {
    0
}

fn anchor(file: &mut FsFile, end: u64) -> io::Result<String> {
    let start = end.saturating_sub(ANCHOR_BYTES);
    file.seek(SeekFrom::Start(start))?;
    let mut buf = vec![0u8; (end - start) as usize];
    file.read_exact(&mut buf)?;
    Ok(blake2b::hex_digest(&buf, 8))
}

/// Whether a line is blank to Python's `json`: only JSON whitespace.
fn is_blank(text: &str) -> bool {
    text.trim_matches([' ', '\t', '\n', '\r']).is_empty()
}

/// The next line of `reader` into `line`, with its `\n` (the last line of a
/// file may have none); `Ok(false)` at the end of the file. The cap counts
/// the bytes held, as for a whole file: a line of more than `HELD_MAX_BYTES`
/// bytes, its `\n` included, is never held whole: the read is declined.
pub(super) fn next_line(reader: &mut impl BufRead, line: &mut Vec<u8>) -> Result<bool, Error> {
    line.clear();
    reader.take(HELD_MAX_BYTES as u64 + 1).read_until(b'\n', line)?;
    if line.len() > HELD_MAX_BYTES {
        return Err(Error::over_cap("a line"));
    }
    Ok(!line.is_empty())
}

/// A file main's reader also reads whole (a sidecar document), read whole
/// up to `HELD_MAX_BYTES`. `Ok(None)`: it
/// cannot be read. The cap counts the bytes held, as for a line: a file of
/// more than `HELD_MAX_BYTES` bytes declines the call (`what` says which file
/// it was), so main's reader reads it: never a part of it.
pub(crate) fn whole_file(path: &Path, what: &'static str) -> Result<Option<Vec<u8>>, Error> {
    let Ok(file) = FsFile::open(path) else { return Ok(None) };
    if file.metadata().is_ok_and(|meta| meta.len() > HELD_MAX_BYTES as u64) {
        return Err(Error::over_cap(what));
    }
    let mut bytes = Vec::new();
    // Bounded too: the file may have grown since its length was read.
    match file.take(HELD_MAX_BYTES as u64 + 1).read_to_end(&mut bytes) {
        Err(_) => Ok(None),
        Ok(_) if bytes.len() > HELD_MAX_BYTES => Err(Error::over_cap(what)),
        Ok(_) => Ok(Some(bytes)),
    }
}

/// What a tail's lines become.
#[derive(Clone, Copy)]
enum Decode {
    /// A JSON object per line.
    Json,
    /// A `{"line": text}` record per line of a plain-text transcript.
    Text,
}

impl Decode {
    /// A line that is not UTF-8, or blank, or JSON that is not an object, or
    /// that Python rejects too, is skipped (`None`) as main skips it. A line
    /// Python's `json` may read and this parser does not is not: it is
    /// `Error::PythonReads`, and the offset stays before it (see `pyjson`).
    fn record(self, line: &[u8], committed: u64) -> Result<Option<Value>, Error> {
        match self {
            Decode::Text => Ok(Some(text_record(&ignore_invalid(line)))),
            Decode::Json => {
                let Ok(text) = std::str::from_utf8(line) else { return Ok(None) };
                if is_blank(text) {
                    return Ok(None);
                }
                match pyjson::parse(text) {
                    Parsed::Value(value) => Ok(Some(value).filter(Value::is_object)),
                    Parsed::Rejected => Ok(None),
                    Parsed::Python => Err(Error::unparsed(format_args!("the record ending at byte {committed}"))),
                }
            }
        }
    }
}

/// Which lines a tail hands on.
enum Lines {
    /// The complete lines after `offset` (main's `JsonlTail`).
    After { offset: u64, decode: Decode },
    /// Every JSON object of the file from the top, the unterminated last
    /// line included, as main's strict text-mode whole-file pass reads it
    /// (see `each_line`).
    AllJson,
    /// Every line of a plain-text transcript, as main's text-mode file yields
    /// them (see `text_lines`), the unterminated last one included.
    Whole,
}

/// A transcript's records, opened: the rotation checks are done, and `each`
/// reads the records one line at a time, as main's `JsonlTail` streams them.
/// Nothing but the line being read is held, so a tail of any size costs one
/// line plus what the caller keeps of it.
pub struct Tail {
    /// The cursor restarted at 0 (rewrite, shrink, replacement).
    pub rotated: bool,
    /// The file is a different one than the checkpoint's.
    pub replaced: bool,
    reader: BufReader<FsFile>,
    lines: Lines,
    /// The checkpoint `each` completes.
    next: Map<String, Value>,
}

impl Tail {
    /// Hand each record to `visit`, in order, with the byte offset just past
    /// it (`None` for a line main's reader skips; see `Decode::record`), and
    /// return the checkpoint after the last complete line. An error stops the
    /// read; what `visit` saw before it is not to be kept.
    pub fn each(self, mut visit: impl FnMut(u64, Option<&Value>)) -> Result<Map<String, Value>, Error> {
        let Tail { mut reader, lines, mut next, .. } = self;
        let mut line = Vec::new();
        match lines {
            Lines::After { offset, decode } => {
                let mut committed = offset;
                // A last line still being written waits for its line end.
                while next_line(&mut reader, &mut line)? && line.ends_with(b"\n") {
                    committed += line.len() as u64;
                    visit(committed, decode.record(&line, committed)?.as_ref());
                }
                let anchor = if committed != 0 { anchor(reader.get_mut(), committed)? } else { String::new() };
                next.insert("offset".into(), committed.into());
                next.insert("anchor".into(), anchor.into());
            }
            // Line numbers in place of offsets: they only tell the records apart.
            Lines::AllJson => each_line(&mut reader, 0, true, |number, _, value| {
                visit(number as u64, value.filter(|v| v.is_object()));
                true
            })?,
            Lines::Whole => {
                // Offsets in the decoded text: they only tell the lines apart.
                // A line end is ASCII, so decoding line by line drops the
                // same bytes as decoding the whole file, and no `\r\n` is
                // split between two reads.
                let mut at = 0;
                while next_line(&mut reader, &mut line)? {
                    let text = ignore_invalid(&line);
                    for piece in text_lines(&text) {
                        visit((at + piece.end) as u64, Some(&text_record(piece.text)));
                    }
                    at += text.len();
                }
            }
        }
        Ok(next)
    }
}

/// The complete JSON records after a checkpoint's offset.
pub fn read_tail(path: &Path, checkpoint: &Map<String, Value>) -> Result<Tail, Error> {
    tail(path, checkpoint, "jsonl", Decode::Json)
}

/// The same tail over a plain-text transcript: every complete line is a
/// `{"line": text}` record.
pub fn read_text_tail(path: &Path, checkpoint: &Map<String, Value>, kind: &str) -> Result<Tail, Error> {
    tail(path, checkpoint, kind, Decode::Text)
}

/// Every JSON record of a transcript (main's whole-file text-mode pass).
fn whole_json(path: &Path) -> Result<Tail, Error> {
    let mut next = Map::new();
    next.insert("kind".into(), "jsonl".into());
    Ok(Tail { rotated: false, replaced: false, reader: BufReader::new(FsFile::open(path)?), lines: Lines::AllJson, next })
}

/// Every line of a plain-text transcript (main's whole-file text-mode pass).
fn whole_text(path: &Path, kind: &str) -> Result<Tail, Error> {
    let mut next = Map::new();
    next.insert("kind".into(), kind.into());
    Ok(Tail { rotated: false, replaced: false, reader: BufReader::new(FsFile::open(path)?), lines: Lines::Whole, next })
}

fn text_record(line: &str) -> Value {
    let mut record = Map::new();
    record.insert("line".into(), line.trim_end_matches(['\r', '\n']).into());
    Value::Object(record)
}

fn tail(path: &Path, checkpoint: &Map<String, Value>, kind: &str, decode: Decode) -> Result<Tail, Error> {
    // One path lookup: the identity and length are the opened file's own.
    let mut file = FsFile::open(path)?;
    let meta = file.metadata()?;
    let identity = identity(&meta);
    let prior_identity = py_str_opt(checkpoint.get("identity"));
    let prior_anchor = py_str_opt(checkpoint.get("anchor"));
    let mut offset = py_int(checkpoint.get("offset")) as u64;
    let mut rotated = offset != 0 && (prior_identity != identity || meta.len() < offset);
    if offset != 0 && !rotated && !prior_anchor.is_empty() && anchor(&mut file, offset)? != prior_anchor {
        rotated = true;
    }
    let replaced = rotated && !prior_identity.is_empty() && prior_identity != identity;
    if rotated {
        offset = 0;
    }
    file.seek(SeekFrom::Start(offset))?;
    // The checkpoint's keys in main's order; `each` fills in the offset and
    // anchor it reaches.
    let mut next = checkpoint.clone();
    next.insert("kind".into(), kind.into());
    next.insert("offset".into(), offset.into());
    next.insert("identity".into(), identity.into());
    next.insert("anchor".into(), String::new().into());
    Ok(Tail { rotated, replaced, reader: BufReader::new(file), lines: Lines::After { offset, decode }, next })
}

/// Where a walk of a file stopped: `(mark line, byte offset just past it,
/// inode)`. Reader memory only, as in main.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LineResume {
    pub line: usize,
    pub offset: u64,
    pub inode: u64,
}

/// Resume points kept per file (main's `_RESUME_POINTS_PER_FILE`). One
/// reader serves the watcher's walks and one-shot walks with a fresh bag
/// (the Formatted view, a turn breakdown), and a one-shot walk mid-turn ends
/// past the watcher's mark. Each point is a fact about the file (where line N
/// ends in this inode), so a walk adds its point and the watcher's next walk
/// still finds its own.
const RESUME_POINTS_PER_FILE: usize = 4;

/// A file's resume points, oldest first, at most one per mark line (main's
/// `resume_offset` and `remember_resume_point`).
#[derive(Debug, Default)]
pub struct ResumePoints(Vec<LineResume>);

impl ResumePoints {
    /// The point of a walk that stopped at line `high_water`.
    fn at(&self, high_water: usize) -> Option<LineResume> {
        self.0.iter().find(|point| point.line == high_water).copied()
    }

    /// Where line `point.line` ends, as the newest point; the oldest goes
    /// past the limit.
    fn remember(&mut self, point: LineResume) {
        self.0.retain(|kept| kept.line != point.line);
        self.0.push(point);
        if self.0.len() > RESUME_POINTS_PER_FILE {
            self.0.remove(0);
        }
    }
}

/// One line a walk hands on: past the mark, non-blank, and either valid JSON
/// or the walk would have stopped.
pub struct Line<'a> {
    pub number: usize,
    /// Byte offset just past the line.
    pub end: u64,
    pub value: &'a Value,
}

pub struct WalkEnd {
    pub last_line: usize,
    pub resume: Option<LineResume>,
    /// A line was not UTF-8. main raises there, after its mark has moved
    /// past the lines before it, and the walk's events are lost.
    pub decode_error: Option<usize>,
}

/// The activity walk every line-cursor reader in main shares: lines after the
/// mark; a blank line is skipped unmarked; an unparseable line stops the walk
/// when it is unterminated (still being written) and is stepped over for good
/// when it is terminated. A line Python's `json` may read and this parser
/// does not (`pyjson`) ends the walk with `Error::PythonReads` before the
/// mark moves: it must not be stepped over.
pub fn walk_lines(
    path: &Path,
    high_water: usize,
    resume: Option<LineResume>,
    mut visit: impl FnMut(Line<'_>),
) -> Result<WalkEnd, Error> {
    let mut file = FsFile::open(path)?;
    let meta = file.metadata()?;
    let inode = inode(&meta);
    let (mut first_line, mut offset) = (1usize, 0u64);
    if let Some(r) = resume.filter(|r| r.line == high_water && r.inode == inode) {
        if meta.len() >= r.offset && r.offset > 0 {
            let mut byte = [0u8; 1];
            file.seek(SeekFrom::Start(r.offset - 1))?;
            if file.read_exact(&mut byte).is_ok() && byte[0] == b'\n' {
                first_line = high_water + 1;
                offset = r.offset;
            }
        }
    }
    file.seek(SeekFrom::Start(offset))?;
    let mut reader = BufReader::new(file);
    let mut raw = Vec::new();
    let mut resume_at = (first_line > 1).then_some(offset);
    let mut last_line = high_water;
    let mut decode_error = None;
    let mut number = first_line;
    while next_line(&mut reader, &mut raw)? {
        offset += raw.len() as u64;
        let line_no = number;
        number += 1;
        let terminated = raw.ends_with(b"\n");
        if line_no == high_water && terminated {
            resume_at = Some(offset);
        }
        let Ok(text) = std::str::from_utf8(&raw) else {
            decode_error = Some(line_no);
            break;
        };
        let stripped = py_strip(text);
        if stripped.is_empty() || line_no <= high_water {
            continue;
        }
        match pyjson::parse(stripped) {
            Parsed::Python => return Err(Error::unparsed(format_args!("line {line_no}"))),
            Parsed::Rejected if !terminated => break,
            Parsed::Rejected => {
                last_line = line_no;
                resume_at = Some(offset);
            }
            Parsed::Value(value) => {
                last_line = line_no;
                resume_at = terminated.then_some(offset);
                visit(Line { number: line_no, end: offset, value: &value });
            }
        }
    }
    let resume = resume_at.map(|offset| LineResume { line: last_line, offset, inode });
    Ok(WalkEnd { last_line, resume, decode_error })
}

/// One line of a text-mode read.
pub struct TextLine<'t> {
    /// 1-based.
    pub number: usize,
    pub text: &'t str,
    /// False for a last line with no line ending yet.
    pub terminated: bool,
    /// Offset just past the line (and its ending) in the decoded text.
    pub end: usize,
}

/// The lines of a text as Python's text-mode file yields them (universal
/// newlines): `\n`, `\r\n` and a lone `\r` each end a line, and what follows
/// the last ending is a line too.
pub fn text_lines(text: &str) -> impl Iterator<Item = TextLine<'_>> {
    let mut at = 0;
    let mut number = 0;
    std::iter::from_fn(move || {
        let rest = &text[at..];
        if rest.is_empty() {
            return None;
        }
        number += 1;
        let (len, width) = match rest.find(['\r', '\n']) {
            Some(found) => (found, if rest[found..].starts_with("\r\n") { 2 } else { 1 }),
            None => (rest.len(), 0),
        };
        at += len + width;
        Some(TextLine { number, text: &rest[..len], terminated: width > 0, end: at })
    })
}

/// A replay walk over a plain-text transcript: every line from the top, read
/// as main's text-mode `open(errors="ignore")` reads it (invalid UTF-8
/// dropped), with whether it is past `high_water`. A new line still
/// unterminated ends the walk before it. Returns the last line walked. The
/// file is read a line at a time (see `Lines::Whole`).
pub fn walk_text(path: &Path, high_water: usize, mut visit: impl FnMut(usize, &Value, bool)) -> Result<usize, Error> {
    let mut reader = BufReader::new(FsFile::open(path)?);
    let mut raw = Vec::new();
    let mut last_line = high_water;
    let mut number = 0;
    'file: while next_line(&mut reader, &mut raw)? {
        for line in text_lines(&ignore_invalid(&raw)) {
            number += 1;
            let fresh = number > high_water;
            if fresh && !line.terminated {
                break 'file;
            }
            last_line = number;
            visit(number, &text_record(line.text), fresh);
        }
    }
    Ok(last_line)
}

/// Every JSON record of the file with its 1-based line number, for the
/// whole-file passes (turns, header slots). Blank lines and lines Python
/// rejects too are skipped but still counted; a line Python's `json` may read
/// and this parser does not is `Error::PythonReads` (`pyjson`). `strict`: a
/// file that is not UTF-8 is an error, as main's strict text-mode open raises
/// (else its bad bytes are replaced).
pub fn all_lines(path: &Path, limit: usize, strict: bool, visit: impl FnMut(usize, &str, Option<&Value>) -> bool) -> Result<(), Error> {
    each_line(&mut BufReader::new(FsFile::open(path)?), limit, strict, visit)
}

/// `all_lines` over an opened file, from where `reader` stands.
fn each_line(
    reader: &mut impl BufRead,
    limit: usize,
    strict: bool,
    mut visit: impl FnMut(usize, &str, Option<&Value>) -> bool,
) -> Result<(), Error> {
    let mut each = |index: usize, raw: &str| -> Result<bool, Error> {
        let stripped = py_strip(raw);
        let value = if stripped.is_empty() {
            None
        } else {
            match pyjson::parse(stripped) {
                Parsed::Value(value) => Some(value),
                Parsed::Rejected => None,
                Parsed::Python => return Err(Error::unparsed(format_args!("line {}", index + 1))),
            }
        };
        Ok(visit(index + 1, stripped, value.as_ref()))
    };
    let mut line = Vec::new();
    if strict {
        // The whole file must be UTF-8 before any line counts: a line that
        // is not is the answer even past where the caller stopped looking,
        // and past a line only Python reads (that error waits for it). A
        // line end is ASCII, so checking line by line is checking the file.
        let (mut index, mut looking, mut python) = (0, true, None);
        while next_line(reader, &mut line)? {
            let Ok(raw) = std::str::from_utf8(&line) else { return Err(Error::Decode { line: index + 1 }) };
            if looking && python.is_none() {
                match each(index, raw) {
                    Ok(more) => looking = more && (limit == 0 || index + 1 < limit),
                    Err(err) => python = Some(err),
                }
            }
            index += 1;
        }
        return python.map_or(Ok(()), Err);
    }
    // Line by line, and no further than the caller looks: a header read
    // (a few lines, on every call) must not cost the whole transcript.
    let mut index = 0;
    while (limit == 0 || index < limit) && next_line(reader, &mut line)? {
        if !each(index, &String::from_utf8_lossy(&line))? {
            break;
        }
        index += 1;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    fn file_with(bytes: &[u8]) -> tempfile_lite::TempFile {
        let f = tempfile_lite::TempFile::new("tail");
        std::fs::File::create(&f.path).unwrap().write_all(bytes).unwrap();
        f
    }

    /// A tail read to its end.
    struct Read {
        records: Vec<(u64, Option<Value>)>,
        checkpoint: Map<String, Value>,
        rotated: bool,
    }

    fn read_all(tail: Result<Tail, Error>) -> Result<Read, Error> {
        let tail = tail?;
        let rotated = tail.rotated;
        let mut records = Vec::new();
        let checkpoint = tail.each(|end, record| records.push((end, record.cloned())))?;
        Ok(Read { records, checkpoint, rotated })
    }

    #[test]
    fn tail_reads_complete_lines_and_detects_a_rewrite() {
        // An object, JSON that is no object, a blank line, and a last line still being written.
        let f = file_with(b"{\"a\":1}\n[1]\n\n{\"c\":3}");
        let tail = read_all(read_tail(&f.path, &Map::new())).unwrap();
        let values: Vec<_> = tail.records.iter().map(|(end, v)| (*end, v.is_some())).collect();
        assert_eq!(values, [(8, true), (12, false), (13, false)]);
        assert_eq!(tail.checkpoint["offset"], 13);
        assert!(!tail.rotated);
        std::fs::write(&f.path, b"{\"z\":1}\n{\"y\":2}\n{\"x\":3}\n").unwrap();
        let again = read_all(read_tail(&f.path, &tail.checkpoint)).unwrap();
        assert!(again.rotated, "same length or longer but different bytes: the anchor catches it");
        assert_eq!(again.records.len(), 3);
    }

    /// The checkpoint keeps main's key order (a new key goes last), with
    /// the offset and anchor of the last complete line.
    #[test]
    fn a_tail_checkpoint_keeps_its_keys_in_order() {
        let f = file_with(b"{\"a\":1}\n{\"b\":2}\n{\"c\":");
        let mut prior = Map::new();
        prior.insert("recent_keys".into(), Value::Array(Vec::new()));
        let tail = read_all(read_tail(&f.path, &prior)).unwrap();
        let keys: Vec<&str> = tail.checkpoint.keys().map(String::as_str).collect();
        assert_eq!(keys, ["recent_keys", "kind", "offset", "identity", "anchor"]);
        assert_eq!(tail.checkpoint["offset"], 16);
        let mut file = FsFile::open(&f.path).unwrap();
        assert_eq!(tail.checkpoint["anchor"], anchor(&mut file, 16).unwrap());
        // Nothing new: the offset stays, and so does the anchor.
        let again = read_all(read_tail(&f.path, &tail.checkpoint)).unwrap();
        assert!(again.records.is_empty() && !again.rotated);
        assert_eq!(again.checkpoint, tail.checkpoint);
    }

    #[test]
    fn walk_marks_blank_lines_and_stops_at_an_unterminated_one() {
        let f = file_with(b"{\"n\":1}\n\n{\"n\":3}\n{\"n\":");
        let mut seen = Vec::new();
        let end = walk_lines(&f.path, 0, None, |line| seen.push(line.number)).unwrap();
        assert_eq!(seen, [1, 3]);
        assert_eq!(end.last_line, 3);
        let resume = end.resume.unwrap();
        assert_eq!((resume.line, resume.offset), (3, 17));
        std::fs::OpenOptions::new().append(true).open(&f.path).unwrap().write_all(b"4}\n").unwrap();
        let mut more = Vec::new();
        let end = walk_lines(&f.path, 3, Some(resume), |line| more.push(line.number)).unwrap();
        assert_eq!(more, [4]);
        assert_eq!(end.last_line, 4);
    }

    /// What Python's `json` reads and this parser does not (C1): a lone
    /// surrogate escape, the non-finite literals, a number out of range,
    /// nesting past 128 levels.
    fn python_only_lines() -> Vec<(&'static str, String)> {
        vec![
            ("a lone surrogate escape", "{\"text\":\"cut \\ud83d\"}\n".to_owned()),
            ("a lone trailing surrogate", "{\"text\":\"\\ude00\"}\n".to_owned()),
            ("NaN", "{\"n\":NaN}\n".to_owned()),
            ("Infinity", "{\"n\":[Infinity,-Infinity]}\n".to_owned()),
            ("a number out of range", "{\"n\":1e999}\n".to_owned()),
            ("deep nesting", format!("{{\"n\":{}{}}}\n", "[".repeat(200), "]".repeat(200))),
        ]
    }

    /// Lines Python rejects too: main skips them, and so does the runtime.
    fn corrupt_lines() -> [&'static str; 3] {
        ["{not json}\n", "{\"n\":\n", "[1,]\n"]
    }

    fn is_python_reads<T>(result: Result<T, Error>) -> bool {
        matches!(result, Err(Error::PythonReads(_)))
    }

    #[test]
    fn a_tail_never_steps_over_a_line_it_cannot_parse() {
        for (what, bad) in python_only_lines() {
            let f = file_with(format!("{{\"a\":1}}\n{bad}{{\"c\":3}}\n").as_bytes());
            assert!(is_python_reads(read_all(read_tail(&f.path, &Map::new()))), "{what}: the whole call is handed over");
            let at = |offset: u64| {
                let mut cp = Map::new();
                cp.insert("offset".into(), offset.into());
                cp.insert("identity".into(), identity(&std::fs::metadata(&f.path).unwrap()).into());
                cp
            };
            // The same bytes after the checkpoint of the line before it.
            assert!(is_python_reads(read_all(read_tail(&f.path, &at(8)))), "{what}: after a checkpoint too");
            // Past the bad line (the Python reader's checkpoint) the tail reads on.
            let tail = read_all(read_tail(&f.path, &at(8 + bad.len() as u64))).unwrap();
            assert_eq!(tail.records.len(), 1, "{what}: only the line after it is left");
            assert!(!tail.rotated, "{what}");
        }
    }

    #[test]
    fn a_walk_hands_a_line_it_cannot_parse_to_python_before_the_mark_moves() {
        for (what, bad) in python_only_lines() {
            let f = file_with(format!("{{\"n\":1}}\n{bad}{{\"n\":3}}\n").as_bytes());
            let mut seen = Vec::new();
            assert!(is_python_reads(walk_lines(&f.path, 0, None, |line| seen.push(line.number))), "{what}");
            assert_eq!(seen, [1], "{what}: the line before it was only looked at");
            // Python's mark is past the bad line: the walk reads on from there.
            let mut seen = Vec::new();
            let end = walk_lines(&f.path, 2, None, |line| seen.push(line.number)).unwrap();
            assert_eq!((seen, end.last_line), (vec![3], 3), "{what}");
        }
    }

    /// A corrupt line is main's to skip too (Python rejects it): the tail, the
    /// walk and the whole-file pass step over it and read the line after it,
    /// so a corrupt line is never handed over, and nothing loops on it.
    #[test]
    fn a_line_python_rejects_too_is_stepped_over() {
        for bad in corrupt_lines() {
            let f = file_with(format!("{{\"n\":1}}\n{bad}{{\"n\":3}}\n").as_bytes());
            let tail = read_all(read_tail(&f.path, &Map::new())).unwrap();
            assert_eq!(tail.records.iter().map(|(_, v)| v.is_some()).collect::<Vec<_>>(), [true, false, true], "{bad:?}");
            let mut seen = Vec::new();
            let end = walk_lines(&f.path, 0, None, |line| seen.push(line.number)).unwrap();
            assert_eq!((seen, end.last_line), (vec![1, 3], 3), "{bad:?}");
            let mut values = Vec::new();
            all_lines(&f.path, 0, true, |line, _, value| {
                values.push((line, value.is_some()));
                true
            })
            .unwrap();
            assert_eq!(values, [(1, true), (2, false), (3, true)], "{bad:?}");
        }
    }

    #[test]
    fn an_unterminated_last_line_that_is_not_yet_json_waits_and_one_python_reads_is_handed_over() {
        let f = file_with(b"{\"n\":1}\n{\"n\":NaN");
        assert_eq!(read_all(read_tail(&f.path, &Map::new())).unwrap().records.len(), 1, "only complete lines are read");
        assert_eq!(walk_lines(&f.path, 0, None, |_| {}).unwrap().last_line, 1, "the walk stops before it");
        assert!(all_lines(&f.path, 0, true, |_, _, _| true).is_ok());
        assert!(all_lines(&f.path, 0, false, |_, _, _| true).is_ok());
        // Complete JSON for Python though it has no line ending yet: main's walk
        // visits it, so the walk is Python's.
        let f = file_with(b"{\"n\":1}\n{\"n\":NaN}");
        assert!(is_python_reads(walk_lines(&f.path, 0, None, |_| {})));
        assert!(is_python_reads(all_lines(&f.path, 0, true, |_, _, _| true)));
        assert_eq!(read_all(read_tail(&f.path, &Map::new())).unwrap().records.len(), 1, "the tail reads complete lines only");
    }

    #[test]
    fn a_whole_file_pass_hands_a_line_it_cannot_parse_to_python() {
        for (what, bad) in python_only_lines() {
            let f = file_with(format!("{{\"n\":1}}\n{bad}{{\"n\":3}}\n").as_bytes());
            for strict in [true, false] {
                assert!(is_python_reads(all_lines(&f.path, 0, strict, |_, _, _| true)), "{what} (strict: {strict})");
                // A header read that stops before the bad line never sees it.
                assert!(all_lines(&f.path, 1, strict, |_, _, _| true).is_ok(), "{what} (strict: {strict}): limit 1");
            }
        }
    }

    /// main's activity-resume read meters, on this side: a resume
    /// point that no longer fits (the file shrank, or the mark is not the one
    /// it was taken at) is ignored and the file is read from its first line.
    #[test]
    fn a_stale_resume_point_reads_from_the_head() {
        let f = file_with(b"{\"n\":1}\n{\"n\":2}\n{\"n\":3}\n");
        let resume = walk_lines(&f.path, 0, None, |_| {}).unwrap().resume.unwrap();
        assert_eq!(resume.offset, 24);
        let mut seen = Vec::new();
        walk_lines(&f.path, 0, Some(resume), |line| seen.push(line.number)).unwrap();
        assert_eq!(seen, [1, 2, 3], "a fresh bag (mark 0) does not match the resume point");
        // Rewritten in place with longer lines: byte 23 is no longer a line end.
        let file = std::fs::OpenOptions::new().write(true).open(&f.path).unwrap();
        file.set_len(0).unwrap();
        drop(file);
        std::fs::OpenOptions::new().append(true).open(&f.path).unwrap().write_all(b"{\"n\":11}\n{\"n\":12}\n{\"n\":13}\n{\"n\":14}\n").unwrap();
        let mut seen = Vec::new();
        walk_lines(&f.path, 3, Some(resume), |line| seen.push((line.number, line.value["n"].as_i64()))).unwrap();
        assert_eq!(seen, [(4, Some(14))], "counted from the head: line 4 is the first past the mark");
    }

    /// Resume points (main's `resume_offset` / `remember_resume_point`), seen
    /// through the walks a watcher and the Formatted view make on one reader.
    /// Line 2 is overwritten in place with bytes that are not UTF-8 (same
    /// length, same inode) before the watcher's last walk: a walk that
    /// resumes past it never reads it, one that starts over at line 1 stops
    /// there with a decode error, as main's would.
    mod resume_points {
        use super::super::super::Observer;
        use super::*;

        fn line(n: usize) -> String {
            format!("{{\"type\":\"progress\",\"n\":{n}}}\n")
        }

        fn append(path: &Path, text: &str) {
            std::fs::OpenOptions::new().append(true).open(path).unwrap().write_all(text.as_bytes()).unwrap();
        }

        /// Line 2 replaced by bytes that are not UTF-8, its line end kept.
        fn spoil_line_2(path: &Path) {
            let mut file = std::fs::OpenOptions::new().write(true).open(path).unwrap();
            file.seek(SeekFrom::Start(line(1).len() as u64)).unwrap();
            file.write_all(&vec![0xff; line(2).len() - 1]).unwrap();
        }

        fn transcript(lines: usize) -> tempfile_lite::TempFile {
            file_with((1..=lines).map(line).collect::<String>().as_bytes())
        }

        type Reader = Observer<crate::vendors::qwen::V>;

        /// One walk with the watcher's bag (`None`: a one-shot walk, fresh bag).
        fn walk(reader: &mut Reader, path: &Path, bag: Option<&mut Vec<String>>) -> Result<(), Error> {
            let mut fresh = Vec::new();
            reader.activity_bag(path, bag.unwrap_or(&mut fresh)).map(drop)
        }

        #[test]
        fn a_one_shot_walk_leaves_the_watchers_resume_point() {
            let f = transcript(3);
            let mut reader = Reader::new().unwrap();
            let mut watcher = Vec::new();
            walk(&mut reader, &f.path, Some(&mut watcher)).unwrap();
            append(&f.path, &line(4));
            // The view's read, ahead of the watcher: its point is added, not swapped in.
            walk(&mut reader, &f.path, None).unwrap();
            append(&f.path, &line(5));
            spoil_line_2(&f.path);
            walk(&mut reader, &f.path, Some(&mut watcher)).expect("the watcher resumes past line 3");
            assert!(watcher.contains(&"act_hw::5".to_owned()), "{watcher:?}");
        }

        #[test]
        fn a_walk_that_ends_without_a_point_keeps_the_others() {
            let f = transcript(3);
            let mut reader = Reader::new().unwrap();
            let mut watcher = Vec::new();
            walk(&mut reader, &f.path, Some(&mut watcher)).unwrap();
            // A last record with no line end yet: the walk visits it and leaves no point.
            append(&f.path, "{\"type\":\"progress\",\"n\":4}");
            walk(&mut reader, &f.path, None).unwrap();
            append(&f.path, &format!("\n{}", line(5)));
            spoil_line_2(&f.path);
            walk(&mut reader, &f.path, Some(&mut watcher)).expect("the watcher's point is still there");
        }

        #[test]
        fn the_newest_four_points_are_kept() {
            let f = transcript(3);
            let mut reader = Reader::new().unwrap();
            let mut watcher = Vec::new();
            walk(&mut reader, &f.path, Some(&mut watcher)).unwrap();
            // Four one-shot walks, each ending a line further on: the watcher's is the fifth point back.
            for n in 4..=7 {
                append(&f.path, &line(n));
                walk(&mut reader, &f.path, None).unwrap();
            }
            spoil_line_2(&f.path);
            let mut copy = watcher.clone();
            assert!(matches!(walk(&mut reader, &f.path, Some(&mut copy)), Err(Error::Decode { line: 2 })), "read from line 1 again");
            // The newest point (line 7) still serves a walk that stopped there.
            let mut at_7 = vec!["act_hw::7".to_owned()];
            walk(&mut reader, &f.path, Some(&mut at_7)).expect("resumed past line 7");
        }
    }

    /// The author's point 5: no read holds more than the cap at once. A line
    /// longer than it declines the whole call (the caller's own reader reads
    /// it), in every read that meets it; a line just within it is read.
    #[test]
    fn a_line_longer_than_the_cap_declines_the_read() {
        const CAP: usize = HELD_MAX_BYTES;
        let declined = |result: Result<(), Error>| matches!(result, Err(Error::Unsupported(_)));
        for (over, body) in [(true, CAP - 8), (false, CAP - 9)] {
            // `{"p":"` + body + `"}` + newline: the cap plus one byte, or the cap exactly.
            let long = format!("{{\"p\":\"{}\"}}\n", "x".repeat(body));
            assert_eq!(long.len(), if over { CAP + 1 } else { CAP });
            let f = file_with(format!("{{\"n\":1}}\n{long}{{\"n\":3}}\n").as_bytes());
            let reads = [
                ("tail", declined(read_all(read_tail(&f.path, &Map::new())).map(drop))),
                ("text tail", declined(read_all(read_text_tail(&f.path, &Map::new(), "k")).map(drop))),
                ("whole text", declined(read_all(whole_text(&f.path, "k")).map(drop))),
                ("line walk", declined(walk_lines(&f.path, 0, None, |_| {}).map(drop))),
                ("line walk past it", declined(walk_lines(&f.path, 2, None, |_| {}).map(drop))),
                ("text walk", declined(walk_text(&f.path, 0, |_, _, _| {}).map(drop))),
                ("strict pass", declined(all_lines(&f.path, 0, true, |_, _, _| true))),
                ("lossy pass", declined(all_lines(&f.path, 0, false, |_, _, _| true))),
            ];
            for (what, was_declined) in reads {
                assert_eq!(was_declined, over, "{what}, a line of {} bytes", long.len());
            }
        }
    }

    /// A header slot read that meets a line past the cap declines the call
    /// too: the slot would otherwise read as empty where main's reader reads
    /// the line and finds the value after it.
    #[test]
    fn a_header_line_longer_than_the_cap_declines_the_call() {
        let long = format!("{{\"p\":\"{}\"}}\n", "x".repeat(64 << 20));
        let cwd = "{\"cwd\":\"/w\"}\n";
        let usage = "{\"type\":\"assistant\",\"uuid\":\"a1\",\"cwd\":\"/w\",\"usageMetadata\":{\"promptTokenCount\":1,\"candidatesTokenCount\":1}}\n";
        let f = file_with(format!("{long}{cwd}{usage}").as_bytes());
        let mut past_the_header = Map::new();
        past_the_header.insert("offset".into(), (long.len() + cwd.len()).into());
        past_the_header.insert("identity".into(), identity(&std::fs::metadata(&f.path).unwrap()).into());
        let mut observer = super::super::Observer::<crate::vendors::qwen::V>::new().unwrap();
        let read = observer.usage(&f.path, &past_the_header);
        assert!(matches!(read, Err(Error::Unsupported(_))), "{:?}", read.map(|r| r.events.into_iter().map(|e| e.cwd).collect::<Vec<_>>()));
    }

    /// A sidecar document main's reader reads whole (a slot's JSON document
    /// beside the transcript, a usage snapshot) is read whole up to the cap,
    /// and past it the call is declined, not read as missing.
    #[test]
    fn a_sidecar_document_past_the_cap_declines_the_call() {
        use crate::decl::{SlotInit, Undecodable};
        static CWD: SlotInit<crate::vendors::qwen::V> = SlotInit::SidecarJson { up: 1, file: "meta.json", keys: &["cwd"], undecodable: Undecodable::Empty };
        let dir = tempfile_lite::TempFile::new("sidecars");
        std::fs::create_dir_all(&dir.path).unwrap();
        let (document, transcript) = (dir.path.join("meta.json"), dir.path.join("chat.jsonl"));
        let declined = |read: Result<String, Error>| matches!(read, Err(Error::Unsupported(_)));

        std::fs::write(&document, b"{\"cwd\":\"/w\"}").unwrap();
        assert_eq!(super::super::init(&CWD, &transcript).unwrap(), "/w", "a small document is read");
        assert!(whole_file(&document, "a sidecar document").unwrap().is_some());
        std::fs::File::create(&document).unwrap().set_len(HELD_MAX_BYTES as u64 + 1).unwrap();
        assert!(declined(super::super::init(&CWD, &transcript)), "a slot's document");
        assert!(matches!(whole_file(&document, "a sidecar document"), Err(Error::Unsupported(_))), "any document read whole");
        let _ = std::fs::remove_dir_all(&dir.path);
    }

    /// Read a line at a time, a plain-text transcript gives the lines (and
    /// offsets) the whole decoded file gives: `\r\n`, a lone `\r`, invalid
    /// bytes before a line end and an unterminated last line.
    #[test]
    fn a_text_read_line_by_line_is_the_whole_file_read() {
        let bytes = b"a\r\nb\rc\n\xe2\x82\nd\xff\re\n\n\rf";
        let f = file_with(bytes);
        let text = ignore_invalid(bytes);
        let whole: Vec<(u64, Option<Value>)> = text_lines(&text).map(|l| (l.end as u64, Some(text_record(l.text)))).collect();
        assert_eq!(read_all(whole_text(&f.path, "k")).unwrap().records, whole);
        let mut walked = Vec::new();
        let last = walk_text(&f.path, 0, |n, record, fresh| walked.push((n, record["line"].as_str().unwrap().to_owned(), fresh))).unwrap();
        let lines: Vec<(usize, String, bool)> = text_lines(&text).filter(|l| l.terminated).map(|l| (l.number, l.text.to_owned(), true)).collect();
        assert_eq!((walked, last), (lines, 8), "the unterminated `f` waits");
        let mut replayed = Vec::new();
        walk_text(&f.path, 5, |n, _, fresh| replayed.push((n, fresh))).unwrap();
        assert_eq!(replayed, (1..=8).map(|n| (n, n > 5)).collect::<Vec<_>>());
    }

    #[test]
    fn text_lines_follow_universal_newlines() {
        let lines: Vec<(usize, &str, bool)> = text_lines("a\r\nb\rc\n\nd").map(|l| (l.number, l.text, l.terminated)).collect();
        assert_eq!(lines, [(1, "a", true), (2, "b", true), (3, "c", true), (4, "", true), (5, "d", false)]);
        assert_eq!(text_lines("").count(), 0);
        assert_eq!(text_lines("x\n").map(|l| l.end).collect::<Vec<_>>(), [2]);
    }

    #[test]
    fn a_strict_pass_refuses_a_file_that_is_not_utf8() {
        let f = file_with(b"{\"n\":1}\n{\"n\":\"\xff\"}\n");
        let mut seen = 0;
        all_lines(&f.path, 0, false, |_, _, _| {
            seen += 1;
            true
        })
        .unwrap();
        assert_eq!(seen, 2);
        assert!(matches!(all_lines(&f.path, 0, true, |_, _, _| true), Err(Error::Decode { line: 2 })));
    }

    /// A slot's header read happens on every call: it must cost the lines it
    /// looks at, not the transcript. A pipe that never ends stands for a
    /// transcript of any size: reading it whole would not return.
    #[cfg(unix)]
    #[test]
    fn a_header_read_stops_at_the_lines_it_was_asked_for() {
        use std::sync::mpsc::channel;
        use std::time::Duration;
        let f = tempfile_lite::TempFile::new("fifo");
        let name = std::ffi::CString::new(f.path.to_str().unwrap()).unwrap();
        assert_eq!(unsafe { libc::mkfifo(name.as_ptr(), 0o600) }, 0);
        let (release, held) = channel::<()>();
        let path = f.path.clone();
        let writer = std::thread::spawn(move || {
            let mut pipe = std::fs::OpenOptions::new().write(true).open(&path).unwrap();
            pipe.write_all(b"{\"cwd\":\"/w\"}\n{\"n\":2}\n").unwrap();
            // Held open: the reader never sees an end of file.
            let _ = held.recv_timeout(Duration::from_secs(20));
        });
        let (found, got) = channel();
        let path = f.path.clone();
        std::thread::spawn(move || {
            let mut seen = Vec::new();
            let read = all_lines(&path, 1, false, |number, text, _| {
                seen.push((number, text.to_owned()));
                true
            });
            let _ = found.send(read.map(|()| seen).map_err(|err| err.to_string()));
        });
        let seen = got.recv_timeout(Duration::from_secs(5)).expect("the read returns without the end of the file");
        assert_eq!(seen, Ok(vec![(1, "{\"cwd\":\"/w\"}".to_owned())]));
        release.send(()).unwrap();
        writer.join().unwrap();
    }
}

/// A scratch file under the system temp dir, removed on drop (tests only;
/// keeps `tempfile` out of the dependency list).
#[cfg(test)]
pub mod tempfile_lite {
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicUsize, Ordering};

    static NEXT: AtomicUsize = AtomicUsize::new(0);

    pub struct TempFile {
        pub path: PathBuf,
    }

    impl TempFile {
        pub fn new(tag: &str) -> Self {
            let n = NEXT.fetch_add(1, Ordering::Relaxed);
            let path = std::env::temp_dir().join(format!("navide-rt-{}-{tag}-{n}.jsonl", std::process::id()));
            TempFile { path }
        }
    }

    impl Drop for TempFile {
        fn drop(&mut self) {
            let _ = std::fs::remove_file(&self.path);
        }
    }
}
