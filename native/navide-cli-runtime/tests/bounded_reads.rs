//! The author's point 5 on #891: a read never holds a transcript's unread
//! tail, or the whole transcript, in memory at once. Every file read hands
//! one line at a time to what folds it, so the peak is one line plus the
//! fold's state, whatever the file's size.
//!
//! Measured with a counting allocator (this test binary's own): the most
//! bytes live at once during each call, above what was live before it. The
//! count is the whole process's, so the tests here take turns.
use navide_cli_runtime::observe::{ActivityState, Observer, HELD_MAX_BYTES};
use navide_cli_runtime::vendors::qwen;
use navide_cli_runtime::wire;
use serde_json::{Map, Value};
use std::alloc::{GlobalAlloc, Layout, System};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};

static ONE_AT_A_TIME: Mutex<()> = Mutex::new(());

fn alone() -> MutexGuard<'static, ()> {
    ONE_AT_A_TIME.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

struct Counting;

static LIVE: AtomicUsize = AtomicUsize::new(0);
static PEAK: AtomicUsize = AtomicUsize::new(0);

fn grew(by: usize) {
    let now = LIVE.fetch_add(by, Ordering::Relaxed) + by;
    PEAK.fetch_max(now, Ordering::Relaxed);
}

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let block = unsafe { System.alloc(layout) };
        if !block.is_null() {
            grew(layout.size());
        }
        block
    }

    unsafe fn dealloc(&self, block: *mut u8, layout: Layout) {
        unsafe { System.dealloc(block, layout) };
        LIVE.fetch_sub(layout.size(), Ordering::Relaxed);
    }

    unsafe fn realloc(&self, block: *mut u8, layout: Layout, size: usize) -> *mut u8 {
        let moved = unsafe { System.realloc(block, layout, size) };
        if !moved.is_null() {
            if size > layout.size() {
                grew(size - layout.size());
            } else {
                LIVE.fetch_sub(layout.size() - size, Ordering::Relaxed);
            }
        }
        moved
    }
}

#[global_allocator]
static ALLOCATOR: Counting = Counting;

/// The most bytes `call` had live at once, above what was live before it.
fn peak_of<T>(call: impl FnOnce() -> T) -> (usize, T) {
    let before = LIVE.load(Ordering::Relaxed);
    PEAK.store(before, Ordering::Relaxed);
    let out = call();
    (PEAK.load(Ordering::Relaxed).saturating_sub(before), out)
}

struct Dir(PathBuf);

impl Drop for Dir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn dir() -> Dir {
    let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
    let dir = std::env::temp_dir().join(format!("navide-cli-runtime-bounded-{}-{nanos}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    Dir(dir)
}

/// `lines` lines of about 1 KiB each, every one made by `line`.
fn write_lines(path: &Path, lines: usize, line: impl Fn(usize) -> String) -> u64 {
    let mut out = std::io::BufWriter::new(std::fs::File::create(path).unwrap());
    for n in 0..lines {
        writeln!(out, "{}", line(n)).unwrap();
    }
    out.flush().unwrap();
    std::fs::metadata(path).unwrap().len()
}

const MIB: usize = 1 << 20;
/// 64 MiB of 1 KiB lines.
const LINES: usize = 64 * 1024;
/// What a call may hold at once while it reads such a file: far below the
/// file, far above one line and the read buffer.
const BOUND: usize = 4 * MIB;

#[test]
fn a_large_file_is_read_a_line_at_a_time() {
    let _alone = alone();
    let dir = dir();
    let pad = "x".repeat(1000);
    // A Qwen Code chat none of whose records is usage, activity or a turn,
    // so every answer is empty and what is measured is the reading.
    let transcript = dir.0.join("0f0e0d0c-0b0a-4908-8706-050403020100.jsonl");
    let size = write_lines(&transcript, LINES, |n| format!(r#"{{"type":"progress","n":{n},"pad":"{pad}"}}"#));
    assert!(size > 60 * MIB as u64);

    let mut qwen = Observer::<qwen::V>::new().unwrap();
    let mut peaks = Vec::new();
    let mut measure = |what: &'static str, peak: usize| {
        eprintln!("{what}: peak {:.2} MiB over a {:.0} MiB file", peak as f64 / MIB as f64, size as f64 / MIB as f64);
        peaks.push((what, peak));
    };

    let (peak, read) = peak_of(|| qwen.usage(&transcript, &Map::new()));
    let read = read.unwrap();
    assert!(read.events.is_empty());
    assert_eq!(read.checkpoint["offset"], size, "the whole tail was read");
    measure("usage tail (jsonl)", peak);

    let mut state = ActivityState::default();
    let (peak, events) = peak_of(|| qwen.activity(&transcript, &mut state));
    assert!(events.unwrap().is_empty());
    assert_eq!(state.hw, LINES, "every line was walked");
    measure("activity line walk (jsonl)", peak);

    let (peak, turns) = peak_of(|| qwen.turns(&transcript, ""));
    assert!(turns.unwrap().is_empty());
    measure("inferred turns, whole-file usage pass and walk (jsonl)", peak);

    let over: Vec<_> = peaks.iter().filter(|(_, peak)| *peak > BOUND).collect();
    assert!(over.is_empty(), "held more than {} MiB at once: {over:?}", BOUND / MIB);
}

/// What the process wrote, read back after `serve_with` has finished.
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

/// A request line is bounded as a transcript line is: one of four times the
/// cap (streamed, never built here) is read at most one byte past the cap,
/// then refused, its rest skipped, and the next line served. The line is
/// all spaces, so the refusal also shows the cap is checked before the
/// blank-line skip.
#[test]
fn a_request_line_past_the_cap_is_never_held_whole() {
    let _alone = alone();
    let long = std::io::repeat(b' ').take(4 * HELD_MAX_BYTES as u64);
    let input = std::io::BufReader::new(long.chain(&b"\n{\"id\":2,\"op\":\"ping\"}\n"[..]));
    let out = Shared::default();
    let (peak, served) = peak_of(|| wire::serve_with(input, out.clone(), 1, wire::ANSWER_MAX_BYTES, wire::handle));
    served.unwrap();
    // The line read up to the cap and one byte: a `Vec` that doubles holds at
    // most twice that. Reading the whole line would hold four times the cap.
    let bound = 3 * HELD_MAX_BYTES;
    eprintln!("request line: peak {:.2} MiB over a {} MiB line", peak as f64 / MIB as f64, 4 * HELD_MAX_BYTES / MIB);
    assert!(peak < bound, "held {peak} bytes at once, more than {bound}");
    let bytes = out.0.lock().unwrap().clone();
    let answers: Vec<Value> = String::from_utf8(bytes).unwrap().lines().map(|line| serde_json::from_str(line).unwrap()).collect();
    assert_eq!(answers.len(), 2, "{answers:?}");
    assert_eq!((answers[0]["id"].clone(), answers[0]["kind"].clone()), (Value::Null, Value::from("request")), "{}", answers[0]);
    assert_eq!((answers[1]["id"].clone(), answers[1]["ok"].clone()), (Value::from(2), Value::from(true)), "{}", answers[1]);
}
