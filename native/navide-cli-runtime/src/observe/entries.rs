//! The steps an activity event shows in the Formatted view: main's
//! `ActivityEvent.entries`, built here from what a declaration names
//! (`decl::Step`) exactly as main's helpers build them
//! (`log_readers/base.py`: `prompt_entry`, `text_entry`, `tool_call_entry`,
//! `tool_result_entry`, `image_entry`), and the image cache an inline image
//! is written to (`rich_images.store_inline`). A vendor declares fields; the
//! caps, `truncated`, `is_error`, the `[Image #n]` numbering, the JSON
//! rendering and the cache are all here.
use crate::decl::{Failed, Image, Output, Step, Vendor};
use crate::expr::{self, get, py_str_opt, Scope};
use crate::pyjson::{self, Dumps};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::cell::Cell;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};

/// `ENTRY_TEXT_MAX_CHARS`, `ENTRY_INPUT_MAX_CHARS`, `ENTRY_OUTPUT_MAX_CHARS`.
pub const TEXT_MAX_CHARS: usize = 20_000;
pub const INPUT_MAX_CHARS: usize = 2_000;
pub const OUTPUT_MAX_CHARS: usize = 8_000;
/// `rich_images.IMAGE_MAX_BYTES`: a larger image is shown by its label only.
pub const IMAGE_MAX_BYTES: usize = 10 * 1024 * 1024;

/// One entry, in main's dict shape: `kind`, the kind's fields, then
/// `is_error` and `truncated`, each present only when true; an image's
/// `path` only when it has one.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Entry {
    Prompt {
        text: String,
    },
    Text {
        text: String,
        #[serde(default, skip_serializing_if = "is_false")]
        truncated: bool,
    },
    ToolCall {
        id: String,
        name: String,
        input: String,
        #[serde(default, skip_serializing_if = "is_false")]
        truncated: bool,
    },
    ToolResult {
        id: String,
        output: String,
        #[serde(default, skip_serializing_if = "is_false")]
        is_error: bool,
        #[serde(default, skip_serializing_if = "is_false")]
        truncated: bool,
    },
    Image {
        label: String,
        #[serde(default, skip_serializing_if = "String::is_empty")]
        path: String,
    },
}

fn is_false(b: &bool) -> bool {
    !b
}

/// `_capped`: the first `max` characters (code points, as Python counts),
/// and whether anything was cut. Only what is kept is copied.
fn capped(text: &str, max: usize) -> (String, bool) {
    match text.char_indices().nth(max) {
        Some((at, _)) => (text[..at].to_owned(), true),
        None => (text.to_owned(), false),
    }
}

/// `capped` for text already owned: cut in place.
fn capped_owned(mut text: String, max: usize) -> (String, bool) {
    match text.char_indices().nth(max) {
        Some((at, _)) => {
            text.truncate(at);
            (text, true)
        }
        None => (text, false),
    }
}

/// Where a walk writes inline images, and whether it wrote a new one (the
/// backend then keeps the cache within its size, `rich_images.prune`).
#[derive(Debug, Clone, Copy)]
pub struct Store<'a> {
    /// The cache directory the backend named; `None`: nothing is written, and
    /// an image main's store would write or touch declines the call.
    dir: Option<&'a Path>,
    /// The observer's flag, set at the write itself, so a walk that panics
    /// after it still leaves it said.
    wrote: &'a Cell<bool>,
    /// The transcript being walked: a `BlobRef` image's file is beside it.
    transcript: Option<&'a Path>,
}

impl<'a> Store<'a> {
    pub fn new(dir: Option<&'a Path>, wrote: &'a Cell<bool>) -> Self {
        Store { dir, wrote, transcript: None }
    }

    /// The store for a walk of `transcript`.
    pub fn beside(self, transcript: &'a Path) -> Self {
        Store { transcript: Some(transcript), ..self }
    }

    /// `rich_images.store_inline`: the cached file's path, or "" when this is
    /// not an image the view shows (an unknown type, malformed base64, empty
    /// or too large) or the file cannot be written.
    pub fn inline(&mut self, mime: &str, data: Option<&Value>) -> String {
        let Some(Value::String(data)) = data else { return String::new() };
        self.base64(mime, data)
    }

