//! The timers, alarms and reminders of `timers.json`: which are due, and how the file is changed. The bridge
//! (bridge/openskydive_bridge/timer_file.py) writes it too, so each change takes the lock of `timers.lock` beside it, from
//! the read to the write. The system lets go of that lock when its program ends, however it ends.

use std::fs::{self, File, OpenOptions, TryLockError};
use std::io;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

const VERSION: u32 = 1;
const LOCK_WITHIN: Duration = Duration::from_secs(2);
pub const SNOOZE_S: i64 = 9 * 60;
/// More than this late, the app was closed or the computer asleep when it was due.
const LATE_S: i64 = 60;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Timer,
    Alarm,
    Reminder,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum When {
    /// The end of a length of time, in seconds since 1970: a changed time zone does not move it.
    Due(i64),
    /// A minute on this computer's clock, "2026-12-27T06:30", whatever the time zone is by then.
    At(String),
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Timer {
    pub id: String,
    pub kind: Kind,
    #[serde(flatten)]
    pub when: When,
    #[serde(default)]
    pub text: String,
}

#[derive(Serialize, Deserialize)]
struct Contents {
    version: u32,
    timers: Vec<Timer>,
}

/// What the clock says, and what it said a minute ago.
#[derive(Clone, Debug)]
pub struct Now {
    pub epoch: i64,
    pub minute: String,
    pub late_before: String,
}

impl Now {
    pub fn at(epoch: i64) -> Self {
        Self { epoch, minute: local_minute(epoch), late_before: local_minute(epoch - LATE_S) }
    }

    pub fn read() -> Self {
        let since = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default();
        Self::at(since.as_secs() as i64)
    }
}

impl Timer {
    fn is_due(&self, now: &Now) -> bool {
        match &self.when {
            When::Due(due) => *due <= now.epoch,
            When::At(minute) => *minute <= now.minute, // both are written so that text order is time order
        }
    }

    fn is_late(&self, now: &Now) -> bool {
        match &self.when {
            When::Due(due) => now.epoch - due > LATE_S,
            When::At(minute) => *minute < now.late_before,
        }
    }
}

fn is_minute(text: &str) -> bool {
    text.len() == 16
        && text.bytes().zip("0000-00-00T00:00".bytes()).all(|(given, like)| if like == b'0' { given.is_ascii_digit() } else { given == like })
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

    /// No file is no timers. One that cannot be read whole is an error: an alarm in it must not be lost silently.
    pub fn load(&self) -> io::Result<Vec<Timer>> {
        let text = match fs::read_to_string(&self.path) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
            read => read?,
        };
        let contents: Contents = serde_json::from_str(&text)?;
        let known = contents.timers.iter().all(|timer| !matches!(&timer.when, When::At(minute) if !is_minute(minute)));
        if contents.version != VERSION || !known {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "written by another version"));
        }
        Ok(contents.timers)
    }

    /// Reads, changes and writes the file while the bridge cannot.
    pub fn change(&self, how: impl FnOnce(&mut Vec<Timer>)) -> io::Result<()> {
        let _held = self.lock()?;
        let mut timers = self.load()?;
        how(&mut timers);
        self.save(timers)
    }

    /// Keeps a file that cannot be read under another name, so that new timers can be set.
    pub fn set_aside(&self, epoch: i64) -> io::Result<()> {
        let _held = self.lock()?;
        fs::rename(&self.path, self.path.with_file_name(format!("timers-unread-{epoch}.json")))
    }

    fn lock(&self) -> io::Result<File> {
        let file = private(OpenOptions::new().create(true).truncate(false).write(true)).open(self.path.with_extension("lock"))?;
        let until = Instant::now() + LOCK_WITHIN;
        loop {
            match file.try_lock() {
                Ok(()) => return Ok(file),
                Err(TryLockError::Error(error)) => return Err(error),
                Err(TryLockError::WouldBlock) if Instant::now() >= until => return Err(io::ErrorKind::TimedOut.into()),
                Err(TryLockError::WouldBlock) => std::thread::sleep(Duration::from_millis(20)),
            }
        }
    }

    fn save(&self, timers: Vec<Timer>) -> io::Result<()> {
        if timers.is_empty() {
            return match fs::remove_file(&self.path) {
                Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
                other => other,
            };
        }
        let next = self.path.with_extension("new");
        let mut file = private(OpenOptions::new().create(true).truncate(true).write(true)).open(&next)?;
        serde_json::to_writer(&mut file, &Contents { version: VERSION, timers })?;
        file.sync_all()?;
        fs::rename(next, &self.path)
    }
}

