//! Evaluation of the declaration's record-access language (`Pred`, `Text`,
//! `Num`) over one JSON record. Semantics follow the Python readers exactly
//! where they matter: `str(x or "")`, `max(0, int(x))`, `str.strip()`.
//! Generic over the vendor, so each CLI gets its own compiled evaluator and
//! its `Ext` values are direct calls.
use crate::decl::{Num, Pred, SlotKey, StrTest, Text, Vendor};
use crate::pyjson::float_repr;
use serde_json::Value;
use std::cell::Cell;
use std::marker::PhantomData;

/// A file's slot values, indexed by the vendor's typed handles.
pub struct Slots<V: Vendor> {
    values: Vec<String>,
    vendor: PhantomData<fn() -> V>,
}

impl<V: Vendor> Default for Slots<V> {
    fn default() -> Self {
        Slots { values: vec![String::new(); V::Slot::ALL.len()], vendor: PhantomData }
    }
}

impl<V: Vendor> Slots<V> {
    pub fn get(&self, slot: V::Slot) -> &str {
        &self.values[slot.index()]
    }

    /// An optional slot (the event's cwd or session id): "" when the CLI has none.
    pub fn of(&self, slot: Option<V::Slot>) -> &str {
        slot.map_or("", |s| self.get(s))
    }

    pub fn set(&mut self, slot: V::Slot, value: String) {
        self.values[slot.index()] = value;
    }

    pub fn is_set(&self, slot: V::Slot) -> bool {
        !self.get(slot).is_empty()
    }
}

/// Everything an expression can see: the record, the slots, and the facts
/// of the walk it is in.
pub struct Scope<'a, V: Vendor> {
    pub record: &'a Value,
    pub line: usize,
    pub offset: u64,
    pub slots: &'a Slots<V>,
    /// The inferred-turn tracker's turn was cancelled.
    pub cancelled: bool,
    /// The key of the map entry being iterated (turn calls over a map).
    pub entry_key: &'a str,
    /// The walk's clock (seconds since the epoch) and the events it has
    /// emitted so far; 0 outside an activity walk.
    pub now: f64,
    pub emitted: usize,
    /// False only for a line a replay walk already walked.
    pub fresh: bool,
    /// The line walk started past the file's first line.
    pub resumed: bool,
    /// `Text::TotalIn` / `TotalOut`.
    pub totals: (i64, i64),
}

impl<'a, V: Vendor> Scope<'a, V> {
    /// A record seen outside any walk: no clock, no walk facts.
    pub fn of(record: &'a Value, slots: &'a Slots<V>) -> Scope<'a, V> {
        Scope { record, line: 0, offset: 0, slots, cancelled: false, entry_key: "", now: 0.0, emitted: 0, fresh: true, resumed: false, totals: (0, 0) }
    }

    pub fn with_record<'b>(&'b self, record: &'b Value) -> Scope<'b, V> {
        Scope { record, ..*self }
    }

    pub fn get(&self, path: &[&str]) -> Option<&'a Value> {
        get(self.record, path)
    }
}

pub fn get<'v>(value: &'v Value, path: &[&str]) -> Option<&'v Value> {
    let mut node = value;
    for key in path {
        node = node.as_object()?.get(*key)?;
    }
    Some(node)
}

/// Python truthiness.
pub fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

thread_local! {
    /// Set when a read met a value this crate would show otherwise than main
    /// (`decline`). Each observer call clears it first and, if it is set at
    /// the end, hands the whole call over as `Error::PythonReads`: the one
    /// hand-over a record only Python parses takes too. A request runs on
    /// one worker thread from start to end, so the flag is that call's.
    static DECLINED: Cell<bool> = const { Cell::new(false) };
}

/// The call in progress is one Python must answer: a value it reads would be
/// shown otherwise than main shows it.
pub(crate) fn decline() {
    DECLINED.with(|declined| declined.set(true));
}

/// Whether the call in progress declined, and clear it.
pub(crate) fn take_declined() -> bool {
    DECLINED.with(|declined| declined.replace(false))
}

/// Python `str(value or "")`. A float is its `repr`. A non-empty dict or
/// list is Python's `repr` too (`{'a': 1}`), which this crate does not
/// write: the call declines, and the "" returned is never shown.
pub fn py_str(value: &Value) -> String {
    if !truthy(value) {
        return String::new();
    }
    match value {
        Value::String(s) => s.clone(),
        Value::Bool(_) => "True".to_owned(),
        Value::Number(n) => match (n.as_i64(), n.as_u64()) {
            (Some(i), _) => i.to_string(),
            (_, Some(u)) => u.to_string(),
            _ => float_repr(n.as_f64().unwrap_or(0.0)),
        },
        Value::Array(_) | Value::Object(_) => {
            decline();
            String::new()
        }
        Value::Null => String::new(),
    }
}

