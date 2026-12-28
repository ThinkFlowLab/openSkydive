//! Owns the bridge process: starts it when the app opens or on the first command, restarts it after it dies,
//! and reports a task the dead process left unfinished.

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

use crate::backend::{AgentBackend, Invocation, ProcessBackend};
use crate::numbers;
use crate::said::Said;
use crate::settings::{InForce, Settings};
use crate::tracker::TaskTracker;

pub type Sink = Arc<dyn Fn(String) + Send + Sync>;
pub type ExitHook = Arc<dyn Fn() + Send + Sync>;

/// The numbers a bridge has on screen, by their id. No other bridge knows them.
#[derive(Clone, Default)]
struct Numbered(Arc<Mutex<Option<String>>>);

impl Numbered {
    fn heard(&self, line: &str) {
        if let Some(numbers) = numbers::read(line) {
            *self.0.lock().unwrap() = (!numbers.marks.is_empty()).then_some(numbers.id);
        }
    }

    fn take_away(&self, sink: &Sink) {
        let up = self.0.lock().unwrap().take();
        if let Some(id) = up {
            sink(numbers::gone_line(&id));
        }
    }
}

/// What the overlay hears when cloud voice goes away with the bridge.
fn voice_lost() -> String {
    let mut event = serde_json::json!({ "dir": "event", "type": "live_voice", "on": false, "connected": false, "spent_usd": 0.0 });
    said!("bar.said.voiceLost").put(&mut event, "reason");
    event.to_string()
}

struct Running {
    backend: ProcessBackend,
    alive: Arc<AtomicBool>,
    /// The one app this process was started for; none when it may see every app.
    shared_app: Option<String>,
}

impl Running {
    fn is_up(&self) -> bool {
        self.alive.load(Ordering::SeqCst)
    }
}

fn turns_voice_on(command: &serde_json::Value) -> bool {
    command["type"] == "set_live_voice" && command["on"] == true
}

/// Hands a line of the bridge to the app, unless it is about a task the core ended.
fn pass_on(tracker: &Mutex<TaskTracker>, sink: &Sink, line: String) {
    let heard = tracker.lock().unwrap().received(&line);
    if heard {
        sink(line);
    }
}

pub struct Agent {
    invocation: Box<dyn Fn() -> Invocation + Send + Sync>,
    sink: Sink,
    numbered: Numbered,
    tracker: Arc<Mutex<TaskTracker>>,
    running: Arc<Mutex<Option<Running>>>,
    pub(crate) duplex: Arc<crate::voice::duplex::Duplex>,
    /// Which bridge process is the current one; lines and exits from a replaced one are ignored.
    generation: Arc<AtomicU64>,
    /// Set when the bridge must be replaced once the task it is running is over.
    stale: AtomicBool,
    /// Called when the current bridge process exits or its output closes, after any failure it left is sent.
    exit_hook: Arc<Mutex<Option<ExitHook>>>,
    /// Set while an update installs, when no bridge may run.
    closed: AtomicBool,
}

impl Agent {
    pub fn new(invocation: impl Fn() -> Invocation + Send + Sync + 'static, sink: Sink) -> Self {
        Self {
            invocation: Box::new(invocation),
            sink,
            numbered: Numbered::default(),
            tracker: Arc::new(Mutex::new(TaskTracker::default())),
            running: Arc::default(),
            duplex: Arc::default(),
            generation: Arc::new(AtomicU64::new(0)),
            stale: AtomicBool::new(false),
            exit_hook: Arc::new(Mutex::new(None)),
            closed: AtomicBool::new(false),
        }
    }

    /// Calls `hook` each time the current bridge process exits or closes its output.
    pub fn on_exit(&self, hook: ExitHook) {
        *self.exit_hook.lock().unwrap() = Some(hook);
    }

    pub fn send(&self, line: &str) {
        let command = serde_json::from_str::<serde_json::Value>(line).unwrap_or_default();
        if command["type"] == "get_ready" {
            // Nobody asked for a task yet: no bridge is started or replaced for it, and no failure is shown.
            if !self.stale.load(Ordering::SeqCst) {
                self.tell_if_running(line);
            }
            return;
        }
        let opening = turns_voice_on(&command);
        if !self.is_busy() && self.stale.swap(false, Ordering::SeqCst) {
            self.replace(opening);
        }
        self.tracker.lock().unwrap().sent(line);
        self.deliver(line);
    }

    /// Writes a line to the bridge, which is started for it if none runs. Not for a task that `end_task` ended since `send`
    /// noted it: its stop is out already, and the task would run unseen.
    fn deliver(&self, line: &str) {
        let mut running = self.running.lock().unwrap();
        if self.tracker.lock().unwrap().is_too_late(line) {
            return;
        }
        // Read under this lock: `close` ends whatever was started before it, and nothing is started after it.
        if self.closed.load(Ordering::SeqCst) {
            drop(running);
            return self.fail(said!("core.task.updating"));
        }
        if let Err(error) = self.ensure_running(&mut running, &self.invocation) {
            return self.fail(said!("core.task.notStarted", error = error.to_string()));
        }
        if let Some(started) = running.as_mut() {
            if let Err(error) = started.backend.send(line) {
                drop(running);
                self.fail(said!("core.task.notReached", error = error.to_string()));
            }
        }
    }

