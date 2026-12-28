use std::io;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::Serialize;

use super::{Timer, When};

pub const SNOOZE_S: i64 = 9 * 60;
const LATE_S: i64 = 60;

#[derive(Clone, Debug)]
pub struct Now {
    pub epoch: i64,
    minute: String,
    late_before: String,
    snooze: i64,
}

impl Now {
    pub fn at(since: Duration) -> io::Result<Self> {
        let epoch = i64::try_from(since.as_secs()).map_err(|_| io::ErrorKind::InvalidInput)?;
        if epoch > 253402300799 - SNOOZE_S - 1 {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let snooze = epoch + SNOOZE_S + i64::from(since.subsec_nanos() != 0);
        Ok(Self {
            epoch,
            minute: local_minute(epoch)?,
            late_before: local_minute(epoch - LATE_S)?,
            snooze,
        })
    }

    pub fn read() -> io::Result<Self> {
        Self::at(SystemTime::now().duration_since(UNIX_EPOCH).map_err(io::Error::other)?)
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

#[derive(Clone, PartialEq, Serialize)]
#[cfg_attr(test, derive(Debug))]
pub struct Ring {
    #[serde(flatten)]
    timer: Timer,
    late: bool,
}

/// Keep ringing across a clock change until the schedule changes.
#[derive(Clone, Default)]
pub struct Ringing {
    rings: Vec<Ring>,
}

impl Ringing {
    pub fn look(&mut self, timers: &[Timer], now: &Now) -> bool {
        let before = std::mem::take(&mut self.rings);
        for timer in timers {
            match before.iter().find(|ring| ring.timer == *timer) {
                Some(ring) => self.rings.push(ring.clone()),
                None if timer.is_due(now) => self.rings.push(Ring {
                    timer: timer.clone(),
                    late: timer.is_late(now),
                }),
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
            timer.when = When::Due(now.snooze);
        }
    }
}

/// The time on this computer's clock, with the time zone of this moment.
#[cfg(unix)]
fn local_minute(epoch: i64) -> io::Result<String> {
    extern "C" {
        fn tzset();
    }
    let at = epoch as libc::time_t;
    // SAFETY: a zeroed `tm` is a valid one, and both pointers live through the call. `tzset` reads the zone again.
    let local = unsafe {
        let mut local: libc::tm = std::mem::zeroed();
        tzset();
        if libc::localtime_r(&at, &mut local).is_null() {
            return Err(io::Error::last_os_error());
        }
        local
    };
    Ok(format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}",
        local.tm_year + 1900,
        local.tm_mon + 1,
        local.tm_mday,
        local.tm_hour,
        local.tm_min
    ))
}

#[cfg(windows)]
fn local_minute(epoch: i64) -> io::Result<String> {
    use windows_sys::Win32::Foundation::{FILETIME, SYSTEMTIME};
    use windows_sys::Win32::System::Time::{FileTimeToSystemTime, SystemTimeToTzSpecificLocalTime};
    const FROM_1601: i64 = 11_644_473_600;
    let ticks = (epoch + FROM_1601) as u64 * 10_000_000;
    let file = FILETIME {
        dwLowDateTime: ticks as u32,
        dwHighDateTime: (ticks >> 32) as u32,
    };
    // SAFETY: zeroed SYSTEMTIMEs are valid, every pointer lives through its call, and no zone means the present one.
    let local = unsafe {
        let (mut utc, mut local): (SYSTEMTIME, SYSTEMTIME) = std::mem::zeroed();
        if FileTimeToSystemTime(&file, &mut utc) == 0
            || SystemTimeToTzSpecificLocalTime(std::ptr::null(), &utc, &mut local) == 0
        {
            return Err(io::Error::last_os_error());
        }
        local
    };
    Ok(format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}",
        local.wYear, local.wMonth, local.wDay, local.wHour, local.wMinute
    ))
}
#[cfg(test)]
mod tests {
    use super::*;
    fn timer(id: &str, when: When) -> Timer {
        Timer {
            id: id.into(),
            kind: super::super::Kind::Timer,
            when,
            text: String::new(),
        }
    }

