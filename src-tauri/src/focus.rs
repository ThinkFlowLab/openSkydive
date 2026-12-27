//! Gives the keyboard back to the app a person was in, so the agent acts there and not in the bar.

/// Which app is in front, and how to bring one back. Each platform has one.
pub trait FrontApp {
    type Handle: Copy;
    /// The app in front, unless it is this one.
    fn frontmost(&self) -> Option<Self::Handle>;
    /// Whether that app has the keyboard now.
    fn activate(&self, handle: Self::Handle) -> bool;
    /// The app's name as the person sees it, where the platform says.
    fn name(&self, handle: Self::Handle) -> Option<String>;
}

/// The last app other than this one that was in front.
#[derive(Clone, Copy)]
pub struct FocusMemo<P: FrontApp> {
    platform: P,
    previous: Option<P::Handle>,
}

impl<P: FrontApp> FocusMemo<P> {
    pub fn new(platform: P) -> Self {
        Self {
            platform,
            previous: None,
        }
    }

    /// Remembers the app in front. When this app is in front (the bar was clicked), the earlier one is kept.
    pub fn remember(&mut self) {
        if let Some(handle) = self.platform.frontmost() {
            self.previous = Some(handle);
        }
    }

    /// The name of the app the person was last in, other than this one.
    pub fn previous_name(&self) -> Option<String> {
        self.previous.and_then(|handle| self.platform.name(handle))
    }

    /// Puts the remembered app back in front. It stays remembered for the next time. False when the system refused.
    pub fn restore(&mut self) -> bool {
        self.remember();
        self.previous.is_none_or(|handle| self.platform.activate(handle))
    }
}

pub type SystemFocus = FocusMemo<platform::System>;

pub fn system_focus() -> SystemFocus {
    #[cfg(target_os = "linux")]
    platform::watch();
    FocusMemo::new(platform::System)
}

#[cfg(target_os = "macos")]
mod platform {
    use objc2_app_kit::{NSApplicationActivationOptions, NSRunningApplication, NSWorkspace};

    #[derive(Clone, Copy)]
    pub struct System;

    impl super::FrontApp for System {
        type Handle = i32;

        fn frontmost(&self) -> Option<i32> {
            let app = NSWorkspace::sharedWorkspace().frontmostApplication()?;
            let pid = app.processIdentifier();
            (pid != std::process::id() as i32).then_some(pid)
        }

        fn activate(&self, pid: i32) -> bool {
            NSRunningApplication::runningApplicationWithProcessIdentifier(pid)
                .is_some_and(|app| app.activateWithOptions(NSApplicationActivationOptions::empty()))
        }

        fn name(&self, pid: i32) -> Option<String> {
            let app = NSRunningApplication::runningApplicationWithProcessIdentifier(pid)?;
            Some(app.localizedName()?.to_string())
        }
    }
}

#[cfg(windows)]
mod platform {
    use std::path::Path;