    /// Starts the bridge if none runs and `ready` accepts how, so that it is up before the first command. A failure
    /// is only logged: the next command tries again and reports it.
    pub fn start(&self, ready: impl FnOnce(&Invocation) -> bool) {
        // Finding the key may take seconds, so it is done before the lock that saving the settings waits for.
        let generation = self.generation.load(Ordering::SeqCst);
        let invocation = (self.invocation)();
        if !ready(&invocation) {
            return;
        }
        let mut running = self.running.lock().unwrap();
        if self.generation.load(Ordering::SeqCst) != generation || self.closed.load(Ordering::SeqCst) {
            return; // started or replaced meanwhile: this invocation may have old settings
        }
        if let Err(error) = self.ensure_running(&mut running, || invocation) {
            eprintln!("openSkydive: couldn't start the agent early: {error}");
        }
    }

    fn ensure_running(
        &self,
        running: &mut Option<Running>,
        invocation: impl FnOnce() -> Invocation,
    ) -> std::io::Result<()> {
        if !running.as_ref().is_some_and(Running::is_up) {
            *running = None;
            *running = Some(self.spawn(&invocation())?);
        }
        Ok(())
    }

    /// Gives a line to the bridge that runs now, if one does; starts none. For news the core alone has, such as
    /// Private mode being chosen while a task keeps the old bridge.
    pub fn tell_if_running(&self, line: &str) {
        let mut running = self.running.lock().unwrap();
        if let Some(started) = running.as_mut().filter(|r| r.alive.load(Ordering::SeqCst)) {
            let _ = started.backend.send(line);
        }
    }

    /// True while a task the bridge was given has not ended.
    pub fn is_busy(&self) -> bool {
        self.tracker.lock().unwrap().is_busy()
    }

    /// Whether a new task would be turned down now: one runs, or an update installs.
    pub fn refuses_tasks(&self) -> bool {
        self.is_busy() || self.closed.load(Ordering::SeqCst)
    }

    /// Ends the bridge and starts none until `open`, so that an update can replace its files. False, with nothing
    /// changed, while a task runs.
    pub fn close(&self) -> bool {
        {
            let tracker = self.tracker.lock().unwrap();
            if tracker.is_busy() {
                return false;
            }
            self.closed.store(true, Ordering::SeqCst);
        }
        self.replace(false);
        true
    }

    /// Ends the bridge for good. When a command is still on its way to it after `within`, it ends once that is there: the app
    /// can go on for minutes, with nothing left on the screen to stop a task.
    pub fn end(self: &Arc<Self>, within: std::time::Duration) {
        if !self.finish(within) {
            let late = self.clone();
            std::thread::spawn(move || while !late.finish(within) {});
        }
    }

