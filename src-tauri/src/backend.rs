//! The agent runs in a child process that speaks the protocol over its pipes.

use std::io::{self, BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, ExitStatus, Stdio};
use std::thread;
use std::time::{Duration, Instant};

#[cfg(windows)]
use crate::job::{Ends, Job};

/// Anything the core can hand a command line to. The core does not know what is behind it.
pub trait AgentBackend: Send {
    fn send(&mut self, line: &str) -> io::Result<()>;
}

/// The bridge's argument for Private mode, followed by the app.
pub const PRIVATE_APP: &str = "--private-app";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Invocation {
    pub program: PathBuf,
    pub args: Vec<String>,
    pub cwd: PathBuf,
    pub env: Vec<(String, String)>,
}

pub struct ProcessBackend {
    child: Child,
    /// None once `finish` has closed it.
    stdin: Option<ChildStdin>,
    /// Windows ends the bridge and its helpers with this, also when this app crashes or is ended by force.
    #[cfg(windows)]
    job: Job,
}

/// An interpreter and the flags it always runs with.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Python {
    pub program: PathBuf,
    pub flags: &'static [&'static str],
}

/// The bundled runtime sits inside a signed app: it must not write bytecode there, nor pick up
/// packages from the user's site directory or `PYTHON*` variables.
const RUNTIME_FLAGS: &[&str] = &["-B", "-s", "-E"];

/// The Python next to the bridge: a checkout's virtual environment, else the runtime the installer bundles.
pub fn python(bridge_dir: &Path, windows: bool) -> Python {
    let venv = bridge_dir.join(".venv");
    let runtime = bridge_dir.join("runtime");
    let (program, flags) = match (venv.is_dir(), windows) {
        (true, true) => (venv.join("Scripts").join("python.exe"), &[][..]),
        (true, false) => (venv.join("bin").join("python"), &[][..]),
        (false, true) => (runtime.join("python.exe"), RUNTIME_FLAGS),
        (false, false) => (runtime.join("bin").join("python3"), RUNTIME_FLAGS),
    };
    Python { program, flags }
}

impl Invocation {
    /// How to start the Python bridge that lives in `bridge_dir`.
    pub fn bridge(bridge_dir: &Path, fake: bool, windows: bool) -> Self {
        Self::python_module(bridge_dir, "openskydive_bridge", fake.then(|| "--fake".into()), windows)
    }

    /// How to start the MCP server that lives in `bridge_dir`, passing it `arguments`.
    pub fn mcp_server(bridge_dir: &Path, arguments: &[String], windows: bool) -> Self {
        Self::python_module(bridge_dir, "openskydive_bridge.mcp_server", arguments.iter().cloned(), windows)
    }

    /// The one app the bridge is started for in Private mode; none when it may see every app.
    pub fn shared_app(&self) -> Option<&str> {
        let at = self.args.iter().position(|arg| arg == PRIVATE_APP)?;
        self.args.get(at + 1).map(String::as_str)
    }

    /// How to run the setup check's probe in `bridge_dir`, pinging the model when `ping`.
    pub fn doctor(bridge_dir: &Path, ping: bool, windows: bool) -> Self {
        Self::python_module(bridge_dir, "openskydive_bridge.doctor", ping.then(|| "--ping".into()), windows)
    }

    /// How to check the speech models cloud voice needs, or fetch the missing ones when `download`.
    pub fn voice_models(bridge_dir: &Path, download: bool, windows: bool) -> Self {
        let arguments = download.then(|| "--download".into());
        Self::python_module(bridge_dir, "openskydive_bridge.voice_models", arguments, windows)
    }

    /// How to run the helper that asks OpenAI about a ChatGPT sign-in; it reads one request from its input.
    pub fn chatgpt_account(bridge_dir: &Path, windows: bool) -> Self {
        Self::python_module(bridge_dir, "openskydive_bridge.chatgpt_account", [], windows)
    }

