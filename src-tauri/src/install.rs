//! Installs a newer release over this app after a click: the download, its signature check, then the swap.

use std::future::{poll_fn, Future};
use std::path::{Path, PathBuf};
use std::pin::pin;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::task::Poll;
use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, Runtime, Url};
use tauri_plugin_updater::{Update, UpdaterExt};

use crate::said::Said;
use crate::update::{Os, Update as Release};

/// The public half of the key releases are signed with (docs/building.md). Empty until the maintainers made one: the
/// app then offers only the browser download.
pub const UPDATE_KEY: &str = include_str!("../update-key.pub");

const WHOLE_DOWNLOAD: Duration = Duration::from_secs(30 * 60);
const SILENCE: Duration = Duration::from_secs(60);
const LARGEST: u64 = 1 << 30;

/// Where an install stands, as Settings shows it.
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize)]
#[serde(rename_all = "camelCase", tag = "state")]
pub enum Install {
    #[default]
    Idle,
    Downloading { percent: Option<u8> },
    /// Downloaded; `why` says what to do before the next click installs it.
    Ready { why: Said },
    Installing,
    Failed { why: Said },
}

/// Why there is no download.
#[derive(Debug, PartialEq, Eq)]
pub enum Stop {
    Cancelled,
    Failed(Said),
}

/// What an install needs from the app around it.
pub trait Host {
    type Package;
    fn show(&self, state: Install);
    /// Whether a second copy of the app runs. Asked before the download; `others_open` sees more, once the agent ended.
    fn copy_open(&self) -> Result<bool, Said>;
    fn download(&self) -> Result<Self::Package, Stop>;
    /// The last moment a cancel counts: shows that the install begins, or gives false when it was cancelled.
    fn commit(&self) -> bool;
    /// Ends the agent and refuses new tasks; false while a task runs.
    fn close(&self) -> bool;
    /// Whether another program still runs from the app's folder.
    fn others_open(&self) -> Result<bool, Said>;
    /// Replaces the app and starts the new one. Returns only when that failed, or as this app ends.
    fn install(&self, package: &Self::Package) -> Result<(), Said>;
    /// Takes tasks again.
    fn reopen(&self);
}

/// One click on Install and restart. `kept` is what an earlier click downloaded and could not install yet; what this
/// one could not install yet is returned.
pub fn run<H: Host>(host: &H, kept: Option<H::Package>) -> Option<H::Package> {
    let package = match kept.map_or_else(|| downloaded(host), Ok) {
        Ok(package) => package,
        Err(state) => {
            host.show(state);
            return None;
        }
    };
    if !host.commit() {
        host.show(Install::Idle);
        return None;
    }
    if !host.close() {
        host.show(Install::Ready { why: said!("core.update.taskRuns") });
        return Some(package);
    }
    let failed = match host.others_open() {
        Ok(true) => {
            host.reopen();
            host.show(Install::Ready { why: said!("core.update.othersOpen") });
            return Some(package);
        }
        Ok(false) => host.install(&package).err(),
        Err(why) => Some(why),
    };
    if let Some(why) = failed {
        host.reopen();
        host.show(Install::Failed { why });
    }
    None
}

fn downloaded<H: Host>(host: &H) -> Result<H::Package, Install> {
    host.show(Install::Downloading { percent: None });
    match host.copy_open() {
        Ok(false) => {}
        Ok(true) => return Err(Install::Failed { why: said!("core.update.othersOpen") }),
        Err(why) => return Err(Install::Failed { why }),
    }
    host.download().map_err(|stop| match stop {
        Stop::Cancelled => Install::Idle,
        Stop::Failed(why) => Install::Failed { why },
    })
}

