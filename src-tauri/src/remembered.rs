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

    /// A key, or the sign-in for somebody who only looks. A key that was refused is asked for again, the sign-in is not.
    pub fn look_up(&self, name: &str) -> Option<String> {
        if name != chatgpt::ENTRY {
            self.ask_again(name);
        }
        self.read(name).ok().flatten()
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

    fn ask_again(&self, name: &str) {
        // Locked means that the question is on the screen now, and its answer counts for this one too.
        if let Ok(mut known) = self.slot(name).try_lock() {
            known.take_if(|known| known.is_err());
        }
    }

    fn forget(&self) {
        self.known.lock().unwrap().retain(|name, _| !name.starts_with(chatgpt::ENTRY));
    }
}
