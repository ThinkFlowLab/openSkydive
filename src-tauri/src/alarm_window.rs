use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

use tauri::utils::config::WindowConfig;
use tauri::{AppHandle, Emitter, LogicalSize, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

use crate::app::{desktop_position, logical_work_area};
use crate::layout::{size_in_logical, Area};
use crate::overlay_window;
use crate::page_zoom::page_zoom;
use crate::timers::display::{Alarm, Answer, Shown};
use crate::timers::Now;

const CHECK_INTERVAL: Duration = Duration::from_secs(1);
const WINDOW: &str = "alarm";
const WIDTH: f64 = 340.0;
const MARGIN: f64 = 16.0;
const ROW: f64 = 52.0;
const CONTROLS: f64 = 104.0;

struct Desktop(Mutex<Alarm>);

impl Desktop {
    fn new(path: PathBuf) -> Self {
        Self(Mutex::new(Alarm::new(path)))
    }

    fn access(&self, label: &str) -> Result<MutexGuard<'_, Alarm>, String> {
        if label != WINDOW {
            return Err("Only the alarm window can access reminders".into());
        }
        self.0.lock().map_err(|_| "The alarm window is unavailable".into())
    }

    fn snapshot(&self, label: &str) -> Result<Shown, String> {
        Ok(self.access(label)?.shown())
    }

    fn answer(&self, label: &str, answer: Answer, revision: u64, now: &Now) -> Result<(), String> {
        self.access(label)?
            .answer(answer, revision, now)
            .map_err(|error| error.kind().to_string())
    }
}

#[derive(Default)]
struct Delivery {
    sent: u64,
}

impl Delivery {
    fn send(
        &mut self,
        desktop: &Desktop,
        now: &Now,
        show: impl FnOnce(Option<f64>) -> Result<bool, String>,
    ) -> Result<(), String> {
        let visible = {
            let mut alarm = desktop.access(WINDOW)?;
            alarm.look(now);
            alarm.shown()
        };
        if self.sent != visible.revision {
            let size = height(&visible);
            if show(size)? == size.is_some() {
                self.sent = visible.revision;
            }
        }
        Ok(())
    }
}

fn height(shown: &Shown) -> Option<f64> {
    let rows = shown.rings.len() + usize::from(shown.unread.is_some());
    (rows > 0).then(|| CONTROLS + ROW * rows.min(5) as f64)
}

fn corner(area: Area, width: f64) -> (f64, f64) {
    (area.x + area.w - width - MARGIN, area.y + MARGIN)
}

fn show(app: &AppHandle, size: Option<f64>) -> tauri::Result<bool> {
    let window = app.get_webview_window(WINDOW).ok_or(tauri::Error::WindowNotFound)?;
    // Other webviews can register global listeners. Only the caller-checked command returns reminder text.
    window.emit_to(WINDOW, "ringing", ())?;
    let Some(size) = size else {
        window.hide()?;
        return window.is_visible();
    };
    let (width, height) = size_in_logical(WIDTH, size, page_zoom());
    window.set_size(LogicalSize::new(width, height))?;
    if let Some(monitor) = window.primary_monitor()? {
        let area = logical_work_area(&monitor);
        let (x, y) = corner(area, width);
        window.set_position(desktop_position(area, x, y))?;
    }
    overlay_window::show(&window.as_ref().window())?;
    window.is_visible()
}

fn watch(app: AppHandle) {
    let mut delivery = Delivery::default();
    let desktop = app.state::<Desktop>();
    while app.get_webview_window(WINDOW).is_some() {
        let result = Now::read().map_err(|error| error.kind().to_string()).and_then(|now| {
            delivery.send(&desktop, &now, |size| {
                show(&app, size).map_err(|error| error.to_string())
            })
        });
        if let Err(error) = result {
            eprintln!("openSkydive: alarm display unavailable: {error}");
        }
        std::thread::sleep(CHECK_INTERVAL);
    }
}

fn window_config() -> WindowConfig {
    WindowConfig {
        label: WINDOW.into(),
        url: WebviewUrl::App("index.html?view=alarm".into()),
        title: "openSkydive alarm".into(),
        transparent: true,
        decorations: false,
        always_on_top: true,
        skip_taskbar: true,
        resizable: cfg!(target_os = "linux"),
        shadow: false,
        focus: false,
        focusable: false,
        visible_on_all_workspaces: true,
        content_protected: true,
        accept_first_mouse: true,
        visible: false,
        ..WindowConfig::default()
    }
}

pub fn start(app: &AppHandle, path: PathBuf) -> tauri::Result<()> {
    app.manage(Desktop::new(path));
    let window = WebviewWindowBuilder::from_config(app, &window_config())?.build()?;
    window.on_window_event(|event| {
        if let tauri::WindowEvent::CloseRequested { api, .. } = event {
            api.prevent_close();
        }
    });
    let handle = app.clone();
    std::thread::Builder::new()
        .name("alarms".into())
        .spawn(move || watch(handle))?;
    Ok(())
}

#[tauri::command]
pub async fn ringing(window: WebviewWindow) -> Result<Shown, String> {
    tauri::async_runtime::spawn_blocking(move || window.state::<Desktop>().snapshot(window.label()))
        .await
        .map_err(|error| error.to_string())?
}

