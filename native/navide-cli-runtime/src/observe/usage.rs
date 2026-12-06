//! Token usage in main's checkpoint shapes: what every backend shares (the
//! rules, the event) and the file mode — one event per usage record
//! (deduplicated through a bounded key window).
use super::activity::{self, At};
use super::file::Tail;
use super::{Error, File, UsageEvent, UsageRead};
use crate::decl::{FileMode, FileUsage, Reading, Restore, SlotKey, UsageRule, Vendor};
use crate::expr::{self, py_int, py_str_opt, Scope, Slots};
use serde_json::{Map, Value};
use std::collections::{HashSet, VecDeque};

pub(crate) fn scope<'a, V: Vendor>(record: &'a Value, at: At, slots: &'a Slots<V>) -> Scope<'a, V> {
    Scope { offset: at.end, ..Scope::of(record, slots) }
}

/// The first rule whose `when` holds: its slot effects run, and its reading
/// (when it has one) is returned.
pub(crate) fn apply_rules<V: Vendor>(
    file: &File<'_, V>,
    rules: &'static [UsageRule<V>],
    record: &Value,
    at: At,
    slots: &mut Slots<V>,
) -> Option<&'static Reading<V>> {
    let rule = rules.iter().find(|r| expr::pred(&r.when, &scope(record, at, slots)))?;
    super::trace::matched(rule);
    if !rule.effects.is_empty() {
        activity::slot_effects(file, rule.effects, record, at, slots);
    }
    rule.reading.as_ref()
}

pub(crate) fn event<V: Vendor>(
    file: &File<'_, V>,
    reading: &Reading<V>,
    s: &Scope<V>,
    (input, output): (i64, i64),
    key: String,
    checkpoint: Map<String, Value>,
) -> UsageEvent {
    UsageEvent {
        vendor: file.vendor().to_owned(),
        input_tokens: input,
        output_tokens: output,
        cwd: expr::text(&reading.cwd, s),
        session_id: expr::text(&reading.session_id, s),
        file_path: file.path_text(),
        dedup_key: key,
        timestamp: expr::text(&reading.timestamp, s),
        model: expr::text(&reading.model, s),
        checkpoint,
        raw: Map::new(),
        cache_read_tokens: expr::num(&reading.cache_read, s).unwrap_or(0),
        cache_creation_tokens: expr::num(&reading.cache_creation, s).unwrap_or(0),
        cli_version: expr::text(&reading.cli_version, s),
    }
}

/// The input and output of a reading (`None`: no reading on this record).
pub(crate) fn counts<V: Vendor>(reading: &Reading<V>, s: &Scope<V>) -> Option<(i64, i64)> {
    Some((expr::num(&reading.input, s)?, expr::num(&reading.output, s)?))
}

fn persist_into<V: Vendor>(spec: &FileUsage<V>, slots: &Slots<V>, checkpoint: &mut Map<String, Value>) {
    for slot in spec.persist {
        let value = slots.get(*slot);
        let value = if spec.flags.contains(slot) { Value::Bool(!value.is_empty()) } else { value.into() };
        checkpoint.insert(slot.name().to_owned(), value);
    }
}

/// A file's usage after `checkpoint`; `tail` reads the records past it.
pub(crate) fn from_file<V: Vendor>(
    file: &File<'_, V>,
    spec: &'static FileUsage<V>,
    checkpoint: &Map<String, Value>,
    full: bool,
    tail: impl FnOnce(&Map<String, Value>) -> Result<Tail, Error>,
) -> Result<UsageRead, Error> {
    let mut slots = file.slots(spec.slots)?;
    let tail = tail(checkpoint)?;
    let restore = match spec.restore {
        Restore::UnlessRotated => !tail.rotated,
    };
    if restore {
        for slot in spec.persist {
            let value = match checkpoint.get(slot.name()) {
                Some(v) if spec.flags.contains(slot) => if expr::truthy(v) { "1".to_owned() } else { String::new() },
                other => py_str_opt(other),
            };
            if !value.is_empty() {
                slots.set(*slot, value);
            }
        }
    }
    match spec.mode {
        FileMode::PerRecord { window, keep_on_rotation, credited } => {
            per_record(file, spec, slots, checkpoint, tail, Window { size: window, keep_on_rotation, credited: credited && !full }, full)
        }
    }
}