/// Files that this makes are readable by this user alone. On Windows they are in the user's own folder.
fn private(options: &mut OpenOptions) -> &mut OpenOptions {
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(options, 0o600);
    options
}

/// One that rings, as the page shows it.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Ring {
    #[serde(flatten)]
    timer: Timer,
    late: bool,
}

/// What rings now. One that began to ring goes on until the file has it no more, also when the clock is set back.
#[derive(Clone, Default)]
pub struct Ringing {
    rings: Vec<Ring>,
}

impl Ringing {
    /// Takes in what the file has now. True when something began or ended.
    pub fn look(&mut self, timers: &[Timer], now: &Now) -> bool {
        let before = std::mem::take(&mut self.rings);
        for timer in timers {
            match before.iter().find(|ring| ring.timer == *timer) {
                Some(ring) => self.rings.push(ring.clone()),
                None if timer.is_due(now) => self.rings.push(Ring { timer: timer.clone(), late: timer.is_late(now) }),
                None => {}
            }
        }
        self.rings != before
    }

    pub fn rings(&self) -> &[Ring] {
        &self.rings
    }

    fn has(&self, timer: &Timer) -> bool {
        self.rings.iter().any(|ring| ring.timer == *timer)
    }

    pub fn stop(&self, timers: &mut Vec<Timer>) {
        timers.retain(|timer| !self.has(timer));
    }

    pub fn snooze(&self, timers: &mut [Timer], now: &Now) {
        for timer in timers.iter_mut().filter(|timer| self.has(timer)) {
            timer.when = When::Due(now.epoch + SNOOZE_S);
        }
    }
}

/// The time on this computer's clock, with the time zone of this moment.
#[cfg(unix)]
fn local_minute(epoch: i64) -> String {
    extern "C" {
        fn tzset();
    }
    let at = epoch as libc::time_t;
    // SAFETY: a zeroed `tm` is a valid one, and both pointers live through the call. `tzset` reads the zone again.
    let local = unsafe {
        let mut local: libc::tm = std::mem::zeroed();
        tzset();
        libc::localtime_r(&at, &mut local);
        local
    };
    format!("{:04}-{:02}-{:02}T{:02}:{:02}", local.tm_year + 1900, local.tm_mon + 1, local.tm_mday, local.tm_hour, local.tm_min)
}

