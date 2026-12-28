use std::io;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};

use super::{Now, Ring, Ringing, TimersFile};

const UNREAD_AFTER: u32 = 3;

pub struct Alarm {
    file: TimersFile,
    revision: u64,
    ringing: Ringing,
    failures: u32,
    dismissed: bool,
}

#[derive(Clone, PartialEq, Serialize)]
#[cfg_attr(test, derive(Debug))]
pub struct Shown {
    pub revision: u64,
    pub rings: Vec<Ring>,
    pub unread: Option<String>,
}

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Answer {
    Stop,
    Snooze,
    Close,
}

impl Alarm {
    pub fn new(path: PathBuf) -> Self {
        Self {
            file: TimersFile::new(path),
            revision: 0,
            ringing: Ringing::default(),
            failures: 0,
            dismissed: false,
        }
    }

    fn warning(&self) -> bool {
        self.failures >= UNREAD_AFTER && !self.dismissed
    }

    pub fn shown(&self) -> Shown {
        Shown {
            revision: self.revision,
            rings: self.ringing.rings().to_vec(),
            unread: self.warning().then(|| self.file.path().display().to_string()),
        }
    }

    pub fn look(&mut self, now: &Now) -> bool {
        let warned = self.warning();
        let changed = match self.file.load() {
            Ok(timers) => {
                self.failures = 0;
                self.dismissed = false;
                self.ringing.look(&timers, now) || warned
            }
            Err(error) => {
                self.failures = self.failures.saturating_add(1);
                let new_warning = !warned && self.warning();
                if new_warning {
                    eprintln!("openSkydive: cannot read the timer schedule: {}", error.kind());
                }
                new_warning
            }
        };
        if changed {
            self.revision += 1;
            return true;
        }
        false
    }

