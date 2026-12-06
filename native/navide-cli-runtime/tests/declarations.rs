//! What the compiler cannot check about a declaration, for every CLI.
use navide_cli_runtime::decl::*;
use navide_cli_runtime::registry::{self, Visit, ALL};

#[test]
fn every_vendor_file_declares_the_cli_it_is_named_after_once() {
    #[derive(Default)]
    struct Seen(Vec<&'static str>);
    impl Visit for Seen {
        fn vendor<V: Vendor>(&mut self, file: &'static str) {
            let key = V::CLI.key;
            assert_eq!(key, file, "src/vendors/{file}.rs declares the CLI it is named after");
            assert!(!self.0.contains(&key), "{key} is declared twice");
            self.0.push(key);
        }
    }
    let mut seen = Seen::default();
    registry::each(&mut seen);
    assert_eq!(seen.0, ALL.iter().map(|cli| cli.key).collect::<Vec<_>>(), "the registry lists every vendor file once, in order");
}

#[test]
fn every_cli_has_its_own_place_in_both_lists() {
    for (n, cli) in ALL.iter().enumerate() {
        for other in &ALL[..n] {
            assert_ne!(cli.order.menu, other.order.menu, "{} and {} share a menu place", cli.key, other.key);
            assert_ne!(cli.order.registry, other.order.registry, "{} and {} share a registry place", cli.key, other.key);
        }
    }
}

#[test]
fn launch_declarations_are_complete() {
    for cli in ALL {
        let launch = &cli.launch;
        assert!(!launch.program.is_empty(), "{}: a program", cli.key);
        assert!(!cli.interrupt.is_empty(), "{}: an interrupt byte", cli.key);
        assert!(launch.efforts.is_empty() || launch.effort.is_some(), "{}: an effort vocabulary needs an effort flag", cli.key);
        for template in [launch.model, launch.effort].into_iter().flatten() {
            assert!(template.iter().any(|arg| arg.contains("{}")), "{}: a model or effort template takes the value", cli.key);
        }
        if let Some(args) = cli.resume.args {
            assert!(args.iter().any(|arg| arg.contains("{id}")), "{}: resume arguments take the id", cli.key);
        }
        // A saved command can name a session only of a CLI that resumes one.
        assert!(cli.resume.parse.is_none() || cli.resume.args.is_some(), "{}: a resume parser without resume arguments", cli.key);
    }
}
