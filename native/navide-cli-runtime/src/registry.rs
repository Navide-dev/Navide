//! Every declared CLI, generated from the list `build.rs` makes of
//! `src/vendors/`: each entry is reached through that vendor's own type.
use crate::decl::{Cli, Vendor};

/// Something done for every declared CLI, generically (`each`).
pub trait Visit {
    fn vendor<V: Vendor>(&mut self, file: &'static str);
}

macro_rules! registry {
    ($($vendor:ident),* $(,)?) => {
        /// Every declared CLI, sorted by key.
        pub static ALL: &[&Cli] = &[$(<crate::vendors::$vendor::V as Vendor>::CLI),*];

        /// Call `visitor` once per declared CLI, with its type and the name
        /// of its file under `src/vendors/`.
        pub fn each(visitor: &mut impl Visit) {
            $(visitor.vendor::<crate::vendors::$vendor::V>(stringify!($vendor));)*
        }
    };
}

each_vendor!(registry);

/// What `declarations launch` prints: every declaration, sorted by key, as
/// the checked-in `cli_declarations.json` holds it (pretty JSON and a final
/// newline).
pub fn launch_json() -> String {
    let mut text = serde_json::to_string_pretty(ALL).expect("declarations are plain data");
    text.push('\n');
    text
}