    fn dismiss_warning(&mut self) -> io::Result<()> {
        if !self.warning() {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        self.dismissed = true;
        self.revision += 1;
        Ok(())
    }

    pub fn answer(&mut self, answer: Answer, revision: u64, now: &Now) -> io::Result<()> {
        if self.revision != revision {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        match answer {
            Answer::Close => return self.dismiss_warning(),
            _ if self.ringing.rings().is_empty() => return Err(io::ErrorKind::InvalidInput.into()),
            Answer::Stop => self.file.change(|timers| self.ringing.stop(timers))?,
            Answer::Snooze => self.file.change(|timers| self.ringing.snooze(timers, now))?,
        }
        // A clock rollback can give a snoozed alarm its original deadline.
        self.ringing = Ringing::default();
        if !self.look(now) {
            self.revision += 1;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::time::Duration;

    const DUE: &str = r#"{"version":1,"timers":[{"id":"a","kind":"timer","due":1000}]}"#;

    fn alarm(contents: &str) -> (tempfile::TempDir, Alarm) {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("timers.json");
        fs::write(&path, contents).unwrap();
        (dir, Alarm::new(path))
    }

    fn now(seconds: u64) -> Now {
        Now::at(Duration::from_secs(seconds)).unwrap()
    }

    #[test]
    fn snoozing_after_rollback_can_reuse_the_original_deadline() {
        let (_dir, mut alarm) = alarm(DUE);
        assert!(alarm.look(&now(1000)));
        assert!(!alarm.look(&now(460)));
        alarm.answer(Answer::Snooze, 1, &now(460)).unwrap();
        assert!(alarm.shown().rings.is_empty());
        assert_eq!(alarm.shown().revision, 2);
        assert!(!alarm.look(&now(999)));
        assert!(alarm.look(&now(1000)));
        assert_eq!(alarm.shown().rings.len(), 1);
    }

    #[test]
    fn recovery_removes_the_warning_even_when_nothing_rings() {
        let (dir, mut alarm) = alarm("broken");
        for _ in 0..3 {
            alarm.look(&now(99));
        }
        assert!(alarm.shown().unread.is_some());
        fs::write(dir.path().join("timers.json"), DUE).unwrap();
        assert!(alarm.look(&now(99)));
        assert!(alarm.shown().unread.is_none());
        assert_eq!(alarm.shown().revision, 2);
    }

    #[test]
    fn unreadable_at_startup_waits_for_three_consecutive_failures() {
        let (_dir, mut alarm) = alarm("broken");
        assert!(!alarm.look(&now(1000)));
        assert!(!alarm.look(&now(1001)));
        assert!(alarm.look(&now(1002)));
        assert!(alarm.shown().unread.is_some());
        assert!(alarm.answer(Answer::Stop, 1, &now(1003)).is_err());
        assert!(alarm.answer(Answer::Snooze, 1, &now(1003)).is_err());
        alarm.answer(Answer::Close, 1, &now(1003)).unwrap();
        assert!(!alarm.look(&now(1004)));
        assert!(alarm.answer(Answer::Close, 2, &now(1004)).is_err());
    }

    #[test]
    fn only_a_change_to_the_display_advances_the_revision() {
        let (_dir, mut alarm) = alarm(DUE);
        assert_eq!(alarm.shown().revision, 0);
        assert!(!alarm.look(&now(999)));
        assert!(alarm.look(&now(1000)));
        assert_eq!(alarm.shown().rings.len(), 1);
        assert!(!alarm.look(&now(1001)));
        assert_eq!(alarm.shown().revision, 1);
        alarm.answer(Answer::Stop, 1, &now(1002)).unwrap();
        assert_eq!(
            alarm.shown(),
            Shown {
                revision: 2,
                rings: vec![],
                unread: None
            }
        );
        assert!(!alarm.look(&now(1003)));
    }

    #[test]
    fn snooze_is_for_the_displayed_alarm_only() {
        let (_dir, mut alarm) = alarm(DUE);
        alarm.look(&now(1000));
        alarm.answer(Answer::Snooze, 1, &now(1010)).unwrap();
        assert!(alarm.shown().rings.is_empty());
        assert!(!alarm.look(&now(1549)));
        assert!(alarm.look(&now(1550)));
        assert_eq!(alarm.shown().rings.len(), 1);
    }

    #[test]
    fn stale_answers_cannot_stop_a_new_alarm() {
        let (dir, mut alarm) = alarm(DUE);
        alarm.look(&now(1000));
        let path = dir.path().join("timers.json");
        let changed = DUE.replace("1000", "1001");
        fs::write(&path, &changed).unwrap();
        assert!(alarm.look(&now(1001)));
        for answer in [Answer::Snooze, Answer::Stop, Answer::Close] {
            assert!(alarm.answer(answer, 1, &now(1001)).is_err());
        }
        assert_eq!(fs::read_to_string(path).unwrap(), changed);
    }

    #[test]
    fn an_edit_after_display_survives_a_click_before_the_next_poll() {
        let (dir, mut alarm) = alarm(DUE);
        alarm.look(&now(1000));
        let path = dir.path().join("timers.json");
        fs::write(&path, DUE.replace("1000", "1001")).unwrap();
        alarm.answer(Answer::Stop, 1, &now(1001)).unwrap();
        assert_eq!(alarm.shown().rings.len(), 1);
        assert_eq!(alarm.shown().revision, 2);
    }

    #[test]
    fn unreadable_schedule_warns_once_until_recovery_and_keeps_ringing() {
        let (dir, mut alarm) = alarm(DUE);
        alarm.look(&now(1000));
        let path = dir.path().join("timers.json");
        fs::write(&path, "broken").unwrap();
        let looks: Vec<_> = (0..5).map(|_| alarm.look(&now(1001))).collect();
        assert_eq!(looks, [false, false, true, false, false]);
        assert_eq!(alarm.shown().unread, Some(path.display().to_string()));
        assert_eq!(alarm.shown().rings.len(), 1);
        assert!(alarm.answer(Answer::Stop, 2, &now(1001)).is_err());
        alarm.answer(Answer::Close, 2, &now(1001)).unwrap();
        assert_eq!(alarm.shown().unread, None);
        assert_eq!(alarm.shown().revision, 3);
        assert!(!alarm.look(&now(1002)));
        assert_eq!(fs::read_to_string(&path).unwrap(), "broken");
        fs::write(&path, DUE).unwrap();
        assert!(!alarm.look(&now(1002)));
        fs::write(&path, "broken").unwrap();
        assert!(!alarm.look(&now(1003)));
        assert!(!alarm.look(&now(1004)));
        assert!(alarm.look(&now(1005)));
    }
}