pub fn py_str_opt(value: Option<&Value>) -> String {
    value.map(py_str).unwrap_or_default()
}

/// Python `int(value)`, `None` where it raises. Where Python's answer is an
/// `int` beyond `i64` (a `u64`, a float at or past 2**63, a long digit
/// string), or a text holds a character outside ASCII (Python reads every
/// Unicode decimal digit, `int("١٢")` is 12), the call declines.
pub fn py_int_raw(value: &Value) -> Option<i64> {
    match value {
        Value::Bool(b) => Some(*b as i64),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                return Some(i);
            }
            if n.is_u64() {
                decline();
                return None;
            }
            let truncated = n.as_f64()?.trunc();
            if (-9_223_372_036_854_775_808.0..9_223_372_036_854_775_808.0).contains(&truncated) {
                Some(truncated as i64)
            } else {
                decline();
                None
            }
        }
        Value::String(s) => py_int_text(number_strip(s)),
        _ => None,
    }
}

/// What `int()` and `float()` strip from a text: Python's whitespace but the
/// ASCII separators `\x1c`..`\x1f`, which `str.strip()` removes and they
/// do not (`int("\x1c7")` raises).
fn number_strip(s: &str) -> &str {
    s.trim_matches(|c| py_space(c) && !('\x1c'..='\x1f').contains(&c))
}

/// `int(text)` of a stripped text: a sign, then digits with single
/// underscores between them (`1_000`; not `_1`, `1_` or `1__0`).
fn py_int_text(text: &str) -> Option<i64> {
    if !text.is_ascii() {
        decline();
        return None;
    }
    let digits = text.strip_prefix(['+', '-']).unwrap_or(text);
    let grouped = !digits.is_empty()
        && digits.bytes().all(|b| b.is_ascii_digit() || b == b'_')
        && !digits.starts_with('_')
        && !digits.ends_with('_')
        && !digits.contains("__");
    if !grouped {
        return None;
    }
    match text.replace('_', "").parse::<i64>() {
        Ok(n) => Some(n),
        Err(_) => {
            decline();
            None
        }
    }
}

/// Python `max(0, int(value))`, 0 where `int` raises.
pub fn py_int(value: Option<&Value>) -> i64 {
    value.and_then(py_int_raw).unwrap_or(0).max(0)
}

/// Python's `str.isspace()` (and `\s`).
pub fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}

/// Python `str.strip()`.
pub fn py_strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

pub fn cap(text: &str, max: usize) -> String {
    let count = text.chars().count();
    if count <= max {
        return text.to_owned();
    }
    let half = max / 2;
    let head: String = text.chars().take(half).collect();
    let tail: String = text.chars().skip(count - half).collect();
    format!("{head}\n…\n{tail}")
}

pub const USER_PROMPT_MAX_CHARS: usize = 500;

/// `log_readers.base.user_prompt_text`.
pub fn user_prompt(raw: &str) -> String {
    let text = py_strip(raw);
    if text.is_empty() || text.starts_with('<') {
        return String::new();
    }
    text.chars().take(USER_PROMPT_MAX_CHARS).collect()
}

pub const FULL_PROMPT_MAX_CHARS: usize = 16000;

/// The `PromptText.full` of a text that is a `UserPrompt` (possibly chosen
/// through `If` / `FirstOf`); "" for any other text.
pub fn prompt_full<V: Vendor>(t: &Text<V>, s: &Scope<V>) -> String {
    match t {
        Text::UserPrompt(inner) => user_prompt_full(&text(inner, s)),
        Text::If(p, inner) if pred(p, s) => prompt_full(inner, s),
        Text::FirstOf(items) => items.iter().find(|i| !text(i, s).is_empty()).map(|i| prompt_full(i, s)).unwrap_or_default(),
        _ => String::new(),
    }
}

/// `PromptText.full`: the same prompt, capped for the chat mirror instead.
pub fn user_prompt_full(raw: &str) -> String {
    let text = py_strip(raw);
    if text.is_empty() || text.starts_with('<') {
        return String::new();
    }
    text.chars().take(FULL_PROMPT_MAX_CHARS).collect()
}

/// `log_readers.base.join_text_blocks`.
pub fn join_blocks(content: Option<&Value>, block_type: &str) -> String {
    match content {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Array(blocks)) => blocks
            .iter()
            .filter(|b| b.get("type").and_then(Value::as_str) == Some(block_type))
            .map(|b| py_str_opt(b.get("text")))
            .filter(|t| !t.is_empty())
            .collect::<Vec<_>>()
            .join("\n"),
        _ => String::new(),
    }
}

