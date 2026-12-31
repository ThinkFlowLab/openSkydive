//! The update check: version compare, installer choice, GitHub's answers and the daily watcher.

use std::cell::RefCell;
use std::collections::VecDeque;
use std::path::Path;
use std::sync::mpsc::{self, Sender};
use std::sync::Mutex;
use std::time::{Duration, SystemTime};

use openskydive_lib::update::*;

fn v(text: &str) -> Version {
    Version::parse(text).unwrap()
}

fn release(tag: &str, assets: &[&str]) -> Release {
    Release {
        tag_name: tag.into(),
        html_url: format!("https://github.com/ThinkFlowLab/openSkydive/releases/tag/{tag}"),
        assets: assets
            .iter()
            .map(|name| Asset {
                name: (*name).into(),
                browser_download_url: format!("https://github.com/ThinkFlowLab/openSkydive/releases/download/{tag}/{name}"),
            })
            .collect(),
    }
}

const ALL: [&str; 4] = [
    "openSkydive-macOS.dmg",
    "openSkydive-Windows-setup.exe",
    "openSkydive-Linux.deb",
    "openSkydive-Linux.tar.xz",
];

struct Answer(Result<(u16, String), CheckError>);

impl Fetch for Answer {
    fn get(&self, url: &str) -> Result<(u16, String), CheckError> {
        assert_eq!(url, LATEST_RELEASE);
        self.0.clone()
    }
}

fn json(tag: &str) -> String {
    format!(
        r#"{{"tag_name":"{tag}","html_url":"https://github.com/ThinkFlowLab/openSkydive/releases/tag/{tag}","draft":false,
        "assets":[{{"name":"openSkydive-Linux.deb","size":1,
        "browser_download_url":"https://github.com/ThinkFlowLab/openSkydive/releases/download/{tag}/openSkydive-Linux.deb"}}]}}"#
    )
}

#[test]
fn versions_compare_by_number_not_by_text() {
    assert!(v("v0.10.0") > v("v0.9.9"));
    assert!(v("1.0.0") > v("v0.99.99"));
    assert!(v("v0.1.1") > v("0.1.0"));
    assert_eq!(v("v0.1.0"), v("0.1.0"));
}

#[test]
fn only_plain_release_numbers_are_versions() {
    for text in ["", "v", "0.1", "v0.1.0-rc.1", "0.1.0.0", "x1.2.3", "v1.-2.3", "v1.+2.3", "1..3", "latest"] {
        assert_eq!(Version::parse(text), None, "{text}");
    }
}

#[test]
fn each_system_gets_its_own_installer() {
    let newest = release("v0.2.0", &ALL);
    let link = |os| newer(v("0.1.0"), &newest, os).unwrap().unwrap().url;
    assert!(link(Os::MacOs).ends_with("/v0.2.0/openSkydive-macOS.dmg"));
    assert!(link(Os::Windows).ends_with("/v0.2.0/openSkydive-Windows-setup.exe"));
    assert!(link(Os::Linux).ends_with("/v0.2.0/openSkydive-Linux.deb"));
    assert!(link(Os::LinuxArchive).ends_with("/v0.2.0/openSkydive-Linux.tar.xz"));
}

#[test]
fn on_linux_only_a_program_the_package_installed_is_offered_the_package() {
    for (program, os) in [
        ("/usr/bin/openskydive", Os::Linux),
        ("/home/kai/openSkydive/bin/openskydive", Os::LinuxArchive),
        ("/home/kai/usr/bin/openskydive", Os::LinuxArchive),
        ("/usr/local/bin/openskydive", Os::LinuxArchive),
        ("/opt/openSkydive/bin/openskydive", Os::LinuxArchive),
    ] {
        assert_eq!(Os::on_linux(Path::new(program)), os, "{program}");
    }
}

#[test]
fn only_a_release_with_signed_update_files_can_be_installed_from_the_app() {
    let found = |assets: &[&str]| newer(v("0.1.0"), &release("v0.2.0", assets), Os::MacOs).unwrap().unwrap();
    assert!(!found(&ALL).signed);
    let signed = found(&["openSkydive-macOS.dmg", "latest.json"]);
    assert!(signed.signed);
    assert_eq!(
        signed.manifest(),
        "https://github.com/ThinkFlowLab/openSkydive/releases/download/v0.2.0/latest.json"
    );
}

#[test]
fn a_release_without_this_systems_installer_links_to_its_page() {
    let newest = release("v0.2.0", &["openSkydive-Linux.deb"]);
    let update = newer(v("0.1.0"), &newest, Os::MacOs).unwrap().unwrap();
    assert_eq!(
        update,
        Update {
            version: "v0.2.0".into(),
            url: "https://github.com/ThinkFlowLab/openSkydive/releases/tag/v0.2.0".into(),
            signed: false
        }
    );
}