    /// `store_inline` of a text.
    fn base64(&mut self, mime: &str, data: &str) -> String {
        let Some(ext) = extension(&mime.to_lowercase()) else { return String::new() };
        // Main measures the text in characters; a text over the limit in
        // bytes but not in characters is not ASCII, which the decoder refuses.
        if data.len() > IMAGE_MAX_BYTES * 4 / 3 + 4 {
            return String::new();
        }
        match crate::base64::decode(data) {
            Some(raw) => self.raw(ext, &raw),
            None => String::new(),
        }
    }

    /// An image's bytes into the cache, named by their hash: the path, or ""
    /// when they are empty or too large or cannot be written.
    fn raw(&mut self, ext: &str, raw: &[u8]) -> String {
        if raw.is_empty() || raw.len() > IMAGE_MAX_BYTES {
            return String::new();
        }
        // Main's store would write or touch this file; with no cache named
        // here, Python answers the call and does.
        let Some(dir) = self.dir else {
            expr::decline();
            return String::new();
        };
        let path = dir.join(format!("{}.{ext}", crate::sha256::hex_digest(raw)));
        if path.exists() {
            touch(&path);
        } else if write(dir, &path, raw).is_ok() {
            self.wrote.set(true);
        } else {
            return String::new();
        }
        path.to_string_lossy().into_owned()
    }

    /// main's `_image_path`: a `<prefix><mime>;<digest>` URL is the file
    /// `<dir>/<digest>` beside the transcript, cached as `mime` (main encodes
    /// its bytes and calls `store_inline`, which decodes them again); any
    /// other URL is `store_data_url`'s.
    pub fn url(&mut self, url: &str, prefix: &str, dir: &str) -> String {
        let Some(reference) = url.strip_prefix(prefix) else { return self.data_url(url) };
        let (mime, digest) = reference.split_once(';').unwrap_or((reference, ""));
        if digest.is_empty() || digest.contains(['/', '\\']) {
            return String::new();
        }
        // `Path.stat` raises `ValueError` on a NUL, which main's reader does not catch.
        if digest.contains('\0') {
            expr::decline();
            return String::new();
        }
        let Some(blob) = self.transcript.and_then(Path::parent).map(|at| at.join(dir).join(digest)) else { return String::new() };
        if std::fs::metadata(&blob).map_or(true, |meta| meta.len() > IMAGE_MAX_BYTES as u64) {
            return String::new();
        }
        let Some(ext) = extension(&mime.to_lowercase()) else { return String::new() };
        match super::file::whole_file(&blob, "an image file") {
            Ok(Some(raw)) => self.raw(ext, &raw),
            Ok(None) => String::new(),
            // A read the runtime hands over (past its read cap, grown since
            // the size check): not "no image", the call declines.
            Err(_) => {
                expr::decline();
                String::new()
            }
        }
    }

    /// `rich_images.store_data_url`: `^data:(image/[a-z+.-]+);base64,(.*)$`,
    /// case ignored, the data running to the end.
    fn data_url(&mut self, url: &str) -> String {
        // Nothing the pattern takes before its `,` is a `,`.
        let Some((head, data)) = url.split_once(',') else { return String::new() };
        // Ignoring case, Python's `re` also takes `ſ`, `ı`, `İ` and the
        // Kelvin sign for ASCII letters.
        if !head.is_ascii() {
            expr::decline();
            return String::new();
        }
        let lower = head.to_ascii_lowercase();
        let Some(subtype) = lower.strip_prefix("data:image/").and_then(|rest| rest.strip_suffix(";base64")) else { return String::new() };
        if subtype.is_empty() || !subtype.bytes().all(|b| b.is_ascii_lowercase() || b"+.-".contains(&b)) {
            return String::new();
        }
        self.base64(&head["data:".len()..head.len() - ";base64".len()], data)
    }
}

/// `rich_images._TYPES`.
fn extension(mime: &str) -> Option<&'static str> {
    Some(match mime {
        "image/png" => "png",
        "image/jpeg" | "image/jpg" => "jpg",
        "image/gif" => "gif",
        "image/webp" => "webp",
        _ => return None,
    })
}