/// Whether the app at `exe` can replace itself: installed by a person, in a place it can write to, and with a key to
/// check the new version with. A Mac app opened from the disk image, or moved aside by macOS, is not.
pub fn can_install(os: Os, exe: &Path, key: &str) -> bool {
    let path = exe.to_string_lossy();
    let installed = match os {
        Os::MacOs => {
            path.contains(".app/Contents/MacOS/")
                && !path.starts_with("/Volumes/")
                && !path.contains("/AppTranslocation/")
        }
        Os::Windows => exe.with_file_name("uninstall.exe").is_file(),
        Os::Linux | Os::LinuxArchive => false,
    };
    installed && !key.trim().is_empty()
}

/// Releases have update files for Apple silicon and Windows x64 only.
const BUILT_FOR_UPDATES: bool = cfg!(any(
    all(target_os = "macos", target_arch = "aarch64"),
    all(windows, target_arch = "x86_64")
));

/// Whether the copy that runs now can replace itself.
pub fn here() -> bool {
    BUILT_FOR_UPDATES && std::env::current_exe().is_ok_and(|exe| can_install(Os::current(), &exe, UPDATE_KEY))
}

/// Whether Settings offers to install `release`, given `here`.
pub fn offered(release: &Release, here: bool) -> bool {
    release.signed && here
}

/// The release a click beside `shown` installs. The daily check may have found a newer one since the page was drawn.
pub fn chosen(found: Option<Release>, shown: &str, here: bool) -> Result<Release, Said> {
    match found.filter(|release| offered(release, here)) {
        Some(release) if release.version == shown => Ok(release),
        Some(newer) => Err(said!("core.update.newer", version = newer.version)),
        None => Err(said!("core.update.notHere")),
    }
}

/// What an update replaces: the app bundle on a Mac, the install folder on Windows.
pub fn app_folder(exe: &Path) -> PathBuf {
    let bundle = exe.ancestors().find(|path| path.extension().is_some_and(|extension| extension == "app"));
    bundle.or(exe.parent()).unwrap_or(exe).to_path_buf()
}

/// The install under way, if any, and how to end its download.
#[derive(Default)]
pub struct Installer {
    state: Mutex<Install>,
    /// Read and written with `state` locked, so that a cancel either counts or comes after `commit`.
    cancelled: AtomicBool,
    abort: Mutex<Option<Box<dyn Fn() + Send>>>,
}

impl Installer {
    pub fn state(&self) -> Install {
        self.state.lock().unwrap().clone()
    }

    pub fn set(&self, state: Install) {
        *self.state.lock().unwrap() = state;
    }

    /// False while another click's install is under way.
    pub fn begin(&self) -> bool {
        let mut state = self.state.lock().unwrap();
        if matches!(*state, Install::Downloading { .. } | Install::Installing) {
            return false;
        }
        *state = Install::Downloading { percent: None };
        self.cancelled.store(false, Ordering::SeqCst);
        true
    }

    /// Goes from downloading to installing, unless it was cancelled.
    pub fn commit(&self) -> bool {
        let mut state = self.state.lock().unwrap();
        let go = !self.cancelled.load(Ordering::SeqCst);
        if go {
            *state = Install::Installing;
        }
        go
    }

    /// Ends the download that runs now. Once it installs, this does nothing.
    pub fn cancel(&self) {
        {
            let _state = self.state.lock().unwrap();
            self.cancelled.store(true, Ordering::SeqCst);
        }
        if let Some(abort) = self.abort.lock().unwrap().take() {
            abort();
        }
    }
}

/// A release's file, whose signature was checked.
pub struct Package {
    update: Update,
    bytes: Vec<u8>,
}

impl Package {
    /// Whether this is the file of `version`.
    pub fn is(&self, version: &str) -> bool {
        self.update.version == version
    }

    pub fn bytes(&self) -> &[u8] {
        &self.bytes
    }

    pub fn install(&self) -> Result<(), Said> {
        self.update.install(&self.bytes).map_err(|error| error.to_string().into())
    }
}