    /// How to open one session with a cloud voice and close it.
    pub fn voice_check(bridge_dir: &Path, provider: &str, windows: bool) -> Self {
        Self::python_module(bridge_dir, "openskydive_bridge.voice_check", [provider.into()], windows)
    }

    // `-m` puts the working directory on the import path: that is how the bundled runtime finds the bridge.
    fn python_module(
        bridge_dir: &Path,
        module: &str,
        arguments: impl IntoIterator<Item = String>,
        windows: bool,
    ) -> Self {
        let Python { program, flags } = python(bridge_dir, windows);
        let mut args: Vec<String> = flags.iter().map(|flag| flag.to_string()).collect();
        args.extend(["-m".to_string(), module.to_string()]);
        args.extend(arguments);
        Self {
            program,
            args,
            cwd: bridge_dir.to_path_buf(),
            env: vec![],
        }
    }

    pub(crate) fn command(&self) -> Command {
        let mut command = Command::new(&self.program);
        // Do not let an absent optional value (especially a key) come back from the parent process.
        for name in crate::voice_chat::VARIABLES {
            command.env_remove(name);
        }
        command
            .args(&self.args)
            .current_dir(&self.cwd)
            .envs(self.env.iter().cloned());
        command
    }
}

/// Runs `invocation` on this process's stdin, stdout and stderr, and returns how it ended.
/// On Unix it replaces this process, so it returns only when it could not start.
#[cfg(unix)]
pub fn hand_over(invocation: &Invocation) -> io::Result<ExitStatus> {
    use std::os::unix::process::CommandExt;
    Err(invocation.command().exec())
}

#[cfg(windows)]
pub fn hand_over(invocation: &Invocation) -> io::Result<ExitStatus> {
    use std::os::windows::process::CommandExt;
    let mut child = invocation.command().creation_flags(CREATE_NO_WINDOW).spawn()?;
    let _job = job_of(&mut child)?;
    child.wait()
}

/// Hands each non-blank line of `reader` to `on_line`, then calls `on_end` once the stream closes.
/// Bytes that are no UTF-8, as a Windows program prints in the system's code page, become U+FFFD and end nothing.
pub fn pump(reader: impl Read, on_line: impl Fn(String), on_end: impl FnOnce()) {
    let mut reader = BufReader::new(reader);
    let mut bytes = Vec::new();
    while matches!(reader.read_until(b'\n', &mut bytes), Ok(1..)) {
        let text = String::from_utf8_lossy(&bytes);
        let line = text.trim_end_matches(['\r', '\n']);
        if !line.trim().is_empty() {
            on_line(line.to_string());
        }
        bytes.clear();
    }
    on_end();
}

impl ProcessBackend {
    pub fn spawn(
        invocation: &Invocation,
        on_line: impl Fn(String) + Send + 'static,
        on_exit: impl FnOnce() + Send + 'static,
    ) -> io::Result<Self> {
        let mut command = invocation.command();
        command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());
        own_process_group(&mut command);
        let mut child = command.spawn()?;
        #[cfg(windows)]
        let job = job_of(&mut child)?;
        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| io::Error::other("the bridge has no input pipe"))?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| io::Error::other("the bridge has no output pipe"))?;
        thread::spawn(move || pump(stdout, on_line, on_exit));
        Ok(Self {
            child,
            stdin: Some(stdin),
            #[cfg(windows)]
            job,
        })
    }
}

impl ProcessBackend {
    /// Ends the bridge as the end of its input does, so that the driver lets go of a key or button it holds. One that
    /// is still there after `within` is ended by force.
    pub fn finish(mut self, within: Duration) {
        drop(self.stdin.take());
        let until = Instant::now() + within;
        while matches!(self.child.try_wait(), Ok(None)) && Instant::now() < until {
            thread::sleep(Duration::from_millis(20));
        }
    }
}