    use windows_sys::core::w;
    use windows_sys::Win32::Foundation::HWND;
    use windows_sys::Win32::Storage::FileSystem::{GetFileVersionInfoSizeW, GetFileVersionInfoW, VerQueryValueW};
    use windows_sys::Win32::System::Com::{CoInitializeEx, CoTaskMemFree, CoUninitialize, COINIT_APARTMENTTHREADED};
    use windows_sys::Win32::UI::Shell::{SHGetNameFromIDList, SHParseDisplayName, SIGDN_NORMALDISPLAY};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        FindWindowExW, GetForegroundWindow, GetWindowThreadProcessId, IsIconic, SetForegroundWindow, ShowWindowAsync, SW_RESTORE,
    };

    #[derive(Clone, Copy)]
    pub struct System;

    fn process_of(window: HWND) -> u32 {
        let mut pid = 0;
        // SAFETY: a stale window leaves `pid` as it is.
        unsafe { GetWindowThreadProcessId(window, &mut pid) };
        pid
    }

    fn bring_forward(window: HWND) -> bool {
        // SAFETY: plain calls; a stale window makes them fail.
        unsafe { SetForegroundWindow(window) != 0 && GetForegroundWindow() == window }
    }

    /// The Start menu's name for the app with this id, as the computer-use driver names it.
    pub(super) fn start_menu_name(id: &str) -> Option<String> {
        let item: Vec<u16> = format!(r"shell:AppsFolder\{id}").encode_utf16().chain([0]).collect();
        let (mut list, mut name) = (std::ptr::null_mut(), std::ptr::null_mut());
        // SAFETY: Windows allocates `list` and `name`, which are freed here. COM is left as it was found.
        unsafe {
            let started = CoInitializeEx(std::ptr::null(), COINIT_APARTMENTTHREADED as u32) >= 0;
            let mut found = None;
            if SHParseDisplayName(item.as_ptr(), std::ptr::null_mut(), &mut list, 0, std::ptr::null_mut()) >= 0 {
                if SHGetNameFromIDList(list, SIGDN_NORMALDISPLAY, &mut name) >= 0 {
                    let length = (0..).take_while(|&at| *name.add(at) != 0).count();
                    found = Some(String::from_utf16_lossy(std::slice::from_raw_parts(name, length)));
                }
                CoTaskMemFree(name.cast());
                CoTaskMemFree(list.cast());
            }
            if started {
                CoUninitialize();
            }
            found
        }
    }

    /// The Start menu's name of the program, else what it says it is called, as Task Manager shows it, else its file's.
    pub(super) fn name_of(program: &Path, store_id: Option<String>) -> Option<String> {
        let explorer = program.file_name()?.eq_ignore_ascii_case("explorer.exe").then(|| "Microsoft.Windows.Explorer".to_string());
        store_id
            .or(explorer)
            .and_then(|id| start_menu_name(&id))
            .or_else(|| described(program))
            .or_else(|| Some(program.file_stem()?.to_string_lossy().into_owned()))
    }

    fn described(program: &Path) -> Option<String> {
        use std::os::windows::ffi::OsStrExt;
        let file: Vec<u16> = program.as_os_str().encode_wide().chain([0]).collect();
        // SAFETY: `info` has the size that Windows asked for.
        let info = unsafe {
            let size = GetFileVersionInfoSizeW(file.as_ptr(), std::ptr::null_mut());
            let mut info = vec![0u8; size as usize];
            if size == 0 || GetFileVersionInfoW(file.as_ptr(), 0, size, info.as_mut_ptr().cast()) == 0 {
                return None;
            }
            info
        };
        // The first language the program is described in: a language and a code page, as two words.
        let words = value(&info, r"\VarFileInfo\Translation", 2)?;
        let (language, page) = (words.first()?, words.get(1)?);
        let text = value(&info, &format!(r"\StringFileInfo\{language:04x}{page:04x}\FileDescription"), 1)?;
        let text = String::from_utf16_lossy(&text);
        let text = text.trim_end_matches('\0').trim();
        (!text.is_empty()).then(|| text.to_string())
    }

    /// A value of a program's version information as 16-bit words. Windows counts a text in `unit`s of 1 word, other
    /// values in bytes, 2 for a word.
    fn value(info: &[u8], name: &str, unit: usize) -> Option<Vec<u16>> {
        let name: Vec<u16> = name.encode_utf16().chain([0]).collect();
        let (mut at, mut length) = (std::ptr::null_mut(), 0u32);
        // SAFETY: `at` points to `length` units inside `info`, which outlives the copy.
        unsafe {
            if VerQueryValueW(info.as_ptr().cast(), name.as_ptr(), &mut at, &mut length) == 0 || at.is_null() {
                return None;
            }
            Some(std::slice::from_raw_parts(at.cast::<u16>(), length as usize / unit).to_vec())
        }
    }

    impl super::FrontApp for System {
        type Handle = isize;

        fn frontmost(&self) -> Option<isize> {
            // SAFETY: plain Win32 calls without pointers we own.
            unsafe {
                let window = GetForegroundWindow();
                if window.is_null() {
                    return None;
                }
                (process_of(window) != std::process::id()).then_some(window as isize)
            }
        }

        fn activate(&self, window: isize) -> bool {
            let window = window as HWND;
            // SAFETY: the handle came from GetForegroundWindow; a stale handle makes the call fail harmlessly.
            unsafe {
                if IsIconic(window) != 0 {
                    ShowWindowAsync(window, SW_RESTORE);
                }
            }
            bring_forward(window)
        }

        fn name(&self, window: isize) -> Option<String> {
            // SAFETY: only looks for a child window. A Store app's own window is inside one of the system's.
            let inside = unsafe { FindWindowExW(window as HWND, std::ptr::null_mut(), w!("Windows.UI.Core.CoreWindow"), std::ptr::null()) };
            let window = if inside.is_null() { window as HWND } else { inside };
            let process = process_of(window);
            name_of(&crate::programs::path_of(process)?, crate::programs::store_id_of(process))
        }
    }
}

#[cfg(target_os = "linux")]
pub(crate) mod linux;
#[cfg(target_os = "linux")]
use linux as platform;

#[cfg(not(any(target_os = "macos", windows, target_os = "linux")))]
mod platform {
    #[derive(Clone, Copy)]
    pub struct System;

