//! Rings what is due in `timers.json`: a small window of its own that never takes the keyboard. It is not the bar, so a
//! ring changes nothing of a task that runs, and it needs no bridge.

use std::path::PathBuf;
use std::sync::Mutex;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, LogicalSize, Manager, State, WebviewUrl, WebviewWindowBuilder};

use crate::app::{desktop_position, hidden_from_capture, primary_area};
use crate::overlay_window;
use crate::timers::{Now, Ring, Ringing, TimersFile};

const WINDOW: &str = "alarm";
const WIDTH: f64 = 340.0;
/// As in glass.css: one that rings, and the buttons with the space around them.
const ROW: f64 = 52.0;
const REST: f64 = 72.0;
const ROWS_MOST: usize = 5;
const MARGIN: f64 = 16.0;
/// The file can be out of reach for a moment while it is replaced: only this many looks in a row are a file that cannot be read.
const UNREAD_AFTER: u32 = 3;

pub struct Alarm {
    file: TimersFile,
    state: Mutex<Seen>,
}

#[derive(Default)]
struct Seen {
    ringing: Ringing,
    failures: u32,
    /// The person closed the notice about the file: it is not shown again until the app starts anew.
    told: bool,
}

/// What the window shows.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Shown {
    rings: Vec<Ring>,
    /// The file that cannot be read.
    unread: Option<String>,
}

#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Answer {
    Stop,
    Snooze,
    /// Keeps the file that cannot be read under another name.
    Aside,
    Close,
}

impl Alarm {
    pub fn new(path: PathBuf) -> Self {
        Self { file: TimersFile::new(path), state: Mutex::default() }
    }

    fn shown(&self) -> Shown {
        let seen = self.state.lock().unwrap();
        let unread = (seen.failures >= UNREAD_AFTER && !seen.told).then(|| self.file.path().display().to_string());
        Shown { rings: seen.ringing.rings().to_vec(), unread }
    }

    /// Looks at the file and the clock. What the window is to show, when that is something else than before.
    fn look(&self, now: &Now) -> Option<Shown> {
        let before = self.shown();
        let read = self.file.load();
        let mut seen = self.state.lock().unwrap();
        match read {
            Ok(timers) => {
                seen.failures = 0;
                seen.ringing.look(&timers, now);
            }
            Err(error) => {
                seen.failures = seen.failures.saturating_add(1);
                if seen.failures == UNREAD_AFTER {
                    eprintln!("openSkydive: timers.json cannot be read: {error}");
                }
            }
        }
        drop(seen);
        Some(self.shown()).filter(|after| *after != before)
    }

    fn answer(&self, answer: Answer, now: &Now) -> std::io::Result<()> {
        // What the person saw. Not held while the file waits for the bridge.
        let shown = self.state.lock().unwrap().ringing.clone();
        self.state.lock().unwrap().told |= matches!(answer, Answer::Close);
        match answer {
            Answer::Stop => self.file.change(|timers| shown.stop(timers)),
            Answer::Snooze => self.file.change(|timers| shown.snooze(timers, now)),
            Answer::Aside => self.file.set_aside(now.epoch),
            Answer::Close => Ok(()),
        }
    }
}

/// Builds the hidden window and starts to look at the clock, once a second.
pub fn start(app: &AppHandle, path: PathBuf) -> tauri::Result<()> {
    app.manage(Alarm::new(path));
    WebviewWindowBuilder::new(app, WINDOW, WebviewUrl::App("index.html?view=alarm".into()))
        .title("openSkydive alarm")
        .transparent(true)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        // GTK keeps a window that is not resizable at least 200 pixels tall.
        .resizable(cfg!(target_os = "linux"))
        .shadow(false)
        .focused(false)
        .visible_on_all_workspaces(true)
        // Kept out of screen captures, so that the agent never sees a reminder in its screenshots.
        .content_protected(hidden_from_capture())
        .accept_first_mouse(true)
        .visible(false)
        .build()?;
    let app = app.clone();
    std::thread::spawn(move || loop {
        show_changes(&app);
        std::thread::sleep(Duration::from_secs(1)); // a computer that slept: the next look comes as it wakes
    });
    Ok(())
}

fn show_changes(app: &AppHandle) {
    let Some(shown) = app.state::<Alarm>().look(&Now::read()) else { return };
    if let Err(error) = show(app, &shown) {
        eprintln!("openSkydive: could not show what rings: {error}");
    }
}