#[cfg(windows)]
fn local_minute(epoch: i64) -> String {
    use windows_sys::Win32::Foundation::{FILETIME, SYSTEMTIME};
    use windows_sys::Win32::System::Time::{FileTimeToSystemTime, SystemTimeToTzSpecificLocalTime};
    const FROM_1601: i64 = 11_644_473_600;
    let ticks = (epoch + FROM_1601) as u64 * 10_000_000;
    let file = FILETIME { dwLowDateTime: ticks as u32, dwHighDateTime: (ticks >> 32) as u32 };
    // SAFETY: zeroed SYSTEMTIMEs are valid, every pointer lives through its call, and no zone means the present one.
    let local = unsafe {
        let (mut utc, mut local): (SYSTEMTIME, SYSTEMTIME) = std::mem::zeroed();
        FileTimeToSystemTime(&file, &mut utc);
        SystemTimeToTzSpecificLocalTime(std::ptr::null(), &utc, &mut local);
        local
    };
    format!("{:04}-{:02}-{:02}T{:02}:{:02}", local.wYear, local.wMonth, local.wDay, local.wHour, local.wMinute)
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
        Timer { id: id.into(), kind: Kind::Timer, when, text: String::new() }
    }

    fn now(epoch: i64, minute: &str) -> Now {
        Now { epoch, minute: minute.into(), late_before: minute.into() }
    }

    fn at(minute: &str) -> Timer {
        timer("at", When::At(minute.into()))
    }

    #[test]
    fn the_example_that_the_bridge_writes_is_read() {
        let example = TimersFile::new(Path::new(env!("CARGO_MANIFEST_DIR")).join("../protocol/timers.json")).load().unwrap();
        let kinds: Vec<_> = example.iter().map(|timer| timer.kind).collect();
        assert_eq!(kinds, [Kind::Timer, Kind::Alarm, Kind::Reminder]);
        assert_eq!(example[0].when, When::Due(1_798_304_400));
        assert_eq!(example[1].when, When::At("2026-12-27T06:30".into()));
        assert_eq!(example[2].text, "call Mia");
        let (dir, copy) = file();
        copy.save(example).unwrap();
        let read = |path: PathBuf| serde_json::from_str::<serde_json::Value>(&fs::read_to_string(path).unwrap()).unwrap();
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
            assert_eq!(fs::metadata(dir.path().join(name)).unwrap().permissions().mode() & 0o777, 0o600, "{name}");
        }
    }

    #[test]
    fn changes_at_the_same_time_all_count() {
        let (dir, _) = file();
        let path = dir.path().join("timers.json");
        let add = |who: usize| {
            let file = TimersFile::new(path.clone());
            move || (0..25).for_each(|n| file.change(|timers| timers.push(timer(&format!("{who}-{n}"), When::Due(1)))).unwrap())
        };
        let writers: Vec<_> = (0..3).map(|who| std::thread::spawn(add(who))).collect();
        writers.into_iter().for_each(|writer| writer.join().unwrap());
        assert_eq!(TimersFile::new(path).load().unwrap().len(), 75);
    }

    #[test]
    fn a_change_waits_for_the_other_program_only_so_long() {
        let (_dir, file) = file();
        let held = file.lock().unwrap();
        assert_eq!(file.change(Vec::clear).unwrap_err().kind(), io::ErrorKind::TimedOut);
        drop(held); // as when its program ends
        file.change(Vec::clear).unwrap();
    }

    #[test]
    fn a_length_of_time_goes_by_the_epoch_and_an_alarm_by_the_clock_on_the_wall() {
        let length = timer("a", When::Due(1000));
        assert!(!length.is_due(&now(999, "2026-12-27T09:00")) && length.is_due(&now(1000, "2026-12-27T03:00")));
        let alarm = at("2026-12-27T06:30");
        // The same moment in two time zones: the person flew west, and it is not half past six there yet.
        assert!(alarm.is_due(&now(5, "2026-12-27T06:30")) && !alarm.is_due(&now(5, "2026-12-27T00:30")));
    }

    #[test]
    fn an_alarm_in_the_hour_that_summer_time_skips_rings_when_it_begins() {
        let alarm = at("2027-03-28T02:30");
        assert!(!alarm.is_due(&now(1, "2027-03-28T01:59")) && alarm.is_due(&now(2, "2027-03-28T03:00")));
    }

    #[test]
    fn one_that_rings_goes_on_when_the_clock_goes_back() {
        let alarm = at("2026-10-25T02:50");
        let mut ringing = Ringing::default();
        assert!(ringing.look(std::slice::from_ref(&alarm), &now(1, "2026-10-25T02:50")));
        assert!(!ringing.look(&[alarm], &now(2, "2026-10-25T02:01")));
        assert_eq!(ringing.rings().len(), 1);
    }

    static ZONE: std::sync::Mutex<()> = std::sync::Mutex::new(());

    #[cfg(unix)]
    #[test]
    fn the_clock_on_the_wall_follows_the_time_zone() {
        let _alone = ZONE.lock().unwrap();
        // `local_minute` reads the variable again each time.
        let in_zone = |zone: &str, epoch| {
            std::env::set_var("TZ", zone);
            local_minute(epoch)
        };
        let before_summer = 1_806_195_599; // 2027-03-28 00:59:59 UTC
        assert_eq!(in_zone("Europe/Berlin", before_summer), "2027-03-28T01:59");
        assert_eq!(in_zone("Europe/Berlin", before_summer + 1), "2027-03-28T03:00");
        assert_eq!(in_zone("America/New_York", before_summer), "2027-03-27T20:59");
        std::env::remove_var("TZ");
    }

    #[test]
    fn one_from_while_the_app_was_closed_is_late() {
        let _alone = ZONE.lock().unwrap();
        let late = |when, epoch| timer("a", when).is_late(&Now::at(epoch));
        assert!(!late(When::Due(1000), 1060) && late(When::Due(1000), 1061));
        let epoch = 1_798_304_400;
        assert!(!late(When::At(local_minute(epoch)), epoch + 60) && late(When::At(local_minute(epoch)), epoch + 120));
    }

    #[test]
    fn stopping_and_snoozing_are_for_what_rings_only() {
        let (due, later) = (timer("due", When::Due(10)), timer("later", When::Due(99)));
        let mut timers = vec![due.clone(), later.clone()];
        let mut ringing = Ringing::default();
        ringing.look(&timers, &Now::at(10));
        let mut snoozed = timers.clone();
        ringing.snooze(&mut snoozed, &Now::at(20));
        assert_eq!(snoozed, [timer("due", When::Due(20 + SNOOZE_S)), later.clone()]);
        ringing.stop(&mut timers);
        assert_eq!(timers, [later]);
    }
}
