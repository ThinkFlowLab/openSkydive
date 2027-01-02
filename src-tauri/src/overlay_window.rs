//! Shows the overlay's windows, and lets clicks through them. The one place that does either, so that tao, which keeps
//! what a window is, and Windows never differ about it.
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

/// Changing WS_EX_NOACTIVATE through tao also shows the visible window again. Guard both transitions.
#[cfg(windows)]
pub fn focusable(win: &Window, on: bool) -> tauri::Result<()> {
    let bar = win.clone();
    win.run_on_main_thread(move || {
        let _held = NoActivation::hold();
        if let Err(error) = bar.set_focusable(on) {
            eprintln!("openSkydive: could not change bar focusability: {error}");
        }
    })
}

/// Shows `win` and gives it the keyboard.
pub fn show_with_keyboard(win: &Window) -> tauri::Result<()> {
    win.show()?;
    win.set_focus()
}

/// Lets clicks through `win` to what is under it, or takes them again. It stays drawn either way.
pub fn pass_clicks(win: &Window, on: bool) -> tauri::Result<()> {
    win.set_ignore_cursor_events(on)?;
    // Queued behind the change, which makes the layer.
    #[cfg(windows)]
    if on {
        let layered = win.clone();
        win.run_on_main_thread(move || opaque_layer(&layered))?;
    }
    Ok(())
}

/// Shows a window that never takes the mouse.
pub fn show_passing_clicks(win: &Window) -> tauri::Result<()> {
    #[cfg(not(target_os = "linux"))]
    pass_clicks(win, true)?;
    show(win)?;
    // Shown first on Linux: tao panics on click-through for a window that is not shown yet (tao#1409).
    #[cfg(target_os = "linux")]
    {
        pass_clicks(win, true)?;
        pass_every_click(win);
    }
    Ok(())
}

/// Windows: click-through makes a window layered (WS_EX_LAYERED), and a layered window that was never given its
/// layer's opacity is not drawn at all: it is there, takes no clicks, and shows nothing. Clear parts stay clear.
#[cfg(windows)]
fn opaque_layer(win: &Window) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{SetLayeredWindowAttributes, LWA_ALPHA};
    if let Ok(hwnd) = win.hwnd() {
        // SAFETY: the handle is this live window's; the call only sets its layer's opacity.
        unsafe { SetLayeredWindowAttributes(hwnd.0 as _, 0, 255, LWA_ALPHA) };
    }
}

/// On top of tao's click-through, which is set first and stays if this fails: an empty input shape, so the X server
/// sends the window no click at all. tao's leaves the top-left pixel taking clicks (its "empty" shape is 1 by 1 px);
/// an empty one is also what the screen stream's helper looks for before it lets an edge strip lie over the window
/// it streams (`--own-pid` in bridge/native/screen-stream-linux). Should this not apply, the helper counts the strip
/// as over the window, as before.
#[cfg(target_os = "linux")]
fn pass_every_click(win: &Window) {
    let again = win.clone();
    let queued = win.run_on_main_thread(move || {
        // At idle priority: after the show and tao's click-through, queued before this on the main loop, so that
        // neither runs after it (tao's would put its 1 by 1 px shape back).
        gtk::glib::idle_add_local_once(move || {
            use gtk::prelude::WidgetExt;
            match again.gtk_window().ok().and_then(|gtk| gtk.window()) {
                Some(window) => window.input_shape_combine_region(&gtk::cairo::Region::create(), 0, 0),
                None => eprintln!("openSkydive: {} has no X window to give an empty input shape", again.label()),
            }
        });
    });
    if let Err(error) = queued {
        eprintln!("openSkydive: could not give {} an empty input shape: {error}", win.label());
    }
}

/// Openbox reads a click-through shape only when it changes after the window manager takes the window, which is
/// after `show` returns, so its frame would catch every click: set the shape again on the resize that follows.
#[cfg(target_os = "linux")]
pub fn keep_passing_clicks(win: &Window) {
    let again = win.clone();
    win.on_window_event(move |event| {
        if let tauri::WindowEvent::Resized(_) = event {
            if again.is_visible().unwrap_or(false) {
                let _ = pass_clicks(&again, true);
                pass_every_click(&again);
            }
        }
    });
}

