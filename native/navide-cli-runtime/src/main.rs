//! `navide-cli-runtime declarations launch` prints the launch and resume
//! declaration of every CLI as JSON: what the backend's registry and the
//! frontend's agent specs are built from (checked in as
//! `backend/agent_team_backend/cli_declarations.json`, with a test that it
//! is current).
use navide_cli_runtime::registry;
use std::io::Write as _;

fn main() {
    let mut args = std::env::args().skip(1);
    if (args.next().as_deref(), args.next().as_deref(), args.next()) != (Some("declarations"), Some("launch"), None) {
        eprintln!("usage: navide-cli-runtime declarations launch");
        std::process::exit(2);
    }
    if let Err(err) = std::io::stdout().lock().write_all(registry::launch_json().as_bytes()) {
        eprintln!("navide-cli-runtime: {err}");
        std::process::exit(1);
    }
}
