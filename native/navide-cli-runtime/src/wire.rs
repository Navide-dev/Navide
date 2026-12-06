//! `serve`: one JSON request per stdin line, one JSON response per stdout
//! line. Responses carry the request's id and may come back in another
//! order: the reads of one file always go to the same worker (so they stay
//! in order, and the reader memory for that file lives in one place), and
//! different files are read side by side, so one long read does not hold up
//! the others. A request that panics answers an error and the process keeps
//! serving.
use crate::observe::{Error, HAS_FILE_IDENTITY, HELD_MAX_BYTES};
use crate::registry::{AnyObserver, KEYS};
use serde::Deserialize;
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::hash::{Hash, Hasher};
use std::io::{BufRead, Read, Write};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::Path;
use std::sync::mpsc::{channel, Sender};
use std::sync::{Arc, Mutex};

/// Readers in flight at once. The backend's own callers are a handful of
/// threads (the watcher, the token monitor, the ledgers).
pub const WORKERS: usize = 4;

#[derive(Deserialize)]
pub struct Request {
    #[serde(default)]
    pub id: Value,
    pub op: String,
    #[serde(default)]
    pub vendor: String,
    #[serde(default)]
    pub path: String,
    #[serde(default)]
    pub checkpoint: Map<String, Value>,
    /// The watcher's seen-keys bag for the file (activity).
    #[serde(default)]
    pub bag: Vec<String>,
    #[serde(default)]
    pub session_id: String,
    /// The caller's clock (seconds since the epoch) for idle flushes.
    #[serde(default)]
    pub now: Option<f64>,
    /// The image cache directory (`rich_images._cache_dir()`) an activity
    /// walk writes inline images into. Named on every call, so it follows
    /// the backend's data directory wherever that is now.
    #[serde(default)]
    pub images: Option<String>,
}

/// One worker's observers, by CLI key.
pub type Observers = HashMap<&'static str, AnyObserver>;

pub fn observers() -> Observers {
    AnyObserver::all().into_iter().map(|observer| (observer.key(), observer)).collect()
}

/// A failed request: what went wrong and of which kind. `unsupported` is the
/// declared "this store is the Python reader's" answer, and `python` is "this
/// call holds a record only Python is sure to read" (see
/// `Error::PythonReads`); `io` is a file the caller's reader decides on.
/// Every other kind is a fault.
pub struct Failure {
    pub kind: &'static str,
    pub error: String,
    /// An activity call wrote a new image into the cache before it failed
    /// (answered as `wrote: true`). The caller's own reader then finds the
    /// image cached and does not prune, so the caller prunes for it, as
    /// main's store does after a write.
    pub wrote: bool,
}

impl From<Error> for Failure {
    fn from(err: Error) -> Self {
        let kind = match err {
            Error::Unsupported(_) => "unsupported",
            Error::Io(_) => "io",
            Error::Decode { .. } => "decode",
            Error::PythonReads(_) => "python",
        };
        Failure { kind, error: err.to_string(), wrote: false }
    }
}

fn bad(error: impl Into<String>) -> Failure {
    Failure { kind: "request", error: error.into(), wrote: false }
}

fn observer<'a>(observers: &'a mut Observers, vendor: &str) -> Result<&'a mut AnyObserver, Failure> {
    observers.get_mut(vendor).ok_or_else(|| bad(format!("no observe declaration for {vendor:?}")))
}

/// The key beside the CLIs in the `observes` answer that says which build
/// answered. No CLI is called this.
pub const RUNTIME_KEY: &str = "_runtime";

/// What `observes` answers: each observed CLI with the form its cwd is to
/// be put in (none where files have no identity: the checkpoints this process
/// shares with the Python readers could never match), and under
/// `RUNTIME_KEY` the crate's version.
fn observed(observers: &Observers) -> Value {
    let mut answer = Map::new();
    if HAS_FILE_IDENTITY {
        for (key, observer) in observers {
            answer.insert((*key).to_owned(), json!({"cwd": observer.cwd_form()}));
        }
    }
    answer.insert(RUNTIME_KEY.to_owned(), json!({"version": env!("CARGO_PKG_VERSION")}));
    Value::Object(answer)
}

