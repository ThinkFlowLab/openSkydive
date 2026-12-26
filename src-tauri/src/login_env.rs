//! An app opened from the Dock or Explorer does not see variables set in a shell profile.
//! The key variable is looked up in the login shell once, when it is not already set.

use std::collections::{BTreeMap, HashMap};
use std::io::Read;
#[cfg(unix)]
use std::os::fd::AsRawFd;
use std::process::{ChildStdout, Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

pub const MARKER: &str = "__OPENSKYDIVE_VALUE__";

/// Comes after the value, so that a part of a key is never taken for the whole.
const END: &str = "__OPENSKYDIVE_END__";

/// The value a shell printed after the marker, ignoring anything its profile printed before.
pub fn value_after_marker(output: &str) -> Option<String> {
    let (_, value) = output.rsplit_once(MARKER)?;
    let value = value.split_once(END).map_or(value, |(value, _)| value);
    let value = value.trim_end_matches(['\r', '\n']);
    (!value.is_empty()).then(|| value.to_string())
}

pub fn is_variable_name(name: &str) -> bool {
    let mut chars = name.chars();
    chars.next().is_some_and(|c| c.is_ascii_alphabetic() || c == '_')
        && chars.all(|c| c.is_ascii_alphanumeric() || c == '_')
}

/// How long a login shell may take to start before it is given up on.
pub const SHELL_TIMEOUT: Duration = Duration::from_secs(4);

/// What the login shell said about each variable, asked at most once per run of the app.
#[derive(Default)]
pub struct ShellCache {
    seen: Mutex<HashMap<String, Option<String>>>,
}

impl ShellCache {
    pub fn get(&self, name: &str, fetch: &dyn Fn(&str) -> Option<String>) -> Option<String> {
        if let Some(known) = self.seen.lock().unwrap().get(name) {
            return known.clone();
        }
        let value = fetch(name);
        self.seen.lock().unwrap().insert(name.to_string(), value.clone());
        value
    }
}

static CACHE: OnceLock<ShellCache> = OnceLock::new();

/// What `recheck` found last. It wins over this process's environment, which is as old as the process.
static RECHECKED: Mutex<BTreeMap<String, String>> = Mutex::new(BTreeMap::new());

/// Reads these variables again where the person sets them: the login shell, or on Windows the user's and the system's
/// variables. Returns whether any value is new. A variable that is gone there still counts until the app restarts.
pub fn recheck(names: &[&str]) -> bool {
    recheck_with(names, &lookup, &set_now, &RECHECKED)
}

fn recheck_with(
    names: &[&str],
    known: &(dyn Fn(&str) -> Option<String> + Sync),
    fetch: &(dyn Fn(&str) -> Option<String> + Sync),
    found: &Mutex<BTreeMap<String, String>>,
) -> bool {
    // Side by side: each may start a login shell, which can take seconds.
    let fresh: Vec<(&str, String)> = std::thread::scope(|scope| {
        let asked: Vec<_> = names
            .iter()
            .map(|name| scope.spawn(move || fetch(name).filter(|now| known(name).as_ref() != Some(now)).map(|now| (*name, now))))
            .collect();
        asked.into_iter().filter_map(|thread| thread.join().ok().flatten()).collect()
    });
    let changed = !fresh.is_empty();
    found.lock().unwrap().extend(fresh.into_iter().map(|(name, value)| (name.to_string(), value)));
    changed
}

/// The variable from the environment, or else from the person's login shell.
pub fn lookup(name: &str) -> Option<String> {
    if let Some(value) = RECHECKED.lock().unwrap().get(name) {
        return Some(value.clone());
    }
    if let Ok(value) = std::env::var(name) {
        if !value.is_empty() {
            return Some(value);
        }
    }
    CACHE.get_or_init(ShellCache::default).get(name, &from_login_shell)
}

/// Runs a program and returns what it printed, or `None` if it fails or outlives the timeout.
pub fn run_with_timeout(program: &str, args: &[&str], timeout: Duration) -> Option<String> {
    let mut command = Command::new(program);
    command.args(args);
    output_within(command, timeout)
}

/// Everything `output` holds. Bytes that are not UTF-8 are replaced: on Windows a program may print window titles in the
/// system's code page, and one such byte must not lose the lines around it.
fn text_of(mut output: impl Read) -> String {
    let mut bytes = Vec::new();
    let _ = output.read_to_end(&mut bytes);
    String::from_utf8_lossy(&bytes).into_owned()
}

/// What a program prints. One it leaves in the background can hold the same pipe open for ever: only what is in the pipe
/// is read, and the rest goes nowhere, on a thread of its own. A closed pipe would end that program at its next line.
#[cfg(unix)]
struct Printed {
    pipe: ChildStdout,
    bytes: Vec<u8>,
}

#[cfg(unix)]
impl Printed {
    fn new(pipe: ChildStdout) -> Self {
        Self { pipe, bytes: Vec::new() }
    }

    fn read_ready(&mut self) {
        let mut ready = libc::c_int::default();
        // SAFETY: the pipe is open, and FIONREAD writes one int.
        unsafe { libc::ioctl(self.pipe.as_raw_fd(), libc::FIONREAD, &mut ready) };
        let _ = self.pipe.by_ref().take(u64::try_from(ready).unwrap_or_default()).read_to_end(&mut self.bytes);
    }

    /// Whether `end` came, or nothing more can: every program that could write to the pipe has let go of it. Call once
    /// the program has ended: all it printed is in the pipe by then, unless a filter of the shell still has it.
    fn is_whole(&mut self, end: Option<&str>) -> bool {
        let mut pipe = libc::pollfd { fd: self.pipe.as_raw_fd(), events: libc::POLLIN, revents: Default::default() };
        // SAFETY: one open descriptor, and no wait.
        unsafe { libc::poll(&mut pipe, 1, Default::default()) };
        self.read_ready();
        let closed = pipe.revents & libc::POLLHUP != 0;
        closed || end.is_none_or(|end| self.bytes.windows(end.len()).any(|part| part == end.as_bytes()))
    }

    fn text(self) -> Option<String> {
        let text = text_of(self.bytes.as_slice());
        self.let_go();
        Some(text)
    }

    fn let_go(mut self) {
        std::thread::spawn(move || std::io::copy(&mut self.pipe, &mut std::io::sink()));
    }
}

/// What a program prints, read to its end. Windows has no login shell to ask.
#[cfg(not(unix))]
struct Printed {
    reader: std::thread::JoinHandle<String>,
}

#[cfg(not(unix))]
impl Printed {
    fn new(pipe: ChildStdout) -> Self {
        Self { reader: std::thread::spawn(move || text_of(pipe)) }
    }

    fn read_ready(&mut self) {}

    /// Only a login shell is asked for an end.
    fn is_whole(&mut self, end: Option<&str>) -> bool {
        // A grandchild can keep the pipe open after the direct child exits. Never join past the deadline.
        end.is_none() && self.reader.is_finished()
    }

    fn text(self) -> Option<String> {
        self.reader.join().ok()
    }

    fn let_go(self) {}
}

/// Runs `command` and returns what it printed, or `None` if it fails or outlives the timeout.
pub fn output_within(command: Command, timeout: Duration) -> Option<String> {
    output_until(command, timeout, None)
}

/// As `output_within`. With `end`, a program that ended before it came is read on until it does, within the timeout.
fn output_until(mut command: Command, timeout: Duration, end: Option<&str>) -> Option<String> {
    crate::update::hide_console(&mut command);
    let mut child = command
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    // Without a job, only the program itself is ended when it is late.
    #[cfg(windows)]
    let job = crate::job::Job::of(&child, crate::job::Ends::WhenTold).ok();
    let mut printed = Printed::new(child.stdout.take()?);
    let deadline = Instant::now() + timeout;
    loop {
        printed.read_ready();
        match child.try_wait().map(|ended| ended.filter(|_| printed.is_whole(end))) {
            Ok(Some(_)) => return printed.text(),
            Ok(None) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(20)),
            _ => {
                printed.let_go();
                #[cfg(windows)]
                if let Some(job) = &job {
                    job.end();
                }
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
        }
    }
}

#[cfg(unix)]
fn from_login_shell(name: &str) -> Option<String> {
    if !is_variable_name(name) {
        return None;
    }
    let shell = std::env::var("SHELL").unwrap_or_else(|_| "/bin/zsh".into());
    let mut command = Command::new(shell);
    command.args(["-ilc", &print_variable(name)]);
    ask_shell(command, SHELL_TIMEOUT)
}

#[cfg(unix)]
fn print_variable(name: &str) -> String {
    format!("printf '%s%s%s' '{MARKER}' \"${name}\" '{END}'")
}

/// The value that `print_variable` made this shell print, if it all came in time.
#[cfg(unix)]
fn ask_shell(shell: Command, timeout: Duration) -> Option<String> {
    value_after_marker(&output_until(shell, timeout, Some(END)).filter(|output| output.contains(END))?)
}

#[cfg(not(unix))]
fn from_login_shell(_name: &str) -> Option<String> {
    None
}

/// The variable as it is set now, whenever this process started.
#[cfg(unix)]
fn set_now(name: &str) -> Option<String> {
    from_login_shell(name)
}

/// The variable as it is set now, whenever this process started: the user's, or else the system's.
#[cfg(windows)]
fn set_now(name: &str) -> Option<String> {
    use windows_sys::Win32::System::Registry::{HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE};
    const SYSTEM: &str = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment";
    registry_text(HKEY_CURRENT_USER, "Environment", name).or_else(|| registry_text(HKEY_LOCAL_MACHINE, SYSTEM, name))
}

/// A text value in the registry, with the variables in it expanded; none when it is missing or empty.
#[cfg(windows)]
fn registry_text(root: windows_sys::Win32::System::Registry::HKEY, key: &str, name: &str) -> Option<String> {
    use windows_sys::Win32::System::Registry::{RegGetValueW, RRF_RT_REG_SZ};
    let wide = |text: &str| text.encode_utf16().chain([0]).collect::<Vec<u16>>();
    let (key, name) = (wide(key), wide(name));
    // The longest value a Windows environment variable can have.
    let mut value = vec![0u16; 32_768];
    let mut bytes = (value.len() * 2) as u32;
    // SAFETY: both names end in a zero, and `bytes` is the size of `value`, which outlives the call.
    let status = unsafe {
        RegGetValueW(
            root,
            key.as_ptr(),
            name.as_ptr(),
            RRF_RT_REG_SZ,
            std::ptr::null_mut(),
            value.as_mut_ptr().cast(),
            &mut bytes,
        )
    };
    if status != 0 {
        return None;
    }
    let text = String::from_utf16_lossy(&value[..value.iter().position(|unit| *unit == 0)?]);
    (!text.is_empty()).then_some(text)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_recheck_keeps_only_values_that_are_new() {
        let known = |name: &str| (name != "NEW").then(|| "old".to_string());
        let now = |name: &str| match name {
            "GONE" => None,
            "SAME" => Some("old".to_string()),
            _ => Some("fresh".to_string()),
        };
        let found = Mutex::new(BTreeMap::new());
        assert!(!recheck_with(&["GONE", "SAME"], &known, &now, &found));
        assert!(recheck_with(&["GONE", "SAME", "CHANGED", "NEW"], &known, &now, &found));
        let kept = found.into_inner().unwrap();
        let kept: Vec<(&str, &str)> = kept.iter().map(|(name, value)| (name.as_str(), value.as_str())).collect();
        assert_eq!(kept, [("CHANGED", "fresh"), ("NEW", "fresh")]);
    }

    #[cfg(windows)]
    #[test]
    fn reads_the_systems_variables_as_they_are_set_now() {
        assert_eq!(set_now("OS").as_deref(), Some("Windows_NT"));
        // Kept as "%SystemRoot%" in the registry.
        assert!(set_now("windir").is_some_and(|dir| !dir.contains('%')));
        assert_eq!(set_now("OPENSKYDIVE_NO_SUCH_VARIABLE"), None);
    }

    /// A console shared with this process, or one with a window, is one the person could see.
    #[cfg(windows)]
    #[test]
    fn a_program_run_for_its_output_gets_a_console_of_its_own_without_a_window() {
        let script = r#"
            $k = Add-Type -PassThru -Name K -Namespace W -MemberDefinition '
                [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
                [DllImport("kernel32.dll")] public static extern uint GetConsoleProcessList(uint[] ids, uint count);'
            "window=$($k::GetConsoleWindow()) programs=$($k::GetConsoleProcessList((New-Object 'uint32[]' 8), 8))"
        "#;
        let printed = run_with_timeout("powershell", &["-NoProfile", "-Command", script], Duration::from_secs(60));
        assert_eq!(printed.as_deref().map(str::trim), Some("window=0 programs=1"));
    }

    #[cfg(windows)]
    #[test]
    fn a_late_program_ends_with_what_it_started() {
        let file = tempfile::tempdir().unwrap();
        let id = file.path().join("id");
        let script = format!(
            "(Start-Process ping -ArgumentList '-n 90 127.0.0.1' -NoNewWindow -PassThru).Id | Set-Content -Encoding ascii '{}'; Start-Sleep 90",
            id.display()
        );
        assert_eq!(run_with_timeout("powershell", &["-NoProfile", "-Command", &script], Duration::from_secs(20)), None);
        let id = std::fs::read_to_string(id).expect("it started one before the limit").trim().parse().unwrap();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(crate::programs::path_of(id), None);
    }

    #[test]
    fn reads_the_value_after_the_marker() {
        assert_eq!(
            value_after_marker("motd noise\n__OPENSKYDIVE_VALUE__abc123"),
            Some("abc123".into())
        );
    }

    #[test]
    fn trims_a_trailing_line_break() {
        assert_eq!(value_after_marker("__OPENSKYDIVE_VALUE__abc\n"), Some("abc".into()));
    }

    #[test]
    fn an_empty_value_is_none() {
        assert_eq!(value_after_marker("__OPENSKYDIVE_VALUE__"), None);
    }

    #[test]
    fn output_without_the_marker_is_none() {
        assert_eq!(value_after_marker("zsh: command not found"), None);
    }

    #[test]
    fn asks_the_shell_once_per_variable() {
        let calls = std::cell::Cell::new(0);
        let cache = ShellCache::default();
        let fetch = |_: &str| {
            calls.set(calls.get() + 1);
            Some("value".to_string())
        };
        assert_eq!(cache.get("OPENROUTER_API_KEY", &fetch), Some("value".into()));
        assert_eq!(cache.get("OPENROUTER_API_KEY", &fetch), Some("value".into()));
        assert_eq!(calls.get(), 1);
    }

    #[test]
    fn remembers_that_a_variable_is_missing() {
        let calls = std::cell::Cell::new(0);
        let cache = ShellCache::default();
        let fetch = |_: &str| {
            calls.set(calls.get() + 1);
            None
        };
        cache.get("X", &fetch);
        cache.get("X", &fetch);
        assert_eq!(calls.get(), 1);
    }

    #[cfg(unix)]
    #[test]
    fn gives_up_on_a_shell_that_takes_too_long() {
        let started = std::time::Instant::now();
        let output = run_with_timeout("/bin/sh", &["-c", "sleep 5"], std::time::Duration::from_millis(200));
        assert_eq!(output, None);
        assert!(started.elapsed() < std::time::Duration::from_secs(2));
    }

    #[cfg(unix)]
    #[test]
    fn returns_what_a_quick_shell_printed() {
        let output = run_with_timeout("/bin/sh", &["-c", "printf hi"], std::time::Duration::from_secs(5));
        assert_eq!(output.as_deref(), Some("hi"));
    }

    #[cfg(unix)]
    fn timed(script: &str, args: &[&str], limit: Duration) -> (Option<String>, Duration) {
        let started = Instant::now();
        let output = run_with_timeout("/bin/sh", &[&["-c", script, "sh"], args].concat(), limit);
        (output, started.elapsed())
    }

    #[cfg(unix)]
    #[test]
    fn a_program_left_in_the_background_delays_no_value() {
        let profile = format!("sleep 3 & printf '%s%s' {MARKER} abc123");
        let (output, took) = timed(&profile, &[], Duration::from_secs(10));
        assert_eq!(output.as_deref().and_then(value_after_marker).as_deref(), Some("abc123"));
        assert!(took < Duration::from_millis(1500), "{took:?}");
    }

    /// A shell without a profile that runs `profile` and then the lookup's own command, as a login shell does.
    #[cfg(unix)]
    fn looked_up(profile: &str, limit: Duration) -> (Option<String>, Duration) {
        let started = Instant::now();
        let mut shell = Command::new("/bin/bash");
        shell.env("PROBE", "abc123").args(["-c", &format!("{profile}\n{}", print_variable("PROBE"))]);
        (ask_shell(shell, limit), started.elapsed())
    }

    #[cfg(unix)]
    #[test]
    fn a_slow_filter_on_the_shells_output_loses_no_value() {
        let (value, took) = looked_up("exec > >(sleep 0.3; cat)", Duration::from_secs(10));
        assert_eq!(value.as_deref(), Some("abc123"));
        assert!(took < Duration::from_millis(2500), "{took:?}");
    }

    #[cfg(unix)]
    #[test]
    fn a_filter_that_passes_the_value_on_in_pieces_gives_the_whole_of_it() {
        let first = "dd bs=1 count=24 2>/dev/null";
        let (value, _) = looked_up(&format!("exec > >({first}; sleep 0.3; cat)"), Duration::from_secs(10));
        assert_eq!(value.as_deref(), Some("abc123"));
        assert_eq!(looked_up(&format!("exec > >({first})"), Duration::from_secs(10)).0, None, "a part is no key");
    }

    #[cfg(unix)]
    #[test]
    fn a_shell_that_ends_without_the_value_is_not_waited_for_and_never_past_the_limit() {
        let (value, took) = looked_up("exit 0", Duration::from_secs(10));
        assert_eq!(value, None);
        assert!(took < Duration::from_millis(1500), "{took:?}");
        let (value, took) = looked_up("sleep 3 & exit 0", Duration::from_millis(300));
        assert_eq!(value, None);
        assert!(took < Duration::from_millis(1500), "{took:?}");
    }

    #[cfg(unix)]
    #[test]
    fn a_program_left_in_the_background_goes_on_and_can_still_print() {
        let dir = tempfile::tempdir().unwrap();
        let done = dir.path().join("done");
        let script = "(sleep 1; echo late; echo later; touch \"$1\") & printf hi";
        assert_eq!(timed(script, &[done.to_str().unwrap()], Duration::from_secs(10)).0.as_deref(), Some("hi"));
        assert!(!done.exists());
        let until = Instant::now() + Duration::from_secs(5);
        while !done.exists() && Instant::now() < until {
            std::thread::sleep(Duration::from_millis(50));
        }
        assert!(done.exists(), "its output went nowhere and ended it");
    }

    #[cfg(unix)]
    #[test]
    fn the_limit_holds_with_a_program_in_the_background_and_a_shell_that_waits() {
        let (output, took) = timed("sleep 3 & printf hi; sleep 3", &[], Duration::from_millis(200));
        assert_eq!(output, None);
        assert!(took < Duration::from_millis(1500), "{took:?}");
    }

    #[cfg(unix)]
    #[test]
    fn what_a_program_printed_just_before_it_ended_is_read() {
        let mut child = Command::new("/bin/sh").args(["-c", "sleep 3 & printf hi"]).stdout(Stdio::piped()).spawn().unwrap();
        let mut printed = Printed::new(child.stdout.take().unwrap());
        child.wait().unwrap();
        assert!(printed.is_whole(None));
        assert_eq!(printed.text().as_deref(), Some("hi"));
    }

    #[cfg(unix)]
    #[test]
    fn output_longer_than_a_pipe_holds_is_read_whole() {
        let (output, _) = timed("head -c 300000 /dev/zero | tr '\\0' x", &[], Duration::from_secs(10));
        assert_eq!(output.map(|text| text.len()), Some(300_000));
    }

    #[test]
    fn output_in_another_code_page_keeps_the_lines_that_can_be_read() {
        // A window title in Windows-1252 ("Résumé"), then the list the caller looks for.
        let printed: &[u8] = b"R\xe9sum\xe9 - Word\n[\"Mail\", \"Notes\"]\n";
        let text = text_of(printed);
        assert_eq!(text.lines().last(), Some("[\"Mail\", \"Notes\"]"));
    }

    #[test]
    fn only_variable_names_are_put_into_the_shell_command() {
        assert!(is_variable_name("OPENROUTER_API_KEY"));
        assert!(!is_variable_name("X; rm -rf ~"));
        assert!(!is_variable_name(""));
        assert!(!is_variable_name("1ABC"));
    }
}
