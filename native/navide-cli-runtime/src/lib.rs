//! Navide's agent-CLI declarations: how each CLI is launched and resumed,
//! declared once under `src/vendors/`. The backend's vendor registry and the
//! frontend's agent specs are built from the JSON `registry::declarations_json`
//! writes (checked in beside them by `tests/checked_in.rs`). See DESIGN.md.
pub mod decl;

// `pub mod vendors` (one module per file of `src/vendors/`) and
// `each_vendor!`, which hands their names to another macro.
include!(concat!(env!("OUT_DIR"), "/vendors.rs"));

pub mod registry;
