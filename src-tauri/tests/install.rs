//! Installing a newer release: the order of its steps, where it may install, and what it refuses to install.

use std::cell::RefCell;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::Path;
use std::sync::{mpsc, Arc};
use std::time::Duration;

use openskydive_lib::install::*;
use openskydive_lib::programs::{another_in, stays};
#[cfg(any(windows, target_os = "macos"))]
use openskydive_lib::programs::runs_from;
use openskydive_lib::said::Said;
use openskydive_lib::update::{Os, Update};

/// Plays the app: each step answers as told, and every state shown is kept.
struct App {
    download: RefCell<Option<Result<&'static str, Stop>>>,
    idle: bool,
    copy: Result<bool, Said>,
    others: Result<bool, Said>,
    cancelled: bool,
    install: Result<(), Said>,
    shown: RefCell<Vec<Install>>,
    did: RefCell<Vec<String>>,
}

fn app(download: Result<&'static str, Stop>) -> App {
    App {
        download: RefCell::new(Some(download)),
        idle: true,
        copy: Ok(false),
        others: Ok(false),
        cancelled: false,
        install: Ok(()),
        shown: RefCell::default(),
        did: RefCell::default(),
    }
}

impl Host for App {
    type Package = &'static str;
    fn show(&self, state: Install) {
        self.shown.borrow_mut().push(state);
    }
    fn copy_open(&self) -> Result<bool, Said> {
        self.copy.clone()
    }
    fn download(&self) -> Result<&'static str, Stop> {
        self.download.borrow_mut().take().expect("downloaded twice")
    }
    fn close(&self) -> bool {
        self.idle
    }
    fn commit(&self) -> bool {
        if !self.cancelled {
            self.show(Install::Installing);
        }
        !self.cancelled
    }
    fn others_open(&self) -> Result<bool, Said> {
        self.others.clone()
    }
    fn install(&self, package: &&'static str) -> Result<(), Said> {
        self.did.borrow_mut().push(format!("installed {package}"));
        self.install.clone()
    }
    fn reopen(&self) {
        self.did.borrow_mut().push("reopened".into());
    }
}

const DOWNLOADING: Install = Install::Downloading { percent: None };

#[test]
fn it_downloads_then_installs() {
    let app = app(Ok("v2"));
    assert_eq!(run(&app, None), None);
    assert_eq!(*app.shown.borrow(), [DOWNLOADING, Install::Installing]);
    assert_eq!(*app.did.borrow(), ["installed v2"]);
}

/// How the last state names itself, and which sentence it gives.
fn why(app: &App) -> (&'static str, Option<String>) {
    match app.shown.borrow().last() {
        Some(Install::Ready { why }) => ("ready", why.code().map(String::from)),
        Some(Install::Failed { why }) => ("failed", why.code().map(String::from)),
        other => panic!("gives no reason: {other:?}"),
    }
}

#[test]
fn a_running_task_keeps_the_download_for_the_next_click() {
    let busy = App { idle: false, ..app(Ok("v2")) };
    let kept = run(&busy, None);
    assert_eq!(kept, Some("v2"));
    assert_eq!(busy.shown.borrow()[..2], [DOWNLOADING, Install::Installing]);
    assert_eq!(why(&busy), ("ready", Some("core.update.taskRuns".into())));
    assert!(busy.did.borrow().is_empty());

    let idle = app(Err(Stop::Failed("not asked again".into())));
    assert_eq!(run(&idle, kept), None);
    assert_eq!(*idle.shown.borrow(), [Install::Installing]);
    assert_eq!(*idle.did.borrow(), ["installed v2"]);
}

#[test]
fn another_agent_that_uses_the_app_stops_it_and_tasks_are_taken_again() {
    let app = App { others: Ok(true), ..app(Ok("v2")) };
    assert_eq!(run(&app, None), Some("v2"));
    assert_eq!(why(&app), ("ready", Some("core.update.othersOpen".into())));
    assert_eq!(*app.did.borrow(), ["reopened"]);
}

#[test]
fn when_the_running_programs_cannot_be_listed_nothing_is_installed() {
    let app = App { others: Err("no list".into()), ..app(Ok("v2")) };
    assert_eq!(run(&app, None), None);
    assert_eq!(app.shown.borrow().last(), Some(&Install::Failed { why: "no list".into() }));
    assert_eq!(*app.did.borrow(), ["reopened"]);
}

#[test]
fn a_cancel_that_comes_as_the_download_ends_still_counts() {
    let app = App { cancelled: true, idle: false, ..app(Ok("v2")) };
    assert_eq!(run(&app, None), None);
    assert_eq!(*app.shown.borrow(), [DOWNLOADING, Install::Idle]);
    assert!(app.did.borrow().is_empty());
}