/// Downloads the file that `manifest`, a release's latest.json, names for this system. It must be signed with `key` for
/// `version`. Waits for the end; `installer.cancel()` ends it early.
pub fn download<R: Runtime>(
    app: &AppHandle<R>,
    manifest: Url,
    key: &str,
    version: &str,
    installer: &Installer,
    progress: impl Fn(Option<u8>) + Send + 'static,
) -> Result<Package, Stop> {
    let (app, key, version) = (app.clone(), key.trim().to_string(), version.to_string());
    let work = tauri::async_runtime::spawn(async move {
        let fetched = fetch(&app, manifest, key, version, progress).await;
        fetched.map_err(|error| error.downcast::<Said>().map_or_else(|error| error.to_string().into(), |said| *said))
    });
    let abort = work.inner().abort_handle();
    *installer.abort.lock().unwrap() = Some(Box::new(move || abort.abort()));
    if installer.cancelled.load(Ordering::SeqCst) {
        installer.cancel(); // It came before there was a download to end.
    }
    let ended = tauri::async_runtime::block_on(work);
    installer.abort.lock().unwrap().take();
    match ended {
        Ok(fetched) => fetched.map_err(Stop::Failed),
        Err(tauri::Error::JoinError(error)) if error.is_cancelled() => Err(Stop::Cancelled),
        Err(error) => Err(Stop::Failed(error.to_string().into())),
    }
}

/// None for a download that names no size.
pub fn percent_of(got: u64, whole: u64) -> Option<u8> {
    Some((got * 100).checked_div(whole)?.min(100) as u8)
}

pub fn too_large(got: u64) -> bool {
    got > LARGEST
}

type AnyError = Box<dyn std::error::Error + Send + Sync>;

async fn fetch<R: Runtime>(
    app: &AppHandle<R>,
    manifest: Url,
    key: String,
    version: String,
    progress: impl Fn(Option<u8>),
) -> Result<Package, AnyError> {
    let updater = app
        .updater_builder()
        .pubkey(key)
        .endpoints(vec![manifest])?
        .version_comparator(move |_, release| release.version.to_string() == version)
        .configure_client(|client| client.read_timeout(SILENCE))
        .build()?;
    let mut update = updater.check().await?.ok_or_else(|| said!("core.update.otherVersion"))?;
    update.timeout = Some(WHOLE_DOWNLOAD);
    let got = &AtomicU64::new(0);
    let mut last = None;
    let count = move |chunk: usize, whole: Option<u64>| {
        let sum = got.fetch_add(chunk as u64, Ordering::Relaxed) + chunk as u64;
        let percent = whole.and_then(|whole| percent_of(sum, whole));
        if percent != last {
            last = percent;
            progress(percent);
        }
    };
    let bytes = {
        let mut download = pin!(update.download(count, || ()));
        // The file is held in memory, and only its end tells whether it is ours.
        poll_fn(|context| match download.as_mut().poll(context) {
            Poll::Pending if too_large(got.load(Ordering::Relaxed)) => Poll::Ready(Err(AnyError::from(said!("core.update.tooLarge")))),
            polled => polled.map_err(Into::into),
        })
        .await?
    };
    Ok(Package { update, bytes })
}

/// Quits, and opens the Mac app `bundle` once this process has ended, as a person opens it: started by this process, the
/// new app would count as part of the old one for macOS's permissions. The shell waits 140 s, longer than a renewal of the
/// ChatGPT sign-in can keep this process (`Plan::settle`): while it runs, `open` would only bring it to the front.
pub fn reopen_after_exit(bundle: &Path, quit: impl FnOnce(i32)) -> std::io::Result<()> {
    const WAIT: &str = r#"for _ in $(/usr/bin/seq 700); do /bin/kill -0 "$0" 2>/dev/null || break; /bin/sleep 0.2; done
        exec /usr/bin/open "$1""#;
    let mut command = std::process::Command::new("/bin/sh");
    command.args(["-c", WAIT]).arg(std::process::id().to_string()).arg(bundle);
    command.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn()?;
    quit(0);
    Ok(())
}