/// `os.utime(path)`: a cached image used now (its mtime is the cache's use
/// clock). A failure is ignored, as main ignores it.
///
/// The file is opened for reading and its times set through the descriptor
/// (`futimens`), which the file's owner may do whatever its mode (a file
/// without its write bit included), as `os.utime` may. Opening it for
/// writing, as this once did, fails without the write bit.
#[cfg(unix)]
fn touch(path: &Path) {
    if let Ok(file) = std::fs::File::open(path) {
        let now = std::time::SystemTime::now();
        let _ = file.set_times(std::fs::FileTimes::new().set_accessed(now).set_modified(now));
    }
}

/// On Windows `os.utime` opens the file for `FILE_WRITE_ATTRIBUTES` only (a
/// read-only file allows that) and sets its times through the handle; so
/// does this. No job compiles this arm: no Windows build of the crate exists.
#[cfg(windows)]
fn touch(path: &Path) {
    use std::os::windows::fs::OpenOptionsExt;
    const FILE_WRITE_ATTRIBUTES: u32 = 0x0100;
    if let Ok(file) = std::fs::OpenOptions::new().access_mode(FILE_WRITE_ATTRIBUTES).open(path) {
        let now = std::time::SystemTime::now();
        let _ = file.set_times(std::fs::FileTimes::new().set_accessed(now).set_modified(now));
    }
}

/// A distinct temporary name per write in this process (main's is the pid
/// and the thread).
static WRITES: AtomicU64 = AtomicU64::new(0);

/// main's write: the directory (mode 0700, its parents as they come), a
/// temporary file beside the image (mode 0600), then a rename over the name.
fn write(dir: &Path, path: &Path, raw: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    let mut folder = std::fs::DirBuilder::new();
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut folder, 0o700);
    let made = match folder.create(dir) {
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => {
            std::fs::create_dir_all(dir.parent().unwrap_or(dir))?;
            folder.create(dir)
        }
        other => other,
    };
    match made {
        Err(err) if !(err.kind() == std::io::ErrorKind::AlreadyExists && dir.is_dir()) => return Err(err),
        _ => {}
    }
    let tmp = path.with_extension(format!("{}.{}.tmp", std::process::id(), WRITES.fetch_add(1, Ordering::Relaxed)));
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    let mut file = options.open(&tmp)?;
    file.write_all(raw)?;
    drop(file);
    std::fs::rename(&tmp, path)
}

/// The entries of one event: `steps` over the record in `s`. `prompt` is the
/// event's prompt in full (`PromptText.full`, else its text).
pub fn build<V: Vendor>(steps: &'static [Step<V>], s: &Scope<'_, V>, prompt: &str, store: &mut Store<'_>) -> Vec<Entry> {
    let mut builder = Builder { out: Vec::new(), images: 0, record: s.record, prompt, store };
    for step in steps {
        builder.step(step, s);
    }
    builder.out
}

struct Builder<'b, 's> {
    out: Vec<Entry>,
    /// Images numbered so far in this event.
    images: usize,
    /// The whole record (a step's item may be an element of it).
    record: &'b Value,
    prompt: &'b str,
    store: &'b mut Store<'s>,
}