#[test]
fn a_cancel_counts_until_the_install_begins_and_not_for_the_next_click() {
    let installer = Installer::default();
    assert!(installer.begin());
    installer.cancel();
    assert!(!installer.commit());
    installer.set(Install::Idle);
    assert!(installer.begin());
    assert!(installer.commit());
    assert_eq!(installer.state(), Install::Installing);
}

#[test]
fn progress_is_a_whole_percent_and_a_file_over_a_gigabyte_is_too_large() {
    let shown = [(0, 200), (99, 200), (100, 200), (200, 200), (300, 200), (5, 0)].map(|(got, whole)| percent_of(got, whole));
    assert_eq!(shown, [Some(0), Some(49), Some(50), Some(100), Some(100), None]);
    assert_eq!([too_large(1 << 30), too_large((1 << 30) + 1)], [false, true]);
}

#[test]
fn a_failed_install_takes_tasks_again_and_drops_the_download() {
    let app = App { install: Err("no space left".into()), ..app(Ok("v2")) };
    assert_eq!(run(&app, None), None);
    assert_eq!(app.shown.borrow().last(), Some(&Install::Failed { why: "no space left".into() }));
    assert_eq!(*app.did.borrow(), ["installed v2", "reopened"]);
}

#[test]
fn a_cancelled_download_leaves_nothing_and_a_failed_one_says_why() {
    let cancelled = app(Err(Stop::Cancelled));
    assert_eq!(run(&cancelled, None), None);
    assert_eq!(*cancelled.shown.borrow(), [DOWNLOADING, Install::Idle]);

    let failed = app(Err(Stop::Failed("the network went away".into())));
    assert_eq!(run(&failed, None), None);
    assert_eq!(*failed.shown.borrow(), [DOWNLOADING, Install::Failed { why: "the network went away".into() }]);
    assert!(cancelled.did.borrow().is_empty() && failed.did.borrow().is_empty());
}

#[test]
fn only_an_installed_app_with_an_update_key_can_install() {
    let mac = |exe: &str| can_install(Os::MacOs, Path::new(exe), "key");
    assert!(mac("/Applications/openSkydive.app/Contents/MacOS/openskydive"));
    assert!(mac("/Users/me/Applications/openSkydive.app/Contents/MacOS/openskydive"));
    for elsewhere in [
        "/Volumes/openSkydive/openSkydive.app/Contents/MacOS/openskydive",
        "/private/var/folders/x/T/AppTranslocation/1/d/openSkydive.app/Contents/MacOS/openskydive",
        "/Users/me/openSkydive/src-tauri/target/release/openskydive",
    ] {
        assert!(!mac(elsewhere), "{elsewhere}");
    }
    let folder = tempfile::tempdir().unwrap();
    let exe = folder.path().join("openskydive.exe");
    assert!(!can_install(Os::Windows, &exe, "key"));
    std::fs::write(folder.path().join("uninstall.exe"), "").unwrap();
    assert!(can_install(Os::Windows, &exe, "key"));
    assert!(!can_install(Os::Windows, &exe, "\n"));
    assert!(!can_install(Os::Linux, &exe, "key"));
}

#[test]
fn a_click_installs_the_release_it_was_shown_beside_and_no_other() {
    let release = |signed| Update { version: "v0.2.0".into(), url: "https://x".into(), signed };
    assert_eq!(chosen(Some(release(true)), "v0.2.0", true), Ok(release(true)));
    let newer = chosen(Some(release(true)), "v0.1.9", true).unwrap_err();
    assert!(newer.english().contains("v0.2.0 is out now"), "{newer}");
    for (found, here) in [(None, true), (Some(release(false)), true), (Some(release(true)), false)] {
        assert_eq!(chosen(found, "v0.2.0", here).map_err(|why| why.code().map(String::from)), Err(Some("core.update.notHere".into())));
    }
    assert!(!here(), "a test program is no installed app");
}

#[test]
fn an_update_replaces_the_whole_bundle_or_install_folder() {
    let mac = Path::new("/Applications/openSkydive.app/Contents/MacOS/openskydive");
    assert_eq!(app_folder(mac), Path::new("/Applications/openSkydive.app"));
    assert_eq!(app_folder(Path::new("/x/openSkydive/openskydive.exe")), Path::new("/x/openSkydive"));
}

