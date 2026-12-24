//! A second start on the same settings folder, with real processes and the built app.

use std::path::Path;
use std::process::{Child, Command, Output, Stdio};
use std::time::{Duration, Instant};

use openskydive_lib::one_copy::{say_it_runs, start, Asks, Running, Start};

const APP: &str = env!("CARGO_BIN_EXE_openskydive");
const PATIENCE: Duration = Duration::from_secs(10);
/// Far longer than a start takes, for a slow CI machine.
const SOON: Duration = Duration::from_secs(60);
/// Names the folder to the test process that plays a copy of the app.
const COPY_ON: &str = "OPENSKYDIVE_TEST_COPY_ON";

fn first(folder: &Path) -> (Running, Asks) {
    match start(folder, PATIENCE).unwrap() {
        Start::First(running, asks) => (running, asks),
        Start::Second => panic!("this start found another copy"),
    }
}

fn is_second(folder: &Path) -> bool {
    matches!(start(folder, PATIENCE).unwrap(), Start::Second)
}

#[test]
fn each_later_start_opens_the_bar_of_the_first_copy() {
    let home = tempfile::tempdir().unwrap();
    let (_running, asks) = first(home.path());
    assert!(asks.waiting.try_recv().is_err());
    for _ in 0..3 {
        assert!(is_second(home.path()));
        assert!(asks.waiting.try_recv().is_ok());
    }
    assert!(asks.waiting.try_recv().is_err());
}

#[test]
fn what_an_earlier_copy_or_a_damaged_file_left_does_not_mislead_a_later_start() {
    let home = tempfile::tempdir().unwrap();
    std::fs::write(home.path().join("running.json"), "x".repeat(500)).unwrap();
    let (_running, asks) = first(home.path());
    assert!(is_second(home.path()));
    assert!(asks.waiting.try_recv().is_ok());
}

#[test]
fn a_lock_without_a_word_on_where_its_copy_listens_is_an_error() {
    let home = tempfile::tempdir().unwrap();
    let lock = std::fs::File::create(home.path().join("running.lock")).unwrap();
    lock.lock().unwrap();
    assert!(start(home.path(), Duration::from_millis(50)).is_err());
}

#[test]
fn copies_on_other_folders_run_side_by_side() {
    let (one, two) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
    let (_first, asks) = first(one.path());
    let _second = first(&two.path().join("not made yet"));
    assert!(asks.waiting.try_recv().is_err());
}

#[test]
fn of_starts_at_the_same_moment_one_goes_on_and_hears_the_others() {
    let home = tempfile::tempdir().unwrap();
    let starts: Vec<Start> = std::thread::scope(|scope| {
        let waiting: Vec<_> = (0..4).map(|_| scope.spawn(|| start(home.path(), PATIENCE).unwrap())).collect();
        waiting.into_iter().map(|one| one.join().unwrap()).collect()
    });
    let firsts: Vec<_> = starts.iter().filter_map(|one| match one {
        Start::First(_, asks) => Some(asks.waiting.try_iter().count()),
        Start::Second => None,
    }).collect();
    assert_eq!(firsts, [3]);
}

#[test]
fn an_app_that_restarts_itself_finds_no_other_copy() {
    let home = tempfile::tempdir().unwrap();
    let (running, asks) = first(home.path());
    running.end().unwrap();
    // The old process still runs here, as it does when it starts the new one.
    let (_next, _) = first(home.path());
    assert!(asks.waiting.try_recv().is_err());
}

#[test]
fn a_start_ends_only_once_the_running_app_has_taken_its_wish_up() {
    for hangs in [false, true] {
        let home = tempfile::tempdir().unwrap();
        let (_running, asks) = first(home.path());
        // One that comes while the app still starts is told at once.
        assert!(is_second(home.path()));
        let (seen, handed_over) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let kept = std::cell::RefCell::new(vec![]);
            asks.each(|ask| {
                if hangs { kept.borrow_mut().push(ask) } else { ask.taken_up() }
                seen.send(()).unwrap();
            });
        });
        handed_over.recv_timeout(SOON).unwrap();
        let next = start(home.path(), Duration::from_millis(50));
        assert_eq!((matches!(next, Ok(Start::Second)), next.is_err()), (!hangs, hangs));
    }
}

