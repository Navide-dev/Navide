//! A walk that writes a new image into the cache and then panics still
//! leaves its observer saying it wrote one, so the panic's answer can say it
//! and the backend prunes in that call, as main's store does after a write
//! (P3 review, finding 1). The flag is the observer's from the moment of the
//! write, not from the end of a walk that never ends.
use navide_cli_runtime::decl::*;
use navide_cli_runtime::expr::Scope;
use navide_cli_runtime::observe::Observer;
use serde::Serialize;
use std::path::PathBuf;

#[derive(Debug)]
struct Boom;

slots! { Cwd = "cwd" }

#[derive(Debug, Clone, Copy, Serialize)]
enum Ext {
    /// A text whose reading panics: a fault in the walk after the image step.
    Panics,
}

impl Vendor for Boom {
    type Slot = Slot;
    type Ext = Ext;
    type Backend = Jsonl;
    const KEY: Str = "boom";
    const OBSERVE: Option<&'static Observe<Self>> = Some(&OBSERVE);

    fn text(ext: Ext, _scope: &Scope<'_, Self>) -> String {
        match ext {
            Ext::Panics => panic!("a fault after the image step"),
        }
    }
}

const STEPS: &[Step<Boom>] = &[
    Step::Image(Image::Inline { mime: Text::Lit("image/png"), data: &["image"] }),
    Step::Text(Text::Ext(Ext::Panics)),
];

static OBSERVE: Observe<Boom> = Observe {
    file_name: None,
    other_files: OtherFiles::Empty,
    slots: &[],
    cwd: None,
    session: None,
    cwd_form: Form::Written,
    records: JsonlRecords { usage: None, cursor: LineCursor::Lines },
    activity: Activity::rules(&[Rule {
        when: Pred::True,
        effects: &[Emit::active(Text::Line, Text::Lit("user"), Text::Lit("look"), Text::Lit("")).showing(STEPS).effect()],
    }]),
    turns: Turns::None,
};

struct Dir(PathBuf);

impl Drop for Dir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[test]
fn a_walk_that_panics_after_a_new_image_leaves_the_observer_saying_it_wrote_one() {
    let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
    let dir = Dir(std::env::temp_dir().join(format!("navide-panic-after-image-{}-{nanos}", std::process::id())));
    std::fs::create_dir_all(&dir.0).unwrap();
    let chat = dir.0.join("chat.jsonl");
    // A PNG header, base64: `b"\x89PNG\r\n\x1a\n" + b"0" * 8`.
    std::fs::write(&chat, "{\"image\": \"iVBORw0KGgowMDAwMDAwMA==\"}\n").unwrap();
    let cache = dir.0.join("rich-images");
    let mut observer = Observer::<Boom>::new().unwrap();
    observer.set_images(Some(cache.clone()));

    let walked = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| observer.activity_bag(&chat, &mut Vec::new())));
    assert!(walked.is_err(), "the walk panicked");
    assert_eq!(std::fs::read_dir(&cache).unwrap().count(), 1, "the image was written before the panic");
    assert!(observer.take_wrote(), "the observer says it wrote a new image");
    assert!(!observer.take_wrote(), "said once");
}
