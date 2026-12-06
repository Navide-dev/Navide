//! Navide's agent-CLI declarations: how each CLI is launched and resumed,
//! declared once under `src/vendors/`. The backend's vendor registry and the
//! frontend's agent specs are built from what `declarations launch` prints
//! (checked in beside them). See DESIGN.md.
pub mod decl;
pub mod resume;

// `pub mod vendors` (one module per file of `src/vendors/`) and
// `each_vendor!`, which hands their names to another macro.
include!(concat!(env!("OUT_DIR"), "/vendors.rs"));

pub mod registry;
