//! Shows a window and leaves the keyboard where it is.
//!
//! tao (0.38) shows a window on Windows with SW_SHOW, which activates it, whatever `focused(false)` and
//! `focusable(false)` said when it was built. Showing it behind tao's back is no way out: tao then takes it for hidden,
//! so a later `hide` changes nothing, and the next change of its click-through hides it. So tao shows it here, and
//! Windows is told meanwhile to activate nothing.

use tauri::Window;

/// Shows `win` through tao. The window that has the keyboard keeps it.
pub fn show(win: &Window) -> tauri::Result<()> {
    #[cfg(not(windows))]
    return win.show();
    // On the main thread, which owns the window: tao then shows it before `show` returns.
    #[cfg(windows)]
    {
        let shown = win.clone();
        win.run_on_main_thread(move || {
            let _held = NoActivation::hold();
            if let Err(error) = shown.show() {
                eprintln!("openSkydive: could not show {}: {error}", shown.label());
            }
        })
    }
}

/// While it lives, no window of this thread is activated.
#[cfg(windows)]
struct NoActivation(windows_sys::Win32::UI::WindowsAndMessaging::HHOOK);

#[cfg(windows)]
impl NoActivation {
    fn hold() -> Self {
        use windows_sys::Win32::{
            System::Threading::GetCurrentThreadId,
            UI::WindowsAndMessaging::{SetWindowsHookExW, WH_CBT},
        };
        // SAFETY: the hook is for this thread alone, `refuse` lives as long as the program, and `drop` takes it off.
        let hook = unsafe { SetWindowsHookExW(WH_CBT, Some(refuse), std::ptr::null_mut(), GetCurrentThreadId()) };
        if hook.is_null() {
            eprintln!("openSkydive: a window that shows now may take the keyboard: {}", std::io::Error::last_os_error());
        }
        Self(hook)
    }
}

#[cfg(windows)]
impl Drop for NoActivation {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: the hook set in `hold`, on this same thread.
            unsafe { windows_sys::Win32::UI::WindowsAndMessaging::UnhookWindowsHookEx(self.0) };
        }
    }
}

/// Windows asks before it activates a window; anything but 0 says no.
#[cfg(windows)]
unsafe extern "system" fn refuse(code: i32, wparam: usize, lparam: isize) -> isize {
    use windows_sys::Win32::UI::WindowsAndMessaging::{CallNextHookEx, HCBT_ACTIVATE};
    if code == HCBT_ACTIVATE as i32 {
        return 1;
    }
    // SAFETY: hands on what Windows gave.
    unsafe { CallNextHookEx(std::ptr::null_mut(), code, wparam, lparam) }
}

/// Real windows, on a desktop made for the test: nobody sees them, and they cannot take the person's keyboard.
#[cfg(all(test, windows))]
mod tests {
    use super::*;
    use tauri::{test::{mock_context, noop_assets}, window::WindowBuilder, App, Wry};
    use windows_sys::Win32::{
        System::StationsAndDesktops::{CloseDesktop, CreateDesktopW, SetThreadDesktop},
        UI::{
            Input::KeyboardAndMouse::{GetActiveWindow, SetActiveWindow},
            WindowsAndMessaging::{
                DispatchMessageW, GetWindowLongPtrW, IsWindowVisible, PeekMessageW, GWL_EXSTYLE, MSG, PM_REMOVE, WS_EX_TRANSPARENT,
            },
        },
    };

    const GENERIC_ALL: u32 = 0x1000_0000;

    /// Runs `test` on a thread of its own, whose windows are on a desktop that is never shown.
    fn unseen(name: &str, test: impl FnOnce(&App<Wry>) + Send + 'static) {
        let name: Vec<u16> = format!("openSkydive-test-{}-{name}\0", std::process::id()).encode_utf16().collect();
        let run = move || {
            // SAFETY: the name ends in 0, the other pointers may be null, and this thread has no window yet.
            let desktop = unsafe { CreateDesktopW(name.as_ptr(), std::ptr::null(), std::ptr::null(), 0, GENERIC_ALL, std::ptr::null()) };
            assert!(!desktop.is_null(), "no desktop: {}", std::io::Error::last_os_error());
            // Never go on without it: the windows would come up in front of the person.
            assert_ne!(unsafe { SetThreadDesktop(desktop) }, 0, "not on it: {}", std::io::Error::last_os_error());
            let app = tauri::Builder::<Wry>::new().any_thread().build(mock_context(noop_assets())).unwrap();
            test(&app);
            drop(app);
            // SAFETY: the desktop made above. Windows takes it away once this thread, the last on it, has ended.
            unsafe { CloseDesktop(desktop) };
        };
        std::thread::spawn(run).join().unwrap();
    }