/// Answer one request.
pub fn handle(observers: &mut Observers, req: Request) -> Result<Value, Failure> {
    let path = Path::new(&req.path);
    match req.op.as_str() {
        "ping" => Ok(json!({"vendors": KEYS})),
        "observes" => Ok(observed(observers)),
        "usage" => {
            let observer = observer(observers, &req.vendor)?;
            let read = observer.usage(path, &req.checkpoint)?;
            Ok(json!({"events": read.events, "checkpoint": read.checkpoint}))
        }
        "activity" => {
            let mut bag = req.bag;
            let observer = observer(observers, &req.vendor)?;
            observer.set_clock(req.now);
            observer.set_images(req.images.map(std::path::PathBuf::from));
            // `wrote`: a new image is in the cache, which the caller keeps
            // within its size; said by this call's answer, whatever it is.
            let result = observer.activity_bag(path, &mut bag);
            let wrote = observer.take_wrote();
            match result {
                Ok(events) => Ok(json!({"events": events, "bag": bag, "wrote": wrote})),
                // The walk's state still moved (main's `finally`), so the bag is returned with the error.
                Err(err @ Error::Decode { .. }) => Ok(json!({"events": [], "bag": bag, "wrote": wrote, "error": err.to_string()})),
                // Unreadable or handed over: the caller's own reader decides (main returns no events).
                Err(err) => Err(Failure { wrote, ..err.into() }),
            }
        }
        "turns" => {
            let observer = observer(observers, &req.vendor)?;
            observer.set_clock(req.now);
            match observer.turns(path, &req.session_id) {
                Ok(turns) => Ok(json!({"turns": turns})),
                // main's strict text-mode pass raises on a file that is not UTF-8.
                Err(err @ Error::Decode { .. }) => Ok(json!({"turns": [], "error": err.to_string()})),
                Err(err) => Err(err.into()),
            }
        }
        other => Err(bad(format!("unknown op {other:?}"))),
    }
}

pub type Handler = fn(&mut Observers, Request) -> Result<Value, Failure>;

/// One request, answered: a panic is an error answer, and the observer it
/// may have left half-updated (the request's CLI's) is replaced; what it
/// remembered is only an optimisation. Every other CLI's keeps its memory.
fn answer(observers: &mut Observers, req: Request, handler: Handler) -> Value {
    let id = req.id.clone();
    let key = observers.get_key_value(req.vendor.as_str()).map(|(key, _)| *key);
    match catch_unwind(AssertUnwindSafe(|| handler(observers, req))) {
        Ok(Ok(result)) => json!({"id": id, "ok": true, "result": result}),
        Ok(Err(failure)) => {
            let mut answer = json!({"id": id, "ok": false, "kind": failure.kind, "error": failure.error});
            if failure.wrote {
                answer["wrote"] = json!(true);
            }
            answer
        }
        Err(_) => {
            // A new image the call wrote before it panicked is still said
            // (`Failure::wrote`): taken before the observer holding it goes.
            let wrote = key.and_then(|key| observers.get_mut(key)).is_some_and(AnyObserver::take_wrote);
            if let Some(fresh) = key.and_then(crate::registry::observer) {
                observers.insert(fresh.key(), fresh);
            }
            // The payload can quote a transcript (a slice cut inside a
            // character names the text), and the backend logs this answer:
            // only the place goes out.
            let at = PANICKED_AT.with(|at| at.borrow_mut().take()).unwrap_or_else(|| UNKNOWN_PLACE.to_owned());
            let mut answer = json!({"id": id, "ok": false, "kind": "panic", "at": at, "error": format!("panic at {at}")});
            if wrote {
                answer["wrote"] = json!(true);
            }
            answer
        }
    }
}

const UNKNOWN_PLACE: &str = "an unknown place";

thread_local! {
    /// Where the last panic on this thread happened (`file:line`), left by
    /// the panic hook for `answer`, which catches it on the same thread.
    static PANICKED_AT: std::cell::RefCell<Option<String>> = const { std::cell::RefCell::new(None) };
}

/// Keep where a panic happened for the request's answer; returns it.
fn remember_panic(info: &std::panic::PanicHookInfo<'_>) -> String {
    let at = info.location().map_or_else(|| UNKNOWN_PLACE.to_owned(), |at| format!("{}:{}", at.file(), at.line()));
    PANICKED_AT.with(|slot| *slot.borrow_mut() = Some(at.clone()));
    at
}

/// The panic hook `serve` runs under: the place, never the message, on stderr
/// (it ends up in the backend's log when the process fails) and in the answer.
pub fn on_panic(info: &std::panic::PanicHookInfo<'_>) {
    eprintln!("{}", panic_line(info));
}

/// The line `on_panic` prints: the place, which it also keeps for the answer.
fn panic_line(info: &std::panic::PanicHookInfo<'_>) -> String {
    format!("navide-cli-runtime: panic at {}", remember_panic(info))
}

/// The longest answer line written, its line end included. The backend reads
/// an answer with a bounded read of this many bytes
/// (`cli_runtime.ANSWER_MAX_BYTES`, which a backend test holds equal to this)
/// and stops a process that writes a longer one. An answer that would be
/// longer (an activity walk over a long session: many small entries) is
/// written as a decline instead, so only that call goes to the caller's own
/// reader and the process keeps serving.
pub const ANSWER_MAX_BYTES: usize = 64 * 1024 * 1024;

