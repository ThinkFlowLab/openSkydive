//! The keychain as this start of the app has read it. On a Mac each read can put a question to the person, so each entry is read
//! once, when it is first needed.

use std::collections::HashMap;
use std::sync::{Arc, LazyLock, Mutex};

use crate::chatgpt::{self, Entries, Keychain};
use crate::said::Said;

pub static KEYCHAIN: LazyLock<Arc<Remembered>> = LazyLock::new(|| Arc::new(Remembered::new(Arc::new(Keychain))));

/// A text that was found, or that the person refused it. Nothing for an entry that is not there: such a read asks nobody.
type Known = Option<Result<String, Said>>;

pub struct Remembered {
    entries: Arc<dyn Entries>,
    /// Each entry has a lock of its own, held while it is read: whoever needs it meanwhile waits for that one answer.
    known: Mutex<HashMap<String, Arc<Mutex<Known>>>>,
}

impl Remembered {
    pub fn new(entries: Arc<dyn Entries>) -> Self {
        Self { entries, known: Mutex::default() }
    }

    fn slot(&self, name: &str) -> Arc<Mutex<Known>> {
        self.known.lock().unwrap().entry(name.into()).or_default().clone()
    }

    pub fn look_up(&self, name: &str) -> Option<String> {
        self.read(name).ok().flatten()
    }

    /// The person may have added, changed or removed a key in the keychain itself.
    pub fn look_for_keys_again(&self) {
        self.known.lock().unwrap().retain(|name, _| name.starts_with(chatgpt::ENTRY));
    }

    /// The entry was written with this text.
    pub fn written(&self, name: &str, text: &str) {
        *self.slot(name).lock().unwrap() = Some(Ok(text.into()));
    }
}

impl Entries for Remembered {
    fn read(&self, name: &str) -> Result<Option<String>, Said> {
        let slot = self.slot(name);
        let mut known = slot.lock().unwrap();
        if let Some(known) = &*known {
            return known.clone().map(Some);
        }
        let read = self.entries.read(name);
        *known = match &read {
            Ok(text) => text.clone().map(Ok),
            Err(why) => (why.code() == Some("core.chatgpt.keychainRefused")).then(|| Err(why.clone())),
        };
        read
    }

    fn write(&self, name: &str, text: &str) -> Result<(), Said> {
        self.entries.write(name, text)?;
        self.written(name, text);
        Ok(())
    }

    fn delete(&self, name: &str) -> Result<(), Said> {
        *self.slot(name).lock().unwrap() = None;
        self.entries.delete(name)
    }

    fn splits(&self) -> bool {
        self.entries.splits()
    }

    /// Also for each server's key, whose names begin with this one.
    fn ask_again(&self, name: &str) {
        // Locked means that the question is on the screen now, and its answer counts for this one too.
        let refused = |slot: &Arc<Mutex<Known>>| slot.try_lock().is_ok_and(|known| matches!(*known, Some(Err(_))));
        self.known.lock().unwrap().retain(|each, slot| !(each.starts_with(name) && refused(slot)));
    }

    fn forget(&self) {
        self.known.lock().unwrap().retain(|name, _| !name.starts_with(chatgpt::ENTRY));
    }
}