#[test]
fn the_agents_programs_get_a_moment_to_end() {
    let looks = RefCell::new(0);
    let ends_at = |last: u32| {
        *looks.borrow_mut() = 0;
        stays(Duration::from_millis(250), || {
            *looks.borrow_mut() += 1;
            Ok(*looks.borrow() < last)
        })
    };
    assert_eq!((ends_at(2), *looks.borrow()), (Ok(false), 2));
    assert_eq!(ends_at(u32::MAX), Ok(true));
    assert!((2..=4).contains(&*looks.borrow()), "{looks:?}");
    assert_eq!(stays(Duration::ZERO, || Err("no list".into())), Err("no list".into()));
}

#[cfg(unix)] // On Windows the installer opens the new app.
#[test]
fn it_quits_without_an_error_once_the_new_app_waits_to_open() {
    let code = RefCell::new(None);
    reopen_after_exit(Path::new("/no/such/openSkydive.app"), |quit| *code.borrow_mut() = Some(quit)).unwrap();
    assert_eq!(*code.borrow(), Some(0));
}

#[test]
fn the_page_reads_each_state_as_it_is_written() {
    let json = |state: Install| serde_json::to_value(state).unwrap();
    assert_eq!(json(Install::Idle), serde_json::json!({ "state": "idle" }));
    let half = Install::Downloading { percent: Some(50) };
    assert_eq!(json(half), serde_json::json!({ "state": "downloading", "percent": 50 }));
    assert_eq!(json(Install::Ready { why: "w".into() }), serde_json::json!({ "state": "ready", "why": "w" }));
    assert_eq!(json(Install::Failed { why: "w".into() }), serde_json::json!({ "state": "failed", "why": "w" }));
}

#[test]
fn only_one_install_runs_at_a_time() {
    let installer = Installer::default();
    assert!(installer.begin());
    assert!(!installer.begin());
    installer.set(Install::Installing);
    assert!(!installer.begin());
    for over in [Install::Idle, Install::Ready { why: "w".into() }, Install::Failed { why: "w".into() }] {
        installer.set(over);
        assert!(installer.begin());
    }
}

#[test]
fn another_program_in_the_folder_is_told_from_this_one_and_from_a_folder_with_a_longer_name() {
    let list = "    1 /sbin/launchd\n  70 /Apps/openSkydive.app/Contents/MacOS/openskydive\n 71 /Apps/openSkydive.app/x y/python3\n\n";
    let another = |own, place: &str| another_in(list, own, &[place.into()]);
    assert_eq!(another(70, "/Apps/openSkydive.app"), Ok(true));
    assert_eq!(another(71, "/Apps/openSkydive.app/x y"), Ok(false));
    assert_eq!(another(1, "/Apps/openSkydive.app/x y/python3"), Ok(true));
    assert_eq!(another(1, "/Apps/openSkydive"), Ok(false));
    assert_eq!(another_in(list, 1, &["/none".into(), "/Apps".into()]), Ok(true));
}

#[test]
fn a_list_without_this_program_is_a_failed_one() {
    for list in ["", "1 /sbin/launchd\n"] {
        assert!(another_in(list, 70, &["/Apps".into()]).is_err(), "{list:?}");
    }
}

#[test]
fn a_second_copy_of_the_app_stops_it_before_the_download() {
    let second = App { copy: Ok(true), ..app(Ok("v2")) };
    assert_eq!(run(&second, None), None);
    assert_eq!((second.shown.borrow().len(), why(&second)), (2, ("failed", Some("core.update.othersOpen".into()))));
    let unknown = App { copy: Err("no list".into()), ..app(Ok("v2")) };
    run(&unknown, None);
    assert_eq!(unknown.shown.borrow().last(), Some(&Install::Failed { why: "no list".into() }));
    assert!(second.download.borrow().is_some() && unknown.download.borrow().is_some(), "it was downloaded");
}

#[test]
#[ignore = "run by the test below, as a program of another folder"]
fn sleeper() {
    std::thread::sleep(Duration::from_secs(30));
}

#[cfg(any(windows, target_os = "macos"))]
#[test]
fn a_program_that_runs_from_the_folder_is_found_and_this_one_is_not() {
    let own = std::env::current_exe().unwrap();
    assert_eq!(runs_from(&own), Ok(false));
    let folder = tempfile::tempdir().unwrap();
    assert_eq!(runs_from(folder.path()), Ok(false));
    // A copy of these tests, because macOS ends a copied system program at once.
    let program = folder.path().join("sleeper.exe");
    std::fs::copy(&own, &program).unwrap();
    let mut child = std::process::Command::new(&program);
    let mut child = child.args(["--exact", "sleeper", "--ignored"]).stdout(std::process::Stdio::null()).spawn().unwrap();
    let found = (0..30).any(|_| {
        std::thread::sleep(Duration::from_millis(100));
        runs_from(folder.path()).unwrap()
    });
    child.kill().unwrap();
    child.wait().unwrap();
    assert!(found);
}