impl Builder<'_, '_> {
    fn step<V: Vendor>(&mut self, step: &'static Step<V>, s: &Scope<'_, V>) {
        match step {
            Step::Prompt | Step::PromptAlways => {
                if !self.prompt.is_empty() || matches!(step, Step::PromptAlways) {
                    let (text, _) = capped(self.prompt, expr::FULL_PROMPT_MAX_CHARS);
                    self.out.push(Entry::Prompt { text });
                }
            }
            Step::Text(t) => {
                let text = expr::text(t, s);
                if !text.is_empty() {
                    let (text, truncated) = capped_owned(text, TEXT_MAX_CHARS);
                    self.out.push(Entry::Text { text, truncated });
                }
            }
            Step::Each { list, when, step } => {
                for item in get(s.record, list).and_then(Value::as_array).into_iter().flatten() {
                    let item = s.with_record(item);
                    if expr::pred(when, &item) {
                        self.step(step, &item);
                    }
                }
            }
            Step::ToolCall { id, name, input } => {
                let (input, truncated) = match get(s.record, input) {
                    Some(Value::String(text)) => capped(text, INPUT_MAX_CHARS),
                    value => capped_owned(pyjson::dumps(value.unwrap_or(&Value::Null), Dumps { indent: Some(2), ..Dumps::default() }), INPUT_MAX_CHARS),
                };
                self.out.push(Entry::ToolCall { id: expr::text(id, s), name: expr::text(name, s), input, truncated });
            }
            Step::ToolResult { id, output, failed } => {
                let (output, truncated) = match output {
                    Output::Value(paths) => match paths.iter().find_map(|path| get(s.record, path)) {
                        None | Some(Value::Null) => (String::new(), false),
                        Some(Value::String(text)) => capped(text, OUTPUT_MAX_CHARS),
                        Some(value) => capped_owned(pyjson::dumps(value, Dumps::default()), OUTPUT_MAX_CHARS),
                    },
                };
                let is_error = failed.iter().any(|test| match test {
                    Failed::RecordStatus(path) => py_str_opt(get(self.record, path)) == "error",
                    Failed::ErrorKey(path) => get(s.record, path).and_then(Value::as_object).is_some_and(|o| o.contains_key("error")),
                    Failed::Truthy(path) => get(s.record, path).is_some_and(expr::truthy),
                });
                self.out.push(Entry::ToolResult { id: expr::text(id, s), output, is_error, truncated });
            }
            Step::Image(image) => {
                self.images += 1;
                let label = format!("[Image #{}]", self.images);
                let path = match image {
                    Image::Inline { mime, data } => self.store.inline(&expr::text(mime, s), get(s.record, data)),
                    Image::BlobRef { url, prefix, dir } => self.store.url(&expr::text(url, s), prefix, dir),
                };
                self.out.push(Entry::Image { label, path });
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// A directory of its own, removed afterwards.
    struct Dir(std::path::PathBuf);

    impl Drop for Dir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn scratch(tag: &str) -> Dir {
        let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        Dir(std::env::temp_dir().join(format!("navide-entries-{tag}-{}-{nanos}", std::process::id())))
    }

    /// A PNG header, base64: `b"\x89PNG\r\n\x1a\n" + b"0" * 8`.
    const PIXEL: &str = "iVBORw0KGgowMDAwMDAwMA==";

    #[test]
    fn caps_count_characters_as_python_does() {
        assert_eq!(capped(&"é".repeat(5), 3), ("ééé".to_owned(), true));
        assert_eq!(capped("ééé", 3), ("ééé".to_owned(), false));
        assert_eq!(capped_owned("a😀b".to_owned(), 2), ("a😀".to_owned(), true));
        assert_eq!(capped_owned(String::new(), 0), (String::new(), false));
    }

    /// main lowercases a media type with `str.lower()`, this crate with
    /// `to_lowercase()`; only the five ASCII types are kept, so they could
    /// differ only on a character outside ASCII that lowercases to ASCII
    /// alone. The one such character is KELVIN SIGN (to `k`, as in Python),
    /// and no known type holds a `k`.
    #[test]
    fn no_media_type_outside_ascii_lowercases_into_a_known_one() {
        let into_ascii: Vec<char> = (0..=0x10FFFF).filter_map(char::from_u32).filter(|c| !c.is_ascii() && c.to_lowercase().all(|l| l.is_ascii())).collect();
        assert_eq!(into_ascii, ['\u{212A}']);
        assert!(["image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp"].iter().all(|known| !known.contains('k')));
        assert_eq!(extension(&"IMAGE/\u{212A}PNG".to_lowercase()), None);
    }

    /// `Step::Prompt` is main's `[prompt_entry(…)] if text else []`;
    /// `Step::PromptAlways` is `prompt_entry` unguarded, so an event without
    /// a prompt shows an empty one. Both cap the text at 16000 characters.
    #[test]
    fn a_prompt_entry_is_guarded_or_not_as_the_reader_calls_it() {
        use crate::vendors::qwen::V;
        let slots = crate::expr::Slots::<V>::default();
        let scope = Scope::of(&Value::Null, &slots);
        let wrote = Cell::new(false);
        let mut store = Store::new(None, &wrote);
        let mut entries = |step: &'static [Step<V>], prompt: &str| build(step, &scope, prompt, &mut store);
        assert_eq!(entries(&[Step::Prompt], ""), []);
        assert_eq!(entries(&[Step::PromptAlways], ""), [Entry::Prompt { text: String::new() }]);
        let long = "é".repeat(expr::FULL_PROMPT_MAX_CHARS + 1);
        let capped = Entry::Prompt { text: "é".repeat(expr::FULL_PROMPT_MAX_CHARS) };
        assert_eq!(entries(&[Step::Prompt], &long), std::slice::from_ref(&capped));
        assert_eq!(entries(&[Step::PromptAlways], &long), [capped]);
    }

    /// `Failed::Truthy` is `bool(value)`: a tool result is failed when the
    /// value is truthy, whatever its type, and not when it is absent.
    #[test]
    fn a_truthy_flag_marks_a_tool_result_failed() {
        use crate::decl::Text;
        use crate::vendors::qwen::V;
        static STEPS: &[Step<V>] = &[Step::ToolResult { id: Text::Lit("c"), output: Output::Value(&[]), failed: &[Failed::Truthy(&["result", "isError"])] }];
        let slots = crate::expr::Slots::<V>::default();
        let wrote = Cell::new(false);
        let mut store = Store::new(None, &wrote);
        for (flag, failed) in [
            (json!(true), true),
            (json!(1), true),
            (json!("no"), true),
            (json!({"a": 1}), true),
            (json!(false), false),
            (json!(0), false),
            (json!(""), false),
            (json!([]), false),
            (json!(null), false),
        ] {
            let record = json!({"result": {"isError": flag}});
            let entries = build(STEPS, &Scope::of(&record, &slots), "", &mut store);
            assert_eq!(entries, [Entry::ToolResult { id: "c".into(), output: String::new(), is_error: failed, truncated: false }], "{flag}");
        }
        let absent = json!({"result": {}});
        assert_eq!(build(STEPS, &Scope::of(&absent, &slots), "", &mut store), [Entry::ToolResult { id: "c".into(), output: String::new(), is_error: false, truncated: false }]);
    }

    #[test]
    fn an_entry_has_mains_keys_in_mains_order() {
        let entries = [
            Entry::ToolResult { id: "c".into(), output: "o".into(), is_error: true, truncated: true },
            Entry::ToolResult { id: "c".into(), output: "o".into(), is_error: false, truncated: false },
            Entry::Image { label: "[Image #1]".into(), path: String::new() },
        ];
        assert_eq!(
            serde_json::to_string(&entries).unwrap(),
            r#"[{"kind":"tool_result","id":"c","output":"o","is_error":true,"truncated":true},{"kind":"tool_result","id":"c","output":"o"},{"kind":"image","label":"[Image #1]"}]"#
        );
    }

    #[test]
    fn an_inline_image_is_written_once_by_its_hash_and_touched_after() {
        let dir = scratch("store");
        let cache = dir.0.join("data").join("rich-images");
        let wrote = Cell::new(false);
        let mut store = Store::new(Some(&cache), &wrote);
        let path = store.inline("IMAGE/PNG", Some(&json!(PIXEL)));
        let raw = crate::base64::decode(PIXEL).unwrap();
        assert_eq!(path, cache.join(format!("{}.png", crate::sha256::hex_digest(&raw))).to_string_lossy());
        assert_eq!(std::fs::read(&path).unwrap(), raw);
        assert!(wrote.get());
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
            assert_eq!(std::fs::metadata(&cache).unwrap().permissions().mode() & 0o077, 0, "the cache directory is the user's only");
        }
        assert_eq!(std::fs::read_dir(&cache).unwrap().count(), 1, "no temporary file is left");

        // Already cached: not written again, its use clock moves.
        let old = std::time::UNIX_EPOCH + std::time::Duration::from_secs(1_000);
        std::fs::File::options().write(true).open(&path).unwrap().set_modified(old).unwrap();
        let again_wrote = Cell::new(false);
        let mut again = Store::new(Some(&cache), &again_wrote);
        assert_eq!(again.inline("image/png", Some(&json!(PIXEL))), path);
        assert!(!again_wrote.get());
        assert!(std::fs::metadata(&path).unwrap().modified().unwrap() > old);
    }

    /// `os.utime(path)` moves the times of a file its owner cannot write; so
    /// must `touch` (else the cache's least-recently-used order goes wrong).
    #[cfg(unix)]
    #[test]
    fn a_cached_image_without_its_write_bit_is_still_marked_used() {
        use std::os::unix::fs::PermissionsExt;
        let dir = scratch("touch");
        std::fs::create_dir_all(&dir.0).unwrap();
        let path = dir.0.join("a.png");
        std::fs::write(&path, b"x").unwrap();
        let old = std::time::UNIX_EPOCH + std::time::Duration::from_secs(1_000);
        std::fs::File::options().write(true).open(&path).unwrap().set_modified(old).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o400)).unwrap();
        touch(&path);
        let meta = std::fs::metadata(&path).unwrap();
        assert!(meta.modified().unwrap() > old, "the use clock moved");
        assert_eq!(meta.permissions().mode() & 0o777, 0o400, "nothing else changed");
    }