#[cfg(not(target_os = "linux"))]
pub fn keep_passing_clicks(_win: &Window) {}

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
pub(crate) mod tests {
    use super::*;
    use tauri::{test::{mock_context, noop_assets}, window::WindowBuilder, App, Wry};
    use windows_sys::Win32::{
        System::StationsAndDesktops::{CloseDesktop, CreateDesktopW, SetThreadDesktop},
        UI::{
            Input::KeyboardAndMouse::{GetActiveWindow, SetActiveWindow},
            WindowsAndMessaging::{
                DispatchMessageW, GetLayeredWindowAttributes, GetWindowLongPtrW, IsWindowVisible, PeekMessageW, GWL_EXSTYLE, LWA_ALPHA, MSG,
                PM_REMOVE, WS_EX_LAYERED, WS_EX_TRANSPARENT,
            },
        },
    };

    const GENERIC_ALL: u32 = 0x1000_0000;

    /// Runs `test` on a thread of its own, whose windows are on a desktop that is never shown.
    pub(crate) fn unseen(name: &str, test: impl FnOnce(&App<Wry>) + Send + 'static) {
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
    pub(crate) fn window(app: &App<Wry>, label: &str, focusable: bool) -> Window {
        let built = WindowBuilder::new(app, label).visible(false).focused(false).focusable(focusable);
        built.decorations(false).skip_taskbar(true).always_on_top(true).inner_size(40.0, 40.0).build().unwrap()
    }

    pub(crate) fn handle(win: &Window) -> windows_sys::Win32::Foundation::HWND {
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

    /// Whether Windows draws it: a layered window is not drawn until its layer has an opacity.
    fn is_drawn(win: &Window) -> bool {
        let (mut alpha, mut flags) = (0, 0);
        // SAFETY: a live window's style, and two valid places to write to.
        unsafe {
            GetWindowLongPtrW(handle(win), GWL_EXSTYLE) as u32 & WS_EX_LAYERED == 0
                || (GetLayeredWindowAttributes(handle(win), std::ptr::null_mut(), &mut alpha, &mut flags) != 0
                    && alpha == 255
                    && flags & LWA_ALPHA != 0)
        }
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
                pass_clicks(&mascot, passes).unwrap();
                assert_eq!((on_screen(&mascot), passes_clicks(&mascot)), (true, passes));
            }
            mascot.hide().unwrap();
            pass_clicks(&mascot, false).unwrap();
            assert_eq!((on_screen(&mascot), passes_clicks(&mascot)), (false, false));
        });
    }

    #[test]
    fn a_window_that_lets_clicks_through_is_still_drawn_each_time() {
        unseen("drawn", |app| {
            let bar = window(app, "bar", true);
            show(&bar).unwrap();
            for passes in [true, false, true] {
                pass_clicks(&bar, passes).unwrap();
                assert_eq!((passes_clicks(&bar), is_drawn(&bar)), (passes, true));
            }
            let ink = window(app, "ink", false);
            show_passing_clicks(&ink).unwrap();
            assert!(on_screen(&ink) && passes_clicks(&ink) && is_drawn(&ink));
        });
    }

    #[test]
    fn an_edge_strip_is_never_larger_than_its_place_and_is_there_when_it_shows() {
        unseen("strip", |app| {
            let strip = crate::app::build_strip(app.handle(), "ring-top").unwrap();
            let built = strip.outer_size().unwrap();
            // Windows gives a new window a least size, larger than the one asked for.
            assert!(built.width < 400 && built.height < 200, "built at {built:?}");
            let place = crate::ring::Rect { x: 5, y: 7, w: 640, h: 6 };
            crate::app::show_strip(&strip, place);
            assert!(on_screen(&strip) && passes_clicks(&strip) && is_drawn(&strip));
            let (at, size) = (strip.outer_position().unwrap(), strip.outer_size().unwrap());
            assert_eq!((at.x, at.y, size.width, size.height), (place.x, place.y, place.w, place.h));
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
                pass_clicks(&win, true).unwrap();
                assert!(on_screen(&win) && has_keyboard(&typed_in), "{label}");
            }
        });
    }

    #[test]
    fn approval_takes_clicks_without_activation_and_releases_the_style() {
        use windows_sys::Win32::UI::WindowsAndMessaging::WS_EX_NOACTIVATE;
        unseen("approval", |app| {
            let excel = typed_in(app);
            let bar = window(app, "bar", true);
            show(&bar).unwrap();
            for on in [false, true] {
                focusable(&bar, on).unwrap();
                assert!(on_screen(&bar) && has_keyboard(&excel) && !passes_clicks(&bar));
                // SAFETY: a live window of this thread.
                let style = unsafe { GetWindowLongPtrW(handle(&bar), GWL_EXSTYLE) } as u32;
                assert_eq!(style & WS_EX_NOACTIVATE == 0, on);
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