// Made for these tests with `tauri signer`; the private keys were deleted. Each signs "the new app".
const KEY: &str = "dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXk6IDY2MzlEOTg2MkJGNjc3RkEKUldUNmQvWXJodGs1WnB3TWd6ZE5FeE0zRnAybnhBTHRXZ3hlemJDZDEvNEdpcWNCR1l3Q25rdy8K";
const GOOD: &str = "dW50cnVzdGVkIGNvbW1lbnQ6IHNpZ25hdHVyZSBmcm9tIHRhdXJpIHNlY3JldCBrZXkKUlVUNmQvWXJodGs1Wm1URE0xbGdFaldnb29rbnFwWVB0RjRSS1h5QVR5bVdheTFmUnVMMmNzU2lsZENWSVAzNkNxMktYNmhaWUkxZVJTVk14NUlXQWc4ekE5WW1Zcll1Z0E0PQp0cnVzdGVkIGNvbW1lbnQ6IHRpbWVzdGFtcDoxNzk4MDQ2NzMyCWZpbGU6cGF5bG9hZAl2ZXJzaW9uOjIuMC4wCjVkZE0vYUFubU1vUkJlL0tYbUlBN1J4MktDOE5ydWN0S3hjbVUyZSttRk1LYm82VzBWbFZHMjZHczFZQjdnQzhpV2lWOCszVVNmem82azRpOGNYMUNBPT0K";
const OTHER_KEY: &str = "dW50cnVzdGVkIGNvbW1lbnQ6IHNpZ25hdHVyZSBmcm9tIHRhdXJpIHNlY3JldCBrZXkKUlVRVGZtRUVlYVR6U3RiY2NGN0RrQU5PVmtHWUd3b2lud1FPQ3BSRDB1emxBUGo5RGg2YjRMa1lpN2ZBd1puMTlhRzl2VG9NK1hQQm8rMkxWcmdaRnhyRGtxeVFjZEplS3dBPQp0cnVzdGVkIGNvbW1lbnQ6IHRpbWVzdGFtcDoxNzk4MDQ2NzMyCWZpbGU6cGF5bG9hZAl2ZXJzaW9uOjIuMC4wCnduQllmTjZUUjVucThMYUlvelNMaVNJdXZjZzhGek9uOVFXRDVhYVNtWHA4c1A4VGltMWxqOE9BbU1Ld25QTWtxclRHRGgybHRUb3dlaVpNUSsrV0JnPT0K";
const NO_VERSION: &str = "dW50cnVzdGVkIGNvbW1lbnQ6IHNpZ25hdHVyZSBmcm9tIHRhdXJpIHNlY3JldCBrZXkKUlVUNmQvWXJodGs1Wm5rdGNYYmZBUkxZUklFTktKWG9DdmllZHZkY3ZReWdSaFNkNTd6YnZvRWthd2pjeVJCV0RkbmRVM0FFWElIZkpYa1hnTHV5eTcrelZOS2x6UHQ5VUFrPQp0cnVzdGVkIGNvbW1lbnQ6IHRpbWVzdGFtcDoxNzk4MDQ2NzMyCWZpbGU6cGF5bG9hZApaam04eG5HMXc0YUhIRG5Vc0I3NENIR1FiNEo4Z001ZDFJem1sb3diUjRXQm80R3FuRGtYZ0hnMWtJM3J5SUhLU2xvY1Jma2IxM254aDdLbnoyV3NEdz09Cg==";
const OLD_VERSION: &str = "dW50cnVzdGVkIGNvbW1lbnQ6IHNpZ25hdHVyZSBmcm9tIHRhdXJpIHNlY3JldCBrZXkKUlVUNmQvWXJodGs1WmtrdWJGNklBbjJxZit1QTBIRDBHRzJSQmJVQ1prMHZmWVFqUndCQXRMZkNBb21BRlVPREtzbW9qb1VCaGdNbi94WUlvaDBOTldJeE95Y25GK3FPZWdrPQp0cnVzdGVkIGNvbW1lbnQ6IHRpbWVzdGFtcDoxNzk4MDQ2NzMyCWZpbGU6cGF5bG9hZAl2ZXJzaW9uOjEuMC4wClltOXBTckY3aDhoQmdmYmJZSDhMRXFadHBYVnZwc21MUnFIcStVWEluYWl6UVlCWmtNTHlxeW9CT2IzUHFJTXhURC9mUXhPQWpGMU16ejlRY0hpV0JnPT0K";
const PAYLOAD: &str = "the new app";