struct Window {
    size: usize,
    keep_on_rotation: bool,
    credited: bool,
}

fn per_record<V: Vendor>(
    file: &File<'_, V>,
    spec: &'static FileUsage<V>,
    mut slots: Slots<V>,
    checkpoint: &Map<String, Value>,
    tail: Tail,
    window: Window,
    full: bool,
) -> Result<UsageRead, Error> {
    let Window { size, keep_on_rotation, credited } = window;
    let mut recent: VecDeque<String> = if tail.rotated && !keep_on_rotation {
        VecDeque::new()
    } else {
        let kept: Vec<String> = checkpoint
            .get("recent_keys")
            .and_then(Value::as_array)
            .map(|keys| keys.iter().map(python_str).collect())
            .unwrap_or_default();
        kept[kept.len().saturating_sub(size)..].iter().cloned().collect()
    };
    let mut all_seen: HashSet<String> = HashSet::new();
    let prior_raw = checkpoint.get("credited_count").filter(|v| !v.is_null());
    let prior = py_int(prior_raw);
    let mut skip_remaining = if tail.rotated { prior } else { 0 };
    let mut credited_count = if tail.rotated { 0 } else { prior };
    let legacy_reread = tail.rotated && prior_raw.is_none();
    let mut events = Vec::new();
    let remember = |recent: &mut VecDeque<String>, key: &str| {
        recent.push_back(key.to_owned());
        while recent.len() > size {
            recent.pop_front();
        }
    };
    // Each event's own checkpoint fields, in the order they go onto the final
    // checkpoint once the tail is read (main's `parse_incremental` does the
    // same: the final fields are known only then).
    let mut own: Vec<Map<String, Value>> = Vec::new();
    let mut next = tail.each(|end, record| {
        let Some(record) = record else { return };
        let at = At::line(0, end);
        let Some(reading) = apply_rules(file, spec.rules, record, at, &mut slots) else { return };
        let s = scope(record, at, &slots);
        let key = expr::text(&reading.key, &s);
        if (reading.key_required && key.is_empty()) || (!reading.key_invalid.is_empty() && key == reading.key_invalid) {
            return;
        }
        let Some((input, output)) = counts(reading, &s) else { return };
        if input == 0 && output == 0 {
            return;
        }
        if full {
            if !all_seen.insert(key.clone()) {
                return;
            }
        } else {
            if credited && (legacy_reread || skip_remaining > 0) {
                skip_remaining = (skip_remaining - 1).max(0);
                credited_count += 1;
                remember(&mut recent, &key);
                return;
            }
            if size > 0 && recent.contains(&key) {
                return;
            }
            if credited {
                credited_count += 1;
            }
            if size > 0 {
                remember(&mut recent, &key);
            }
        }
        let mut cp = Map::new();
        cp.insert("offset".into(), end.into());
        if size > 0 {
            cp.insert("recent_keys".into(), recent.iter().cloned().collect::<Vec<_>>().into());
        }
        persist_into(spec, &slots, &mut cp);
        if credited {
            cp.insert("credited_count".into(), credited_count.into());
        }
        own.push(cp);
        events.push(event(file, reading, &s, (input, output), key, Map::new()));
    })?;
    // What every event's checkpoint starts from. The window the previous
    // checkpoint carried is each event's own, so it is not copied once per
    // event just to be replaced.
    let mut base = next.clone();
    if size > 0 {
        base.shift_remove("recent_keys");
    }
    for (event, own) in events.iter_mut().zip(own) {
        let mut cp = base.clone();
        cp.extend(own);
        event.checkpoint = cp;
    }
    if size > 0 {
        next.insert("recent_keys".into(), recent.into_iter().collect::<Vec<_>>().into());
    }
    persist_into(spec, &slots, &mut next);
    if credited {
        next.insert("credited_count".into(), credited_count.into());
    }
    Ok(UsageRead { events, checkpoint: next })
}

/// Python `str(k)` of a JSON value read back from a checkpoint.
fn python_str(value: &Value) -> String {
    match value {
        Value::String(s) => s.clone(),
        Value::Null => "None".to_owned(),
        other => expr::py_str(other),
    }
}

