//! The numbers on the controls of the window in front. The bridge says where the controls are, in the desktop's own
//! units; this finds the screen they are on and their places on the ink page that covers it.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{LogicalPosition, LogicalSize, PhysicalPosition, PhysicalSize, Position, Size};

/// One number, and the box of the control it is on.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Mark {
    pub n: u32,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

/// The bridge's `numbers` line. No marks: the numbers go.
#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Numbers {
    pub id: String,
    pub marks: Vec<Mark>,
    pub outlined: bool,
    /// How long they may stay.
    pub seconds: u64,
}

/// What the ink page draws, in its own pixels.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Drawing {
    pub id: String,
    pub marks: Vec<Mark>,
    pub outlined: bool,
}

/// A screen in the desktop's units, and how many of them are in one pixel of a page.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Screen {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
    pub units: f64,
}

impl Screen {
    /// A Mac counts in points on every screen; Windows and X11 count in the pixels of the screen.
    pub fn new((at, size): Place, scale: f64, points: bool) -> Self {
        let (shrink, units) = if points { (scale, 1.0) } else { (1.0, scale) };
        Self {
            x: f64::from(at.0) / shrink,
            y: f64::from(at.1) / shrink,
            w: f64::from(size.0) / shrink,
            h: f64::from(size.1) / shrink,
            units,
        }
    }

    fn has(&self, mark: &Mark) -> bool {
        let (x, y) = (mark.x + mark.w / 2.0, mark.y + mark.h / 2.0);
        (self.x..self.x + self.w).contains(&x) && (self.y..self.y + self.h).contains(&y)
    }

    fn on_page(&self, mark: Mark) -> Mark {
        Mark {
            n: mark.n,
            x: (mark.x - self.x) / self.units,
            y: (mark.y - self.y) / self.units,
            w: mark.w / self.units,
            h: mark.h / self.units,
        }
    }
}

impl Numbers {
    /// These numbers go.
    pub fn gone(id: &str) -> Self {
        Self { id: id.into(), marks: Vec::new(), outlined: false, seconds: 0 }
    }

    /// The screen that has most of the controls, by its place in the list, and what the ink page draws there.
    pub fn placed(&self, screens: &[Screen]) -> Option<(usize, Drawing)> {
        let on = |screen: &Screen| self.marks.iter().filter(|mark| screen.has(mark)).count();
        let (at, screen) = screens.iter().enumerate().max_by_key(|(at, screen)| (on(screen), std::cmp::Reverse(*at)))?;
        let marks: Vec<Mark> = self.marks.iter().filter(|mark| screen.has(mark)).map(|mark| screen.on_page(*mark)).collect();
        let drawing = Drawing { id: self.id.clone(), marks, outlined: self.outlined };
        (!drawing.marks.is_empty()).then_some((at, drawing))
    }
}

/// The place and the size of a screen, as tao gives them.
pub type Place = ((i32, i32), (u32, u32));

/// Where a window goes to cover a screen, and its size. tao turns these into the system's units by the scale of the
/// screen the window comes from, so they are given in those units: points on a Mac, pixels elsewhere.
pub fn cover(screen: Screen, points: bool) -> (Position, Size) {
    if points {
        (LogicalPosition::new(screen.x, screen.y).into(), LogicalSize::new(screen.w, screen.h).into())
    } else {
        (PhysicalPosition::new(screen.x, screen.y).into(), PhysicalSize::new(screen.w, screen.h).into())
    }
}

#[derive(Debug, Clone, PartialEq)]
struct Up {
    id: String,
    shown: Vec<u32>,
    screen: Screen,
}

/// The numbers on screen now, if there are any.
#[derive(Debug, Default)]
pub struct Board(Option<Up>);

impl Board {
    /// Takes these numbers in the place of any before them. What the ink page draws; none when they cannot be shown.
    pub fn put(&mut self, wanted: &Numbers, screens: &[Screen]) -> Option<Drawing> {
        let found = wanted.placed(screens);
        self.0 = found.as_ref().map(|(at, drawing)| Up {
            id: wanted.id.clone(),
            shown: drawing.marks.iter().map(|mark| mark.n).collect(),
            screen: screens[*at],
        });
        found.map(|(_, drawing)| drawing)
    }

    pub fn is_up(&self) -> bool {
        self.0.is_some()
    }

    /// The screen the ink covers for them.
    pub fn screen(&self) -> Option<Screen> {
        self.0.as_ref().map(|up| up.screen)
    }

    /// The numbers the bridge knows by this id, while they are the ones on screen.
    pub fn shown(&self, id: &str) -> Option<&[u32]> {
        self.0.as_ref().filter(|up| up.id == id).map(|up| up.shown.as_slice())
    }

    /// What one press of Esc takes away. Nothing while Esc is the stop key of a task or an area agreement.
    pub fn let_go(&self, is_stop_key: bool) -> Option<&str> {
        self.0.as_ref().filter(|_| !is_stop_key).map(|up| up.id.as_str())
    }
}

/// The bridge's line about the numbers, or none for any other line.
pub fn read(line: &str) -> Option<Numbers> {
    let value: Value = serde_json::from_str(line).ok()?;
    if value.get("dir")? != "event" || value.get("type")? != "numbers" {
        return None;
    }
    serde_json::from_value(value).ok()
}

/// The bridge's line that takes these numbers away, for a bridge that can no longer write it.
pub fn gone_line(id: &str) -> String {
    json!({ "dir": "event", "type": "numbers", "id": id, "marks": [], "outlined": false, "seconds": 0 }).to_string()
}

/// Tells the bridge which numbers the person sees now. None: they are gone.
pub fn shown_command(id: &str, shown: &[u32]) -> String {
    json!({ "dir": "command", "type": "numbers_shown", "id": id, "shown": shown }).to_string()
}

#[cfg(test)]
#[path = "tests/numbers.rs"]
mod tests;
