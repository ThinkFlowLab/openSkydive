//! The edge of the screen while the agent acts: four thin plain windows, one per side, instead of a see-through
//! layer over the whole screen. A whole-screen layer is composited on every frame and slows the local model that
//! watches the screen; four solid strips cost almost nothing. The full-screen ink stays for guide marks only.

use serde::Deserialize;

/// How thick each strip is, in logical pixels.
pub const RING_PX: f64 = 6.0;

/// The size, in logical pixels, each strip's window is built at on Windows and Linux. Built at tao/GTK's default of
/// 800 by 600, Linux window managers push the right and bottom strips inside the screen's edge and Windows can flash
/// a full-sized rectangle before resize; built smaller than any strip, a strip only grows to its place. (On Linux it
/// must also be resizable: GTK never shrinks a window that is not below its own minimum, 200 pixels for an empty one.)
pub const BUILT_PX: f64 = 1.0;

/// The four strips, in the order their windows are made.
pub const SIDES: [&str; 4] = ["ring-top", "ring-bottom", "ring-left", "ring-right"];

/// What the edge shows. Decided by the overlay (src/core/ring.ts).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum Ring {
    /// The agent acts.
    Blue,
    /// A dry run: nothing is clicked, so a paler edge.
    Dry,
    /// Your move: paused, asking, or just undone.
    Amber,
    #[default]
    None,
}

impl Ring {
    /// The strips' colour, as red, green, blue and alpha; none hides them.
    pub fn color(self) -> Option<(u8, u8, u8, u8)> {
        match self {
            Ring::Blue => Some((80, 170, 255, 255)),
            Ring::Dry => Some((170, 210, 255, 255)),
            Ring::Amber => Some((255, 176, 50, 255)),
            Ring::None => None,
        }
    }

    /// Whether the agent may click now, so nothing of ours that takes clicks may be in its way.
    pub fn agent_clicks(self) -> bool {
        self == Ring::Blue
    }
}

/// A rectangle in physical pixels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: u32,
    pub h: u32,
}

/// The four strips along a screen at `(x, y)` of `w` by `h` physical pixels, in the order of `SIDES`.
/// The top and bottom strips run the full width and cover the corners; the sides fill the height between them.
pub fn strips(x: i32, y: i32, w: u32, h: u32, scale: f64) -> [Rect; 4] {
    let t = ((RING_PX * scale).round() as u32).clamp(1, w.min(h) / 2);
    let between = h - 2 * t;
    [
        Rect { x, y, w, h: t },
        Rect { x, y: y + (h - t) as i32, w, h: t },
        Rect { x, y: y + t as i32, w: t, h: between },
        Rect { x: x + (w - t) as i32, y: y + t as i32, w: t, h: between },
    ]
}

/// What the overlay asks to have on screen.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Default)]
pub struct Marks {
    pub ring: Ring,
    /// Whether the full-screen ink is needed, for a guide mark.
    pub ink: bool,
}

/// What the windows must do to go from one set of marks to the next. Only what changed is touched.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Change {
    pub ring: Option<Ring>,
    pub ink: Option<bool>,
}

pub fn change(prev: Marks, next: Marks) -> Change {
    Change {
        ring: (prev.ring != next.ring).then_some(next.ring),
        ink: (prev.ink != next.ink).then_some(next.ink),
    }
}

/// The steps to change click-through on a window, and optionally show it, in the order each system requires.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ClickThroughStep {
    IgnoreCursor(bool),
    /// Windows: give the layered window `set_ignore_cursor_events(true)` just created full opacity, queued after that
    /// call runs on the main thread and before the window is shown.
    OpaqueLayer,
    Show,
    /// Linux: replace tao's 1x1 input shape with an empty one, after the window is shown.
    EmptyInputShape,
}

/// Returns the ordered steps for changing click-through (and optionally showing) an overlay window.
pub fn click_through_steps(on: bool, show: bool, windows: bool, linux: bool) -> Vec<ClickThroughStep> {
    let mut steps = Vec::with_capacity(3);
    if linux {
        // Shown first on Linux: tao panics on click-through for a window that is not shown yet (tao#1409).
        if show {
            steps.push(ClickThroughStep::Show);
        }
        steps.push(ClickThroughStep::IgnoreCursor(on));
        if show && on {
            steps.push(ClickThroughStep::EmptyInputShape);
        }
    } else {
        steps.push(ClickThroughStep::IgnoreCursor(on));
        if windows && on {
            steps.push(ClickThroughStep::OpaqueLayer);
        }
        if show {
            steps.push(ClickThroughStep::Show);
        }
    }
    steps
}

/// The initial size each edge-ring strip is built at, so it never starts at tao's 800 by 600 default on Windows or
/// Linux.
pub fn strip_built_size(windows: bool, linux: bool) -> Option<f64> {
    (windows || linux).then_some(BUILT_PX)
}