/// Values of `<tag>…</tag>` occurrences: non-empty, without a `<` inside.
pub fn tag_values(text: &str, tag: &str, first_only: bool) -> Vec<String> {
    let open = format!("<{tag}>");
    let close = format!("</{tag}>");
    let mut out = Vec::new();
    let mut from = 0;
    while let Some(found) = text[from..].find(&open) {
        let start = from + found + open.len();
        let len = text[start..].find('<').unwrap_or(text.len() - start);
        if len > 0 && text[start + len..].starts_with(&close) {
            out.push(text[start..start + len].to_owned());
            if first_only {
                break;
            }
            from = start + len + close.len();
        } else {
            from += found + 1;
        }
    }
    out
}

fn str_test(value: &str, test: StrTest) -> bool {
    match test {
        StrTest::Eq(s) => value == s,
        StrTest::In(set) => set.contains(&value),
        StrTest::StartsWith(s) => value.starts_with(s),
        StrTest::Contains(s) => value.contains(s),
        StrTest::NonEmpty => !value.is_empty(),
    }
}

pub fn pred<V: Vendor>(p: &Pred<V>, s: &Scope<V>) -> bool {
    match p {
        Pred::True => true,
        Pred::Eq(path, lit) => get(s.record, path).and_then(Value::as_str) == Some(*lit),
        Pred::In(path, set) => get(s.record, path).and_then(Value::as_str).is_some_and(|v| set.contains(&v)),
        Pred::Has(path) => get(s.record, path).is_some(),
        Pred::Truthy(path) => get(s.record, path).is_some_and(truthy),
        Pred::IsObject(path) => get(s.record, path).is_some_and(Value::is_object),
        Pred::IsList(path) => get(s.record, path).is_some_and(Value::is_array),
        Pred::IsString(path) => get(s.record, path).is_some_and(Value::is_string),
        Pred::Text(t, test) => str_test(&text(t, s), *test),
        Pred::AnyItem(path, inner) => get(s.record, path)
            .and_then(Value::as_array)
            .is_some_and(|items| items.iter().any(|item| pred(inner, &s.with_record(item)))),
        Pred::SlotSet(slot) => s.slots.is_set(*slot),
        Pred::All(ps) => ps.iter().all(|p| pred(p, s)),
        Pred::Any(ps) => ps.iter().any(|p| pred(p, s)),
        Pred::Not(p) => !pred(p, s),
        Pred::Ext(ext) => V::pred(*ext, s),
    }
}

pub fn text<V: Vendor>(t: &Text<V>, s: &Scope<V>) -> String {
    match t {
        Text::Lit(l) => (*l).to_owned(),
        Text::Py(path) => py_str_opt(get(s.record, path)),
        Text::Str(path) => get(s.record, path).and_then(Value::as_str).unwrap_or_default().to_owned(),
        Text::Slot(slot) => s.slots.get(*slot).to_owned(),
        Text::FirstOf(options) => options.iter().map(|o| text(o, s)).find(|v| !v.is_empty()).unwrap_or_default(),
        Text::Concat(parts) => parts.iter().map(|p| text(p, s)).collect(),
        Text::Blocks(path, kind) => join_blocks(get(s.record, path), kind),
        Text::Join { list, filter, item, sep, keep_empty } => get(s.record, list)
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter_map(|element| {
                        let scope = s.with_record(element);
                        pred(filter, &scope).then(|| text(item, &scope))
                    })
                    .filter(|v| *keep_empty || !v.is_empty())
                    .collect::<Vec<_>>()
                    .join(sep)
            })
            .unwrap_or_default(),
        Text::TagValues(inner, tag) => tag_values(&text(inner, s), tag, false).join("\n"),
        Text::UserPrompt(inner) => user_prompt(&text(inner, s)),
        Text::Strip(inner) => py_strip(&text(inner, s)).to_owned(),
        Text::Cap(inner, max) => cap(&text(inner, s), *max),
        Text::If(p, inner) => if pred(p, s) { text(inner, s) } else { String::new() },
        Text::Num(n) => num(n, s).map(|v| v.to_string()).unwrap_or_default(),
        Text::Line => s.line.to_string(),
        Text::Offset => s.offset.to_string(),
        Text::TotalIn => s.totals.0.to_string(),
        Text::TotalOut => s.totals.1.to_string(),
        Text::Ext(ext) => V::text(*ext, s),
    }
}