    /// The paths `Image::BlobRef` gives, one URL at a time, beside the
    /// transcript `<dir>/agents/main/wire.jsonl`, and whether the call declined.
    fn blob_ref_paths(dir: &Dir, urls: &[&str], beside: bool) -> Vec<(String, bool)> {
        use crate::decl::Text;
        use crate::vendors::qwen::V;
        static STEPS: &[Step<V>] = &[Step::Image(Image::BlobRef { url: Text::Str(&["url"]), prefix: "blobref:", dir: "blobs" })];
        let transcript = dir.0.join("agents").join("main").join("wire.jsonl");
        let cache = dir.0.join("rich-images");
        let slots = crate::expr::Slots::<V>::default();
        let wrote = Cell::new(false);
        let store = Store::new(Some(&cache), &wrote);
        let mut store = if beside { store.beside(&transcript) } else { store };
        urls.iter()
            .map(|url| {
                crate::expr::take_declined();
                let record = json!({"url": url});
                let entries = build(STEPS, &Scope::of(&record, &slots), "", &mut store);
                let [Entry::Image { label, path }] = &entries[..] else { panic!("{entries:?}") };
                assert_eq!(label, "[Image #1]");
                (path.clone(), crate::expr::take_declined())
            })
            .collect()
    }

    /// main's `_image_path`: a `blobref:<mime>;<digest>` URL is the file
    /// `blobs/<digest>` beside the transcript, cached under its media type
    /// when it is at most `IMAGE_MAX_BYTES`; a digest that is empty or holds a
    /// path separator is none. Any other URL is a data URL,
    /// `^data:(image/[a-z+.-]+);base64,(.*)$` with case ignored.
    #[test]
    fn an_image_url_is_a_blob_beside_the_transcript_or_a_data_url() {
        let dir = scratch("blobref");
        let blobs = dir.0.join("agents").join("main").join("blobs");
        std::fs::create_dir_all(&blobs).unwrap();
        std::fs::write(blobs.join("d1"), b"raw image bytes").unwrap();
        std::fs::write(blobs.join("empty"), b"").unwrap();
        std::fs::File::create(blobs.join("big")).unwrap().set_len(IMAGE_MAX_BYTES as u64 + 1).unwrap();
        std::fs::File::create(blobs.join("at-limit")).unwrap().set_len(IMAGE_MAX_BYTES as u64).unwrap();
        let cached = |raw: &[u8], ext: &str| dir.0.join("rich-images").join(format!("{}.{ext}", crate::sha256::hex_digest(raw))).to_string_lossy().into_owned();
        let pixel = crate::base64::decode(PIXEL).unwrap();
        let data_url = format!("data:image/png;base64,{PIXEL}");
        let shouting = format!("DATA:IMAGE/PNG;BASE64,{PIXEL}");
        let cases: Vec<(&str, String)> = vec![
            ("blobref:image/png;d1", cached(b"raw image bytes", "png")),
            ("blobref:IMAGE/JPEG;d1", cached(b"raw image bytes", "jpg")),
            ("blobref:image/png;at-limit", cached(&vec![0; IMAGE_MAX_BYTES], "png")),
            ("blobref:image/png;big", String::new()),
            ("blobref:image/png;empty", String::new()),
            ("blobref:image/tiff;d1", String::new()),
            ("blobref:image/png;missing", String::new()),
            ("blobref:image/png;", String::new()),
            ("blobref:image/png", String::new()),
            ("blobref:image/png;../blobs/d1", String::new()),
            ("blobref:image/png;..\\d1", String::new()),
            ("blobref:image/png;..", String::new()),
            ("Blobref:image/png;d1", String::new()),
            (&data_url, cached(&pixel, "png")),
            (&shouting, cached(&pixel, "png")),
            ("data:image/tiff;base64,iVBORw0KGgowMDAwMDAwMA==", String::new()),
            ("data:image/png;base64,not base64", String::new()),
            ("data:image/png;base64,", String::new()),
            ("data:image/;base64,iVBORw0KGgowMDAwMDAwMA==", String::new()),
            ("data:image/png;charset=x;base64,iVBORw0KGgowMDAwMDAwMA==", String::new()),
            ("data:text/plain;base64,iVBORw0KGgowMDAwMDAwMA==", String::new()),
            ("https://example.com/a.png", String::new()),
            ("", String::new()),
        ];
        let urls: Vec<&str> = cases.iter().map(|(url, _)| *url).collect();
        let got = blob_ref_paths(&dir, &urls, true);
        for ((url, wanted), (path, declined)) in cases.iter().zip(&got) {
            assert_eq!((path, *declined), (wanted, false), "{url}");
        }
        assert_eq!(std::fs::read(&got[0].0).unwrap(), b"raw image bytes");
        // Without the transcript there is no file beside it.
        assert_eq!(blob_ref_paths(&dir, &["blobref:image/png;d1"], false), [(String::new(), false)]);
    }