impl AgentBackend for ProcessBackend {
    fn send(&mut self, line: &str) -> io::Result<()> {
        let stdin = self.stdin.as_mut().ok_or(io::ErrorKind::BrokenPipe)?;
        writeln!(stdin, "{line}")?;
        stdin.flush()
    }
}

impl Drop for ProcessBackend {
    fn drop(&mut self) {
        #[cfg(unix)]
        kill_tree(&mut self.child);
        #[cfg(windows)]
        {
            self.job.end();
            let _ = self.child.kill();
        }
        let _ = self.child.wait();
    }
}

/// The bridge leads its own group, so it and every helper it starts can be ended together.
/// On Windows it also gets no console window, which would take the foreground from the person's app.
#[cfg(unix)]
fn own_process_group(command: &mut Command) {
    use std::os::unix::process::CommandExt;
    command.process_group(0);
}

// A console program started by a GUI program gets a console window of its own unless this flag is set.
#[cfg(windows)]
pub(crate) const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[cfg(windows)]
fn own_process_group(command: &mut Command) {
    use std::os::windows::process::CommandExt;
    command.creation_flags(CREATE_NO_WINDOW);
}

#[cfg(unix)]
fn kill_tree(child: &mut Child) {
    // SAFETY: signals the process group this backend created; a stale id makes the call fail harmlessly.
    unsafe {
        libc::kill(-(child.id() as libc::pid_t), libc::SIGKILL);
    }
    let _ = child.kill();
}