#[test]
fn connections_that_say_nothing_do_not_keep_a_later_start_waiting() {
    let home = tempfile::tempdir().unwrap();
    let (running, _asks) = first(home.path());
    let port = port_in(home.path(), &running);
    let silent: Vec<_> = (0..12).map(|_| std::net::TcpStream::connect(("127.0.0.1", port)).unwrap()).collect();
    let since = Instant::now();
    assert!(is_second(home.path()));
    assert!(since.elapsed() < Duration::from_secs(4), "{:?}", since.elapsed());
    drop(silent);
}

/// How long it takes until the running copy closes this connection.
fn closed_after(mut stream: std::net::TcpStream) -> Duration {
    use std::io::Read;
    let since = Instant::now();
    stream.set_read_timeout(Some(SOON)).unwrap();
    // On Windows a connection closed with unread bytes ends in an error.
    let _ = stream.read(&mut [0]);
    since.elapsed()
}

#[test]
fn a_line_that_comes_bit_by_bit_is_cut_off_after_one_second() {
    use std::io::Write;
    let home = tempfile::tempdir().unwrap();
    let (running, _asks) = first(home.path());
    let stream = std::net::TcpStream::connect(("127.0.0.1", port_in(home.path(), &running))).unwrap();
    let mut slow = stream.try_clone().unwrap();
    std::thread::spawn(move || (0..40).all(|_| {
        std::thread::sleep(Duration::from_millis(100));
        slow.write_all(b"x").is_ok()
    }));
    let took = closed_after(stream);
    assert!(took > Duration::from_millis(700) && took < Duration::from_secs(3), "{took:?}");
}

/// What the running copy answers to its own token in a line of `length` bytes that has no end.
fn answer_to_a_line_of(length: usize) -> (String, usize) {
    use std::io::{Read, Write};
    let home = tempfile::tempdir().unwrap();
    let (_running, asks) = first(home.path());
    let contact = std::fs::read_to_string(home.path().join("running.json")).unwrap();
    let port = serde_json::from_str::<serde_json::Value>(&contact).unwrap()["port"].as_u64().unwrap() as u16;
    let mut stream = std::net::TcpStream::connect(("127.0.0.1", port)).unwrap();
    write!(stream, "{contact:>length$}").unwrap();
    stream.set_read_timeout(Some(SOON)).unwrap();
    let mut answer = String::new();
    // A connection closed with a byte left unread may end in an error.
    let _ = stream.read_to_string(&mut answer);
    (answer, asks.waiting.try_iter().count())
}

#[test]
fn a_line_is_read_up_to_4096_bytes_and_no_further() {
    assert_eq!(answer_to_a_line_of(4096), ("opened\n".into(), 1));
    assert_eq!(answer_to_a_line_of(4097), (String::new(), 0));
}

#[test]
fn at_most_sixteen_connections_are_read_at_once_and_later_starts_are_heard_again() {
    let home = tempfile::tempdir().unwrap();
    let (running, _asks) = first(home.path());
    let port = port_in(home.path(), &running);
    let connect = || std::net::TcpStream::connect(("127.0.0.1", port)).unwrap();
    let silent: Vec<_> = (0..15).map(|_| connect()).collect();
    assert!(is_second(home.path()));
    // That start may still count, so either of the next two can be the one too many: it is closed first.
    let (closed, closings) = std::sync::mpsc::channel();
    for stream in [connect(), connect()] {
        let closed = closed.clone();
        std::thread::spawn(move || closed.send(closed_after(stream)));
    }
    let took = closings.recv().unwrap();
    assert!(took < Duration::from_millis(700), "{took:?}");
    let last = silent.into_iter().map(closed_after).max().unwrap().max(closings.recv().unwrap());
    assert!(last > took, "{last:?}");
    std::thread::sleep(Duration::from_millis(100)); // its thread counts itself out after it closed the connection
    assert!(is_second(home.path()));
}