    /// A window built as the bar and the mascot are, or as the ones that never take the keyboard.
    fn window(app: &App<Wry>, label: &str, focusable: bool) -> Window {
        let built = WindowBuilder::new(app, label).visible(false).focused(false).focusable(focusable);
        built.decorations(false).skip_taskbar(true).always_on_top(true).inner_size(40.0, 40.0).build().unwrap()
    }

    fn handle(win: &Window) -> windows_sys::Win32::Foundation::HWND {
        win.hwnd().unwrap().0 as _
    }

    /// What Windows itself says, once it has done what was asked of it.
    fn on_screen(win: &Window) -> bool {
        // SAFETY: a zeroed MSG is a valid place to write to, and the messages are this thread's.
        unsafe {
            let mut message: MSG = std::mem::zeroed();
            while PeekMessageW(&mut message, std::ptr::null_mut(), 0, 0, PM_REMOVE) != 0 {
                DispatchMessageW(&message);
            }
            IsWindowVisible(handle(win)) != 0
        }
    }

    fn passes_clicks(win: &Window) -> bool {
        // SAFETY: a live window's style.
        unsafe { GetWindowLongPtrW(handle(win), GWL_EXSTYLE) as u32 & WS_EX_TRANSPARENT != 0 }
    }

    /// The window that has the keyboard, among this thread's.
    fn has_keyboard(win: &Window) -> bool {
        // SAFETY: only asks.
        unsafe { GetActiveWindow() == handle(win) }
    }

    /// A window that has the keyboard, as the app the person types in.
    fn typed_in(app: &App<Wry>) -> Window {
        let typed_in = window(app, "typed-in", true);
        typed_in.show().unwrap();
        // SAFETY: a live window of this thread.
        unsafe { SetActiveWindow(handle(&typed_in)) };
        assert!(on_screen(&typed_in) && has_keyboard(&typed_in));
        typed_in
    }

    #[test]
    fn a_window_shown_quietly_hides_again_each_time() {
        unseen("hides", |app| {
            let mascot = window(app, "mascot", true);
            for _ in 0..2 {
                show(&mascot).unwrap();
                assert!(on_screen(&mascot));
                mascot.hide().unwrap();
                assert!(!on_screen(&mascot));
            }
        });
    }

    #[test]
    fn it_stays_on_screen_as_its_click_through_changes_and_stays_hidden_too() {
        unseen("clicks", |app| {
            let mascot = window(app, "mascot", true);
            show(&mascot).unwrap();
            assert!(on_screen(&mascot));
            for passes in [true, false, true] {
                mascot.set_ignore_cursor_events(passes).unwrap();
                assert_eq!((on_screen(&mascot), passes_clicks(&mascot)), (true, passes));
            }
            mascot.hide().unwrap();
            mascot.set_ignore_cursor_events(false).unwrap();
            assert_eq!((on_screen(&mascot), passes_clicks(&mascot)), (false, false));
        });
    }

    #[test]
    fn it_leaves_the_keyboard_where_it_is() {
        unseen("keyboard", |app| {
            let typed_in = typed_in(app);
            for (label, focusable) in [("mascot", true), ("chip", false)] {
                let win = window(app, label, focusable);
                show(&win).unwrap();
                assert!(on_screen(&win), "{label}");
                win.set_ignore_cursor_events(true).unwrap();
                assert!(on_screen(&win) && has_keyboard(&typed_in), "{label}");
            }
        });
    }

    #[test]
    fn a_window_shown_quietly_can_still_be_given_the_keyboard() {
        unseen("given", |app| {
            let typed_in = typed_in(app);
            let bar = window(app, "bar", true);
            show(&bar).unwrap();
            assert!(on_screen(&bar) && has_keyboard(&typed_in));
            // SAFETY: a live window of this thread.
            unsafe { SetActiveWindow(handle(&bar)) };
            assert!(has_keyboard(&bar));
        });
    }

    /// Why `show` is here: once tao shows a window by itself without this, `show` can go.
    #[test]
    fn taos_own_show_takes_the_keyboard_even_for_a_window_that_must_not_have_it() {
        unseen("tao", |app| {
            let typed_in = typed_in(app);
            let chip = window(app, "chip", false);
            chip.show().unwrap();
            assert!(on_screen(&chip) && has_keyboard(&chip) && !has_keyboard(&typed_in));
        });
    }
}