#[tauri::command]
pub async fn answer_alarm(window: WebviewWindow, answer: Answer, revision: u64) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let now = Now::read().map_err(|error| error.kind().to_string())?;
        window.state::<Desktop>().answer(window.label(), answer, revision, &now)
    })
    .await
    .map_err(|error| error.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    const DUE: &str = r#"{"version":1,"timers":[{"id":"a","kind":"timer","due":1000}]}"#;

    fn alarm() -> (tempfile::TempDir, Desktop) {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("timers.json");
        fs::write(&path, DUE).unwrap();
        (dir, Desktop::new(path))
    }

    fn clock(epoch: u64) -> Now {
        Now::at(Duration::from_secs(epoch)).unwrap()
    }

    #[test]
    fn hidden_overlay_requests_capture_protection_without_taking_keyboard_focus() {
        let config = window_config();
        assert_eq!(config.url, WebviewUrl::App("index.html?view=alarm".into()));
        assert_eq!(config.label, "alarm");
        assert!(!config.visible && !config.focus && !config.focusable);
        assert!(config.accept_first_mouse && config.content_protected);
        assert!(config.always_on_top && config.skip_taskbar && config.visible_on_all_workspaces);
        assert!(config.transparent && !config.decorations && !config.shadow);
        assert_eq!(config.resizable, cfg!(target_os = "linux"));
        assert_eq!(CHECK_INTERVAL.as_millis(), 1000);
    }

    #[test]
    fn place_against_the_right_edge_of_the_primary_work_area() {
        let area = Area {
            x: -1200.0,
            y: 30.0,
            w: 1200.0,
            h: 960.0,
            scale: 2.0,
        };
        assert_eq!(corner(area, WIDTH), (-356.0, 46.0));
    }

    #[test]
    fn only_the_alarm_window_can_read_or_change_a_schedule() {
        let (_dir, desk) = alarm();
        let mut delivery = Delivery::default();
        delivery.send(&desk, &clock(1000), |_| Ok(true)).unwrap();
        for other in ["bar", "settings", "alarm-other", ""] {
            assert!(desk.snapshot(other).is_err());
            assert!(desk.answer(other, Answer::Stop, 1, &clock(1000)).is_err());
        }
        assert_eq!(desk.snapshot("alarm").unwrap().rings.len(), 1);
    }

    #[test]
    fn queued_display_retries_until_the_window_is_visible_without_forwarding_reminders() {
        let (dir, desk) = alarm();
        fs::write(
            dir.path().join("timers.json"),
            r#"{"version":1,"timers":[{"id":"a","kind":"reminder","text":"private note","due":1000}]}"#,
        )
        .unwrap();
        let mut delivery = Delivery::default();
        for visible in [false, true] {
            delivery
                .send(&desk, &clock(1000), |size| {
                    assert_eq!(size, Some(156.0));
                    Ok(visible)
                })
                .unwrap();
            assert_eq!(delivery.sent, u64::from(visible));
        }
        delivery
            .send(&desk, &clock(1001), |_| panic!("already visible"))
            .unwrap();
        desk.answer("alarm", Answer::Stop, 1, &clock(1002)).unwrap();
        delivery
            .send(&desk, &clock(1003), |size| {
                assert_eq!(size, None);
                Ok(true)
            })
            .unwrap();
        assert_eq!(delivery.sent, 1);
        delivery.send(&desk, &clock(1004), |_| Ok(false)).unwrap();
        assert_eq!(delivery.sent, 2);
    }

    #[test]
    fn failed_delivery_retries_and_a_late_page_sees_the_latest_display() {
        let (_dir, desk) = alarm();
        let mut delivery = Delivery::default();
        delivery.send(&desk, &clock(999), |_| panic!("early")).unwrap();
        let failed = delivery.send(&desk, &clock(1000), |_| Err("offline".to_owned()));
        assert!(failed.is_err());
        let mut displayed = Vec::new();
        delivery
            .send(&desk, &clock(1001), |size| {
                assert_eq!(size, Some(156.0));
                displayed.push(desk.snapshot("alarm").unwrap());
                Ok(true)
            })
            .unwrap();
        assert_eq!(displayed.len(), 1);
        assert_eq!(displayed[0].revision, 1);
        delivery.send(&desk, &clock(1002), |_| panic!("duplicate")).unwrap();
        desk.answer("alarm", Answer::Stop, 1, &clock(1002)).unwrap();
        delivery
            .send(&desk, &clock(1003), |size| {
                assert_eq!(size, None);
                displayed.push(desk.snapshot("alarm").unwrap());
                Ok(false)
            })
            .unwrap();
        assert_eq!(displayed.len(), 2);
    }

    #[test]
    fn stale_answers_and_unreadable_schedules_report_failure_without_reminder_text() {
        let (dir, desk) = alarm();
        Delivery::default().send(&desk, &clock(1000), |_| Ok(true)).unwrap();
        assert!(desk.answer("alarm", Answer::Snooze, 0, &clock(1000)).is_err());
        let path = dir.path().join("timers.json");
        fs::write(&path, "private note").unwrap();
        let error = desk.answer("alarm", Answer::Stop, 1, &clock(1001)).unwrap_err();
        assert!(!error.contains("private note"));
        assert_eq!(desk.snapshot("alarm").unwrap().rings.len(), 1);
        assert_eq!(fs::read_to_string(path).unwrap(), "private note");
    }

    #[test]
    fn the_window_reserves_room_for_controls_and_scrolls_after_five_rows() {
        let (_dir, desk) = alarm();
        let mut visible = desk.snapshot("alarm").unwrap();
        assert_eq!(height(&visible), None);
        visible.unread = Some("path".to_owned());
        assert_eq!(height(&visible), Some(156.0));
        Delivery::default().send(&desk, &clock(1000), |_| Ok(true)).unwrap();
        let ring = desk.snapshot("alarm").unwrap().rings[0].clone();
        visible.rings = vec![ring.clone(); 4];
        assert_eq!(height(&visible), Some(364.0));
        visible.rings = vec![ring; 20];
        assert_eq!(height(&visible), Some(364.0));
    }
}
