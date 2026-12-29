//! The bridge and desktop lock timers.lock before changing the local schedule.
pub mod display;
mod ringing;
pub use ringing::{Now, Ring, Ringing, SNOOZE_S};

use std::collections::HashSet;
use std::fmt;
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use serde::de::{value::MapAccessDeserializer, MapAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};
use time::macros::format_description;
use time::PrimitiveDateTime;

const VERSION: u32 = 1;
const LOCK_WITHIN: Duration = Duration::from_secs(2);
const MAX_BYTES: u64 = 65536;
const MAX_ENTRIES: usize = 20;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase", try_from = "String")]
pub enum Kind {
    Timer,
    Alarm,
    Reminder,
}

impl TryFrom<String> for Kind {
    type Error = &'static str;

    fn try_from(value: String) -> Result<Self, Self::Error> {
        match value.as_str() {
            "timer" => Ok(Self::Timer),
            "alarm" => Ok(Self::Alarm),
            "reminder" => Ok(Self::Reminder),
            _ => Err("Invalid schedule kind"),
        }
    }
}

// Serde also accepts positional arrays for structs. The bridge requires named fields.
struct Object<T>(T);

impl<'de, T: Deserialize<'de>> Deserialize<'de> for Object<T> {
    fn deserialize<D: Deserializer<'de>>(input: D) -> Result<Self, D::Error> {
        input.deserialize_map(Object(std::marker::PhantomData))
    }
}

impl<'de, T: Deserialize<'de>> Visitor<'de> for Object<std::marker::PhantomData<T>> {
    type Value = Object<T>;

    fn expecting(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        out.write_str("a JSON object")
    }

    fn visit_map<A: MapAccess<'de>>(self, fields: A) -> Result<Self::Value, A::Error> {
        T::deserialize(MapAccessDeserializer::new(fields)).map(Object)
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum When {
    Due(i64),
    At(String),
}

#[derive(Clone, PartialEq, Serialize, Deserialize)]
#[cfg_attr(test, derive(Debug))]
#[serde(try_from = "Object<Row>")]
pub struct Timer {
    pub id: String,
    pub kind: Kind,
    #[serde(flatten)]
    pub when: When,
    pub text: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Row {
    id: String,
    kind: Kind,
    #[serde(default, deserialize_with = "present")]
    due: Option<i64>,
    #[serde(default, deserialize_with = "present")]
    at: Option<String>,
    #[serde(default)]
    text: String,
}

// The bridge rejects an explicit null even when the other time field is valid.
fn present<'de, D: Deserializer<'de>, T: Deserialize<'de>>(input: D) -> Result<Option<T>, D::Error> {
    T::deserialize(input).map(Some)
}

impl TryFrom<Object<Row>> for Timer {
    type Error = &'static str;

    fn try_from(Object(row): Object<Row>) -> Result<Self, Self::Error> {
        let when = match (row.due, row.at) {
            (Some(due), None) => When::Due(due),
            (None, Some(at)) => When::At(at),
            _ => return Err("Expected one deadline"),
        };
        Ok(Self {
            id: row.id,
            kind: row.kind,
            when,
            text: row.text,
        })
    }
}