/// The job that ends `child` with this app. A child that cannot be in one is ended now.
#[cfg(windows)]
fn job_of(child: &mut Child) -> io::Result<Job> {
    Job::of(child, Ends::WithUs).inspect_err(|_| {
        let _ = child.kill();
        let _ = child.wait();
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{mpsc, Mutex};
    use std::time::Duration;

    /// PowerShell, the shell here on Windows, can take seconds to start on a busy computer.
    const WAIT: Duration = Duration::from_secs(if cfg!(windows) { 60 } else { 5 });

    fn checkout() -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        std::fs::create_dir(dir.path().join(".venv")).unwrap();
        dir
    }

    #[test]
    fn a_checkout_runs_the_bridge_from_its_virtual_environment() {
        let dir = checkout();
        let invocation = Invocation::bridge(dir.path(), false, false);
        assert_eq!(invocation.program, dir.path().join(".venv/bin/python"));
        assert_eq!(invocation.args, ["-m", "openskydive_bridge"]);
        assert_eq!(invocation.cwd, dir.path());
        assert_eq!(
            python(dir.path(), true).program,
            dir.path().join(".venv").join("Scripts").join("python.exe")
        );
    }

    #[test]
    fn an_installed_app_runs_the_bridge_from_its_bundled_runtime() {
        let dir = tempfile::tempdir().unwrap();
        let invocation = Invocation::bridge(dir.path(), false, false);
        assert_eq!(invocation.program, dir.path().join("runtime/bin/python3"));
        assert_eq!(
            python(dir.path(), true).program,
            dir.path().join("runtime").join("python.exe")
        );
    }

    #[test]
    fn the_bundled_runtime_ignores_the_user_environment_and_writes_no_bytecode() {
        let dir = tempfile::tempdir().unwrap();
        let invocation = Invocation::bridge(dir.path(), false, false);
        assert_eq!(invocation.args, ["-B", "-s", "-E", "-m", "openskydive_bridge"]);
    }

    #[test]
    fn the_scripted_agent_is_asked_for_with_a_flag() {
        let dir = checkout();
        let invocation = Invocation::bridge(dir.path(), true, false);
        assert_eq!(invocation.args, ["-m", "openskydive_bridge", "--fake"]);
    }

    #[test]
    fn the_mcp_server_runs_in_the_bridge_folder_with_the_bridges_python_and_the_callers_arguments() {
        let dir = tempfile::tempdir().unwrap();
        let invocation = Invocation::mcp_server(dir.path(), &["--tools".into(), "drive".into()], false);
        assert_eq!(invocation.program, dir.path().join("runtime/bin/python3"));
        assert_eq!(
            invocation.args,
            ["-B", "-s", "-E", "-m", "openskydive_bridge.mcp_server", "--tools", "drive"]
        );
        assert_eq!(invocation.cwd, dir.path());
        assert_eq!(
            Invocation::mcp_server(checkout().path(), &[], true).args,
            ["-m", "openskydive_bridge.mcp_server"]
        );
    }

    #[test]
    fn pump_delivers_each_line_then_says_the_stream_ended() {
        let (tx, rx) = mpsc::channel();
        let done = tx.clone();
        pump(
            "one\ntwo\n".as_bytes(),
            move |line| tx.send(line).unwrap(),
            move || done.send("<end>".into()).unwrap(),
        );
        assert_eq!(rx.iter().take(3).collect::<Vec<_>>(), ["one", "two", "<end>"]);
    }

    #[test]
    fn pump_skips_blank_lines() {
        let (tx, rx) = mpsc::channel();
        pump("one\n\n  \ntwo\n".as_bytes(), move |line| tx.send(line).unwrap(), || {});
        assert_eq!(rx.iter().collect::<Vec<_>>(), ["one", "two"]);
    }

    #[test]
    fn pump_reads_on_after_a_line_that_is_no_utf8() {
        let (tx, rx) = mpsc::channel();
        let done = tx.clone();
        // What a program such as `ping` starts with where Windows is in Chinese: GBK.
        pump(
            &b"one\r\n\xd5\xfd\xd4\xda Ping\r\ntwo\r\nthree"[..],
            move |line| tx.send(line).unwrap(),
            move || done.send("<end>".into()).unwrap(),
        );
        let lines: Vec<String> = rx.iter().collect();
        assert_eq!(lines, ["one", "\u{fffd}\u{fffd}\u{fffd}\u{fffd} Ping", "two", "three", "<end>"]);
    }

    #[cfg(windows)]
    fn shell(script: &str) -> Invocation {
        let system = PathBuf::from(std::env::var_os("SystemRoot").unwrap()).join("System32");
        Invocation {
            program: system.join(r"WindowsPowerShell\v1.0\powershell.exe"),
            args: ["-NoProfile", "-NonInteractive", "-Command", script].map(String::from).to_vec(),
            cwd: system,
            env: vec![],
        }
    }

    #[cfg(windows)]
    mod scripts {
        pub const ECHO: &str = "while ($null -ne ($line = [Console]::In.ReadLine())) { $line }";
        pub const MODEL: &str = "$env:OPENSKYDIVE_MODEL";
        pub const SLEEP: &str = "Start-Sleep 60";
        pub const LETS_GO: &str = "'up'; while ($null -ne [Console]::In.ReadLine()) {}; Set-Content 'PLACE' x";
        pub const STAYS: &str = "'up'; Start-Sleep 60";
        pub const HELPER: &str =
            "$helper = Start-Process ping -ArgumentList '-n 60 127.0.0.1' -NoNewWindow -PassThru; \"id $($helper.Id)\"; Start-Sleep 60";
    }
    #[cfg(unix)]
    mod scripts {
        pub const ECHO: &str = "cat";
        pub const MODEL: &str = "echo $OPENSKYDIVE_MODEL";
        pub const SLEEP: &str = "sleep 30";
        pub const LETS_GO: &str = "echo up; while read -r line; do :; done; echo x > 'PLACE'";
        pub const STAYS: &str = "echo up; exec sleep 60";
        pub const HELPER: &str = "sleep 30 & echo id $!; wait";
    }

    #[cfg(windows)]
    fn is_running(id: &str) -> bool {
        crate::programs::path_of(id.parse().unwrap()).is_some()
    }
    #[cfg(unix)]
    fn is_running(id: &str) -> bool {
        Command::new("kill").args(["-0", id]).status().unwrap().success()
    }

    #[cfg(unix)]
    fn shell(script: &str) -> Invocation {
        Invocation {
            program: "/bin/sh".into(),
            args: vec!["-c".into(), script.into()],
            cwd: "/".into(),
            env: vec![],
        }
    }

    #[test]
    fn lines_sent_reach_the_process_and_its_lines_come_back() {
        let (tx, rx) = mpsc::channel();
        let mut backend = ProcessBackend::spawn(&shell(scripts::ECHO), move |line| tx.send(line).unwrap(), || {}).unwrap();
        backend.send(r#"{"type":"stop"}"#).unwrap();
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), r#"{"type":"stop"}"#);
    }

    #[test]
    fn the_exit_of_the_process_is_reported() {
        let (tx, rx) = mpsc::channel();
        let _backend = ProcessBackend::spawn(&shell("exit 3"), |_| {}, move || tx.send(()).unwrap()).unwrap();
        assert!(rx.recv_timeout(WAIT).is_ok());
    }

    #[test]
    fn the_process_sees_the_environment_it_was_given() {
        let (tx, rx) = mpsc::channel();
        let mut invocation = shell(scripts::MODEL);
        invocation.env.push(("OPENSKYDIVE_MODEL".into(), "some/model".into()));
        let _backend = ProcessBackend::spawn(&invocation, move |line| tx.send(line).unwrap(), || {}).unwrap();
        assert_eq!(rx.recv_timeout(WAIT).unwrap(), "some/model");
    }

    #[test]
    fn dropping_the_backend_ends_the_process() {
        let (tx, rx) = mpsc::channel();
        let backend = ProcessBackend::spawn(&shell(scripts::SLEEP), |_| {}, move || tx.send(()).unwrap()).unwrap();
        drop(backend);
        assert!(rx.recv_timeout(WAIT).is_ok());
    }

    #[test]
    fn dropping_the_backend_also_ends_what_the_process_started() {
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let on_line = move |line: String| {
            // `ping` prints on the same pipe.
            if let Some(id) = line.strip_prefix("id ") {
                tx.lock().unwrap().send(id.to_string()).unwrap();
            }
        };
        let backend = ProcessBackend::spawn(&shell(scripts::HELPER), on_line, || {}).unwrap();
        let id = rx.recv_timeout(WAIT).unwrap();
        assert!(is_running(&id));
        drop(backend);
        std::thread::sleep(Duration::from_millis(200));
        assert!(!is_running(&id), "the helper {id} outlived the bridge");
    }

    #[test]
    fn a_finished_backend_hears_the_end_of_its_input_and_one_that_stays_is_ended() {
        let place = tempfile::tempdir().unwrap();
        let let_go = place.path().join("let go");
        let script = scripts::LETS_GO.replace("PLACE", &let_go.display().to_string());
        for (script, within, lets_go) in [(script.as_str(), WAIT, true), (scripts::STAYS, Duration::from_millis(100), false)] {
            let _ = std::fs::remove_file(&let_go);
            let (tx, rx) = mpsc::channel();
            let backend = ProcessBackend::spawn(&shell(script), move |line| tx.send(line).unwrap(), || {}).unwrap();
            assert_eq!(rx.recv_timeout(WAIT).unwrap(), "up");
            let id = backend.child.id().to_string();
            backend.finish(within);
            assert_eq!((let_go.is_file(), is_running(&id)), (lets_go, false));
        }
    }

    #[test]
    fn a_program_that_does_not_exist_is_an_error() {
        let invocation = Invocation {
            program: "/no/such/program".into(),
            args: vec![],
            cwd: ".".into(),
            env: vec![],
        };
        assert!(ProcessBackend::spawn(&invocation, |_| {}, || {}).is_err());
    }
}
