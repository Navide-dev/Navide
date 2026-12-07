//! Per-turn usage. `inferred`: main's generic cut of usage on
//! `turn_complete` timestamps.
use super::{ActivityEvent, TurnCall, TurnUsage, UsageEvent};
use crate::expr;
use crate::time::{sort_key, turn_timestamp};
use std::collections::BTreeMap;

const TURN_EXCERPT_MAX_CHARS: usize = 80;

/// `turn_excerpt`: whitespace collapsed, capped.
fn excerpt(text: &str) -> String {
    text.split(expr::py_space).filter(|w| !w.is_empty()).collect::<Vec<_>>().join(" ").chars().take(TURN_EXCERPT_MAX_CHARS).collect()
}

/// main's `LogReader.turns_for_session`: each call goes to the first
/// boundary not earlier than it; calls past the last boundary form the open
/// trailing turn; the prompt comes from the user-prompt event in the window.
pub fn inferred(usages: &[UsageEvent], activity: &[ActivityEvent], session_id: &str) -> Vec<TurnUsage> {
    let usages: Vec<&UsageEvent> = usages.iter().filter(|u| session_id.is_empty() || u.session_id == session_id).collect();
    let activity: Vec<&ActivityEvent> = activity.iter().filter(|a| session_id.is_empty() || a.session_id == session_id).collect();
    let mut boundaries: Vec<f64> =
        activity.iter().filter(|a| a.event_type == "turn_complete").filter_map(|a| sort_key(&a.timestamp)).collect();
    boundaries.sort_by(f64::total_cmp);
    let mut prompts: Vec<(f64, &str, &str)> = activity
        .iter()
        .filter(|a| a.event_type == "agent_active" && ["user", "prompt", "user_message"].contains(&a.detail.as_str()) && !a.text.is_empty())
        .filter_map(|a| Some((sort_key(&a.timestamp)?, a.timestamp.as_str(), a.text.as_str())))
        .collect();
    prompts.sort_by(|a, b| a.0.total_cmp(&b.0).then_with(|| a.1.cmp(b.1)).then_with(|| a.2.cmp(b.2)));
    let window = |key: Option<f64>| -> usize {
        match key {
            None => boundaries.len(),
            Some(k) => boundaries.iter().position(|edge| k <= *edge).unwrap_or(boundaries.len()),
        }
    };
    let sid = if session_id.is_empty() { usages.first().map(|u| u.session_id.clone()).unwrap_or_default() } else { session_id.to_owned() };
    let mut turns: BTreeMap<usize, TurnUsage> = BTreeMap::new();
    for (key, stamp, text) in &prompts {
        let turn = turns.entry(window(Some(*key))).or_insert_with(|| TurnUsage::new(sid.clone(), None));
        if turn.prompt_excerpt.is_empty() {
            turn.prompt_excerpt = excerpt(text);
            turn.started_at = turn_timestamp(stamp);
        }
    }
    let mut ordered = usages.clone();
    // Python's `key or float("inf")`: a key of exactly 0 sorts last too.
    ordered.sort_by(|a, b| {
        let k = |u: &UsageEvent| sort_key(&u.timestamp).filter(|k| *k != 0.0).unwrap_or(f64::INFINITY);
        k(a).total_cmp(&k(b))
    });
    for usage in ordered {
        let turn = turns.entry(window(sort_key(&usage.timestamp))).or_insert_with(|| TurnUsage::new(sid.clone(), None));
        let stamp = turn_timestamp(&usage.timestamp);
        turn.add_call(TurnCall {
            ts: stamp.clone(),
            model: usage.model.clone(),
            input: usage.input_tokens,
            cache_read: 0,
            cache_creation: 0,
            output: usage.output_tokens,
            cli_version: String::new(),
        });
        if let Some(stamp) = stamp {
            if turn.started_at.is_none() {
                turn.started_at = Some(stamp.clone());
            }
            turn.ended_at = Some(stamp);
        }
    }
    let mut out: Vec<TurnUsage> = turns.into_values().filter(|t| !t.calls.is_empty()).collect();
    for (n, turn) in out.iter_mut().enumerate() {
        turn.turn_index = n + 1;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::excerpt;

    #[test]
    fn excerpts_follow_main() {
        assert_eq!(excerpt("  a \n b  "), "a b");
    }
}