impl Timer {
    fn valid(&self) -> bool {
        if !(1..=64).contains(&self.id.chars().count()) || self.text.chars().count() > 160 {
            return false;
        }
        match &self.when {
            When::Due(due) => (0..=253402300799).contains(due),
            When::At(at) => {
                let pattern = format_description!("[year]-[month]-[day]T[hour]:[minute]");
                at.len() == 16 && PrimitiveDateTime::parse(at, pattern).is_ok_and(|stamp| stamp.year() > 0)
            }
        }
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Contents {
    version: u32,
    timers: Vec<Timer>,
}

impl Contents {
    fn validate(&self) -> io::Result<()> {
        let mut ids = HashSet::new();
        if self.version != VERSION
            || self.timers.len() > MAX_ENTRIES
            || !self.timers.iter().all(|timer| timer.valid() && ids.insert(&timer.id))
        {
            return Err(io::ErrorKind::InvalidData.into());
        }
        Ok(())
    }
}

pub struct TimersFile {
    path: PathBuf,
}

impl TimersFile {
    pub fn new(path: PathBuf) -> Self {
        Self { path }
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    pub fn load(&self) -> io::Result<Vec<Timer>> {
        if !self.path.try_exists()? {
            return Ok(Vec::new());
        }
        let _held = self.lock()?;
        self.read()
    }

    fn read(&self) -> io::Result<Vec<Timer>> {
        let file = match File::open(&self.path) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
            read => read?,
        };
        let mut bytes = Vec::new();
        if file.take(MAX_BYTES + 1).read_to_end(&mut bytes)? as u64 > MAX_BYTES {
            return Err(io::ErrorKind::InvalidData.into());
        }
        let Object(contents): Object<Contents> =
            serde_json::from_slice(&bytes).map_err(|_| io::ErrorKind::InvalidData)?;
        contents.validate()?;
        Ok(contents.timers)
    }

    pub fn change(&self, how: impl FnOnce(&mut Vec<Timer>)) -> io::Result<()> {
        let _held = self.lock()?;
        let mut timers = self.read()?;
        how(&mut timers);
        self.save(timers)
    }

    fn lock(&self) -> io::Result<File> {
        let until = Instant::now() + LOCK_WITHIN;
        let mut options = OpenOptions::new();
        #[cfg(unix)]
        std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
        let file = options
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(self.path.with_extension("lock"))?;
        while !until.saturating_duration_since(Instant::now()).is_zero() {
            match file.try_lock() {
                Ok(()) => return Ok(file),
                Err(TryLockError::Error(error)) => return Err(error),
                Err(TryLockError::WouldBlock) => std::thread::sleep(
                    until
                        .saturating_duration_since(Instant::now())
                        .min(Duration::from_millis(20)),
                ),
            }
        }
        Err(io::ErrorKind::TimedOut.into())
    }

    fn save(&self, timers: Vec<Timer>) -> io::Result<()> {
        if timers.is_empty() {
            return match fs::remove_file(&self.path) {
                Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
                other => other,
            };
        }
        let contents = Contents {
            version: VERSION,
            timers,
        };
        contents.validate()?;
        self.replace(&contents)
    }

    fn replace(&self, contents: &Contents) -> io::Result<()> {
        let parent = self.path.parent().ok_or(io::ErrorKind::InvalidInput)?;
        let mut next = tempfile::Builder::new().prefix(".timers-").tempfile_in(parent)?;
        serde_json::to_writer(&mut next, contents)?;
        next.as_file().sync_all()?;
        next.persist(&self.path)?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn file() -> (tempfile::TempDir, TimersFile) {
        let dir = tempfile::tempdir().unwrap();
        let file = TimersFile::new(dir.path().join("timers.json"));
        (dir, file)
    }

    fn timer(id: &str, when: When) -> Timer {
        Timer {
            id: id.into(),
            kind: Kind::Timer,
            when,
            text: String::new(),
        }
    }
    #[test]
    fn the_example_that_the_bridge_writes_is_read() {
        let (_dir, input) = file();
        fs::write(input.path(), include_str!("../../protocol/timers.json")).unwrap();
        let example = input.load().unwrap();
        let kinds: Vec<_> = example.iter().map(|timer| timer.kind).collect();
        assert_eq!(kinds, [Kind::Timer, Kind::Alarm, Kind::Reminder]);
        assert_eq!(example[0].when, When::Due(1_798_304_400));
        assert_eq!(example[1].when, When::At("2026-12-27T06:30".into()));
        assert_eq!(example[2].text, "call Mia");
        let (dir, copy) = file();
        copy.save(example).unwrap();
        let read =
            |path: PathBuf| serde_json::from_str::<serde_json::Value>(&fs::read_to_string(path).unwrap()).unwrap();
        let written = read(dir.path().join("timers.json"));
        assert_eq!(written["timers"][1]["at"], "2026-12-27T06:30");
        assert_eq!(copy.load().unwrap().len(), 3);
    }

    #[test]
    fn no_timers_are_no_file() {
        let (dir, file) = file();
        assert_eq!(file.load().unwrap(), []);
        file.change(|timers| timers.push(timer("a", When::Due(1)))).unwrap();
        assert_eq!(file.load().unwrap(), [timer("a", When::Due(1))]);
        file.change(Vec::clear).unwrap();
        assert!(!dir.path().join("timers.json").exists());
    }

    #[test]
    fn a_file_cut_off_of_another_version_or_with_no_real_time_is_an_error_and_stays() {
        let (dir, file) = file();
        for broken in [
            r#"{"version":1,"timers":[{"id":"a","#,
            "",
            r#"{"version":2,"timers":[]}"#,
            r#"{"version":1,"timers":[{"id":"a","kind":"alarm","at":"half past six"}]}"#,
            r#"{"version":1,"timers":[{"id":"a","kind":"alarm"}]}"#,
        ] {
            fs::write(dir.path().join("timers.json"), broken).unwrap();
            assert!(file.load().is_err(), "{broken}");
            assert!(file.change(Vec::clear).is_err(), "{broken}");
            assert_eq!(fs::read_to_string(dir.path().join("timers.json")).unwrap(), broken);
        }
    }

    #[cfg(unix)]
    #[test]
    fn its_files_are_for_this_user_alone() {
        use std::os::unix::fs::PermissionsExt;
        let (dir, file) = file();
        file.change(|timers| timers.push(timer("a", When::Due(1)))).unwrap();
        for name in ["timers.json", "timers.lock"] {
            assert_eq!(
                fs::metadata(dir.path().join(name)).unwrap().permissions().mode() & 0o777,
                0o600,
                "{name}"
            );
        }
    }

    #[test]
    fn changes_at_the_same_time_all_count() {
        let (dir, _) = file();
        let path = dir.path().join("timers.json");
        let until = Instant::now() + Duration::from_secs(60);
        let add = |who: usize| {
            let file = TimersFile::new(path.clone());
            move || {
                (0..6).for_each(|n| {
                    // A slow disk can keep the lock busy past the limit, and then nothing was written.
                    let id = format!("{who}-{n}");
                    while let Err(error) = file.change(|timers| timers.push(timer(&id, When::Due(1)))) {
                        assert_eq!(error.kind(), io::ErrorKind::TimedOut);
                        assert!(Instant::now() < until, "the lock was never free");
                    }
                })
            }
        };
        let writers: Vec<_> = (0..3).map(|who| std::thread::spawn(add(who))).collect();
        writers.into_iter().for_each(|writer| writer.join().unwrap());
        assert_eq!(TimersFile::new(path).load().unwrap().len(), 18);
    }

    #[test]
    fn a_change_goes_in_once_the_other_program_is_done() {
        let (_dir, file) = file();
        let held = file.lock().unwrap();
        let other = TimersFile::new(file.path().into());
        let waiting = std::thread::spawn(move || other.change(|timers| timers.push(timer("a", When::Due(1)))));
        std::thread::sleep(Duration::from_millis(100));
        drop(held);
        waiting.join().unwrap().unwrap();
        assert_eq!(file.load().unwrap().len(), 1);
    }

    #[test]
    fn a_change_waits_for_the_other_program_only_so_long() {
        let (_dir, file) = file();
        let held = file.lock().unwrap();
        assert_eq!(file.change(Vec::clear).unwrap_err().kind(), io::ErrorKind::TimedOut);
        drop(held);
        file.change(Vec::clear).unwrap();
    }

    #[test]
    fn rejects_invalid_and_ambiguous_entries_without_rewriting() {
        let valid = r#"{"id":"a","kind":"timer","due":1}"#;
        let (_dir, file) = file();
        for row in [
            r#"{"id":"a","kind":"alarm","at":"2026-02-29T00:00"}"#.to_string(),
            r#"{"id":"a","kind":"alarm","at":"2024-02-29T24:00"}"#.to_string(),
            r#"{"id":"a","kind":"timer","due":1,"at":null}"#.to_string(),
            r#"{"id":"a","kind":"timer","due":1,"due":2}"#.to_string(),
            r#"{"id":"a","kind":"timer","due":-1}"#.to_string(),
            r#"{"id":"a","kind":"timer","due":253402300800}"#.to_string(),
            r#"{"id":"","kind":"timer","due":1}"#.to_string(),
            r#"{"id":"a","kind":"timer","due":1,"unknown":true}"#.to_string(),
            format!(
                r#"{{"id":"a","kind":"reminder","due":1,"text":"{}"}}"#,
                "文".repeat(161)
            ),
            format!("{valid},{valid}"),
        ] {
            let input = format!(r#"{{"version":1,"timers":[{row}]}}"#);
            fs::write(file.path(), &input).unwrap();
            assert!(file.change(Vec::clear).is_err(), "{row}");
            assert_eq!(fs::read_to_string(file.path()).unwrap(), input);
        }
    }

    #[test]
    fn validates_before_replacing_an_existing_schedule() {
        let (_dir, file) = file();
        let initial: Vec<_> = (0..20).map(|id| timer(&id.to_string(), When::Due(1))).collect();
        file.save(initial.clone()).unwrap();
        assert!(file.change(|items| items.push(timer("extra", When::Due(3)))).is_err());
        assert_eq!(file.load().unwrap(), initial);
    }

    #[test]
    fn refuses_oversized_input_and_preserves_a_valid_leap_day() {
        let (_dir, file) = file();
        let when = timer("alarm", When::At("2024-02-29T23:59".into()));
        file.save(vec![when.clone()]).unwrap();
        assert_eq!(file.load().unwrap(), vec![when]);
        fs::write(
            file.path(),
            format!(r#"{{"version":1,"timers":[]}}{}"#, " ".repeat(65536)),
        )
        .unwrap();
        assert!(file.load().is_err());
    }

    #[test]
    fn exact_record_and_byte_limits_round_trip() {
        let (_dir, file) = file();
        let mut first = timer(&"a".repeat(64), When::Due(0));
        first.text = "提".repeat(160);
        let entries = vec![first, timer("b", When::At("0001-01-01T00:00".into()))];
        file.save(entries.clone()).unwrap();
        let mut input = fs::read(file.path()).unwrap();
        input.resize(65536, b' ');
        fs::write(file.path(), input).unwrap();
        assert_eq!(file.load().unwrap(), entries);
        assert!(file
            .change(|items| items[1].when = When::At("0000-01-01T00:00".into()))
            .is_err());
        assert_eq!(file.load().unwrap(), entries);
    }

    #[test]
    fn taking_the_lock_preserves_its_contents() {
        let (_dir, file) = file();
        let path = file.path().with_extension("lock");
        fs::write(&path, "x").unwrap();
        let mut lock = file.lock().unwrap();
        let mut found = String::new();
        lock.read_to_string(&mut found).unwrap();
        assert_eq!(found, "x");
    }

    #[test]
    fn rejects_array_records_and_non_string_kinds_before_any_change() {
        let (_dir, file) = file();
        for input in [
            r#"[1,[{"id":"a","kind":"timer","due":1}]]"#,
            r#"{"version":1,"timers":[["a","timer",1]]}"#,
            r#"{"version":1,"timers":[{"id":"a","kind":{"timer":null},"due":1}]}"#,
            r#"{"version":1,"version":1,"timers":[]}"#,
            r#"{"version":1,"timers":[{"id":"b","kind":"other","due":1}]}"#,
        ] {
            fs::write(file.path(), input).unwrap();
            assert!(file.load().is_err(), "{input}");
            assert!(file.change(Vec::clear).is_err());
            assert_eq!(fs::read_to_string(file.path()).unwrap(), input);
        }
    }
}