/// Whether an edge strip or full-screen ink window is positioned and sized before `show()`.
/// On Windows, showing first briefly flashes the window at its old size and spot; macOS and Linux place after `show()`
/// because showing at `above_the_dock` / WM level can move the window.
pub fn place_before_show(windows: bool) -> bool {
    windows
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strips_frame_the_screen_without_overlap() {
        let [top, bottom, left, right] = strips(0, 0, 1440, 900, 1.0);
        assert_eq!(top, Rect { x: 0, y: 0, w: 1440, h: 6 });
        assert_eq!(bottom, Rect { x: 0, y: 894, w: 1440, h: 6 });
        assert_eq!(left, Rect { x: 0, y: 6, w: 6, h: 888 });
        assert_eq!(right, Rect { x: 1434, y: 6, w: 6, h: 888 });
    }

    #[test]
    fn strips_keep_their_logical_thickness_on_a_retina_screen() {
        let [top, _, _, right] = strips(0, 0, 2880, 1800, 2.0);
        assert_eq!(top.h, 12);
        assert_eq!(right, Rect { x: 2868, y: 12, w: 12, h: 1776 });
    }

    #[test]
    fn strips_follow_a_screen_left_of_and_above_the_main_one() {
        let [top, bottom, left, right] = strips(-1920, -200, 1920, 1080, 1.0);
        assert_eq!(top, Rect { x: -1920, y: -200, w: 1920, h: 6 });
        assert_eq!(bottom.y, -200 + 1074);
        assert_eq!(left.x, -1920);
        assert_eq!(right.x, -1920 + 1914);
    }

    #[test]
    fn strips_never_outgrow_a_tiny_screen() {
        let [top, _, left, _] = strips(0, 0, 8, 8, 2.0);
        assert_eq!(top.h, 4);
        assert_eq!(left.h, 0);
    }

    #[test]
    fn strips_are_built_no_bigger_than_they_are_shown() {
        for (w, h, scale) in [(1920, 1080, 1.0), (1440, 900, 1.0), (2880, 1800, 2.0), (1280, 720, 1.25)] {
            for rect in strips(0, 0, w, h, scale) {
                let (lw, lh) = (f64::from(rect.w) / scale, f64::from(rect.h) / scale);
                assert!(lw >= BUILT_PX && lh >= BUILT_PX, "{rect:?} at {scale}x is smaller than it is built");
            }
        }
    }

    #[test]
    fn each_ring_has_its_colour_and_none_hides() {
        assert_eq!(Ring::Blue.color(), Some((80, 170, 255, 255)));
        assert_ne!(Ring::Dry.color(), Ring::Blue.color());
        assert_eq!(Ring::Amber.color(), Some((255, 176, 50, 255)));
        assert_eq!(Ring::None.color(), None);
    }

    #[test]
    fn only_an_agent_that_clicks_needs_the_mascot_out_of_its_way() {
        assert!(Ring::Blue.agent_clicks());
        for ring in [Ring::Dry, Ring::Amber, Ring::None] {
            assert!(!ring.agent_clicks(), "{ring:?}");
        }
    }

    #[test]
    fn only_what_changed_is_touched() {
        let idle = Marks::default();
        let acting = Marks { ring: Ring::Blue, ink: false };
        assert_eq!(change(idle, idle), Change::default());
        assert_eq!(change(idle, acting), Change { ring: Some(Ring::Blue), ink: None });
        let guiding = Marks { ring: Ring::None, ink: true };
        assert_eq!(change(acting, guiding), Change { ring: Some(Ring::None), ink: Some(true) });
    }

    #[test]
    fn marks_read_from_the_overlay() {
        let marks: Marks = serde_json::from_str(r#"{"ring":"amber","ink":false}"#).unwrap();
        assert_eq!(marks, Marks { ring: Ring::Amber, ink: false });
    }

    #[test]
    fn windows_click_through_sets_opaque_layer_after_ignore_cursor_and_before_show() {
        use ClickThroughStep::*;
        assert_eq!(click_through_steps(true, true, true, false), vec![IgnoreCursor(true), OpaqueLayer, Show]);
        assert_eq!(click_through_steps(true, false, true, false), vec![IgnoreCursor(true), OpaqueLayer]);
        assert_eq!(click_through_steps(false, false, true, false), vec![IgnoreCursor(false)]);
    }

    #[test]
    fn macos_and_linux_keep_their_click_through_order() {
        use ClickThroughStep::*;
        assert_eq!(click_through_steps(true, true, false, false), vec![IgnoreCursor(true), Show]);
        assert_eq!(click_through_steps(true, false, false, false), vec![IgnoreCursor(true)]);
        assert_eq!(click_through_steps(false, false, false, false), vec![IgnoreCursor(false)]);
        assert_eq!(click_through_steps(true, true, false, true), vec![Show, IgnoreCursor(true), EmptyInputShape]);
        assert_eq!(click_through_steps(true, false, false, true), vec![IgnoreCursor(true)]);
        assert_eq!(click_through_steps(false, false, false, true), vec![IgnoreCursor(false)]);
    }

    #[test]
    fn windows_builds_tiny_strips_and_places_before_show() {
        assert_eq!(strip_built_size(true, false), Some(BUILT_PX));
        assert_eq!(strip_built_size(false, true), Some(BUILT_PX));
        assert_eq!(strip_built_size(false, false), None);
        assert!(place_before_show(true));
        assert!(!place_before_show(false));
    }
}