    fn now(epoch: i64, minute: &str) -> Now {
        Now {
            epoch,
            minute: minute.into(),
            late_before: minute.into(),
            snooze: epoch + SNOOZE_S,
        }
    }

    fn at(minute: &str) -> Timer {
        timer("at", When::At(minute.into()))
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

    #[test]
    fn stopping_and_snoozing_are_for_what_rings_only() {
        let (due, later) = (timer("due", When::Due(10)), timer("later", When::Due(99)));
        let mut timers = vec![due.clone(), later.clone()];
        let mut ringing = Ringing::default();
        ringing.look(&timers, &now(10, "2026-01-01T10:00"));
        let mut snoozed = timers.clone();
        ringing.snooze(&mut snoozed, &now(20, "2026-01-01T10:00"));
        assert_eq!(snoozed, [timer("due", When::Due(20 + SNOOZE_S)), later.clone()]);
        ringing.stop(&mut timers);
        assert_eq!(timers, [later]);
    }

    #[test]
    fn only_a_new_deadline_changes_the_display() {
        let early = now(999, "2026-01-01T10:00");
        let later = now(1061, "2026-01-01T10:01");
        let mut ringing = Ringing::default();
        let mut entries = vec![timer("a", When::Due(1000))];
        assert!(!ringing.look(&entries, &early));
        assert!(ringing.look(&entries, &later));
        assert!(ringing.rings()[0].late);
        assert!(!ringing.look(&entries, &later));
        entries[0].when = When::Due(1500);
        ringing.stop(&mut entries);
        assert_eq!(entries.len(), 1);
        assert!(ringing.look(&entries, &later));
        assert!(ringing.rings().is_empty());
    }

    #[test]
    fn late_boundary_and_fractional_snooze() {
        let clock = Now::at(Duration::new(1060, 999_000_000)).unwrap();
        assert!(!timer("a", When::Due(1000)).is_late(&clock));
        assert!(timer("a", When::Due(999)).is_late(&clock));
        assert_eq!(clock.snooze, 1601);
        assert_eq!(Now::at(Duration::from_secs(1060)).unwrap().snooze, 1600);
        assert_eq!(clock.minute.len(), 16);
        assert_ne!(clock.late_before, clock.minute);
        assert!(Now::read().is_ok());
    }

    #[test]
    fn wall_clock_marks_only_earlier_minutes_late() {
        let mut clock = now(1060, "2026-01-01T10:05");
        clock.late_before = "2026-01-01T10:04".into();
        assert!(at("2026-01-01T10:03").is_late(&clock));
        assert!(!at("2026-01-01T10:04").is_late(&clock));
        assert!(!at("2026-01-01T10:05").is_late(&clock));
    }

    #[test]
    fn rejects_clocks_that_cannot_produce_a_valid_snooze() {
        assert!(Now::at(Duration::MAX).is_err());
        assert!(Now::at(Duration::from_secs(253402300799 - 540)).is_err());
        let last = Now::at(Duration::new(253402300799 - 541, 1)).unwrap();
        assert_eq!(last.snooze, 253402300799);
    }

    #[test]
    fn ring_payload_preserves_the_alarm_time_and_late_marker() {
        let mut ringing = Ringing::default();
        let alarm = at("2026-03-16T08:03");
        let later = at("2026-03-16T08:05");
        assert!(ringing.look(&[alarm, later], &now(123, "2026-03-16T08:04")));
        let result = serde_json::to_value(ringing.rings()).unwrap();
        assert_eq!(result[0]["at"], "2026-03-16T08:03");
        assert_eq!(result[0]["late"], true);
        assert_eq!(result.as_array().unwrap().len(), 1);
    }
}
