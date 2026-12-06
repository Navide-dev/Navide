//! Navide's agent-CLI runtime: it reads a CLI's records (observe: records →
//! usage, activity, turns) for the backend's log readers. See DESIGN.md. A
//! CLI is one declaration under `src/vendors/`.
pub mod decl;
pub mod expr;
pub mod observe;
pub mod pyjson;
pub mod text;
pub mod time;
pub mod wire;

mod base64;
mod blake2b;
mod sha256;

/// For `slots!` in a crate that does not name serde itself.
pub use serde;

// `pub mod vendors` (one module per file of `src/vendors/`) and
// `each_vendor!`, which hands their names to another macro.
include!(concat!(env!("OUT_DIR"), "/vendors.rs"));

pub mod registry;