/// `None` is "this record carries no reading".
pub fn num<V: Vendor>(n: &Num<V>, s: &Scope<V>) -> Option<i64> {
    match n {
        Num::Zero => Some(0),
        Num::Of(path) => Some(py_int(get(s.record, path))),
        // A sum past `i64` is Python's exact `int`: the call declines.
        Num::Sum(parts) => parts.iter().try_fold(0i64, |acc, p| {
            Some(acc.checked_add(num(p, s)?).unwrap_or_else(|| {
                decline();
                i64::MAX
            }))
        }),
        Num::Ext(ext) => V::num(*ext, s),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn python_scalar_semantics() {
        assert_eq!(py_str(&json!(0)), "");
        assert_eq!(py_str(&json!(5)), "5");
        assert_eq!(py_str(&json!(true)), "True");
        assert_eq!(py_str(&json!(2.0)), "2.0");
        assert_eq!(py_int(Some(&json!(" 12 "))), 12);
        assert_eq!(py_int(Some(&json!(-3))), 0);
        assert_eq!(py_int(Some(&json!(3.9))), 3);
        assert_eq!(py_int(Some(&json!("1.5"))), 0);
        assert_eq!(py_int(Some(&json!(null))), 0);
        assert_eq!(py_strip("\u{1c} a \n"), "a");
    }

    /// `str(value or "")` as Python wrote it for each case of
    /// `tests/json_dialect.json` that this crate reads (`null`: the `repr`
    /// of a dict or a list, which declines the call instead).
    #[test]
    fn str_shows_what_python_shows_or_declines() {
        let cases: Vec<Value> = serde_json::from_str(include_str!("../tests/json_dialect.json")).unwrap();
        let mut checked = 0;
        for case in cases.iter().filter(|case| case.get("str").is_some()) {
            let text = case["text"].as_str().unwrap();
            let crate::pyjson::Parsed::Value(value) = crate::pyjson::parse(text) else { panic!("{text}: not read") };
            take_declined();
            let shown = py_str(&value);
            match case["str"].as_str() {
                Some(python) => assert!(shown == python && !take_declined(), "{text}: {shown:?}, Python {python:?}"),
                None => assert!(take_declined(), "{text}: shown as {shown:?} where Python writes a repr"),
            }
            checked += 1;
        }
        assert!(checked > 30);
    }

    /// `tests/python_text_cases.json`, recorded from Python by
    /// `backend/tests/test_cli_runtime_json.py`.
    fn text_cases() -> Value {
        serde_json::from_str(include_str!("../tests/python_text_cases.json")).unwrap()
    }

    #[test]
    fn strip_removes_what_python_calls_whitespace() {
        let cases = text_cases();
        let python: std::collections::HashSet<u32> = cases["isspace"].as_array().unwrap().iter().map(|c| c.as_u64().unwrap() as u32).collect();
        let wrong: Vec<u32> = (0..=0x10FFFF).filter_map(char::from_u32).filter(|c| py_space(*c) != python.contains(&(*c as u32))).map(|c| c as u32).collect();
        assert!(wrong.is_empty(), "{wrong:x?}");
    }

    /// `int(text)` as Python answered it, or a decline exactly where this
    /// crate cannot give Python's answer.
    #[test]
    fn int_of_a_text_is_pythons_or_declines() {
        let cases = text_cases();
        let mut wrong = Vec::new();
        for case in cases["numbers"].as_array().unwrap() {
            let text = case["text"].as_str().unwrap();
            let value = Value::String(text.to_owned());
            let foreign = !number_strip(text).is_ascii();

            take_declined();
            let int = py_int_raw(&value);
            let declined = take_declined();
            let python = &case["int"];
            let beyond = python.is_number() && python.as_i64().is_none();
            if declined != (foreign || beyond) || (!declined && int != python.as_i64()) {
                wrong.push(format!("int({text:?}): {int:?} (declined: {declined}), Python {python}"));
            }
        }
        assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    }

    /// Numbers whose Python `int()` is past `i64`, and a sum past it, decline.
    #[test]
    fn an_int_past_i64_declines() {
        take_declined();
        assert_eq!(py_int_raw(&json!(9_223_372_036_854_775_807i64)), Some(i64::MAX));
        assert_eq!(py_int_raw(&json!(-9.2e18)), Some(-9_200_000_000_000_000_000));
        assert!(!take_declined());
        for big in [json!(9_223_372_036_854_775_808u64), json!(9.3e18), json!(-1e19)] {
            assert_eq!(py_int_raw(&big), None);
            assert!(take_declined(), "{big}");
        }
    }

    #[test]
    fn tags_and_prefixes() {
        let s = "<task-notification><task-id>a1</task-id><task-id></task-id><task-id>b2</task-id><status>done</status>";
        assert_eq!(tag_values(s, "task-id", false), ["a1", "b2"]);
        assert_eq!(tag_values(s, "status", true), ["done"]);
        assert_eq!(cap(&"x".repeat(10), 4), "xx\n…\nxx");
        assert_eq!(user_prompt("  <cmd>  "), "");
        assert_eq!(user_prompt(" hi "), "hi");
    }
}