    /// Where main's reader would raise or read the URL otherwise, the call
    /// declines: a digest holding a NUL (`Path.stat` raises `ValueError`), and
    /// a data URL whose head before the first `,` is not ASCII (Python's
    /// case-blind match folds `ſ`, `ı`, `İ` and the Kelvin sign into ASCII
    /// letters). A NUL beside a separator is still none, as in main.
    #[test]
    fn an_image_url_main_would_raise_on_or_read_otherwise_declines() {
        let dir = scratch("blobref-declines");
        let got = blob_ref_paths(&dir, &["blobref:image/png;d\0x","data:ımage/png;base64,iVBORw0KGgowMDAwMDAwMA==", "blobref:image/png;a/\0"], true);
        assert_eq!(got, [(String::new(), true), (String::new(), true), (String::new(), false)]);
    }

    #[test]
    fn an_image_main_would_not_show_has_no_path() {
        let dir = scratch("refused");
        let wrote = Cell::new(false);
        let mut store = Store::new(Some(&dir.0), &wrote);
        let too_big = "A".repeat(IMAGE_MAX_BYTES * 4 / 3 + 8);
        for (mime, data) in [
            ("image/tiff", json!(PIXEL)),
            ("", json!(PIXEL)),
            ("image/png", json!(5)),
            ("image/png", json!(null)),
            ("image/png", json!("")),
            ("image/png", json!("not base64")),
            ("image/png", json!(too_big)),
        ] {
            assert_eq!(store.inline(mime, Some(&data)), "", "{mime} {}", data.to_string().len());
        }
        assert_eq!(store.inline("image/png", None), "");
        // Decoded past the limit, though the text is within it.
        let decoded_too_big = "A".repeat((IMAGE_MAX_BYTES + 3) / 3 * 4);
        assert_eq!(store.inline("image/png", Some(&json!(decoded_too_big))), "");
        assert!(!wrote.get() && !dir.0.exists(), "nothing written");
        assert!(!expr::take_declined(), "nothing to cache, nothing declined");
        assert_eq!(Store::new(None, &wrote).inline("image/png", Some(&json!(PIXEL))), "", "no cache named");
        assert!(expr::take_declined(), "an image main would cache declines with no cache named");
    }
}
