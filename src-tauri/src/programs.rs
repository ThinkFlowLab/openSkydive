//! Which programs run from a folder, so that an update does not replace files another program uses.

use std::path::{Path, PathBuf};

/// Whether a program other than this one runs from `place`: a folder with what is in it, or one program's file.
/// Always false on Linux, where the app does not replace itself.
pub fn runs_from(place: &Path) -> bool {
    let place = plain(&place.canonicalize().unwrap_or_else(|_| place.to_path_buf()));
    let own = std::process::id();
    ids().into_iter().filter(|id| *id != own).filter_map(path_of).any(|path| plain(&path).starts_with(&place))
}

/// Windows compares paths without case, and `canonicalize` adds a prefix there that a program's path lacks.
fn plain(path: &Path) -> PathBuf {
    match cfg!(windows) {
        true => PathBuf::from(path.to_string_lossy().trim_start_matches(r"\\?\").to_lowercase()),
        false => path.to_path_buf(),
    }
}

#[cfg(target_os = "macos")]
fn ids() -> Vec<u32> {
    // SAFETY: with no buffer the call only counts; then the buffer's true size in bytes is given.
    unsafe {
        let count = libc::proc_listallpids(std::ptr::null_mut(), 0).max(0) as usize;
        let mut ids = vec![0i32; count * 2];
        let filled = libc::proc_listallpids(ids.as_mut_ptr().cast(), std::mem::size_of_val(&ids[..]) as i32);
        ids.truncate(filled.max(0) as usize);
        ids.into_iter().map(|id| id as u32).collect()
    }
}

#[cfg(target_os = "macos")]
fn path_of(id: u32) -> Option<PathBuf> {
    use std::os::unix::ffi::OsStringExt;
    let mut path = vec![0u8; libc::PROC_PIDPATHINFO_MAXSIZE as usize];
    // SAFETY: the buffer's true size is given, and the call writes at most that much.
    let length = unsafe { libc::proc_pidpath(id as i32, path.as_mut_ptr().cast(), path.len() as u32) };
    path.truncate(length.max(0) as usize);
    (!path.is_empty()).then(|| std::ffi::OsString::from_vec(path).into())
}

#[cfg(windows)]
fn ids() -> Vec<u32> {
    use windows_sys::Win32::System::ProcessStatus::EnumProcesses;
    let mut ids = vec![0u32; 1024];
    loop {
        let size = std::mem::size_of_val(&ids[..]) as u32;
        let mut filled = 0;
        // SAFETY: the buffer's true size in bytes is given, and `filled` outlives the call.
        if unsafe { EnumProcesses(ids.as_mut_ptr(), size, &mut filled) } == 0 {
            return Vec::new();
        }
        if filled < size {
            ids.truncate(filled as usize / std::mem::size_of::<u32>());
            return ids;
        }
        ids = vec![0; ids.len() * 2];
    }
}

#[cfg(windows)]
fn path_of(id: u32) -> Option<PathBuf> {
    use windows_sys::Win32::Foundation::CloseHandle;
    use windows_sys::Win32::System::Threading::{
        OpenProcess, QueryFullProcessImageNameW, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    // SAFETY: the handle is checked, used while open and closed once; the buffer's true length is given.
    unsafe {
        let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, id);
        if process.is_null() {
            return None;
        }
        let mut path = vec![0u16; 32_768];
        let mut length = path.len() as u32;
        let read = QueryFullProcessImageNameW(process, 0, path.as_mut_ptr(), &mut length);
        CloseHandle(process);
        (read != 0).then(|| PathBuf::from(String::from_utf16_lossy(&path[..length as usize])))
    }
}

#[cfg(not(any(windows, target_os = "macos")))]
fn ids() -> Vec<u32> {
    Vec::new()
}

#[cfg(not(any(windows, target_os = "macos")))]
fn path_of(_id: u32) -> Option<PathBuf> {
    None
}