    impl super::FrontApp for System {
        type Handle = ();
        fn frontmost(&self) -> Option<()> {
            None
        }
        fn activate(&self, _: ()) -> bool {
            true
        }
        fn name(&self, _: ()) -> Option<String> {
            None
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::rc::Rc;

    /// `front` is the app in front; `None` means this app is.
    #[derive(Clone, Default)]
    struct Desk {
        front: Rc<RefCell<Option<u32>>>,
        activated: Rc<RefCell<Vec<u32>>>,
        refuses: bool,
    }

    impl FrontApp for Desk {
        type Handle = u32;
        fn frontmost(&self) -> Option<u32> {
            *self.front.borrow()
        }
        fn activate(&self, handle: u32) -> bool {
            self.activated.borrow_mut().push(handle);
            if !self.refuses {
                *self.front.borrow_mut() = Some(handle);
            }
            !self.refuses
        }
        fn name(&self, handle: u32) -> Option<String> {
            Some(format!("App {handle}"))
        }
    }

    #[test]
    fn names_the_app_the_person_was_in_before_the_bar_was_clicked() {
        let desk = Desk::default();
        *desk.front.borrow_mut() = Some(7);
        let mut memo = FocusMemo::new(desk.clone());
        memo.remember();
        *desk.front.borrow_mut() = None;
        memo.remember();
        assert_eq!(memo.previous_name().as_deref(), Some("App 7"));
    }

    #[test]
    fn names_no_app_when_none_was_in_front() {
        assert_eq!(FocusMemo::new(Desk::default()).previous_name(), None);
    }

    #[test]
    fn gives_the_keyboard_back_to_the_app_that_had_it() {
        let desk = Desk::default();
        *desk.front.borrow_mut() = Some(7);
        let mut memo = FocusMemo::new(desk.clone());
        memo.remember();
        *desk.front.borrow_mut() = None;
        memo.restore();
        assert_eq!(*desk.activated.borrow(), [7]);
    }

    #[test]
    fn keeps_the_earlier_app_when_this_one_was_clicked() {
        let desk = Desk::default();
        *desk.front.borrow_mut() = Some(7);
        let mut memo = FocusMemo::new(desk.clone());
        memo.remember();
        *desk.front.borrow_mut() = None;
        memo.remember();
        memo.restore();
        assert_eq!(*desk.activated.borrow(), [7]);
    }

    #[test]
    fn can_give_it_back_again_after_a_click_on_the_bar() {
        let desk = Desk::default();
        *desk.front.borrow_mut() = Some(7);
        let mut memo = FocusMemo::new(desk.clone());
        memo.remember();
        memo.restore();
        *desk.front.borrow_mut() = None;
        memo.restore();
        assert_eq!(*desk.activated.borrow(), [7, 7]);
    }

    #[test]
    fn follows_the_person_to_another_app() {
        let desk = Desk::default();
        *desk.front.borrow_mut() = Some(7);
        let mut memo = FocusMemo::new(desk.clone());
        memo.remember();
        *desk.front.borrow_mut() = Some(9);
        memo.restore();
        assert_eq!(*desk.activated.borrow(), [9]);
    }

    #[test]
    fn says_whether_the_app_got_the_keyboard() {
        for refuses in [false, true] {
            let desk = Desk { refuses, ..Desk::default() };
            *desk.front.borrow_mut() = Some(7);
            let mut memo = FocusMemo::new(desk.clone());
            memo.remember();
            *desk.front.borrow_mut() = None;
            assert_eq!(memo.restore(), !refuses);
        }
    }

    #[cfg(windows)]
    #[test]
    fn a_program_is_called_as_in_the_start_menu_else_what_it_says_else_by_its_file() {
        let windows = std::path::PathBuf::from(std::env::var_os("SystemRoot").unwrap());
        // The names are in the system's language, so they are only told from others.
        let described = platform::name_of(&windows.join(r"System32\WindowsPowerShell\v1.0\powershell.exe"), None).unwrap();
        assert!(described.contains("PowerShell") && described != "powershell", "{described}");
        assert_eq!(platform::name_of(std::path::Path::new(r"C:\none\Some App.exe"), None).as_deref(), Some("Some App"));
        let explorer = platform::start_menu_name("Microsoft.Windows.Explorer").unwrap();
        assert_eq!(platform::name_of(&windows.join("explorer.exe"), None).unwrap(), explorer);
        let store_app = Some("Microsoft.Windows.Explorer".to_string());
        assert_eq!(platform::name_of(std::path::Path::new(r"C:\none\Some App.exe"), store_app).unwrap(), explorer);
        assert_eq!(platform::start_menu_name("no.such.app"), None);
    }

    #[test]
    fn does_nothing_when_no_other_app_was_ever_in_front() {
        let desk = Desk::default();
        let mut memo = FocusMemo::new(desk.clone());
        memo.restore();
        assert!(desk.activated.borrow().is_empty());
    }
}
