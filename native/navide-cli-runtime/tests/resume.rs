//! The resume-id reader names the session main's own parsers named, in the
//! commands `backend/tests/record_main.py` recorded on main: every command in
//! which one named a session, with its id, and a sample of the commands in
//! which none did. The backend's reader (`cli_vendors/_declared.py`) is held
//! to the same file by `backend/tests/test_main_recording.py`, so the two
//! readers of one declaration agree with each other through it.
use navide_cli_runtime::decl::Cli;
use navide_cli_runtime::registry::ALL;
use navide_cli_runtime::resume::{id_from_command, Command};
use serde_json::Value;
use std::path::Path;

const RECORDING: &str = "backend/tests/cli_declarations_main.json";

fn recording() -> Value {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).ancestors().nth(2).expect("the crate lives in native/<name>").join(RECORDING);
    let text = std::fs::read_to_string(&path).unwrap_or_else(|err| panic!("{RECORDING}: {err}"));
    serde_json::from_str(&text).unwrap_or_else(|err| panic!("{RECORDING}: {err}"))
}

/// A recorded command as the backend receives it: a string, an argv, or
/// another JSON value, which `base.command_text` reads as its `str()`.
fn read(cli: &Cli, command: &Value) -> String {
    match command {
        Value::String(text) => id_from_command(cli, &Command::Text(text)),
        Value::Array(items) => {
            let argv: Vec<String> = items.iter().map(|item| item.as_str().expect("an argv of strings").to_owned()).collect();
            id_from_command(cli, &Command::Argv(&argv))
        }
        Value::Null => id_from_command(cli, &Command::Text("")),
        other => id_from_command(cli, &Command::Text(&other.to_string())),
    }
}

#[test]
fn every_recorded_command_names_the_session_it_named_on_main() {
    let recording = recording();
    let recorded = recording["resume_ids"].as_object().expect("resume_ids by CLI");
    let mut checked = 0;
    for (key, entry) in recorded {
        let cli = ALL.iter().find(|cli| cli.key == key).unwrap_or_else(|| panic!("{key} is recorded but not declared"));
        let mut differ = Vec::new();
        for pair in entry["named"].as_array().expect("named commands") {
            let (command, id) = (&pair[0], pair[1].as_str().expect("an id"));
            let now = read(cli, command);
            if now != id {
                differ.push(format!("{command} -> {now:?}, on main {id:?}"));
            }
            checked += 1;
        }
        for command in entry["unnamed"].as_array().expect("unnamed commands") {
            let now = read(cli, command);
            if !now.is_empty() {
                differ.push(format!("{command} -> {now:?}, on main none"));
            }
            checked += 1;
        }
        assert!(differ.is_empty(), "{key}: {} command(s) name another session than on main: {:?}", differ.len(), &differ[..differ.len().min(5)]);
    }
    assert!(checked > 0, "the recording holds no commands");
}

#[test]
fn every_declared_cli_is_recorded() {
    let recording = recording();
    for cli in ALL {
        assert!(recording["resume_ids"].get(cli.key).is_some(), "{} has no recorded commands", cli.key);
    }
}
