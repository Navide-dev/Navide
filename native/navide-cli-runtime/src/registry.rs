//! Every declared CLI, generated from the lists `build.rs` makes of
//! `src/vendors/`: `ALL`, every CLI's launch and resume declaration, and the
//! observed CLIs behind one type, for the callers that only have a key (the
//! wire). Each observer arm is that vendor's own compiled observer, so
//! looking one up by key is the only dispatch there is.
use crate::decl::{Cli, Form, Vendor};
use crate::observe::{ActivityEvent, Error, Observer, TurnUsage, UsageRead};
use serde_json::{Map, Value};
use std::path::Path;

/// Something done for every declared CLI, generically (`each`): the parity
/// replay checks with it that every declared rule has a recorded record.
pub trait Visit {
    fn vendor<V: Vendor>(&mut self, file: &'static str);
}

macro_rules! registry {
    ($($vendor:ident),* $(,)?) => {
        /// Every declared CLI's key, sorted.
        pub static KEYS: &[&str] = &[$(<crate::vendors::$vendor::V as Vendor>::KEY),*];

        /// Call `visitor` once per declared CLI, with its type and the name
        /// of its file under `src/vendors/`.
        pub fn each(visitor: &mut impl Visit) {
            $(visitor.vendor::<crate::vendors::$vendor::V>(stringify!($vendor));)*
        }

        /// The observer of one CLI by key (`None`: unknown, or it declares no records).
        pub fn observer(key: &str) -> Option<AnyObserver> {
            $(
                if <crate::vendors::$vendor::V as Vendor>::KEY == key {
                    return Observer::<crate::vendors::$vendor::V>::new().map(AnyObserver::$vendor);
                }
            )*
            None
        }

        /// One CLI's observer, whichever CLI it is.
        #[allow(non_camel_case_types)]
        pub enum AnyObserver {
            $($vendor(Observer<crate::vendors::$vendor::V>)),*
        }

        impl AnyObserver {
            /// An observer for every CLI that declares its records.
            pub fn all() -> Vec<AnyObserver> {
                let mut out = Vec::new();
                $(
                    if let Some(observer) = Observer::<crate::vendors::$vendor::V>::new() {
                        out.push(AnyObserver::$vendor(observer));
                    }
                )*
                out
            }

            pub fn key(&self) -> &'static str {
                match self { $(AnyObserver::$vendor(observer) => observer.key()),* }
            }

            pub fn cwd_form(&self) -> Form {
                match self { $(AnyObserver::$vendor(observer) => observer.spec().cwd_form),* }
            }

            pub fn set_clock(&mut self, now: Option<f64>) {
                match self { $(AnyObserver::$vendor(observer) => observer.set_clock(now)),* }
            }

            pub fn set_images(&mut self, dir: Option<std::path::PathBuf>) {
                match self { $(AnyObserver::$vendor(observer) => observer.set_images(dir)),* }
            }

            pub fn take_wrote(&mut self) -> bool {
                match self { $(AnyObserver::$vendor(observer) => observer.take_wrote()),* }
            }

            pub fn usage(&mut self, path: &Path, checkpoint: &Map<String, Value>) -> Result<UsageRead, Error> {
                match self { $(AnyObserver::$vendor(observer) => observer.usage(path, checkpoint)),* }
            }

            pub fn activity_bag(&mut self, path: &Path, bag: &mut Vec<String>) -> Result<Vec<ActivityEvent>, Error> {
                match self { $(AnyObserver::$vendor(observer) => observer.activity_bag(path, bag)),* }
            }

            pub fn turns(&mut self, path: &Path, session_id: &str) -> Result<Vec<TurnUsage>, Error> {
                match self { $(AnyObserver::$vendor(observer) => observer.turns(path, session_id)),* }
            }
        }
    };
}

each_observed!(registry);

macro_rules! declarations {
    ($($vendor:ident),* $(,)?) => {
        /// Every declared CLI, sorted by key.
        pub static ALL: &[&Cli] = &[$(&crate::vendors::$vendor::CLI),*];
    };
}

each_vendor!(declarations);

/// Every declaration, sorted by key, as the checked-in
/// `cli_declarations.json` holds it (pretty JSON and a final newline).
pub fn declarations_json() -> String {
    let mut text = serde_json::to_string_pretty(ALL).expect("declarations are plain data");
    text.push('\n');
    text
}
