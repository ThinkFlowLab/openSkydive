//! Which programs run from a folder, so that an update does not replace files another program uses.

use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use crate::said::Said;

/// Whether a program other than this one runs from `place`: a folder with what is in it, or one program's file. Not for
/// Linux, where `ps` cuts names short and the app does not install its updates.
pub fn runs_from(place: &Path) -> Result<bool, Said> {
    let list = running().ok_or_else(|| said!("core.update.noPrograms"))?;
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

/// Every program that runs, a line each: its process id and its file. On Windows without those of other people and of the
/// system that this one may not ask about; one that runs as administrator is listed.
#[cfg(windows)]
fn running() -> Option<String> {
    use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
    use windows_sys::Win32::Foundation::INVALID_HANDLE_VALUE;
    use windows_sys::Win32::System::Diagnostics::ToolHelp::{
        CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS,
    };
    // SAFETY: the handle is owned once it is known to be valid, and `entry` says its own size, as the calls want.
    unsafe {
        let snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snapshot == INVALID_HANDLE_VALUE {
            return None;
        }
        let snapshot = OwnedHandle::from_raw_handle(snapshot);
        let mut entry = PROCESSENTRY32W { dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32, ..Default::default() };
        let mut lines = String::new();
        let mut more = Process32FirstW(snapshot.as_raw_handle(), &mut entry);
        while more != 0 {
            if let Some(path) = path_of(entry.th32ProcessID) {
                lines += &format!("{} {}\n", entry.th32ProcessID, path.display());
            }
            more = Process32NextW(snapshot.as_raw_handle(), &mut entry);
        }
        Some(lines)
    }
}

/// The file of the program that runs as process `id`. Windows tells it also for a program that runs as administrator.
#[cfg(windows)]
pub(crate) fn path_of(id: u32) -> Option<PathBuf> {
    use std::os::windows::ffi::OsStringExt;
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::System::Threading::{QueryFullProcessImageNameW, PROCESS_NAME_WIN32};
    let process = opened(id)?;
    // The longest path Windows has.
    let mut path = vec![0u16; 32_768];
    let mut length = path.len() as u32;
    // SAFETY: `length` is the room in `path`.
    let told = unsafe { QueryFullProcessImageNameW(process.as_raw_handle(), PROCESS_NAME_WIN32, path.as_mut_ptr(), &mut length) };
    (told != 0).then(|| std::ffi::OsString::from_wide(&path[..length as usize]).into())
}

/// The app id of process `id`, which only a program from a package has, such as one from the Microsoft Store.
#[cfg(windows)]
pub(crate) fn store_id_of(id: u32) -> Option<String> {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::Packaging::Appx::{GetApplicationUserModelId, APPLICATION_USER_MODEL_ID_MAX_LENGTH};
    let process = opened(id)?;
    let mut text = [0u16; APPLICATION_USER_MODEL_ID_MAX_LENGTH as usize];
    let mut length = text.len() as u32;
    // SAFETY: `length` is the room in `text`; it comes back as the length with the final zero.
    let failed = unsafe { GetApplicationUserModelId(process.as_raw_handle(), &mut length, text.as_mut_ptr()) };
    (failed == 0).then(|| String::from_utf16_lossy(&text[..length as usize - 1]))
}

/// Process `id`, to ask about it; None when it is gone or not for this one to ask about.
#[cfg(windows)]
fn opened(id: u32) -> Option<std::os::windows::io::OwnedHandle> {
    use std::os::windows::io::{FromRawHandle, OwnedHandle};
    use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION};
    // SAFETY: the handle is owned once it is known to be valid.
    unsafe {
        let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, id);
        (!process.is_null()).then(|| OwnedHandle::from_raw_handle(process))
    }
}

#[cfg(not(windows))]
fn running() -> Option<String> {
    let mut command = std::process::Command::new("/bin/ps");
    command.args(["-axww", "-o", "pid=,comm="]);
    crate::login_env::output_within(command, Duration::from_secs(20))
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