#[test]
fn a_copy_that_is_ending_does_not_promise_its_bar() {
    let home = tempfile::tempdir().unwrap();
    let (running, asks) = first(home.path());
    running.end().unwrap();
    // As a start sees it that looked at the lock just before.
    let lock = std::fs::File::open(home.path().join("running.lock")).unwrap();
    lock.lock().unwrap();
    assert!(start(home.path(), Duration::from_millis(50)).is_err());
    assert!(asks.waiting.try_recv().is_err());
}

#[test]
fn a_start_while_the_first_copy_ends_waits_for_its_end_and_goes_on() {
    let home = tempfile::tempdir().unwrap();
    let (running, asks) = first(home.path());
    // Nobody listens for later starts any more, and the lock is still there.
    drop(asks);
    std::thread::scope(|scope| {
        let next = scope.spawn(|| first(home.path()));
        assert!(!next.is_finished());
        running.end().unwrap();
        next.join().unwrap();
    });
}

#[test]
fn a_copy_that_neither_answers_nor_ends_is_an_error_and_not_a_silent_end() {
    let home = tempfile::tempdir().unwrap();
    let (_running, asks) = first(home.path());
    drop(asks);
    assert!(start(home.path(), Duration::from_millis(50)).is_err());
}

#[test]
fn only_a_start_that_can_read_the_folder_opens_the_bar() {
    use std::io::{Read, Write};
    let home = tempfile::tempdir().unwrap();
    let (running, asks) = first(home.path());
    let port = port_in(home.path(), &running);
    let mut stream = std::net::TcpStream::connect(("127.0.0.1", port)).unwrap();
    writeln!(stream, r#"{{"token":"a guess"}}"#).unwrap();
    let mut answer = String::new();
    stream.read_to_string(&mut answer).unwrap();
    assert_eq!((answer.as_str(), asks.waiting.try_recv().is_err()), ("", true));
}

fn port_in(folder: &Path, _while: &Running) -> u16 {
    let contact = std::fs::read_to_string(folder.join("running.json")).unwrap();
    serde_json::from_str::<serde_json::Value>(&contact).unwrap()["port"].as_u64().unwrap() as u16
}

#[cfg(unix)]
#[test]
fn other_users_cannot_read_where_the_copy_listens() {
    use std::os::unix::fs::PermissionsExt;
    let home = tempfile::tempdir().unwrap();
    let _copy = first(home.path());
    let mode = std::fs::metadata(home.path().join("running.json")).unwrap().permissions().mode();
    assert_eq!(mode & 0o777, 0o600);
}

/// Plays a copy of the app for `a_killed_copy_...`, which starts this test alone in its own process.
#[test]
fn copy_until_killed() {
    let Some(folder) = std::env::var_os(COPY_ON) else { return };
    let (_running, asks) = first(Path::new(&folder));
    let _ = asks.waiting.recv_timeout(SOON);
    let _ = asks.waiting.recv_timeout(SOON);
}

/// Plays a copy that ends as the updater ends it on Windows: at once, and without giving up the folder.
#[test]
fn copy_until_an_update() {
    let Some(folder) = std::env::var_os(COPY_ON) else { return };
    let folder = Path::new(&folder);
    let (_running, asks) = first(folder);
    asks.each(|ask| {
        if folder.join("runs").exists() {
            std::process::exit(0);
        }
        ask.taken_up();
        std::fs::write(folder.join("runs"), "").unwrap();
    });
}

fn wait_for(what: impl Fn() -> bool) {
    let since = Instant::now();
    while !what() {
        assert!(since.elapsed() < SOON, "the copy did not get that far");
        std::thread::sleep(Duration::from_millis(20));
    }
}

/// A copy of the app in a process of its own, which listens for later starts.
fn copy_in_its_own_process(plays: &str, home: &Path) -> Ended {
    let copy = Command::new(std::env::current_exe().unwrap())
        .args(["--exact", plays])
        .env(COPY_ON, home)
        .stdout(Stdio::null())
        .spawn()
        .unwrap();
    let contact = home.join("running.json");
    wait_for(|| std::fs::metadata(&contact).is_ok_and(|file| file.len() > 0));
    Ended(copy)
}

#[test]
fn a_start_that_meets_a_copy_ended_by_an_update_goes_on() {
    let home = tempfile::tempdir().unwrap();
    let mut old = copy_in_its_own_process("copy_until_an_update", home.path());
    assert!(is_second(home.path()));
    wait_for(|| home.path().join("runs").exists());
    // The old copy hears of this start and ends with the answer still owed.
    let _new = first(home.path());
    assert!(old.0.wait().unwrap().success());
}

#[test]
fn a_killed_copy_leaves_nothing_that_stops_the_next_start() {
    let home = tempfile::tempdir().unwrap();
    let mut copy = copy_in_its_own_process("copy_until_killed", home.path());
    assert!(is_second(home.path()));
    copy.0.kill().unwrap();
    copy.0.wait().unwrap();
    assert!(home.path().join("running.json").exists());
    first(home.path());
}

/// A process that does not outlive the test.
struct Ended(Child);

impl Drop for Ended {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

/// The built app's output, once it ends by itself; a copy that goes on running fails.
fn app_ends(home: &Path, arguments: &[&str]) -> Output {
    let mut app = Ended(
        Command::new(APP)
            .args(arguments)
            .env("OPENSKYDIVE_HOME", home)
            .env("OPENSKYDIVE_FAKE", "1")
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap(),
    );
    let since = Instant::now();
    while app.0.try_wait().unwrap().is_none() {
        assert!(since.elapsed() < SOON, "the app {arguments:?} went on running");
        std::thread::sleep(Duration::from_millis(50));
    }
    let mut output = Output { status: app.0.wait().unwrap(), stdout: vec![], stderr: vec![] };
    std::io::copy(&mut app.0.stdout.take().unwrap(), &mut output.stdout).unwrap();
    std::io::copy(&mut app.0.stderr.take().unwrap(), &mut output.stderr).unwrap();
    output
}

#[test]
fn a_second_start_is_no_failure() {
    assert_eq!(say_it_runs(Path::new("settings")), 0);
}

#[cfg(not(target_os = "macos"))]
#[test]
fn the_app_started_again_opens_the_first_copys_bar_and_ends() {
    let home = tempfile::tempdir().unwrap();
    let (_running, asks) = first(home.path());
    let output = app_ends(home.path(), &[]);
    let said = String::from_utf8_lossy(&output.stderr);
    assert!(output.status.success(), "{:?}: {said}", output.status);
    assert!(said.contains("already runs"), "{said}");
    assert_eq!(asks.waiting.try_iter().count(), 1);
}

#[test]
fn the_command_line_modes_work_beside_a_running_copy_and_leave_its_bar_alone() {
    let home = tempfile::tempdir().unwrap();
    let (_running, asks) = first(home.path());
    let entries = app_ends(home.path(), &["--mcp", "--print-config"]);
    assert!(String::from_utf8_lossy(&entries.stdout).contains("claude mcp add openskydive"));
    let doctor = app_ends(home.path(), &["--doctor", "--not-an-option"]);
    assert!(String::from_utf8_lossy(&doctor.stderr).contains("openSkydive --doctor: unknown arguments"));
    assert!(asks.waiting.try_recv().is_err());
}