    /// Lets the bridge end by itself as the app quits: ended by force, it could leave a key or button held.
    /// It returns after `within` also when a command is still on its way to the bridge: false, as the bridge can still run.
    fn finish(&self, within: std::time::Duration) -> bool {
        let until = std::time::Instant::now() + within;
        let left = || until.saturating_duration_since(std::time::Instant::now());
        self.closed.store(true, Ordering::SeqCst);
        self.generation.fetch_add(1, Ordering::SeqCst);
        self.duplex.stop();
        while !left().is_zero() {
            if let Ok(mut running) = self.running.try_lock() {
                if let Some(running) = running.take() {
                    running.backend.finish(left());
                }
                return true;
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        false
    }

    /// Takes tasks again after `close`.
    pub fn open(&self) {
        self.closed.store(false, Ordering::SeqCst);
    }

    /// Ends the bridge so that the next task uses new settings, for example a new model.
    /// A task that is running is left to finish on the bridge it started on.
    pub fn restart(&self) {
        if self.is_busy() {
            self.stale.store(true, Ordering::SeqCst);
        } else {
            self.replace(false);
        }
    }

    /// Makes `settings` the ones in force, which the next bridge starts with. A bridge that started with others is replaced;
    /// a task that could see more than `settings` allow is ended at once. Returns the settings before, and whether a task
    /// was ended.
    pub fn adopt(&self, in_force: &InForce, settings: &Settings) -> (Settings, bool) {
        let before = in_force.replace(settings);
        if before.private_mode != settings.private_mode {
            self.duplex.stop();
            // A task may keep its bridge until it ends: that bridge is told now, and turns cloud voice off.
            let line = serde_json::json!({ "dir": "command", "type": "private_mode", "on": settings.private_mode });
            self.tell_if_running(&line.to_string());
        }
        let ended = self.sees_more_than(settings) && self.end_task(said!("core.task.seesLess"));
        if !ended && before.restarts_bridge(settings) {
            self.restart();
        }
        (before, ended)
    }

    /// Whether the bridge that runs was started with more in sight than `settings` allow.
    fn sees_more_than(&self, settings: &Settings) -> bool {
        let running = self.running.lock().unwrap();
        running.as_ref().is_some_and(|bridge| !settings.allows(bridge.shared_app.as_deref()))
    }

    /// Ends the task that runs, if there is one, and says why. The bridge is told to stop, so that a step under way lets
    /// go of the mouse and the keys, and is replaced before the next command.
    fn end_task(&self, reason: Said) -> bool {
        let Some((stop, failed)) = self.tracker.lock().unwrap().end(reason) else { return false };
        self.stale.store(true, Ordering::SeqCst);
        // First, so that another agent waiting for its step hears why, before the bridge says "stopped".
        (self.sink)(failed);
        self.tell_if_running(&stop);
        true
    }

    fn replace(&self, opening: bool) {
        self.generation.fetch_add(1, Ordering::SeqCst);
        // Keep a pending click for the new process. Never re-arm a request revoked by close or Private.
        let lost = if opening { self.duplex.stop_device() } else { self.duplex.stop() };
        if lost {
            (self.sink)(voice_lost());
        }
        self.numbered.take_away(&self.sink);
        self.stale.store(false, Ordering::SeqCst);
        *self.running.lock().unwrap() = None;
    }

    fn fail(&self, reason: Said) {
        if let Some(event) = self.tracker.lock().unwrap().failure(reason) {
            (self.sink)(event);
        }
    }

    fn spawn(&self, invocation: &Invocation) -> std::io::Result<Running> {
        self.tracker.lock().unwrap().bridge_starts();
        let alive = Arc::new(AtomicBool::new(true));
        let mine = self.generation.fetch_add(1, Ordering::SeqCst) + 1;
        let current = self.generation.clone();
        let (sink, tracker, numbered) = (self.sink.clone(), self.tracker.clone(), self.numbered.clone());
        let running = Arc::downgrade(&self.running);
        let generation = current.clone();
        let write: crate::voice::duplex::SendLine = Arc::new(move |line| {
            if let Some(running) = running.upgrade() {
                let mut slot = running.lock().unwrap();
                if generation.load(Ordering::Acquire) == mine {
                    if let Some(child) = slot.as_mut().filter(|r| r.alive.load(Ordering::Acquire)) {
                        let _ = child.backend.send(line);
                    }
                }
            }
        });
        let duplex = self.duplex.clone();
        let on_line = move |line: String| {
            if current.load(Ordering::SeqCst) == mine {
                if duplex.receive(&line, write.clone()) {
                    return;
                }
                numbered.heard(&line);
                pass_on(&tracker, &sink, line);
            }
        };
        let (sink, tracker, flag, left) = (self.sink.clone(), self.tracker.clone(), alive.clone(), self.numbered.clone());
        let current = self.generation.clone();
        let hook = self.exit_hook.clone();
        let duplex = self.duplex.clone();
        let on_exit = move || {
            flag.store(false, Ordering::SeqCst);
            if current.load(Ordering::SeqCst) != mine {
                return;
            }
            left.take_away(&sink);
            if duplex.stop() {
                sink(voice_lost());
            }
            let failure = tracker.lock().unwrap().bridge_ended();
            if let Some(event) = failure {
                sink(event);
            }
            let hook = hook.lock().unwrap().clone();
            if let Some(hook) = hook {
                hook();
            }
        };
        let backend = ProcessBackend::spawn(invocation, on_line, on_exit)?;
        let shared_app = invocation.shared_app().map(String::from);
        Ok(Running { backend, alive, shared_app })
    }
}

/// Where the bridge lives: in the app's resources when the installer bundled a runtime there,
/// else next to the sources this app was built from.
pub fn bridge_dir(resources: Option<PathBuf>) -> PathBuf {
    if let Ok(dir) = std::env::var("OPENSKYDIVE_BRIDGE_DIR") {
        return PathBuf::from(dir);
    }
    let bundled = resources.map(|dir| without_verbatim_prefix(dir).join("bridge"));
    match bundled {
        Some(dir) if dir.join("runtime").is_dir() => dir,
        _ => PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("bridge"),
    }
}

/// The path without Windows' `\\?\` prefix, which the app's resource folder comes with (Tauri canonicalizes the
/// executable's path). Every program the bridge starts inherits that prefix through the runtime's own path, and the
/// computer-use driver, a .NET Framework program, cannot start from such a path ("Illegal characters in path"). Kept
/// when the plain form would not be a path Windows reads as the same file: not a drive or a share, or MAX_PATH or
/// longer.
fn without_verbatim_prefix(path: PathBuf) -> PathBuf {
    const MAX_PATH: usize = 260;
    let Some(text) = path.to_str() else { return path };
    let plain = match text.strip_prefix(r"\\?\") {
        Some(rest) if matches!(rest.as_bytes(), [drive, b':', b'\\', ..] if drive.is_ascii_alphabetic()) => {
            rest.to_string()
        }
        // The first four bytes are ASCII, so `rest[4..]` starts on a character.
        Some(rest) if rest.len() > 4 && rest.as_bytes()[..4].eq_ignore_ascii_case(b"UNC\\") => {
            format!(r"\\{}", &rest[4..])
        }
        _ => return path,
    };
    if plain.len() >= MAX_PATH {
        return path;
    }
    PathBuf::from(plain)
}

#[cfg(test)]
mod bridge_dir_tests {
    use super::*;

    fn checkout_bridge() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("bridge")
    }

    #[test]
    fn an_app_with_a_bundled_runtime_uses_it_even_beside_a_checkout() {
        let resources = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(resources.path().join("bridge").join("runtime")).unwrap();
        assert_eq!(
            bridge_dir(Some(resources.path().to_path_buf())),
            resources.path().join("bridge")
        );
    }

    #[test]
    fn the_resource_folder_loses_the_verbatim_prefix_the_driver_cannot_start_from() {
        let plain = |text: &str| without_verbatim_prefix(PathBuf::from(text));
        assert_eq!(
            plain(r"\\?\C:\Users\me\AppData\Local\openSkydive"),
            PathBuf::from(r"C:\Users\me\AppData\Local\openSkydive")
        );
        assert_eq!(
            plain(r"\\?\UNC\server\share\openSkydive"),
            PathBuf::from(r"\\server\share\openSkydive")
        );
        // Paths without the prefix, and prefixed ones with no plain equivalent, stay as they are.
        for kept in [
            r"C:\Program Files\openSkydive",
            "/Applications/openSkydive.app/Contents/Resources",
            r"\\?\Volume{0b1c2d3e-0000-0000-0000-100000000000}\openSkydive",
        ] {
            assert_eq!(plain(kept), PathBuf::from(kept));
        }
        let long = format!(r"\\?\C:\{}", "a".repeat(260));
        assert_eq!(plain(&long), PathBuf::from(&long));
    }

    #[cfg(windows)]
    #[test]
    fn a_canonicalized_resource_folder_gives_a_bridge_without_the_prefix() {
        let resources = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(resources.path().join("bridge").join("runtime")).unwrap();
        let canonical = std::fs::canonicalize(resources.path()).unwrap();
        assert!(canonical.to_str().unwrap().starts_with(r"\\?\"));
        assert!(!bridge_dir(Some(canonical)).to_str().unwrap().starts_with(r"\\?\"));
    }

    #[test]
    fn an_app_without_a_bundled_runtime_uses_the_checkout() {
        let resources = tempfile::tempdir().unwrap();
        assert_eq!(bridge_dir(Some(resources.path().to_path_buf())), checkout_bridge());
        assert_eq!(bridge_dir(None), checkout_bridge());
    }
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use crate::backend::PRIVATE_APP;
    use crate::settings::{FileStore, OverlayMode, SettingsStore};
    use std::sync::mpsc;
    use std::time::Duration;

    const START: &str = r#"{"dir":"command","type":"start","task":"t1","text":"x","mode":"act"}"#;
    const WAIT: Duration = Duration::from_secs(5);

    fn shell(script: &'static str) -> impl Fn() -> Invocation + Send + Sync {
        move || Invocation {
            program: "/bin/sh".into(),
            args: vec!["-c".into(), script.into()],
            cwd: "/".into(),
            env: vec![],
        }
    }

    fn agent(script: &'static str) -> (Agent, mpsc::Receiver<String>) {
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        (
            Agent::new(
                shell(script),
                Arc::new(move |line| tx.lock().unwrap().send(line).unwrap()),
            ),
            rx,
        )
    }

    #[test]
    fn passes_lines_both_ways() {
        let (agent, rx) = agent("read line; echo \"$line\"; sleep 5");
        agent.send(START);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
    }

    #[test]
    fn replacing_a_stale_bridge_keeps_only_the_new_request_for_the_microphone() {
        let (agent, rx) = agent(r#"read line; echo '{"dir":"event","type":"voice_ready"}'; read line; echo "$line"; sleep 1"#);
        agent.stale.store(true, Ordering::SeqCst);
        agent.duplex.request();
        agent.send(r#"{"dir":"command","type":"set_live_voice","on":true}"#);
        // No real device in tests: the new request got as far as the permission check.
        let line = rx.recv_timeout(WAIT).unwrap();
        assert!(line.contains("voice_device_failed"), "{line}");
    }

    #[test]
    fn a_bridge_that_dies_mid_task_is_reported_as_a_failure() {
        let (agent, rx) = agent("read line; exit 1");
        agent.send(START);
        let event: serde_json::Value = serde_json::from_str(&rx.recv_timeout(WAIT).unwrap()).unwrap();
        assert_eq!(
            (event["type"].as_str(), event["task"].as_str()),
            (Some("failed"), Some("t1"))
        );
        assert_eq!(event["reason"], "The agent stopped unexpectedly");
    }

    #[test]
    fn the_exit_hook_runs_when_the_bridge_exits_even_with_no_task_running() {
        let (agent, _rx) = agent("read line; exit 0");
        let (tx, exits) = mpsc::channel();
        let tx = Mutex::new(tx);
        agent.on_exit(Arc::new(move || tx.lock().unwrap().send(()).unwrap()));
        agent.send(r#"{"dir":"command","type":"set_mode","mode":"act"}"#);
        exits.recv_timeout(WAIT).unwrap();
    }

    const NUMBERS: &str = r#"read line; echo '{"dir":"event","type":"numbers","id":"n1","marks":[{"n":1,"x":1,"y":1,"w":9,"h":9}],"outlined":false,"seconds":30}'; "#;

    /// The next line about numbers, by its id and how many there are.
    fn numbered(rx: &mpsc::Receiver<String>) -> (String, usize) {
        let line = rx.recv_timeout(WAIT).unwrap();
        let numbers = numbers::read(&line).unwrap_or_else(|| panic!("no line about numbers: {line}"));
        (numbers.id, numbers.marks.len())
    }

    #[test]
    fn numbers_go_with_the_bridge_that_drew_them() {
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let crashes = move || Invocation { args: vec!["-c".into(), format!("{NUMBERS} exit 1")], ..shell("")() };
        let agent = Agent::new(crashes, Arc::new(move |line| tx.lock().unwrap().send(line).unwrap()));
        agent.send(r#"{"dir":"command","type":"set_mode","mode":"act"}"#);
        assert_eq!((numbered(&rx), numbered(&rx)), (("n1".into(), 1), ("n1".into(), 0)));
        assert!(rx.recv_timeout(Duration::from_millis(200)).is_err(), "once");
    }

    #[test]
    fn numbers_go_when_settings_replace_the_bridge() {
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let stays = move || Invocation { args: vec!["-c".into(), format!("{NUMBERS} sleep 5")], ..shell("")() };
        let agent = Agent::new(stays, Arc::new(move |line| tx.lock().unwrap().send(line).unwrap()));
        agent.send(r#"{"dir":"command","type":"set_mode","mode":"act"}"#);
        assert_eq!(numbered(&rx), ("n1".into(), 1));
        agent.restart();
        assert_eq!(numbered(&rx), ("n1".into(), 0));
        agent.restart();
        assert!(rx.recv_timeout(Duration::from_millis(200)).is_err(), "nothing is left to take away");
    }

    #[test]
    fn a_bridge_that_cannot_start_is_reported_as_a_failure() {
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let missing = || Invocation {
            program: "/no/such/python".into(),
            args: vec![],
            cwd: "/".into(),
            env: vec![],
        };
        let agent = Agent::new(missing, Arc::new(move |line| tx.lock().unwrap().send(line).unwrap()));
        agent.send(START);
        let event: serde_json::Value = serde_json::from_str(&rx.recv_timeout(WAIT).unwrap()).unwrap();
        assert!(event["reason"]
            .as_str()
            .unwrap()
            .starts_with("Couldn't start the agent"));
        assert_eq!(event["say"]["reason"]["code"], "core.task.notStarted");
    }

    const GET_READY: &str = r#"{"dir":"command","type":"get_ready"}"#;

    #[test]
    fn getting_ready_starts_no_bridge_and_says_nothing_when_none_can_start() {
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let missing =
            || Invocation { program: "/no/such/python".into(), args: vec![], cwd: "/".into(), env: vec![] };
        let agent = Agent::new(missing, Arc::new(move |line| tx.lock().unwrap().send(line).unwrap()));
        agent.send(GET_READY);
        assert!(rx.try_recv().is_err());
    }

    #[test]
    fn getting_ready_reaches_a_running_bridge_but_not_one_about_to_be_replaced() {
        let (agent, rx) = agent("while read line; do echo \"$line\"; done");
        agent.send(START);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
        agent.send(GET_READY);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), GET_READY);
        agent.stale.store(true, Ordering::SeqCst);
        agent.send(GET_READY);
        assert!(rx.recv_timeout(Duration::from_millis(300)).is_err());
    }

    const DONE: &str = r#"{"dir":"event","type":"done","task":"t1","summary":"","steps":0}"#;

    #[test]
    fn a_replaced_bridge_ending_late_does_not_fail_the_new_task() {
        // The shell's own child keeps the old output open after the shell is killed.
        let (agent, rx) = agent(
            "read line; echo \"$line\"; echo '{\"dir\":\"event\",\"type\":\"done\",\"task\":\"t1\",\"summary\":\"\",\"steps\":0}'; sleep 4",
        );
        agent.send(START);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), DONE);
        agent.restart();
        let next = START.replace("t1", "t2");
        agent.send(&next);
        let deadline = std::time::Instant::now() + Duration::from_millis(1500);
        while let Some(left) = deadline.checked_duration_since(std::time::Instant::now()) {
            match rx.recv_timeout(left) {
                Ok(line) => assert!(!(line.contains("failed") && line.contains("t2")), "{line}"),
                Err(_) => break,
            }
        }
    }

    /// Prints its process id, then echoes every line it is sent.
    const ECHO: &str = "echo \"pid $$\"; while read line; do echo \"$line\"; done";

    #[test]
    fn a_restart_during_a_task_leaves_the_task_running() {
        let (agent, rx) = agent(ECHO);
        agent.send(START);
        let first = rx.recv_timeout(WAIT).unwrap();
        assert!(first.starts_with("pid "), "{first}");
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
        agent.restart();
        let pause = r#"{"dir":"command","type":"pause","task":"t1"}"#;
        agent.send(pause);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), pause, "the running bridge was replaced");
        assert!(agent.is_busy());
    }

    #[test]
    fn a_restart_during_a_task_takes_effect_once_the_task_is_over() {
        let (agent, rx) = agent(ECHO);
        agent.send(START);
        let first = rx.recv_timeout(WAIT).unwrap();
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
        agent.restart();
        // The echo bridge ends the task by sending the ending back.
        agent.send(DONE);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), DONE);
        assert!(!agent.is_busy());
        let next = START.replace("t1", "t2");
        agent.send(&next);
        let second = rx.recv_timeout(WAIT).unwrap();
        assert!(second.starts_with("pid ") && second != first, "{first} then {second}");
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), next);
    }

