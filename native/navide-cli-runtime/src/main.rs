//! `navide-cli-runtime serve` answers JSON-line requests on stdin (see
//! `wire.rs`).
use navide_cli_runtime::wire;

fn main() {
    let mut args = std::env::args().skip(1);
    let result = match (args.next().as_deref(), args.next().as_deref()) {
        (Some("serve"), None) => {
            // A panic's message can quote what a transcript said (a slice cut
            // inside a character names the text): the hook keeps it off
            // stderr and off the answer, which carry only the place.
            std::panic::set_hook(Box::new(wire::on_panic));
            wire::serve(std::io::stdin().lock(), std::io::stdout())
        }
        _ => {
            eprintln!("usage: navide-cli-runtime serve");
            std::process::exit(2);
        }
    };
    if let Err(err) = result {
        eprintln!("navide-cli-runtime: {err}");
        std::process::exit(1);
    }
}
