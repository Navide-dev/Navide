//! Navide's agent-CLI runtime. A CLI is one declaration under
//! `src/vendors/`: how it is launched and resumed, and, for a CLI whose
//! records are read, how (observe: records → usage, activity, turns). The
//! backend's vendor registry and the frontend's agent specs are built from
//! the JSON `registry::declarations_json` writes (checked in beside them by
//! `tests/checked_in.rs`). See DESIGN.md.
pub mod decl;
pub mod expr;
pub mod observe;
pub mod pyjson;
pub mod time;

mod base64;
mod blake2b;
mod sha256;

/// For `slots!` in a crate that does not name serde itself.
pub use serde;

// `pub mod vendors` (one module per file of `src/vendors/`) and
// `each_vendor!` / `each_observed!`, which hand their names to another macro.
include!(concat!(env!("OUT_DIR"), "/vendors.rs"));

pub mod registry;