    #[test]
    fn a_running_task_keeps_the_agent_open_for_it() {
        let (agent, rx) = agent(ECHO);
        agent.send(START);
        rx.recv_timeout(WAIT).unwrap();
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
        assert!(!agent.close());
        assert!(agent.refuses_tasks());
        agent.send(DONE);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), DONE, "the task's bridge was ended");
        assert!(!agent.refuses_tasks());
    }

    #[test]
    fn a_closed_agent_ends_its_bridge_and_says_why_it_starts_nothing_until_it_is_opened() {
        let (agent, rx) = agent(ECHO);
        agent.send(r#"{"dir":"command","type":"set_mode","mode":"act"}"#);
        let first = rx.recv_timeout(WAIT).unwrap();
        rx.recv_timeout(WAIT).unwrap();
        agent.duplex.request();
        assert!(agent.close());
        let lost = rx.recv_timeout(WAIT).unwrap();
        assert!(lost.contains("Voice stopped with the agent"), "a click on the microphone still waits: {lost}");
        let event: serde_json::Value = serde_json::from_str(&lost).unwrap();
        assert_eq!((&event["on"], &event["connected"]), (&false.into(), &false.into()));
        assert_eq!(event["say"]["reason"]["code"], "bar.said.voiceLost");
        assert!(agent.refuses_tasks());
        assert!(agent.running.lock().unwrap().is_none());
        agent.send(r#"{"dir":"command","type":"set_mode","mode":"act"}"#);
        agent.start(|_| true);
        assert!(agent.running.lock().unwrap().is_none());
        agent.send(START);
        let refused: serde_json::Value = serde_json::from_str(&rx.recv_timeout(WAIT).unwrap()).unwrap();
        assert_eq!((&refused["type"], &refused["task"]), (&"failed".into(), &"t1".into()));
        assert_eq!(refused["reason"], "openSkydive is installing an update");
        assert_eq!(refused["say"]["reason"]["code"], "core.task.updating");
        agent.open();
        assert!(!agent.refuses_tasks());
        agent.send(START);
        let second = rx.recv_timeout(WAIT).unwrap();
        assert!(second.starts_with("pid ") && second != first, "{first} then {second}");
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
    }

    #[test]
    fn a_restart_when_idle_replaces_the_bridge_at_once() {
        let (agent, rx) = agent(ECHO);
        let line = r#"{"dir":"command","type":"set_mode","mode":"dry"}"#;
        agent.send(line);
        let first = rx.recv_timeout(WAIT).unwrap();
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), line);
        agent.restart();
        agent.send(line);
        let second = rx.recv_timeout(WAIT).unwrap();
        assert!(second.starts_with("pid ") && second != first, "{first} then {second}");
    }

    #[test]
    fn a_bridge_started_early_takes_the_first_command() {
        let (agent, rx) = agent(ECHO);
        agent.start(|_| true);
        let early = rx.recv_timeout(WAIT).unwrap();
        assert!(early.starts_with("pid "), "{early}");
        agent.start(|_| true);
        agent.send(START);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START, "a second bridge was started");
    }

    #[test]
    fn an_early_start_that_fails_shows_nothing_and_the_first_command_tries_again() {
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let tries = AtomicU64::new(0);
        let echo = shell(ECHO);
        let missing_once = move || {
            let mut invocation = echo();
            if tries.fetch_add(1, Ordering::SeqCst) == 0 {
                invocation.program = "/no/such/python".into();
            }
            invocation
        };
        let agent = Agent::new(
            missing_once,
            Arc::new(move |line| tx.lock().unwrap().send(line).unwrap()),
        );
        agent.start(|_| true);
        assert!(rx.try_recv().is_err());
        agent.send(START);
        assert!(rx.recv_timeout(WAIT).unwrap().starts_with("pid "));
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
    }

    #[test]
    fn a_start_after_a_restart_runs_a_new_bridge_before_any_command() {
        let (agent, rx) = agent(ECHO);
        agent.start(|_| true);
        let first = rx.recv_timeout(WAIT).unwrap();
        agent.restart();
        agent.start(|_| true);
        let second = rx.recv_timeout(WAIT).unwrap();
        assert!(second.starts_with("pid ") && second != first, "{first} then {second}");
    }

    #[test]
    fn a_start_after_a_restart_during_a_task_leaves_the_task_running() {
        let (agent, rx) = agent(ECHO);
        agent.send(START);
        rx.recv_timeout(WAIT).unwrap();
        rx.recv_timeout(WAIT).unwrap();
        agent.restart();
        agent.start(|_| true);
        let pause = r#"{"dir":"command","type":"pause","task":"t1"}"#;
        agent.send(pause);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), pause, "the running bridge was replaced");
    }

    #[test]
    fn an_early_start_that_is_not_ready_leaves_the_start_to_the_first_command() {
        let (agent, rx) = agent(ECHO);
        agent.start(|_| false);
        assert!(agent.running.lock().unwrap().is_none());
        agent.send(START);
        assert!(rx.recv_timeout(WAIT).unwrap().starts_with("pid "));
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
    }

    #[test]
    fn settings_saved_while_an_early_start_looks_up_the_key_neither_wait_nor_get_the_old_bridge() {
        let (agent, _rx) = agent(ECHO);
        agent.start(|_| {
            // As save_settings does, on another thread: both take the lock on the running bridge.
            agent.tell_if_running("{}");
            agent.restart();
            true
        });
        assert!(
            agent.running.lock().unwrap().is_none(),
            "a bridge with the old settings was started"
        );
    }

    /// An agent as the app runs it: its bridge starts with the settings in force, says what it may see, then echoes and
    /// keeps every line it is sent in `heard`.
    struct App {
        _dir: tempfile::TempDir,
        file: PathBuf,
        heard: PathBuf,
        store: FileStore,
        in_force: Arc<InForce>,
        agent: Agent,
        rx: mpsc::Receiver<String>,
    }

    fn mail() -> Settings {
        Settings { private_mode: true, private_app: Some("Mail".into()), ..Settings::default() }
    }

    fn app(started_with: &str) -> App {
        let dir = tempfile::tempdir().unwrap();
        let (file, heard) = (dir.path().join("settings.json"), dir.path().join("heard"));
        std::fs::write(&file, started_with).unwrap();
        let store = FileStore::new(file.clone());
        let in_force = Arc::new(InForce::new(store.load()));
        let (seen, (tx, rx)) = (in_force.clone(), mpsc::channel());
        let tx = Mutex::new(tx);
        let log = heard.to_str().unwrap().to_string();
        let invocation = move || {
            let mut invocation = shell("echo \"sees $0\"; while read line; do echo \"$line\" >> \"$1\"; echo \"$line\"; done")();
            invocation.args.extend([seen.get().shared_app().unwrap_or("all").into(), log.clone()]);
            invocation.args.extend(seen.get().shared_app().into_iter().flat_map(|app| [PRIVATE_APP.into(), app.into()]));
            invocation
        };
        let agent = Agent::new(invocation, Arc::new(move |line| tx.lock().unwrap().send(line).unwrap()));
        App { _dir: dir, file, heard, store, in_force, agent, rx }
    }

    impl App {
        fn next(&self) -> String {
            self.rx.recv_timeout(WAIT).unwrap()
        }

        /// The person picks another mode on the bar, which saves it on top of the file as it is.
        fn saves_a_mode(&self) {
            let settings = Settings { mode: OverlayMode::Dry, ..self.store.load() };
            self.store.save(&settings).unwrap();
            self.agent.adopt(&self.in_force, &settings);
        }

        fn starts(&self, task: &str) -> [String; 2] {
            self.agent.send(&START.replace("t1", task));
            [self.next(), self.next()]
        }
    }

    fn json(settings: &Settings) -> String {
        serde_json::to_string(settings).unwrap()
    }

    #[test]
    fn after_a_save_the_agent_sees_what_the_file_edited_by_hand_says() {
        let all = json(&Settings::default());
        for (started, edited, first, then) in [
            (all.as_str(), &mail(), "sees all", "sees Mail"),
            (json(&mail()).as_str(), &Settings::default(), "sees Mail", "sees all"),
            ("{damaged", &Settings::default(), "sees ", "sees all"),
            ("{damaged", &mail(), "sees ", "sees Mail"),
        ] {
            let app = app(started);
            app.agent.start(|_| true);
            assert_eq!(app.next(), first);
            std::fs::write(&app.file, json(edited)).unwrap();
            app.saves_a_mode();
            assert_eq!(app.starts("t1")[0], then, "started with {started}");
        }
    }

    #[test]
    fn a_task_that_could_see_more_than_the_new_settings_allow_is_stopped_and_says_why() {
        let app = app(&json(&Settings::default()));
        assert_eq!(app.starts("t1"), ["sees all".to_string(), START.into()]);
        app.agent.adopt(&app.in_force, &mail());
        assert!(!app.agent.is_busy());
        let said = [app.next(), app.next()].map(|line| serde_json::from_str::<serde_json::Value>(&line).unwrap());
        let of = |kind: &str| said.iter().find(|line| line["type"] == kind).unwrap();
        assert_eq!((&of("failed")["task"], &of("failed")["reason"]), (&"t1".into(), &"You changed what the agent may see, so this task was ended.".into()));
        assert_eq!(of("private_mode")["on"], true);
        // The bridge is told to stop, and its echo of that is about a task that is over: nobody hears it.
        let stop = r#"{"dir":"command","task":"t1","type":"stop"}"#;
        let deadline = std::time::Instant::now() + WAIT;
        while !std::fs::read_to_string(&app.heard).unwrap().contains(stop) {
            assert!(std::time::Instant::now() < deadline, "the bridge was not told to let go");
            std::thread::sleep(Duration::from_millis(10));
        }
        assert_eq!(app.starts("t2")[0], "sees Mail");
    }

    #[test]
    fn private_mode_off_and_on_again_does_not_end_a_task_that_only_ever_saw_the_shared_app() {
        let app = app(&json(&mail()));
        assert_eq!(app.starts("t1")[0], "sees Mail");
        app.agent.adopt(&app.in_force, &Settings::default());
        assert!(!app.agent.adopt(&app.in_force, &mail()).1);
        assert!(app.agent.is_busy(), "it sees Mail, as the bar says");
        let (before, ended) = app.agent.adopt(&app.in_force, &Settings { private_app: Some("Notes".into()), ..mail() });
        assert_eq!((before, ended), (mail(), true));
        assert!(!app.agent.is_busy(), "it sees Mail, and the bar says Notes");
    }

    #[test]
    fn a_task_ended_before_its_line_went_out_never_starts() {
        let app = app(&json(&Settings::default()));
        app.agent.start(|_| true);
        assert_eq!(app.next(), "sees all");
        // As in `send`, with the change landing between the note of the task and its line.
        app.agent.tracker.lock().unwrap().sent(START);
        app.agent.adopt(&app.in_force, &mail());
        app.agent.deliver(START);
        app.agent.tell_if_running("last");
        let said: Vec<String> = std::iter::from_fn(|| Some(app.next())).take(8).take_while(|line| line != "last").collect();
        assert!(!said.iter().any(|line| line == START), "{said:?}");
        assert!(!std::fs::read_to_string(&app.heard).unwrap().contains(START));
    }

    #[test]
    fn a_task_goes_on_when_it_could_see_less_than_the_new_settings_allow() {
        let app = app(&json(&mail()));
        assert_eq!(app.starts("t1")[0], "sees Mail");
        app.agent.adopt(&app.in_force, &Settings::default());
        assert!(app.agent.is_busy());
        assert_eq!(app.next(), r#"{"dir":"command","on":false,"type":"private_mode"}"#, "voice may start again");
        app.agent.send(DONE);
        assert_eq!(app.next(), DONE);
        assert_eq!(app.starts("t2")[0], "sees all");
    }

    #[test]
    fn settings_that_change_nothing_for_the_agent_leave_its_bridge_running() {
        let app = app(&json(&mail()));
        app.agent.start(|_| true);
        assert_eq!(app.next(), "sees Mail");
        app.saves_a_mode();
        app.agent.send(START);
        assert_eq!(app.next(), START, "a second bridge was started");
        assert_eq!(app.in_force.get().mode, OverlayMode::Dry);
    }

    #[test]
    fn a_request_lost_with_a_bridge_that_ended_itself_fails_with_its_reason_and_nothing_runs_until_the_next() {
        let ends = r#"read a; read b; read c; echo '{"dir":"event","type":"helper_ended","reason":"why"}'; exit 1"#;
        let (agent, rx) = agent(ends);
        let next = || rx.recv_timeout(WAIT).unwrap();
        agent.send(START);
        agent.send(r#"{"dir":"command","type":"stop","task":"t1"}"#);
        agent.send(&START.replace("t1", "t2"));
        assert!(next().contains("helper_ended"));
        let lost: serde_json::Value = serde_json::from_str(&next()).unwrap();
        assert_eq!((&lost["type"], &lost["task"], &lost["reason"]), (&"failed".into(), &"t2".into(), &"why".into()));
        assert!(rx.recv_timeout(Duration::from_millis(300)).is_err(), "no other bridge starts by itself");
    }

    #[test]
    fn a_new_bridge_does_not_fail_with_the_reason_of_the_one_before() {
        let dir = tempfile::tempdir().unwrap();
        let used = dir.path().join("used");
        let said = r#"{"dir":"event","type":"helper_ended","reason":"why"}"#;
        let script = format!("if mkdir '{}'; then echo '{said}'; else echo second; fi; read a; exit 1", used.display());
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let invocation = move || Invocation {
            program: "/bin/sh".into(),
            args: vec!["-c".into(), script.clone()],
            cwd: "/".into(),
            env: vec![],
        };
        let agent = Agent::new(invocation, Arc::new(move |line| tx.lock().unwrap().send(line).unwrap()));
        agent.start(|_| true);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), said);
        agent.restart(); // settings saved while the first one is ending
        agent.send(START);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), "second");
        assert!(rx.recv_timeout(WAIT).unwrap().contains("The agent stopped unexpectedly"));
    }

    #[test]
    fn a_dead_bridge_is_started_again_for_the_next_command() {
        let (agent, rx) = agent("read line; echo \"$line\"; exit 0");
        agent.send(START);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), START);
        let _failure = rx.recv_timeout(WAIT).unwrap();
        std::thread::sleep(Duration::from_millis(100));
        let again = START.replace("t1", "t2");
        agent.send(&again);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), again);
    }
}