#[test]
fn the_same_or_an_older_release_is_no_update() {
    assert_eq!(newer(v("0.1.0"), &release("v0.1.0", &ALL), Os::Linux), Ok(None));
    assert_eq!(newer(v("0.2.0"), &release("v0.1.9", &ALL), Os::Linux), Ok(None));
}

#[test]
fn a_tag_that_is_not_a_version_is_an_error() {
    let result = newer(v("0.1.0"), &release("nightly", &ALL), Os::Linux);
    assert!(matches!(result, Err(CheckError::BadReply(_))), "{result:?}");
}

#[test]
fn a_link_outside_github_is_never_offered() {
    let mut newest = release("v0.2.0", &ALL);
    newest.assets[2].browser_download_url = "file:///etc/passwd".into();
    let result = newer(v("0.1.0"), &newest, Os::Linux);
    assert!(matches!(result, Err(CheckError::BadReply(_))), "{result:?}");
}

#[test]
fn the_latest_release_is_read_from_githubs_answer() {
    let update = check(&Answer(Ok((200, json("v0.3.1")))), v("0.1.0"), Os::Linux).unwrap();
    assert_eq!(
        update.map(|u| u.url),
        Some("https://github.com/ThinkFlowLab/openSkydive/releases/download/v0.3.1/openSkydive-Linux.deb".into())
    );
}