fn show(app: &AppHandle, shown: &Shown) -> tauri::Result<()> {
    let Some(window) = app.get_webview_window(WINDOW) else { return Ok(()) };
    app.emit_to(WINDOW, "ringing", shown)?;
    let rows = shown.rings.len() + usize::from(shown.unread.is_some());
    if rows == 0 {
        return window.hide();
    }
    window.set_size(LogicalSize::new(WIDTH, REST + ROW * rows.min(ROWS_MOST) as f64))?;
    if let Some(area) = primary_area(&window) {
        window.set_position(desktop_position(area, area.x + area.w - WIDTH - MARGIN, area.y + MARGIN))?;
    }
    overlay_window::show(&window.as_ref().window())
}

/// For the page as it loads: on Linux only once its window is first shown, after the event for it went out.
#[tauri::command]
pub fn ringing(alarm: State<'_, Alarm>) -> Shown {
    alarm.shown()
}

#[tauri::command]
pub async fn answer_alarm(app: AppHandle, answer: Answer) -> Result<(), String> {
    let done = app.state::<Alarm>().answer(answer, &Now::read());
    show_changes(&app);
    done.map_err(|error| error.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    const DUE: &str = r#"{"version":1,"timers":[{"id":"a","kind":"timer","due":1000}]}"#;

    fn alarm(contents: &str) -> (tempfile::TempDir, Alarm) {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("timers.json");
        std::fs::write(&path, contents).unwrap();
        (dir, Alarm::new(path))
    }

    fn kept(dir: &tempfile::TempDir) -> Vec<String> {
        let mut names: Vec<_> = std::fs::read_dir(dir.path()).unwrap().map(|file| file.unwrap().file_name().into_string().unwrap()).collect();
        names.sort();
        names
    }

    #[test]
    fn it_says_when_one_begins_and_again_only_when_it_ends() {
        let (_dir, alarm) = alarm(DUE);
        assert_eq!(alarm.look(&Now::at(999)), None);
        assert_eq!(alarm.look(&Now::at(1000)).unwrap().rings.len(), 1);
        assert_eq!(alarm.look(&Now::at(1001)), None);
        alarm.answer(Answer::Stop, &Now::at(1002)).unwrap();
        assert_eq!(alarm.look(&Now::at(1002)), Some(Shown { rings: vec![], unread: None }));
    }

    #[test]
    fn a_snoozed_one_rings_again() {
        let (_dir, alarm) = alarm(DUE);
        alarm.look(&Now::at(1000));
        alarm.answer(Answer::Snooze, &Now::at(1010)).unwrap();
        assert!(alarm.look(&Now::at(1010)).unwrap().rings.is_empty());
        assert_eq!(alarm.look(&Now::at(1010 + crate::timers::SNOOZE_S - 1)), None);
        assert_eq!(alarm.look(&Now::at(1010 + crate::timers::SNOOZE_S)).unwrap().rings.len(), 1);
    }

    #[test]
    fn a_file_that_cannot_be_read_is_told_once_and_kept() {
        let (dir, alarm) = alarm(&DUE[..40]);
        let looks: Vec<_> = (0..5).map(|n| alarm.look(&Now::at(n)).is_some()).collect();
        assert_eq!(looks, [false, false, true, false, false]);
        assert_eq!(alarm.shown().unread, Some(dir.path().join("timers.json").display().to_string()));
        assert!(alarm.answer(Answer::Stop, &Now::at(5)).is_err());
        alarm.answer(Answer::Close, &Now::at(6)).unwrap();
        assert_eq!((alarm.shown().unread, kept(&dir)), (None, vec!["timers.json".to_string(), "timers.lock".to_string()]));
        alarm.answer(Answer::Aside, &Now::at(7)).unwrap();
        assert_eq!(kept(&dir), ["timers-unread-7.json", "timers.lock"]);
        assert_eq!(std::fs::read_to_string(dir.path().join("timers-unread-7.json")).unwrap(), DUE[..40]);
    }

    #[test]
    fn what_rings_goes_on_while_the_file_is_out_of_reach() {
        let (dir, alarm) = alarm(DUE);
        alarm.look(&Now::at(1000));
        std::fs::write(dir.path().join("timers.json"), "").unwrap();
        for n in 0..4 {
            alarm.look(&Now::at(1001 + n));
        }
        assert_eq!((alarm.shown().rings.len(), alarm.shown().unread.is_some()), (1, true));
    }
}