#[cfg(test)]
mod quit_tests {
    use super::*;
    use std::sync::mpsc;
    use std::time::{Duration, Instant};

    const WAIT: Duration = Duration::from_secs(60);

    #[test]
    fn a_quit_lets_the_bridge_end_by_itself_and_waits_no_longer_than_it_may_for_a_command_on_its_way() {
        let place = tempfile::tempdir().unwrap();
        let ended = place.path().join("ended");
        let place_of = ended.display();
        let (program, flags, script) = if cfg!(windows) {
            ("powershell.exe", vec!["-NoProfile", "-Command"], format!("'up'; while ($null -ne [Console]::In.ReadLine()) {{}}; Set-Content '{place_of}' x"))
        } else {
            ("/bin/sh", vec!["-c"], format!("echo up; while read -r line; do :; done; echo x > '{place_of}'"))
        };
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let bridge = move || Invocation {
            program: program.into(),
            args: flags.iter().map(|flag| flag.to_string()).chain([script.clone()]).collect(),
            cwd: std::env::temp_dir(),
            env: vec![],
        };
        let agent = Agent::new(bridge, Arc::new(move |line| tx.lock().unwrap().send(line).unwrap()));
        agent.start(|_| true);
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), "up");
        agent.duplex.request();

        let on_its_way = agent.running.lock().unwrap();
        let started = Instant::now();
        assert!(!agent.finish(Duration::from_millis(200)));
        assert!(started.elapsed() < Duration::from_secs(5), "{:?}", started.elapsed());
        assert!(!ended.exists());
        assert!(!agent.duplex.stop(), "a click on the microphone still waits");
        drop(on_its_way);

        assert!(agent.finish(WAIT));
        assert!(ended.is_file());
    }

    #[test]
    fn a_bridge_that_a_command_kept_from_ending_ends_after_it() {
        let (program, args) = if cfg!(windows) { ("powershell.exe", ["-NoProfile", "-Command", "Start-Sleep 60"].as_slice()) } else { ("/bin/sleep", ["60"].as_slice()) };
        let bridge = move || Invocation { program: program.into(), args: args.iter().map(|arg| arg.to_string()).collect(), cwd: std::env::temp_dir(), env: vec![] };
        let agent = Arc::new(Agent::new(bridge, Arc::new(|_| ())));
        agent.start(|_| true);
        let on_its_way = agent.running.lock().unwrap();
        assert!(on_its_way.is_some());
        agent.end(Duration::from_millis(50));
        std::thread::sleep(Duration::from_millis(200)); // longer than the second try, too
        drop(on_its_way);
        let until = Instant::now() + WAIT;
        while agent.running.lock().unwrap().is_some() {
            assert!(Instant::now() < until, "it still runs");
            std::thread::sleep(Duration::from_millis(5));
        }
    }
}