/// For tests only: a smaller answer cap for `serve`, so that a test can show
/// a legitimate answer past the cap without building one of 64 MiB. It can
/// only lower the cap, and a lower cap only declines more calls; it never
/// changes an answer. The backend never sets it.
pub const ANSWER_MAX_ENV: &str = "NAVIDE_CLI_RUNTIME_ANSWER_MAX_BYTES";

/// The lowest cap `ANSWER_MAX_ENV` can set: room for the decline
/// (`line_of`), so a decline is itself within the cap it reports.
const ANSWER_FLOOR_BYTES: usize = 1024;

/// The answer cap `serve` runs under, given `ANSWER_MAX_ENV`'s value.
fn answer_max(asked: Option<&str>) -> usize {
    asked.and_then(|max| max.parse().ok()).map_or(ANSWER_MAX_BYTES, |max: usize| max.clamp(ANSWER_FLOOR_BYTES, ANSWER_MAX_BYTES))
}

/// Serialised JSON that refuses to grow past `room` bytes, so an answer past
/// the cap is never held whole as text.
struct Capped {
    line: Vec<u8>,
    room: usize,
}

impl Write for Capped {
    fn write(&mut self, data: &[u8]) -> std::io::Result<usize> {
        if self.line.len() + data.len() > self.room {
            return Err(std::io::Error::other("past the answer cap"));
        }
        self.line.extend_from_slice(data);
        Ok(data.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// `response` as one line of at most `max` bytes, its line end included; past
/// that, the decline the caller's own reader answers (`unsupported`), which
/// still says whether the call wrote a new image (see `Failure::wrote`).
fn line_of(response: &Value, max: usize) -> std::io::Result<Vec<u8>> {
    let mut capped = Capped { line: Vec::new(), room: max.saturating_sub(1) };
    let mut line = match serde_json::to_writer(&mut capped, response) {
        Ok(()) => capped.line,
        Err(err) if err.is_io() => {
            let mut decline = json!({"id": response["id"], "ok": false, "kind": "unsupported", "error": format!("the answer is longer than the runtime's answer cap of {max} bytes")});
            // Under `result` for an answered call, at the top for a failure or a panic.
            if response["wrote"] == true || response["result"]["wrote"] == true {
                decline["wrote"] = json!(true);
            }
            serde_json::to_vec(&decline)?
        }
        Err(err) => return Err(err.into()),
    };
    line.push(b'\n');
    Ok(line)
}

fn write(output: &Mutex<impl Write>, response: &Value, max: usize) -> std::io::Result<()> {
    let line = line_of(response, max)?;
    let mut output = output.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    output.write_all(&line)?;
    output.flush()
}

/// The worker a request belongs to: the same file always the same one.
fn lane(req: &Request, workers: usize) -> usize {
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    (&req.vendor, &req.path).hash(&mut hasher);
    (hasher.finish() % workers as u64) as usize
}

/// A request line as a `Request`, or the answer that refuses it. The line is
/// read as a JSON value first, so whatever is wrong with a field, the answer
/// carries the request's id and the caller hears of it at once instead of
/// waiting out its timeout.
///
/// A line `serde_json` rejects that Python's `json` may read (a lone surrogate
/// escape: a path with undecodable bytes) is refused as `python`: the
/// caller's own reader reads that call. The backend does not send those;
/// this is for a caller that does.
fn parse_request(line: &[u8]) -> Result<Request, Value> {
    let refuse = |id: Value, kind: &str, error: String| json!({"id": id, "ok": false, "kind": kind, "error": error});
    let (text, utf8) = match std::str::from_utf8(line) {
        Ok(text) => (std::borrow::Cow::Borrowed(text), true),
        Err(_) => (String::from_utf8_lossy(line), false),
    };
    let value = match serde_json::from_str::<Value>(&text) {
        Ok(value) => value,
        Err(err) => {
            let id = crate::pyjson::lenient(&text).map_or(Value::Null, |value| value["id"].clone());
            let kind = if matches!(crate::pyjson::parse(&text), crate::pyjson::Parsed::Python) { "python" } else { "request" };
            return Err(refuse(id, kind, format!("bad request: {err}")));
        }
    };
    let id = value["id"].clone();
    if !utf8 {
        return Err(refuse(id, "request", "bad request: the line is not UTF-8".to_owned()));
    }
    serde_json::from_value::<Request>(value).map_err(|err| refuse(id, "request", format!("bad request: {err}")))
}

pub fn serve(input: impl BufRead, output: impl Write + Send + 'static) -> std::io::Result<()> {
    serve_with(input, output, WORKERS, answer_max(std::env::var(ANSWER_MAX_ENV).ok().as_deref()), handle)
}

/// `serve` with its parts named: the lanes, the answer cap
/// (`ANSWER_MAX_BYTES`) and what answers a request.
pub fn serve_with(input: impl BufRead, output: impl Write + Send + 'static, workers: usize, answer_max: usize, handler: Handler) -> std::io::Result<()> {
    let output = Arc::new(Mutex::new(output));
    let mut lanes: Vec<Sender<Request>> = Vec::new();
    let mut threads = Vec::new();
    for _ in 0..workers.max(1) {
        let (sender, receiver) = channel::<Request>();
        let output = Arc::clone(&output);
        lanes.push(sender);
        threads.push(std::thread::spawn(move || {
            let mut observers = observers();
            for req in receiver {
                // A closed pipe ends the process from the reading side.
                let _ = write(&output, &answer(&mut observers, req, handler), answer_max);
            }
        }));
    }
    let mut result = Ok(());
    let mut input = input;
    let mut line = Vec::new();
    loop {
        // Bytes, not `lines()`: a line that is not UTF-8 is a bad request to
        // answer, not an error that ends the process. Bounded as a transcript
        // line is (`file::next_line`): a request line of more than
        // `HELD_MAX_BYTES` bytes, its `\n` included, is never held whole.
        line.clear();
        match Read::take(&mut input, HELD_MAX_BYTES as u64 + 1).read_until(b'\n', &mut line) {
            Ok(0) => break,
            Ok(_) => {}
            Err(err) => {
                result = Err(err);
                break;
            }
        }
        // The rest of a line past the cap is skipped, not read.
        if line.len() > HELD_MAX_BYTES && !line.ends_with(b"\n") {
            if let Err(err) = input.skip_until(b'\n') {
                result = Err(err);
                break;
            }
        }
        // The cap first: a line past it is refused even when it is blank.
        let parsed = if line.len() > HELD_MAX_BYTES {
            let error = format!("bad request: the line is longer than the runtime's {} MiB read cap", HELD_MAX_BYTES >> 20);
            Err(json!({"id": null, "ok": false, "kind": "request", "error": error}))
        } else if line.iter().all(u8::is_ascii_whitespace) {
            continue;
        } else {
            parse_request(&line)
        };
        let sent = match parsed {
            Ok(req) => {
                let lane = lane(&req, lanes.len());
                lanes[lane].send(req).map_err(|_| std::io::Error::other("worker gone"))
            }
            Err(refusal) => write(&output, &refusal, answer_max),
        };
        if let Err(err) = sent {
            result = Err(err);
            break;
        }
    }
    drop(lanes);
    for thread in threads {
        let _ = thread.join();
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    /// A writer the test can read back after `serve` has finished.
    #[derive(Clone, Default)]
    struct Shared(Arc<Mutex<Vec<u8>>>);

    impl Write for Shared {
        fn write(&mut self, data: &[u8]) -> std::io::Result<usize> {
            self.0.lock().unwrap().extend_from_slice(data);
            Ok(data.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    fn run(requests: &str, workers: usize, handler: Handler) -> Vec<Value> {
        run_bytes(requests.as_bytes(), workers, handler)
    }

    fn run_bytes(requests: &[u8], workers: usize, handler: Handler) -> Vec<Value> {
        run_capped(requests, workers, ANSWER_MAX_BYTES, handler).1
    }

    /// The raw output and its answers, under an answer cap of `max`.
    fn run_capped(requests: &[u8], workers: usize, max: usize, handler: Handler) -> (Vec<u8>, Vec<Value>) {
        let out = Shared::default();
        serve_with(Cursor::new(requests.to_vec()), out.clone(), workers, max, handler).unwrap();
        let bytes = out.0.lock().unwrap().clone();
        let answers = String::from_utf8(bytes.clone()).unwrap().lines().map(|line| serde_json::from_str(line).unwrap()).collect();
        (bytes, answers)
    }

    /// The review's F1: an answer longer than the cap is not written (the
    /// backend would stop the process for it); a decline is, and the process
    /// serves the next request. A line of exactly the cap, its line end
    /// included, is written as it is.
    #[test]
    fn an_answer_past_the_cap_is_declined_and_the_next_one_is_served() {
        fn handler(_: &mut Observers, req: Request) -> Result<Value, Failure> {
            Ok(json!("x".repeat(req.path.len())))
        }
        let fits = r#"{"id":1,"ok":true,"result":""}"#.len() + 1;
        let max = fits + 100;
        let request = |id: i64, len: usize| format!("{{\"id\":{id},\"op\":\"x\",\"path\":\"{}\"}}\n", "p".repeat(len));
        let requests = [request(1, 100), request(2, 101), request(3, 1)].concat();
        let (bytes, answers) = run_capped(requests.as_bytes(), 1, max, handler);
        let lines: Vec<&[u8]> = bytes.split_inclusive(|b| *b == b'\n').collect();
        assert_eq!(lines[0].len(), max, "exactly the cap: written");
        assert_eq!(by_id(&answers, 1)["result"], "x".repeat(100));
        let declined = by_id(&answers, 2);
        assert_eq!((declined["ok"].clone(), declined["kind"].clone()), (json!(false), json!("unsupported")), "{declined}");
        assert!(lines[1].len() <= max);
        assert_eq!(by_id(&answers, 3)["ok"], true, "the process serves the next request");
    }

    /// The review's L1: a call that wrote a new image says so whatever it
    /// answers, a failure or the decline of an answer past the cap, so the
    /// caller prunes in that call.
    #[test]
    fn a_failed_or_declined_answer_still_says_it_wrote_an_image() {
        fn handler(_: &mut Observers, req: Request) -> Result<Value, Failure> {
            match req.op.as_str() {
                "handed" => Err(Failure { wrote: true, ..Error::declined().into() }),
                "plain" => Err(Error::declined().into()),
                _ => Ok(json!({"events": [], "bag": [], "wrote": true, "pad": "x".repeat(200)})),
            }
        }
        let requests = "{\"id\":1,\"op\":\"handed\"}\n{\"id\":2,\"op\":\"plain\"}\n{\"id\":3,\"op\":\"long\"}\n";
        let (_, answers) = run_capped(requests.as_bytes(), 1, 150, handler);
        assert_eq!((by_id(&answers, 1)["kind"].clone(), by_id(&answers, 1)["wrote"].clone()), (json!("python"), json!(true)));
        assert!(by_id(&answers, 2).get("wrote").is_none(), "said only when it wrote");
        assert_eq!((by_id(&answers, 3)["kind"].clone(), by_id(&answers, 3)["wrote"].clone()), (json!("unsupported"), json!(true)));
    }

    /// The P3 review's finding 1: a call that writes a new image and then
    /// panics says so in the panic's answer, though the observer that held the
    /// flag is replaced; a panic that wrote nothing does not.
    #[test]
    fn a_panicking_call_still_says_it_wrote_an_image() {
        fn handler(observers: &mut Observers, req: Request) -> Result<Value, Failure> {
            let qwen = observer(observers, "qwen")?;
            qwen.set_images(req.images.map(std::path::PathBuf::from));
            let _ = qwen.activity_bag(Path::new(&req.path), &mut Vec::new());
            panic!("a fault after the walk");
        }
        let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let dir = std::env::temp_dir().join(format!("navide-wire-panic-{}-{nanos}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let record = |uuid: &str, parts: Value| {
            json!({"uuid": uuid, "parentUuid": null, "sessionId": "s1", "timestamp": "2026-07-27T10:00:00.000Z", "type": "user",
                   "cwd": "/work", "version": "0.21.0", "message": {"role": "user", "parts": parts}})
        };
        let (with_image, plain) = (dir.join("image.jsonl"), dir.join("plain.jsonl"));
        let image = json!([{"text": "look"}, {"inlineData": {"mimeType": "image/png", "data": "iVBORw0KGgowMDAwMDAwMA=="}}]);
        std::fs::write(&with_image, format!("{}\n", record("u1", image))).unwrap();
        std::fs::write(&plain, format!("{}\n", record("u2", json!([{"text": "go"}])))).unwrap();
        let cache = dir.join("rich-images");
        let request = |id: i64, path: &Path| json!({"id": id, "op": "activity", "vendor": "qwen", "path": path, "images": cache}).to_string() + "\n";
        let answers = quietly(|| run(&(request(1, &with_image) + &request(2, &plain)), 1, handler));
        let _ = std::fs::remove_dir_all(&dir);
        assert_eq!((by_id(&answers, 1)["kind"].clone(), by_id(&answers, 1)["wrote"].clone()), (json!("panic"), json!(true)));
        assert_eq!(by_id(&answers, 2)["kind"], "panic");
        assert!(by_id(&answers, 2).get("wrote").is_none(), "said only when it wrote");
    }

    /// The P3 review's finding 5: the decline is itself within the cap, for
    /// every cap `serve` can run under (`answer_max`) and the longest id a
    /// caller's number can be. Its length grows only with the cap's digits.
    /// The P4 review's finding 1: it says `wrote` from every answer shape that
    /// can say it, under `result` (an answered call) or at the top level (a
    /// handed-over call, a panic).
    #[test]
    fn a_decline_is_within_every_cap_serve_can_run_under() {
        let mut caps = vec![answer_max(Some("0")), answer_max(Some("100")), ANSWER_MAX_BYTES];
        caps.extend((4..8).flat_map(|n| [10usize.pow(n) - 1, 10usize.pow(n)]));
        for max in caps {
            let pad = "x".repeat(max);
            for id in [json!(u64::MAX), json!(i64::MIN), json!(-f64::MAX)] {
                let shapes = [
                    json!({"id": id, "ok": true, "result": {"wrote": true, "pad": pad}}),
                    json!({"id": id, "ok": false, "kind": "python", "error": pad, "wrote": true}),
                    json!({"id": id, "ok": false, "kind": "panic", "at": pad, "error": "panic at", "wrote": true}),
                ];
                for shape in shapes {
                    let line = line_of(&shape, max).unwrap();
                    let decline: Value = serde_json::from_slice(&line).unwrap();
                    assert_eq!((decline["kind"].clone(), decline["wrote"].clone()), (json!("unsupported"), json!(true)), "{max}: {}", shape["kind"]);
                    assert!(line.len() <= max, "a decline of {} bytes under a cap of {max}", line.len());
                }
            }
        }
    }

    #[test]
    fn the_answer_cap_can_only_be_lowered() {
        assert_eq!(answer_max(Some("4096")), 4096);
        assert_eq!(answer_max(Some("0")), ANSWER_FLOOR_BYTES, "not below the floor");
        assert_eq!(answer_max(Some(&(ANSWER_MAX_BYTES + 1).to_string())), ANSWER_MAX_BYTES);
        assert_eq!(answer_max(Some("many")), ANSWER_MAX_BYTES);
        assert_eq!(answer_max(None), ANSWER_MAX_BYTES);
    }

    /// `run` with the panics it provokes on purpose kept off the test output
    /// (their place is still kept for the answer, as `on_panic` keeps it).
    /// The hook is the process's, so two tests must not swap it at once: the
    /// second would save the first's silent hook and leave it in place.
    fn quietly<T>(run: impl FnOnce() -> T) -> T {
        hooked(
            |info| {
                remember_panic(info);
            },
            run,
        )
    }

    /// `run` under the panic hook `hook`, then the previous hook again.
    fn hooked<T>(hook: impl Fn(&std::panic::PanicHookInfo<'_>) + Send + Sync + 'static, run: impl FnOnce() -> T) -> T {
        static SWAP: Mutex<()> = Mutex::new(());
        let _one_at_a_time = SWAP.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let previous = std::panic::take_hook();
        std::panic::set_hook(Box::new(hook));
        let out = run();
        std::panic::set_hook(previous);
        out
    }

    /// The review's F2: what the hook `serve` runs under prints (stderr ends
    /// up in the backend's log) is the place in this crate, and nothing of the
    /// panic's message.
    #[test]
    fn the_panic_hook_prints_the_place_and_never_the_message() {
        const MARKER: &str = "transcript-text-91c2";
        static PRINTED: Mutex<Option<String>> = Mutex::new(None);
        let this_test = std::thread::current().id();
        let caught = hooked(
            // Only this test's panic: another test's may run under the hook too.
            move |info| {
                if std::thread::current().id() == this_test {
                    *PRINTED.lock().unwrap() = Some(panic_line(info));
                }
            },
            || catch_unwind(|| panic!("byte index 3 is not a char boundary; it is inside 'é' of `{MARKER}`")),
        );
        assert!(caught.is_err());
        let printed = PRINTED.lock().unwrap().take().expect("the hook ran");
        assert!(!printed.contains(MARKER), "no payload in {printed:?}");
        let at = printed.strip_prefix("navide-cli-runtime: panic at ").unwrap_or_else(|| panic!("the line: {printed:?}"));
        let (file, line) = at.rsplit_once(':').unwrap_or_else(|| panic!("a place: {at:?}"));
        assert!(file.starts_with("src/") && file.ends_with(".rs"), "a file of this crate: {file:?}");
        assert!(!line.is_empty() && line.bytes().all(|b| b.is_ascii_digit()), "a line number: {line:?}");
    }

    /// `serve` runs under that hook: `main` installs it in the `serve` arm,
    /// before it serves.
    #[test]
    fn main_installs_the_panic_hook_for_serve() {
        let main = include_str!("main.rs");
        let arm = main.split_once("(Some(\"serve\"), None) => {").map(|(_, rest)| rest).expect("main has a serve arm");
        let (before_serving, _) = arm.split_once("wire::serve(").expect("the serve arm serves");
        assert!(before_serving.contains("std::panic::set_hook(Box::new(wire::on_panic));"), "{before_serving}");
    }

    fn by_id(answers: &[Value], id: i64) -> &Value {
        answers.iter().find(|a| a["id"] == id).unwrap_or_else(|| panic!("no answer for {id}"))
    }

    #[test]
    fn a_panicking_request_answers_an_error_and_the_next_one_is_served() {
        fn handler(observers: &mut Observers, req: Request) -> Result<Value, Failure> {
            if req.op == "boom" {
                panic!("declared rule blew up");
            }
            handle(observers, req)
        }
        let answers = quietly(|| run("{\"id\":1,\"op\":\"boom\"}\n{\"id\":2,\"op\":\"ping\"}\nnot json\n", 1, handler));
        assert_eq!(by_id(&answers, 1)["ok"], false);
        assert_eq!(by_id(&answers, 1)["kind"], "panic");
        assert_eq!(by_id(&answers, 2)["ok"], true);
        assert!(answers.iter().any(|a| a["id"].is_null() && a["kind"] == "request"));
    }

    /// The author's point 4: a panic's message can quote a transcript, and the
    /// backend logs the answer, so the answer carries where it happened and
    /// nothing of what it said.
    #[test]
    fn a_panic_answers_its_place_and_never_its_message() {
        const MARKER: &str = "transcript-text-7f3a";
        fn handler(_: &mut Observers, _: Request) -> Result<Value, Failure> {
            panic!("byte index 3 is not a char boundary; it is inside 'é' of `{MARKER}`");
        }
        let answers = quietly(|| run("{\"id\":1,\"op\":\"boom\",\"vendor\":\"qwen\"}\n", 1, handler));
        let answer = by_id(&answers, 1);
        assert_eq!(answer["kind"], "panic");
        assert!(!answer.to_string().contains(MARKER), "no payload in {answer}");
        let at = answer["at"].as_str().unwrap_or_default();
        assert!(at.starts_with("src/wire.rs:"), "the place: {at:?}");
        assert_eq!(answer["error"], format!("panic at {at}"));
    }

    /// A request the process cannot parse is answered under its own id, at
    /// once, and the lines after it are still served (the caller would
    /// otherwise wait out its timeout and kill the process).
    #[test]
    fn a_request_that_cannot_be_parsed_is_answered_under_its_id() {
        fn handler(_: &mut Observers, req: Request) -> Result<Value, Failure> {
            Ok(req.id)
        }
        let mut requests: Vec<u8> = Vec::new();
        // A field of the wrong type.
        requests.extend_from_slice(b"{\"id\":1,\"op\":\"x\",\"checkpoint\":[1]}\n");
        // A path with a lone surrogate escape: not for this parser, for Python's.
        requests.extend_from_slice(b"{\"id\":2,\"op\":\"x\",\"path\":\"/a/\\udcff\"}\n");
        // Bytes that are not UTF-8, which used to end the process.
        requests.extend_from_slice(b"{\"id\":3,\"op\":\"x\",\"path\":\"/a/\xff\"}\n");
        // Not JSON at all: no id to answer under.
        requests.extend_from_slice(b"{{{\n");
        requests.extend_from_slice(b"{\"id\":5,\"op\":\"x\"}\n");
        let answers = run_bytes(&requests, 1, handler);
        assert_eq!((by_id(&answers, 1)["ok"].clone(), by_id(&answers, 1)["kind"].clone()), (json!(false), json!("request")));
        assert_eq!((by_id(&answers, 2)["ok"].clone(), by_id(&answers, 2)["kind"].clone()), (json!(false), json!("python")));
        assert_eq!((by_id(&answers, 3)["ok"].clone(), by_id(&answers, 3)["kind"].clone()), (json!(false), json!("request")));
        assert!(answers.iter().any(|a| a["id"].is_null() && a["kind"] == "request"));
        assert_eq!(by_id(&answers, 5)["ok"], true, "the line after the bad ones is served");
        assert_eq!(answers.len(), 5);
    }

    /// The crate review's Blocker 2: a request line past the read cap is
    /// refused as a bad request, the rest of it is skipped, and the next line
    /// is served. That it is never held whole is measured in
    /// `tests/bounded_reads.rs`.
    #[test]
    fn a_request_line_past_the_read_cap_is_refused_and_the_next_one_is_served() {
        fn handler(_: &mut Observers, req: Request) -> Result<Value, Failure> {
            Ok(req.id)
        }
        let long = std::io::repeat(b'x').take(HELD_MAX_BYTES as u64 + 4096);
        let input = std::io::BufReader::new(long.chain(Cursor::new(b"\n{\"id\":2,\"op\":\"x\"}\n".to_vec())));
        let out = Shared::default();
        serve_with(input, out.clone(), 1, ANSWER_MAX_BYTES, handler).unwrap();
        let bytes = out.0.lock().unwrap().clone();
        let answers: Vec<Value> = String::from_utf8(bytes).unwrap().lines().map(|line| serde_json::from_str(line).unwrap()).collect();
        assert_eq!(answers.len(), 2, "{answers:?}");
        assert_eq!((answers[0]["id"].clone(), answers[0]["kind"].clone()), (Value::Null, json!("request")));
        assert!(answers[0]["error"].as_str().unwrap_or_default().contains("read cap"), "{}", answers[0]);
        assert_eq!(by_id(&answers, 2)["result"], 2, "the next request is served");
    }

    #[test]
    fn observes_says_which_build_answered() {
        let answers = run("{\"id\":1,\"op\":\"observes\"}\n", 1, handle);
        let runtime = &by_id(&answers, 1)["result"][RUNTIME_KEY];
        assert_eq!(runtime["version"], env!("CARGO_PKG_VERSION"));
    }

    /// The handshake (`observes`) lists every CLI whose records are declared,
    /// where files have an identity, and `ping` lists every declared CLI.
    #[test]
    fn the_handshake_lists_every_observed_cli() {
        let answers = run("{\"id\":1,\"op\":\"observes\"}\n{\"id\":2,\"op\":\"ping\"}\n", 1, handle);
        let mut listed: Vec<&str> = by_id(&answers, 1)["result"].as_object().unwrap().keys().map(String::as_str).filter(|key| *key != RUNTIME_KEY).collect();
        listed.sort_unstable();
        let mut observed: Vec<&str> = AnyObserver::all().iter().map(AnyObserver::key).collect();
        observed.sort_unstable();
        assert!(!observed.is_empty());
        assert_eq!(listed, if HAS_FILE_IDENTITY { observed } else { Vec::new() });
        assert_eq!(by_id(&answers, 2)["result"]["vendors"], json!(KEYS));
    }

    /// What an observer remembers between calls (where a walk stopped) is
    /// lost only to a panic in a request for its own CLI: one in a request
    /// for no declared CLI replaces no observer.
    #[test]
    fn a_panic_costs_only_its_own_clis_reader_memory() {
        fn handler(observers: &mut Observers, req: Request) -> Result<Value, Failure> {
            match req.op.as_str() {
                "boom" => panic!("declared rule blew up"),
                "remembers" => Ok(json!(observer(observers, "qwen")?.remembers())),
                _ => handle(observers, req),
            }
        }
        let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let dir = std::env::temp_dir().join(format!("navide-wire-memory-{}-{nanos}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let chat = dir.join("chat.jsonl");
        let record = json!({"uuid": "u1", "parentUuid": null, "sessionId": "s1", "timestamp": "2026-07-27T10:00:00.000Z", "type": "user",
                            "cwd": "/work", "version": "0.21.0", "message": {"role": "user", "parts": [{"text": "go"}]}});
        std::fs::write(&chat, format!("{record}\n")).unwrap();
        let walk = |id: i64| json!({"id": id, "op": "activity", "vendor": "qwen", "path": chat}).to_string();
        let requests = [
            walk(1),
            "{\"id\":2,\"op\":\"boom\",\"vendor\":\"none\"}".to_owned(),
            "{\"id\":3,\"op\":\"remembers\"}".to_owned(),
            "{\"id\":4,\"op\":\"boom\",\"vendor\":\"qwen\"}".to_owned(),
            "{\"id\":5,\"op\":\"remembers\"}".to_owned(),
        ]
        .map(|line| line + "\n")
        .concat();
        let answers = quietly(|| run(&requests, 1, handler));
        let _ = std::fs::remove_dir_all(&dir);
        assert_eq!(by_id(&answers, 1)["ok"], true, "{}", by_id(&answers, 1));
        assert_eq!((by_id(&answers, 2)["kind"].clone(), by_id(&answers, 4)["kind"].clone()), (json!("panic"), json!("panic")));
        assert_eq!(by_id(&answers, 3)["result"], true, "a panic for no declared CLI keeps the observer");
        assert_eq!(by_id(&answers, 5)["result"], false, "a panic for the CLI replaces its observer");
    }

    #[test]
    fn a_slow_read_does_not_hold_up_another_file() {
        // Two lanes: the slow request is still running when the fast one answers.
        fn handler(_: &mut Observers, req: Request) -> Result<Value, Failure> {
            if req.path == "slow" {
                std::thread::sleep(std::time::Duration::from_millis(300));
            }
            Ok(json!(req.path))
        }
        let slow = Request { id: json!(1), op: "x".into(), vendor: "v".into(), path: "slow".into(), ..empty() };
        let slow_lane = lane(&slow, 2);
        let fast_path = (0..64).map(|n| format!("fast-{n}")).find(|p| lane(&Request { path: p.clone(), vendor: "v".into(), ..empty() }, 2) != slow_lane).unwrap();
        let requests = format!("{{\"id\":1,\"op\":\"x\",\"vendor\":\"v\",\"path\":\"slow\"}}\n{{\"id\":2,\"op\":\"x\",\"vendor\":\"v\",\"path\":\"{fast_path}\"}}\n");
        let answers = run(&requests, 2, handler);
        let order: Vec<i64> = answers.iter().map(|a| a["id"].as_i64().unwrap()).collect();
        assert_eq!(order, [2, 1], "the fast file's answer is written first");
    }

    #[test]
    fn one_files_requests_are_answered_in_order() {
        fn handler(_: &mut Observers, req: Request) -> Result<Value, Failure> {
            Ok(req.id)
        }
        let requests: String = (0..50).map(|n| format!("{{\"id\":{n},\"op\":\"x\",\"vendor\":\"v\",\"path\":\"same\"}}\n")).collect();
        let order: Vec<i64> = run(&requests, 4, handler).iter().map(|a| a["id"].as_i64().unwrap()).collect();
        assert_eq!(order, (0..50).collect::<Vec<_>>());
    }

    fn empty() -> Request {
        serde_json::from_str("{\"op\":\"\"}").unwrap()
    }
}
