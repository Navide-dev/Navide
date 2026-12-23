//! What the compiler cannot check about a declaration, for every CLI.
use navide_cli_runtime::registry::{ALL, KEYS};
use std::path::Path;

#[test]
fn every_observed_cli_is_a_declared_one() {
    // An observed vendor's key is its file's `CLI.key`; a `Vendor` keyed
    // any other way would read records for a CLI that is never launched.
    let declared: Vec<&str> = ALL.iter().map(|cli| cli.key).collect();
    for key in KEYS {
        assert!(declared.contains(key), "{key} is observed but declares no launch");
    }
}

#[test]
fn every_vendor_file_declares_the_cli_it_is_named_after_once() {
    // `ALL` lists the files sorted by name, so the keys must be the file
    // names in the same order: a file declaring another CLI's key, or the
    // same key in two files, breaks the match.
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("src").join("vendors");
    let mut files: Vec<String> = std::fs::read_dir(&dir)
        .expect("src/vendors is readable")
        .map(|entry| entry.expect("a directory entry").path())
        .filter(|path| path.extension().is_some_and(|ext| ext == "rs"))
        .map(|path| path.file_stem().expect("a file name").to_string_lossy().into_owned())
        .filter(|stem| !stem.starts_with('_'))
        .collect();
    files.sort();
    let keys: Vec<&str> = ALL.iter().map(|cli| cli.key).collect();
    assert_eq!(keys, files, "each src/vendors/<key>.rs declares the CLI <key>, once");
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
