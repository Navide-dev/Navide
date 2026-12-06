//! Every declared CLI, generated from the list `build.rs` makes of
//! `src/vendors/`.
use crate::decl::Cli;

macro_rules! registry {
    ($($vendor:ident),* $(,)?) => {
        /// Every declared CLI, sorted by key.
        pub static ALL: &[&Cli] = &[$(&crate::vendors::$vendor::CLI),*];
    };
}

each_vendor!(registry);

/// Every declaration, sorted by key, as the checked-in
/// `cli_declarations.json` holds it (pretty JSON and a final newline).
pub fn declarations_json() -> String {
    let mut text = serde_json::to_string_pretty(ALL).expect("declarations are plain data");
    text.push('\n');
    text
}