/// Serves a release's `latest.json` and its one file, cut short by `missing` bytes, and downloads it as the app does.
fn fetched(signature: &str, listed: &str, file: &'static str, missing: usize, stop: &Arc<Installer>) -> Result<Vec<u8>, Stop> {
    let server = TcpListener::bind("127.0.0.1:0").unwrap();
    let base = format!("http://{}", server.local_addr().unwrap());
    let entry = serde_json::json!({ "url": format!("{base}/file"), "signature": signature });
    let platforms: serde_json::Map<_, _> = ["darwin-aarch64", "darwin-x86_64", "windows-x86_64", "linux-x86_64", "linux-aarch64"]
        .map(|platform| (platform.to_string(), entry.clone()))
        .into_iter()
        .collect();
    let manifest = serde_json::json!({ "version": listed, "platforms": platforms }).to_string();
    std::thread::spawn(move || {
        for stream in server.incoming() {
            let mut stream = stream.unwrap();
            let mut asked = [0; 2048];
            let read = stream.read(&mut asked).unwrap();
            let is_file = asked[..read].starts_with(b"GET /file");
            let body = if is_file { file } else { &manifest };
            let _ = write!(stream, "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", body.len());
            let sent = if is_file { body.len() - missing } else { body.len() };
            let _ = stream.write_all(&body.as_bytes()[..sent]);
            if is_file && missing == file.len() {
                std::thread::sleep(Duration::from_secs(20));
            }
        }
    });
    let mut context = tauri::test::mock_context(tauri::test::noop_assets());
    let config = serde_json::json!({ "pubkey": "", "requireSignedVersion": true });
    context.config_mut().plugins.0.insert("updater".into(), config);
    let app = tauri::test::mock_builder().plugin(tauri_plugin_updater::Builder::new().build()).build(context).unwrap();
    let (told, percents) = mpsc::channel();
    let manifest = format!("{base}/latest.json").parse().unwrap();
    let ended = download(app.handle(), manifest, KEY, "2.0.0", stop, move |percent| told.send(percent).unwrap());
    let refused_early = listed != "2.0.0";
    if missing < file.len() && !refused_early {
        assert_eq!(percents.iter().last(), Some(Some(((file.len() - missing) * 100 / file.len()) as u8)));
    }
    let package = ended?;
    assert!(package.is("2.0.0") && !package.is("2.0.1"));
    Ok(package.bytes().to_vec())
}

fn refused(signature: &str, listed: &str, file: &'static str, missing: usize) -> String {
    match fetched(signature, listed, file, missing, &Arc::default()) {
        Err(Stop::Failed(why)) => why.to_string(),
        other => panic!("not refused: {other:?}"),
    }
}

#[test]
fn the_signed_file_of_the_release_that_was_shown_is_taken() {
    assert_eq!(fetched(GOOD, "2.0.0", PAYLOAD, 0, &Arc::default()), Ok(PAYLOAD.into()));
}

#[test]
fn a_changed_file_another_key_and_a_wrong_or_missing_version_are_refused() {
    refused(GOOD, "2.0.0", "the bad app", 0);
    refused(OTHER_KEY, "2.0.0", PAYLOAD, 0);
    refused(NO_VERSION, "2.0.0", PAYLOAD, 0);
    refused(OLD_VERSION, "2.0.0", PAYLOAD, 0);
    assert!(refused(GOOD, "2.0.1", PAYLOAD, 0).contains("another version"));
}

#[test]
fn a_download_that_breaks_off_fails() {
    refused(GOOD, "2.0.0", PAYLOAD, 10);
}

#[test]
fn a_cancel_before_the_download_starts_ends_it_too() {
    let installer = Arc::new(Installer::default());
    installer.cancel();
    assert_eq!(fetched(GOOD, "2.0.0", PAYLOAD, PAYLOAD.len(), &installer), Err(Stop::Cancelled));
}

#[test]
fn cancel_ends_a_download_that_gives_nothing() {
    let installer = Arc::new(Installer::default());
    let click = installer.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_secs(2));
        click.cancel();
    });
    let started = std::time::Instant::now();
    assert_eq!(fetched(GOOD, "2.0.0", PAYLOAD, PAYLOAD.len(), &installer), Err(Stop::Cancelled));
    assert!(started.elapsed() < Duration::from_secs(10));
}
