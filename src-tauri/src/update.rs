//! Whether a newer release exists, and where this system downloads it. `install.rs` installs it.

use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, SendError, Sender};
use std::time::{Duration, SystemTime};

use serde::{Deserialize, Serialize};

use crate::said::Said;

pub const LATEST_RELEASE: &str = "https://api.github.com/repos/ThinkFlowLab/openSkydive/releases/latest";
/// How often a check is due, and how often the watcher wakes to see whether one is.
#[derive(Debug, Clone, Copy)]
pub struct Timing {
    pub every: Duration,
    /// Short, because the wait counts only time awake while the gap counts wall-clock time.
    pub tick: Duration,
}

pub const DAILY: Timing = Timing {
    every: Duration::from_secs(86_400),
    tick: Duration::from_secs(3_600),
};
pub(crate) const LINK_PREFIX: &str = "https://github.com/ThinkFlowLab/openSkydive/";
const MANIFEST: &str = "latest.json";

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Version {
    major: u64,
    minor: u64,
    patch: u64,
}

impl Version {
    /// Reads `1.2.3` or `v1.2.3`; anything else, pre-release tags included, is `None`.
    pub fn parse(text: &str) -> Option<Version> {
        let number = |part: &str| part.bytes().all(|b| b.is_ascii_digit()).then(|| part.parse().ok()).flatten();
        let mut parts = text.strip_prefix('v').unwrap_or(text).split('.');
        let version = Version {
            major: number(parts.next()?)?,
            minor: number(parts.next()?)?,
            patch: number(parts.next()?)?,
        };
        parts.next().is_none().then_some(version)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Os {
    MacOs,
    Windows,
    /// Installed from the .deb.
    Linux,
    /// Unpacked from the archive for other distributions.
    LinuxArchive,
}

impl Os {
    pub fn current() -> Os {
        match std::env::consts::OS {
            "macos" => Os::MacOs,
            "windows" => Os::Windows,
            _ => std::env::current_exe().map_or(Os::Linux, |program| Os::on_linux(&program)),
        }
    }

    /// Which download `program` came from. The .deb installs it in /usr/bin.
    pub fn on_linux(program: &Path) -> Os {
        if program.parent() == Some(Path::new("/usr/bin")) {
            Os::Linux
        } else {
            Os::LinuxArchive
        }
    }

    /// The installer's name on a release, as `.github/workflows/build.yml` uploads it.
    pub fn asset_name(self) -> &'static str {
        match self {
            Os::MacOs => "openSkydive-macOS.dmg",
            Os::Windows => "openSkydive-Windows-setup.exe",
            Os::Linux => "openSkydive-Linux.deb",
            Os::LinuxArchive => "openSkydive-Linux.tar.xz",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Asset {
    pub name: String,
    pub browser_download_url: String,
}

/// The parts of a GitHub release this check reads.
#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Release {
    pub tag_name: String,
    pub html_url: String,
    pub assets: Vec<Asset>,
}

/// A newer release and the page or file to open for it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Update {
    pub version: String,
    pub url: String,
    /// Whether the release has the signed files the app can install itself.
    #[serde(skip)]
    pub signed: bool,
}

impl Update {
    /// The release's list of signed files, which `scripts/update_manifest.py` writes.
    pub fn manifest(&self) -> String {
        format!("{LINK_PREFIX}releases/download/{}/{MANIFEST}", self.version)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CheckError {
    NoRelease,
    Status(u16),
    /// `code` is curl's exit code, when curl ran.
    Network { code: Option<i32>, detail: Said },
    BadReply(Said),
}

impl CheckError {
    pub fn said(&self) -> Said {
        match self {
            CheckError::NoRelease => said!("core.update.noRelease"),
            CheckError::Status(status) => said!("core.update.status", status = usize::from(*status)),
            CheckError::Network { detail, .. } => said!("core.update.unreachable", detail = detail.clone()),
            CheckError::BadReply(detail) => said!("core.update.unreadable", detail = detail.clone()),
        }
    }
}

/// Remembers the last failure, so a check that keeps failing the same way is logged once.
#[derive(Debug, Default)]
pub struct Failures {
    last: Option<CheckError>,
}

impl Failures {
    /// The failure to log for this check's result, or `None` when it worked or failed as the last one did.
    pub fn note(&mut self, result: &Result<Option<Update>, CheckError>) -> Option<CheckError> {
        let now = result.as_ref().err().cloned();
        let fresh = now.clone().filter(|error| !self.last.as_ref().is_some_and(|last| same_failure(last, error)));
        self.last = now;
        fresh
    }
}

impl Failures {
    fn log_new(&mut self, host: &dyn Host, result: &Result<Option<Update>, CheckError>) {
        if let Some(error) = self.note(result) {
            host.log(&error);
        }
    }
}

/// Network failures are the same when curl's exit code is; their text has timings in it.
fn same_failure(a: &CheckError, b: &CheckError) -> bool {
    match (a, b) {
        (CheckError::Network { code: x, .. }, CheckError::Network { code: y, .. }) => x == y,
        _ => a == b,
    }
}

/// Whether `every` has passed on the wall clock since the last check; a clock set back counts as due.
pub fn due(last: Option<SystemTime>, now: SystemTime, every: Duration) -> bool {
    match last {
        None => true,
        Some(last) => now.duration_since(last).map_or(true, |gap| gap >= every),
    }
}

/// The newer release for this system, or `None` when this version is the latest.
pub fn newer(current: Version, release: &Release, os: Os) -> Result<Option<Update>, CheckError> {
    let latest = Version::parse(&release.tag_name)
        .ok_or_else(|| CheckError::BadReply(said!("core.update.noVersion", tag = format!("{:?}", release.tag_name))))?;
    if latest <= current {
        return Ok(None);
    }
    let url = release
        .assets
        .iter()
        .find(|asset| asset.name == os.asset_name())
        .map_or(&release.html_url, |asset| &asset.browser_download_url);
    if !url.starts_with(LINK_PREFIX) {
        return Err(CheckError::BadReply(said!("core.update.otherLink", url = format!("{url:?}"))));
    }
    Ok(Some(Update {
        version: release.tag_name.clone(),
        url: url.clone(),
        signed: release.assets.iter().any(|asset| asset.name == MANIFEST),
    }))
}

/// One GET request: the HTTP status and the body.
pub trait Fetch {
    fn get(&self, url: &str) -> Result<(u16, String), CheckError>;
}

pub fn check(fetch: &dyn Fetch, current: Version, os: Os) -> Result<Option<Update>, CheckError> {
    let release: Release = match fetch.get(LATEST_RELEASE)? {
        (200, body) => serde_json::from_str(&body).map_err(|e| CheckError::BadReply(e.to_string().into()))?,
        (404, _) => return Err(CheckError::NoRelease),
        (status, _) => return Err(CheckError::Status(status)),
    };
    newer(current, &release, os)
}

/// How the last check ended, as Settings shows it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum LastCheck {
    NotYet,
    Done,
    Failed(Said),
}

impl From<&Result<Option<Update>, CheckError>> for LastCheck {
    fn from(result: &Result<Option<Update>, CheckError>) -> LastCheck {
        match result {
            Ok(_) => LastCheck::Done,
            Err(error) => LastCheck::Failed(error.said()),
        }
    }
}

/// What wakes the watcher before its next tick.
#[derive(Debug)]
pub enum Wake {
    /// The Settings switch "Check for updates" was turned on or off.
    SwitchChanged,
    /// A click on Check now, which hears here that its check is over.
    CheckNow(Sender<()>),
}

/// What the watcher needs from the app around it.
pub trait Host {
    /// The Settings switch "Check for updates".
    fn checks_on(&self) -> bool;
    fn now(&self) -> SystemTime;
    /// Called when the update to show changes; `None` hides it.
    fn show(&self, update: Option<Update>);
    /// Called after every check, before a click on Check now hears that it is over, and when the switch is turned off.
    fn checked(&self, outcome: LastCheck);
    fn log(&self, error: &CheckError);
}

/// Checks at once, when a check is due and on every wake, until the wake sender is dropped.
/// With the switch off it checks only for Check now, and what that found stays shown.
pub fn watch(host: &dyn Host, fetch: &dyn Fetch, current: Version, os: Os, wakes: &Receiver<Wake>, timing: Timing) {
    let mut watcher = Watcher::default();
    let mut woken = Woken::default();
    loop {
        if woken.switched && !host.checks_on() {
            // With nothing shown and no check, "up to date" would be a guess.
            watcher.show(host, None);
            host.checked(LastCheck::NotYet);
        }
        if watcher.must_check(host, &woken, timing.every) {
            watcher.note(host, check(fetch, current, os));
        }
        woken.answer();
        woken = match wakes.recv_timeout(timing.tick) {
            Ok(first) => std::iter::once(first).chain(wakes.try_iter()).collect(),
            Err(RecvTimeoutError::Timeout) => Woken::default(),
            Err(RecvTimeoutError::Disconnected) => return,
        };
    }
}

/// What the watcher remembers from one check to the next.
#[derive(Default)]
struct Watcher {
    failures: Failures,
    shown: Option<Update>,
    last: Option<SystemTime>,
}

impl Watcher {
    /// A click checks always; the switch, turned on, checks at once and then when a check is due.
    fn must_check(&mut self, host: &dyn Host, woken: &Woken, every: Duration) -> bool {
        let now = host.now();
        let last = self.last.filter(|_| !woken.switched);
        let must = !woken.clicks.is_empty() || (host.checks_on() && due(last, now, every));
        if must {
            self.last = Some(now);
        }
        must
    }

    fn note(&mut self, host: &dyn Host, result: Result<Option<Update>, CheckError>) {
        self.failures.log_new(host, &result);
        host.checked(LastCheck::from(&result));
        if let Ok(found) = result {
            self.show(host, found);
        }
    }

    fn show(&mut self, host: &dyn Host, found: Option<Update>) {
        if found != self.shown {
            host.show(found.clone());
            self.shown = found;
        }
    }
}

/// The wakes that came in together: one check answers them all.
#[derive(Default)]
struct Woken {
    switched: bool,
    clicks: Vec<Sender<()>>,
}

impl FromIterator<Wake> for Woken {
    fn from_iter<I: IntoIterator<Item = Wake>>(wakes: I) -> Woken {
        let mut woken = Woken::default();
        for wake in wakes {
            match wake {
                Wake::SwitchChanged => woken.switched = true,
                Wake::CheckNow(done) => woken.clicks.push(done),
            }
        }
        woken
    }
}

impl Woken {
    /// A click whose window has closed no longer listens, which is no error.
    fn answer(self) {
        for done in self.clicks {
            let _ = done.send(());
        }
    }
}

/// Has the watcher check now and waits until it has. An error means the watcher has stopped.
pub fn check_now(wake: &Sender<Wake>) -> Result<(), Said> {
    let stopped = || said!("core.update.notRunning");
    let (done, over) = mpsc::channel();
    wake.send(Wake::CheckNow(done)).map_err(|_| stopped())?;
    over.recv().map_err(|_| stopped())
}

/// Wakes the watcher when the switch changed. An error means the watcher has stopped.
pub fn nudge_on_change(nudge: &Sender<Wake>, was_on: bool, is_on: bool) -> Result<(), SendError<Wake>> {
    match was_on == is_on {
        true => Ok(()),
        false => nudge.send(Wake::SwitchChanged),
    }
}

/// Asks the system's curl, which bounds the request with its own timeout.
pub struct Curl;

impl Fetch for Curl {
    fn get(&self, url: &str) -> Result<(u16, String), CheckError> {
        #[cfg(windows)]
        let mut command = {
            let root = std::env::var_os("SystemRoot").ok_or_else(|| CheckError::Network {
                code: None,
                detail: said!("core.update.noWindowsFolder"),
            })?;
            Command::new(std::path::PathBuf::from(root).join(r"System32\curl.exe"))
        };
        #[cfg(not(windows))]
        let mut command = Command::new("curl");
        command
            .args(["--silent", "--show-error", "--location", "--max-time", "20"])
            .args(["--user-agent", "openSkydive-update-check"])
            .args(["--header", "Accept: application/vnd.github+json"])
            .args(["--write-out", "\n%{http_code}", url])
            .stdin(Stdio::null());
        hide_console(&mut command);
        let output = command.output().map_err(|e| CheckError::Network {
            code: None,
            detail: format!("curl: {e}").into(),
        })?;
        if !output.status.success() {
            return Err(CheckError::Network {
                code: output.status.code(),
                detail: String::from_utf8_lossy(&output.stderr).trim().into(),
            });
        }
        split_status(&String::from_utf8_lossy(&output.stdout))
            .ok_or_else(|| CheckError::BadReply(said!("core.update.noStatus")))
    }
}

/// Splits curl's output, the body then a line with the status its `--write-out` adds.
pub fn split_status(output: &str) -> Option<(u16, String)> {
    let (body, status) = output.rsplit_once('\n')?;
    Some((status.trim().parse().ok()?, body.to_string()))
}

/// Opens a release link in the default browser.
#[cfg(windows)]
pub fn open_link(url: &str) -> std::io::Result<()> {
    use std::ptr::{null, null_mut};
    use windows_sys::Win32::UI::{Shell::ShellExecuteW, WindowsAndMessaging::SW_SHOWNORMAL};
    if !url.starts_with("https://") || url.contains('\0') {
        return Err(std::io::Error::other("Expected an HTTPS link"));
    }
    let wide: Vec<u16> = url.encode_utf16().chain([0]).collect();
    // SAFETY: the terminated URL lives until the call returns. Other arguments use shell defaults.
    let result = unsafe { ShellExecuteW(null_mut(), null(), wide.as_ptr(), null(), null(), SW_SHOWNORMAL) } as isize;
    if result <= 32 {
        return Err(std::io::Error::other(format!("Windows could not open the link ({result})")));
    }
    Ok(())
}

#[cfg(not(windows))]
pub fn open_link(url: &str) -> std::io::Result<()> {
    let mut command = Command::new(if cfg!(target_os = "macos") { "open" } else { "xdg-open" });
    hide_console(&mut command);
    let mut child = command.arg(url).stdin(Stdio::null()).spawn()?;
    let url = url.split('?').next().unwrap_or_default().to_string(); // what follows can name the person
    std::thread::spawn(move || match child.wait() {
        Ok(status) if status.success() => {}
        Ok(status) => eprintln!("openSkydive: opening {url} failed: {status}"),
        Err(error) => eprintln!("openSkydive: opening {url} failed: {error}"),
    });
    Ok(())
}

#[cfg(windows)]
pub(crate) fn hide_console(command: &mut Command) {
    use std::os::windows::process::CommandExt;
    command.creation_flags(crate::backend::CREATE_NO_WINDOW);
}

#[cfg(not(windows))]
pub(crate) fn hide_console(_command: &mut Command) {}
