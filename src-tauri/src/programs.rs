//! Which programs run from a folder, so that an update does not replace files another program uses.

use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};

use crate::login_env::output_within;
use crate::said::Said;

/// PowerShell takes about a second to start, and longer on a busy computer.
const TIMEOUT: Duration = Duration::from_secs(20);
#[cfg(windows)]
const LIST: &str = "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); \
    Get-Process | Where-Object Path | ForEach-Object { \"$($_.Id) $($_.Path)\" }";

/// Whether a program other than this one runs from `place`: a folder with what is in it, or one program's file. Not for
/// Linux, where `ps` cuts names short and the app does not install its updates.
pub fn runs_from(place: &Path) -> Result<bool, Said> {
    let list = output_within(lister(), TIMEOUT).ok_or_else(|| said!("core.update.noPrograms"))?;
    // The system may name a program by the path it was started with, or by the one without links.
    let places = [place.to_path_buf(), place.canonicalize().unwrap_or_else(|_| place.to_path_buf())];
    another_in(&list, std::process::id(), &places)
}

/// Whether `busy` is still true after `limit`. It returns as soon as it is not.
pub fn stays(limit: Duration, mut busy: impl FnMut() -> Result<bool, Said>) -> Result<bool, Said> {
    let started = Instant::now();
    while busy()? {
        if limit.checked_sub(started.elapsed()).is_none() {
            return Ok(true);
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    Ok(false)
}

#[cfg(windows)]
fn lister() -> Command {
    let mut command = Command::new("powershell");
    command.args(["-NoProfile", "-NonInteractive", "-Command", LIST]);
    command
}

#[cfg(not(windows))]
fn lister() -> Command {
    let mut command = Command::new("/bin/ps");
    command.args(["-axww", "-o", "pid=,comm="]);
    command
}

/// Whether a line of `list`, a process id and its program's path, has a program in one of `places` that is not process
/// `own`. A list without `own` is not one of the running programs: the system's command failed.
pub fn another_in(list: &str, own: u32, places: &[PathBuf]) -> Result<bool, Said> {
    let programs: Vec<(&str, &str)> = list.trim_start_matches('\u{feff}').lines().filter_map(|line| line.trim().split_once(' ')).collect();
    let is_own = |id: &str| id.parse() == Ok(own);
    if !programs.iter().any(|(id, _)| is_own(id)) {
        return Err(said!("core.update.noPrograms"));
    }
    let inside = |path: &str| places.iter().any(|place| plain(Path::new(path.trim())).starts_with(plain(place)));
    Ok(programs.iter().any(|(id, path)| !is_own(id) && inside(path)))
}

/// Windows compares paths without case, and `canonicalize` adds a prefix there that a program's path lacks.
fn plain(path: &Path) -> PathBuf {
    match cfg!(windows) {
        true => {
            let lower = path.to_string_lossy().to_lowercase();
            match lower.strip_prefix(r"\\?\unc\") {
                Some(share) => PathBuf::from(format!(r"\\{share}")),
                None => PathBuf::from(lower.trim_start_matches(r"\\?\")),
            }
        }
        false => path.to_path_buf(),
    }
}

#[test]
fn powershell_bom_and_network_paths() {
    assert_eq!(another_in("\u{feff}12 /home/app\n13 /home/app", 12, &["/home".into()]), Ok(true));
    #[cfg(windows)]
    assert_eq!(plain(Path::new(r"\\?\UNC\server\share")), PathBuf::from(r"\\server\share"));
}