#[test]
fn no_release_yet_is_a_404() {
    let result = check(&Answer(Ok((404, r#"{"message":"Not Found"}"#.into()))), v("0.1.0"), Os::MacOs);
    assert_eq!(result, Err(CheckError::NoRelease));
}

#[test]
fn a_rate_limit_or_an_outage_is_an_error() {
    assert_eq!(check(&Answer(Ok((403, String::new()))), v("0.1.0"), Os::MacOs), Err(CheckError::Status(403)));
    let offline = network(28, "timed out");
    assert_eq!(check(&Answer(Err(offline.clone())), v("0.1.0"), Os::MacOs), Err(offline));
}

#[test]
fn an_unreadable_answer_is_an_error() {
    let result = check(&Answer(Ok((200, "<html>".into()))), v("0.1.0"), Os::MacOs);
    assert!(matches!(result, Err(CheckError::BadReply(_))), "{result:?}");
}

fn network(code: i32, detail: &str) -> CheckError {
    CheckError::Network {
        code: Some(code),
        detail: detail.into(),
    }
}

#[test]
fn a_failure_that_repeats_is_logged_once_even_when_its_detail_changes() {
    let mut failures = Failures::default();
    let timeout = network(28, "Connection timed out after 1006 milliseconds");
    assert_eq!(failures.note(&Err(timeout.clone())), Some(timeout));
    assert_eq!(failures.note(&Err(network(28, "Connection timed out after 1002 milliseconds"))), None);
    assert_eq!(failures.note(&Err(network(6, "Could not resolve host"))), Some(network(6, "Could not resolve host")));
    assert_eq!(failures.note(&Err(CheckError::NoRelease)), Some(CheckError::NoRelease));
    assert_eq!(failures.note(&Err(CheckError::NoRelease)), None);
    assert_eq!(failures.note(&Ok(None)), None);
    assert_eq!(failures.note(&Err(CheckError::NoRelease)), Some(CheckError::NoRelease));
}

const HOUR: Duration = Duration::from_secs(3600);

#[test]
fn a_check_is_due_once_a_day_of_wall_clock_time_has_passed() {
    let t0 = SystemTime::UNIX_EPOCH + 1000 * HOUR;
    assert!(due(None, t0, DAILY.every));
    assert!(!due(Some(t0), t0 + 23 * HOUR, DAILY.every));
    assert!(due(Some(t0), t0 + 24 * HOUR, DAILY.every));
    assert!(due(Some(t0), t0 - HOUR, DAILY.every), "a clock set back checks again");
}

#[test]
fn the_watcher_wakes_often_enough_to_notice_a_day_passed_during_sleep() {
    assert!(DAILY.tick <= HOUR && DAILY.tick < DAILY.every);
}

/// Answers in order and refuses to be asked once more than it has answers for.
struct Answers(Mutex<VecDeque<Result<(u16, String), CheckError>>>);

impl Fetch for Answers {
    fn get(&self, _url: &str) -> Result<(u16, String), CheckError> {
        self.0.lock().unwrap().pop_front().expect("asked more often than expected")
    }
}

/// Reads the clock once per round; the watch ends after the last reading, once its nudges are drained.
struct Recorder {
    switch: RefCell<VecDeque<bool>>,
    clock: RefCell<VecDeque<SystemTime>>,
    nudge: RefCell<Option<Sender<Wake>>>,
    shown: RefCell<Vec<Option<String>>>,
    checked: RefCell<Vec<LastCheck>>,
    logged: RefCell<Vec<CheckError>>,
}

impl Host for Recorder {
    fn checks_on(&self) -> bool {
        let mut switch = self.switch.borrow_mut();
        match switch.len() {
            1 => switch[0],
            _ => switch.pop_front().unwrap(),
        }
    }
    fn now(&self) -> SystemTime {
        let mut clock = self.clock.borrow_mut();
        let now = clock.pop_front().expect("read the clock more often than expected");
        if clock.is_empty() {
            self.nudge.borrow_mut().take();
        }
        now
    }
    fn show(&self, update: Option<Update>) {
        self.shown.borrow_mut().push(update.map(|u| u.version));
    }
    fn checked(&self, outcome: LastCheck) {
        self.checked.borrow_mut().push(outcome);
    }
    fn log(&self, error: &CheckError) {
        self.logged.borrow_mut().push(error.clone());
    }
}

/// Runs the watcher over these rounds, `hours` after the first, with `wakes` waiting from the start.
fn watched(switch: &[bool], hours: &[u32], wakes: Vec<Wake>, answers: Vec<Result<(u16, String), CheckError>>) -> Recorder {
    let (nudge, woken) = mpsc::channel();
    wakes.into_iter().for_each(|wake| nudge.send(wake).unwrap());
    let t0 = SystemTime::UNIX_EPOCH + 1000 * HOUR;
    let host = Recorder {
        switch: RefCell::new(switch.iter().copied().collect()),
        clock: RefCell::new(hours.iter().map(|h| t0 + *h * HOUR).collect()),
        nudge: RefCell::new(Some(nudge)),
        shown: RefCell::default(),
        checked: RefCell::default(),
        logged: RefCell::default(),
    };
    let fetch = Answers(Mutex::new(answers.into()));
    let timing = Timing {
        every: DAILY.every,
        tick: Duration::from_millis(1),
    };
    watch(&host, &fetch, v("0.1.0"), Os::Linux, &woken, timing);
    assert!(fetch.0.lock().unwrap().is_empty(), "some answers were never asked for");
    host
}

#[test]
fn the_check_runs_at_launch_and_again_only_after_a_day() {
    let host = watched(&[true], &[0, 1, 25], vec![], vec![Ok((200, json("v0.1.0"))), Ok((200, json("v0.2.0")))]);
    assert_eq!(*host.shown.borrow(), vec![Some("v0.2.0".to_string())]);
}

#[test]
fn a_nudge_checks_at_once() {
    let host = watched(&[true], &[0, 0], vec![Wake::SwitchChanged], vec![Ok((200, json("v0.1.0"))), Ok((200, json("v0.2.0")))]);
    assert_eq!(*host.shown.borrow(), vec![Some("v0.2.0".to_string())]);
}

#[test]
fn a_newer_release_is_shown_once_while_it_stays_the_newest() {
    let host = watched(&[true], &[0, 25], vec![], vec![Ok((200, json("v0.2.0"))), Ok((200, json("v0.2.0")))]);
    assert_eq!(*host.shown.borrow(), vec![Some("v0.2.0".to_string())]);
    assert!(host.logged.borrow().is_empty());
}

#[test]
fn a_failed_check_keeps_the_update_shown_and_is_logged_once() {
    let answers = vec![
        Ok((200, json("v0.2.0"))),
        Err(network(28, "timed out after 1006 milliseconds")),
        Err(network(28, "timed out after 1002 milliseconds")),
    ];
    let host = watched(&[true], &[0, 25, 50], vec![], answers);
    assert_eq!(*host.shown.borrow(), vec![Some("v0.2.0".to_string())]);
    assert_eq!(*host.logged.borrow(), vec![network(28, "timed out after 1006 milliseconds")]);
}

#[test]
fn switching_checks_off_hides_the_update_and_asks_nothing() {
    let host = watched(&[true, false], &[0, 0], vec![Wake::SwitchChanged], vec![Ok((200, json("v0.2.0")))]);
    assert_eq!(*host.shown.borrow(), vec![Some("v0.2.0".to_string()), None]);
    assert_eq!(*host.checked.borrow(), vec![LastCheck::Done, LastCheck::NotYet]);
}

#[test]
fn a_click_that_fails_does_not_bring_back_what_switching_off_hid() {
    let (wake, _over) = click();
    let answers = vec![Ok((200, json("v0.2.0"))), Err(network(28, "timed out"))];
    let host = watched(&[true, false], &[0, 0], vec![Wake::SwitchChanged, wake], answers);
    assert_eq!(*host.shown.borrow(), vec![Some("v0.2.0".to_string()), None]);
    assert!(matches!(host.checked.borrow().last(), Some(LastCheck::Failed(_))));
}

/// A click on Check now, and where the click hears that its check is over.
fn click() -> (Wake, mpsc::Receiver<()>) {
    let (done, over) = mpsc::channel();
    (Wake::CheckNow(done), over)
}

#[test]
fn check_now_asks_github_when_the_daily_check_is_off() {
    let (wake, over) = click();
    let host = watched(&[false], &[0, 0], vec![wake], vec![Ok((200, json("v0.2.0")))]);
    assert_eq!(*host.shown.borrow(), vec![Some("v0.2.0".to_string())]);
    assert_eq!(*host.checked.borrow(), vec![LastCheck::Done]);
    assert_eq!(over.recv(), Ok(()));
}

#[test]
fn what_check_now_found_stays_and_the_daily_check_stays_off() {
    let (wake, _over) = click();
    let host = watched(&[false], &[0, 0, 25, 50], vec![wake], vec![Ok((200, json("v0.2.0")))]);
    assert_eq!(*host.shown.borrow(), vec![Some("v0.2.0".to_string())]);
}

#[test]
fn clicks_that_wait_together_make_one_request_and_all_hear_its_end() {
    let ((first, first_over), (second, second_over)) = (click(), click());
    let host = watched(&[false], &[0, 0], vec![first, second], vec![Ok((200, json("v0.1.0")))]);
    assert_eq!(*host.checked.borrow(), vec![LastCheck::Done]);
    assert_eq!((first_over.recv(), second_over.recv()), (Ok(()), Ok(())));
}

#[test]
fn a_failed_check_reports_its_reason_each_time_and_a_working_one_clears_it() {
    let failed = || Err(network(28, "timed out"));
    let host = watched(&[true], &[0, 25, 50], vec![], vec![failed(), failed(), Ok((200, json("v0.1.0")))]);
    let reason = LastCheck::Failed(network(28, "timed out").said());
    assert_eq!(*host.checked.borrow(), vec![reason.clone(), reason.clone(), LastCheck::Done]);
    let sent = serde_json::to_value(reason).unwrap();
    assert_eq!(sent["failed"]["text"], "could not reach GitHub: timed out");
    assert_eq!(sent["failed"]["say"], serde_json::json!({ "code": "core.update.unreachable", "values": { "detail": "timed out" } }));
}

#[test]
fn check_now_counts_as_the_days_check() {
    let (wake, _over) = click();
    let answers = vec![Ok((200, json("v0.1.0"))), Ok((200, json("v0.1.0"))), Ok((200, json("v0.2.0")))];
    let host = watched(&[true], &[0, 20, 25, 44], vec![wake], answers);
    assert_eq!(host.checked.borrow().len(), 3);
}

#[test]
fn the_last_check_reaches_the_page_as_it_reads_it() {
    let json = |outcome: LastCheck| serde_json::to_value(outcome).unwrap();
    assert_eq!(json(LastCheck::NotYet), "notYet");
    assert_eq!(json(LastCheck::Done), "done");
    assert_eq!(json(LastCheck::Failed("why".into())), serde_json::json!({ "failed": "why" }));
}

#[test]
fn a_changed_switch_wakes_the_watcher_and_an_unchanged_one_does_not() {
    let (nudge, wakes) = mpsc::channel();
    nudge_on_change(&nudge, true, true).unwrap();
    assert!(wakes.try_recv().is_err());
    nudge_on_change(&nudge, false, true).unwrap();
    nudge_on_change(&nudge, true, false).unwrap();
    assert_eq!(wakes.try_iter().count(), 2);
    drop(wakes);
    assert!(nudge_on_change(&nudge, false, true).is_err());
}

#[test]
fn curl_that_cannot_fetch_is_a_network_error_with_its_exit_code() {
    let result = Curl.get("file:///no/such/openskydive/file");
    assert!(matches!(result, Err(CheckError::Network { code: Some(37), .. })), "{result:?}");
}

#[test]
fn curls_output_splits_into_body_and_status() {
    assert_eq!(split_status("{\"a\":1}\n200"), Some((200, "{\"a\":1}".to_string())));
    assert_eq!(split_status("\n404"), Some((404, String::new())));
    assert_eq!(split_status("no status"), None);
}
