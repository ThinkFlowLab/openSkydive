//! Where the bar sits: centred at the top of the screen, just under the menu bar, or where it was dragged.

use serde::{Deserialize, Serialize};

pub const GAP_BELOW_MENU_BAR: f64 = 16.0;

/// A rectangle in logical (scale-independent) pixels of the screen it is on.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Area {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
    /// Logical pixels times this are the desktop's coordinates, the only ones in which screens with different scaling
    /// lie side by side.
    pub scale: f64,
}

impl Area {
    /// A point of this area in the desktop's coordinates.
    pub fn on_desktop(&self, x: f64, y: f64) -> (f64, f64) {
        (x * self.scale, y * self.scale)
    }
}

/// The top-left corner for a bar of the given size on the given work area.
pub fn bar_origin(work_area: Area, width: f64) -> (f64, f64) {
    let x = work_area.x + ((work_area.w - width) / 2.0).max(0.0);
    (x, work_area.y + GAP_BELOW_MENU_BAR)
}

/// What keeps a switched-on mascot off the screen for now.
#[derive(Debug, Default, Clone, Copy)]
pub struct MascotAway {
    /// An area agreement holds: the mascot would count as over the area.
    aside: bool,
    /// The person hid it from its menu.
    hidden: bool,
}

impl MascotAway {
    pub fn step_aside(&mut self, on: bool) {
        self.aside = on;
    }

    pub fn hide(&mut self) {
        self.hidden = true;
    }

    /// Its switch in Settings was used, which takes back an earlier hide.
    pub fn switched(&mut self) {
        self.hidden = false;
    }
}

/// Whether the mascot goes on screen: switched on, on a desktop that can draw a see-through window, and not away.
pub fn mascot_shows(on: bool, can_draw: bool, away: MascotAway) -> bool {
    on && can_draw && !away.aside && !away.hidden
}

/// Where the mascot goes: where it was dragged, on the screen nearest to that, or the corner of its `home` screen.
pub fn mascot_origin(spot: Option<Spot>, home: Area, areas: &[Area], size: f64) -> (f64, f64) {
    let area = mascot_area(spot, home, areas);
    match spot {
        Some(spot) => spot_origin(spot, area, size, size),
        None => corner_origin(area, size),
    }
}

/// The screen the mascot is on, as `mascot_origin` picks it.
pub fn mascot_area(spot: Option<Spot>, home: Area, areas: &[Area]) -> Area {
    spot.and_then(|spot| area_of(spot, areas)).unwrap_or(home)
}

pub const CORNER_GAP: f64 = 16.0;

/// Where a square of the given size sits in the bottom-right corner of the work area.
pub fn corner_origin(work_area: Area, size: f64) -> (f64, f64) {
    let inset = size + CORNER_GAP;
    (work_area.x + work_area.w - inset, work_area.y + work_area.h - inset)
}

/// The most room the bar has on the given work area: its page lays out within it.
pub fn bar_room(work_area: Area) -> (f64, f64) {
    (work_area.w, work_area.h - GAP_BELOW_MENU_BAR)
}

/// The room the bar's page was last told of.
#[derive(Default)]
pub struct ToldRoom(Option<(f64, f64)>);

impl ToldRoom {
    /// The room, if the page was not told of it last.
    pub fn news(&mut self, room: (f64, f64)) -> Option<(f64, f64)> {
        (self.0.replace(room) != Some(room)).then_some(room)
    }
}

/// The size the bar may take on the given work area.
pub fn clamp_size(work_area: Area, width: f64, height: f64) -> (f64, f64) {
    let (most_w, most_h) = bar_room(work_area);
    (width.min(most_w), height.min(most_h))
}

/// How many logical pixels one CSS pixel of the bar's page covers: WebKit's device pixel ratio over the window's scale
/// factor. On Linux, GNOME's text scaling raises the former but not the latter, so a page's CSS size must be multiplied
/// by this to fill the window. Where the two agree, this is 1.
pub fn css_to_logical(pixel_ratio: Option<f64>, window_scale: f64) -> f64 {
    let scale = if window_scale.is_finite() && window_scale > 0.0 { window_scale } else { 1.0 };
    match pixel_ratio.filter(|ratio| ratio.is_finite() && *ratio > 0.0) {
        Some(ratio) => {
            let factor = ratio / scale;
            if factor.is_finite() && factor > 0.0 { factor } else { 1.0 }
        },
        None => 1.0,
    }
}

/// The page's device pixel ratio to convert CSS pixels with, or none where the conversion is not used. Only Linux
/// reports GNOME text scaling above the window scale; macOS and Windows keep their existing sizing.
pub fn page_ratio(pixel_ratio: Option<f64>, linux: bool) -> Option<f64> {
    if linux {
        pixel_ratio.filter(|ratio| ratio.is_finite() && *ratio > 0.0)
    } else {
        None
    }
}

/// Round a size up to whole logical pixels, ignoring floating-point noise below a ten-thousandth of a pixel.
fn ceil_size(value: f64) -> f64 {
    (value - 1e-4).ceil()
}

/// The logical size of a bar whose page asks for `width` × `height` CSS pixels.
pub fn bar_size_in_logical(width: f64, height: f64, pixel_ratio: Option<f64>, window_scale: f64) -> (f64, f64) {
    let factor = css_to_logical(pixel_ratio, window_scale);
    (ceil_size(width * factor), ceil_size(height * factor))
}

/// The room the bar has on `work_area`, in CSS pixels of its page.
pub fn bar_room_in_css(work_area: Area, pixel_ratio: Option<f64>, window_scale: f64) -> (f64, f64) {
    let (width, height) = bar_room(work_area);
    let factor = css_to_logical(pixel_ratio, window_scale);
    (width / factor, height / factor)
}

/// Where the bar was last put and how big it was: `(x, y, w, h)` in logical pixels.
pub type Placement = (f64, f64, f64, f64);

/// Whether the window must be moved or resized; asking the window to stay put still redraws it.
pub fn needs_move(last: Option<Placement>, next: Placement) -> bool {
    let Some((x, y, w, h)) = last else {
        return true;
    };
    let (nx, ny, nw, nh) = next;
    [(x, nx), (y, ny), (w, nw), (h, nh)]
        .iter()
        .any(|(a, b)| (a - b).abs() >= 0.5)
}

/// The bar's new placement on `area`, or none when it is there already. On a screen with another scale the same numbers
/// are another place.
pub fn moved_to(last: Option<(Placement, f64)>, next: Placement, area: Area) -> Option<(Placement, f64)> {
    let here = last.filter(|(_, scale)| *scale == area.scale).map(|(placement, _)| placement);
    needs_move(here, next).then_some((next, area.scale))
}

/// Where a window with another scale goes before it is sized for `area`: the area's corner. Windows gives a window the
/// scale of the screen it is mostly on, and its size follows that scale.
pub fn first_stop(area: Area, window_scale: f64) -> Option<(f64, f64)> {
    (window_scale != area.scale).then_some((area.x, area.y))
}

/// Where a person dragged the bar or the mascot: its horizontal centre and its top edge, in logical pixels.
/// The centre, so the pill and the panel, of different widths, stay on the same point.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Spot {
    pub centre_x: f64,
    pub top: f64,
    /// The scale of the screen it is on; none in a file from a version that did not save it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub scale: Option<f64>,
}

impl Spot {
    /// The same point of the desktop in the pixels of `area`.
    fn seen_from(self, area: Area) -> Self {
        let ratio = self.scale.map_or(1.0, |scale| scale / area.scale);
        Self { centre_x: self.centre_x * ratio, top: self.top * ratio, scale: Some(area.scale) }
    }
}

/// How close to a screen's centre line, in logical pixels, a dragged bar snaps onto it.
pub const SNAP: f64 = 12.0;

/// Keeps a bar of this size wholly inside the area, its left and top edges winning when it is too big.
fn clamp_spot(spot: Spot, area: Area, width: f64, height: f64) -> Spot {
    let half = width / 2.0;
    Spot {
        centre_x: spot.centre_x.min(area.x + area.w - half).max(area.x + half),
        top: spot.top.min(area.y + area.h - height).max(area.y),
        ..spot
    }
}

/// The top-left corner for a bar of the given size at a saved spot.
pub fn spot_origin(spot: Spot, area: Area, width: f64, height: f64) -> (f64, f64) {
    let kept = clamp_spot(spot.seen_from(area), area, width, height);
    (kept.centre_x - width / 2.0, kept.top)
}

/// Room around the chip for its shadow: `CHIP_MARGIN` in src/ui/chips.ts.
pub const CHIP_MARGIN: f64 = 14.0;
/// Between the bar and a chip that goes above it.
const CHIP_GAP: f64 = 6.0;

/// The name of the button under the pointer, in pixels from the bar's top left corner.
#[derive(Debug, Clone, serde::Deserialize)]
pub struct Chip {
    pub text: String,
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

/// Where the chip's window goes: on the bar's screen, below its button, and above the bar where there is no room under it.
/// A chip meant for beside the bar goes above it at the screen's edge, or it would lie on the button it names.
pub fn chip_placement(bar: Placement, chip: &Chip, area: Area) -> Placement {
    let right = area.x + area.w - chip.width;
    let x = (bar.0 + chip.x).min(right).max(area.x);
    let above = bar.1 - CHIP_GAP - chip.height;
    let squeezed = chip.x >= bar.2 && bar.0 + chip.x > right;
    let below = bar.1 + if squeezed { bar.3 + CHIP_GAP } else { chip.y };
    let y = if below + chip.height > area.y + area.h || (squeezed && above >= area.y) { above } else { below };
    (x - CHIP_MARGIN, y - CHIP_MARGIN, chip.width + 2.0 * CHIP_MARGIN, chip.height + 2.0 * CHIP_MARGIN)
}

pub fn spot_of((x, y, w, _): Placement, scale: f64) -> Spot {
    Spot {
        centre_x: x + w / 2.0,
        top: y,
        scale: Some(scale),
    }
}

fn distance((x, y): (f64, f64), area: Area) -> f64 {
    let dx = (area.x - x).max(x - (area.x + area.w)).max(0.0);
    let dy = (area.y - y).max(y - (area.y + area.h)).max(0.0);
    dx.hypot(dy)
}

/// The area holding the point, or else the one closest to it, such as the screen under a menu bar.
pub fn nearest_area(point: (f64, f64), areas: &[Area]) -> Option<Area> {
    areas
        .iter()
        .copied()
        .min_by(|a, b| distance(point, *a).total_cmp(&distance(point, *b)))
}

/// The area a spot is on, or the one closest to it, such as when its screen is gone.
pub fn area_of(spot: Spot, areas: &[Area]) -> Option<Area> {
    // A pixel into the bar: its top edge may also be the bottom edge of a screen above.
    let (x, y) = (spot.centre_x, spot.top + 1.0);
    let Some(scale) = spot.scale else {
        return nearest_area((x, y), areas);
    };
    let point = (x * scale, y * scale);
    let away = |area: &Area| {
        let ((x, y), (w, h)) = (area.on_desktop(area.x, area.y), area.on_desktop(area.w, area.h));
        distance(point, Area { x, y, w, h, scale: 1.0 })
    };
    areas.iter().copied().min_by(|a, b| away(a).total_cmp(&away(b)))
}

/// A drag of the bar or the mascot under way.
#[derive(Debug, Clone, Copy)]
pub struct Drag {
    pub from: Spot,
    /// The pointer as the drag began, in the desktop's coordinates, where the system tells.
    pub pointer: Option<(f64, f64)>,
}

impl Drag {
    /// How far the pointer has gone, in the pixels of the screen the drag began on. The page counts in the pixels of the
    /// screen its window is on, which is another number on the way to a screen with another scale.
    pub fn travelled(&self, by_page: (f64, f64), pointer: Option<(f64, f64)>, areas: &[Area]) -> (f64, f64) {
        let mixed = areas.windows(2).any(|pair| pair[0].scale != pair[1].scale);
        match (self.pointer, pointer, self.from.scale) {
            (Some((x0, y0)), Some((x, y)), Some(scale)) if mixed => ((x - x0) / scale, (y - y0) / scale),
            _ => by_page,
        }
    }
}

/// Where the bar goes when the pointer has moved `dx`, `dy` since the drag began at `from`.
pub fn dragged(from: Spot, dx: f64, dy: f64, areas: &[Area], width: f64, height: f64) -> Spot {
    let moved = Spot {
        centre_x: from.centre_x + dx,
        top: from.top + dy,
        ..from
    };
    let Some(area) = area_of(moved, areas) else {
        return moved;
    };
    let moved = moved.seen_from(area);
    let centre = area.x + area.w / 2.0;
    let snapped = if (moved.centre_x - centre).abs() < SNAP {
        Spot {
            centre_x: centre,
            ..moved
        }
    } else {
        moved
    };
    clamp_spot(snapped, area, width, height)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_first_placement_always_moves() {
        assert!(needs_move(None, (10.0, 20.0, 520.0, 48.0)));
    }

    #[test]
    fn the_same_placement_does_not_move() {
        let at = (1020.0, 41.0, 520.0, 48.0);
        assert!(!needs_move(Some(at), at));
    }

    #[test]
    fn a_change_in_height_alone_moves() {
        assert!(needs_move(
            Some((1020.0, 41.0, 520.0, 48.0)),
            (1020.0, 41.0, 520.0, 96.0)
        ));
    }

    #[test]
    fn less_than_half_a_pixel_does_not_move() {
        assert!(!needs_move(
            Some((1020.0, 41.0, 520.0, 48.0)),
            (1020.2, 41.0, 520.0, 48.3)
        ));
    }

    const SCREEN: Area = Area {
        x: 0.0,
        y: 25.0,
        w: 1440.0,
        h: 875.0,
        scale: 1.0,
    };

    #[test]
    fn the_bar_is_centred_horizontally() {
        assert_eq!(bar_origin(SCREEN, 400.0).0, 520.0);
    }

    #[test]
    fn the_bar_sits_just_below_the_top_of_the_work_area() {
        assert_eq!(bar_origin(SCREEN, 400.0).1, 41.0);
    }

    #[test]
    fn a_second_screen_to_the_right_is_offset_by_its_origin() {
        let right = Area {
            x: 1440.0,
            y: 0.0,
            w: 1920.0,
            h: 1080.0,
            scale: 1.0,
        };
        assert_eq!(bar_origin(right, 400.0), (2200.0, 16.0));
    }

    #[test]
    fn a_bar_wider_than_the_screen_starts_at_its_left_edge() {
        assert_eq!(bar_origin(SCREEN, 2000.0).0, 0.0);
    }


    #[test]
    fn a_chip_goes_under_its_button_and_stays_on_the_bars_screen() {
        let chip = |x, y| Chip { text: "Stop".into(), x, y, width: 90.0, height: 24.0 };
        let right = SCREEN.x + SCREEN.w;
        let bottom = SCREEN.y + SCREEN.h;
        let size = (90.0 + 2.0 * CHIP_MARGIN, 24.0 + 2.0 * CHIP_MARGIN);
        let at = |x: f64, y: f64| (x - CHIP_MARGIN, y - CHIP_MARGIN, size.0, size.1);
        assert_eq!(chip_placement((400.0, 100.0, 400.0, 48.0), &chip(300.0, 46.0), SCREEN), at(700.0, 146.0));
        assert_eq!(chip_placement((right - 400.0, 100.0, 400.0, 48.0), &chip(350.0, 46.0), SCREEN), at(right - 90.0, 146.0));
        assert_eq!(chip_placement((SCREEN.x, 100.0, 400.0, 48.0), &chip(-20.0, 46.0), SCREEN), at(SCREEN.x, 146.0));
        assert_eq!(chip_placement((400.0, bottom - 70.0, 400.0, 48.0), &chip(300.0, 46.0), SCREEN), at(700.0, bottom - 24.0));
        assert_eq!(chip_placement((400.0, bottom - 48.0, 400.0, 48.0), &chip(300.0, 46.0), SCREEN), at(700.0, bottom - 78.0));
    }

    #[test]
    fn a_chip_beside_the_bar_leaves_it_at_the_screens_edge_and_never_covers_its_button() {
        let (right, bottom) = (SCREEN.x + SCREEN.w, SCREEN.y + SCREEN.h);
        let beside = |from_right: f64, top: f64, tall: f64| {
            let (x, y, ..) = chip_placement((right - 400.0 - from_right, top, 400.0, tall), &Chip { text: "Expand".into(), x: 400.0, y: 13.0, width: 90.0, height: 24.0 }, SCREEN);
            (x + CHIP_MARGIN, y + CHIP_MARGIN)
        };
        assert_eq!(beside(90.0, 100.0, 200.0), (right - 90.0, 113.0), "just room beside it");
        assert_eq!(beside(89.0, 100.0, 200.0), (right - 90.0, 70.0), "above it");
        assert_eq!(beside(0.0, SCREEN.y + 30.0, 200.0), (right - 90.0, SCREEN.y), "just room above it");
        assert_eq!(beside(0.0, SCREEN.y + 29.0, 200.0), (right - 90.0, SCREEN.y + 235.0), "below all of it");
        assert_eq!(beside(0.0, bottom - 60.0, 60.0), (right - 90.0, bottom - 90.0));
    }

    #[test]
    fn the_mascot_stays_hidden_when_off_or_where_it_would_be_a_black_box() {
        let here = MascotAway::default();
        assert!(mascot_shows(true, true, here));
        assert!(!mascot_shows(false, true, here));
        assert!(!mascot_shows(true, false, here));
    }

    #[test]
    fn a_hidden_mascot_stays_away_until_its_switch_is_used() {
        let mut away = MascotAway::default();
        away.hide();
        assert!(!mascot_shows(true, true, away));
        away.step_aside(true);
        away.step_aside(false);
        assert!(!mascot_shows(true, true, away), "the end of an area agreement must not bring it back");
        away.switched();
        assert!(mascot_shows(true, true, away));
    }

    #[test]
    fn a_mascot_steps_aside_only_while_an_area_is_watched() {
        let mut away = MascotAway::default();
        away.step_aside(true);
        assert!(!mascot_shows(true, true, away));
        away.step_aside(false);
        assert!(mascot_shows(true, true, away));
    }

    #[test]
    fn the_mascot_starts_in_the_corner_and_stays_where_it_was_dragged() {
        let screens = [SCREEN, RIGHT_SCREEN];
        assert_eq!(mascot_origin(None, SCREEN, &screens, 120.0), corner_origin(SCREEN, 120.0));
        let left = Spot { centre_x: 100.0, top: 300.0, scale: Some(1.0) };
        assert_eq!(mascot_origin(Some(left), SCREEN, &screens, 120.0), (40.0, 300.0));
        let on_right = Spot { centre_x: RIGHT_SCREEN.x + 200.0, top: 300.0, scale: Some(1.0) };
        assert_eq!(mascot_origin(Some(on_right), SCREEN, &screens, 120.0), (RIGHT_SCREEN.x + 140.0, 300.0));
    }

    #[test]
    fn a_mascot_left_on_a_screen_that_is_gone_comes_back_into_view() {
        let gone = Spot { centre_x: RIGHT_SCREEN.x + 900.0, top: 300.0, scale: Some(1.0) };
        let (x, _) = mascot_origin(Some(gone), SCREEN, &[SCREEN], 120.0);
        assert_eq!(x, SCREEN.x + SCREEN.w - 120.0);
    }

    #[test]
    fn a_corner_square_keeps_its_gap_on_each_screen() {
        assert_eq!(corner_origin(SCREEN, 120.0), (1304.0, 764.0));
        assert_eq!(corner_origin(RIGHT_SCREEN, 120.0), (3224.0, 944.0));
    }

    #[test]
    fn a_bar_is_never_taller_or_wider_than_the_work_area() {
        assert_eq!(clamp_size(SCREEN, 2000.0, 2000.0), (1440.0, 875.0 - GAP_BELOW_MENU_BAR));
        assert_eq!(clamp_size(SCREEN, 400.0, 48.0), (400.0, 48.0));
    }

    #[test]
    fn a_page_whose_device_pixel_ratio_exceeds_the_window_scale_sizes_in_logical_pixels() {
        assert_eq!(css_to_logical(Some(1.3), 1.0), 1.3, "GNOME text scaling on Linux");
        assert_eq!(css_to_logical(Some(2.0), 2.0), 1.0, "a Retina screen");
        assert_eq!(css_to_logical(Some(2.6), 2.0), 1.3, "Retina with text scaling");
        assert_eq!(css_to_logical(None, 1.0), 1.0, "an older page without a ratio");
        assert_eq!(css_to_logical(Some(0.0), 0.0), 1.0, "unusable numbers");
        let screen = Area { x: 0.0, y: 0.0, w: 1920.0, h: 1080.0, scale: 1.0 };
        assert_eq!(bar_room_in_css(screen, Some(1.3), 1.0), (1920.0 / 1.3, (1080.0 - GAP_BELOW_MENU_BAR) / 1.3));
        assert_eq!(bar_room_in_css(screen, Some(2.0), 2.0), bar_room(screen));
    }

    #[test]
    fn a_bar_page_asking_in_css_pixels_sizes_and_gets_room_in_css_pixels() {
        let screen = Area { x: 0.0, y: 0.0, w: 1920.0, h: 1080.0, scale: 1.0 };
        assert_eq!(bar_size_in_logical(680.0, 137.0, Some(1.3), 1.0), (884.0, 179.0));
        assert_eq!(bar_room_in_css(screen, Some(1.3), 1.0), (1920.0 / 1.3, (1080.0 - GAP_BELOW_MENU_BAR) / 1.3));
        assert_eq!(bar_size_in_logical(680.0, 137.0, Some(2.0), 2.0), (680.0, 137.0));
        assert_eq!(bar_room_in_css(screen, Some(2.0), 2.0), bar_room(screen));
    }

    #[test]
    fn a_ratio_stored_in_32_bit_precision_does_not_grow_the_bar() {
        assert_eq!(bar_size_in_logical(680.0, 137.0, Some(1.2000000476837158), 1.2), (680.0, 137.0));
    }

    #[test]
    fn a_scale_change_forgets_the_old_pixel_ratio_until_the_page_reports_again() {
        let screen = Area { x: 0.0, y: 0.0, w: 1920.0, h: 1080.0, scale: 1.0 };
        assert_eq!(bar_room_in_css(screen, Some(2.0), 1.0), (960.0, 532.0));
        assert_eq!(bar_room_in_css(screen, None, 1.0), (1920.0, 1064.0));
    }

    #[test]
    fn text_scaling_conversion_is_only_used_on_linux() {
        assert_eq!(page_ratio(Some(1.3), true), Some(1.3));
        assert_eq!(page_ratio(Some(1.3), false), None);
        assert_eq!(page_ratio(Some(0.0), true), None);
        assert_eq!(page_ratio(None, true), None);
    }

    #[test]
    fn a_page_is_told_of_a_room_only_when_it_is_another_one() {
        let mut told = ToldRoom::default();
        let (large, small) = ((2560.0, 1399.0), (1440.0, 834.0));
        let news: Vec<_> = [large, large, small, small, large].map(|room| told.news(room)).into();
        assert_eq!(news, [Some(large), None, Some(small), None, Some(large)]);
    }

    #[test]
    fn the_room_a_page_is_told_is_the_size_its_window_is_cut_to() {
        for area in [SCREEN, RIGHT_SCREEN] {
            assert_eq!(bar_room(area), clamp_size(area, f64::MAX, f64::MAX));
        }
        assert_eq!(bar_room(SCREEN), (1440.0, 875.0 - GAP_BELOW_MENU_BAR));
    }

    const RIGHT_SCREEN: Area = Area {
        x: 1440.0,
        y: 0.0,
        w: 1920.0,
        h: 1080.0,
        scale: 1.0,
    };

    #[test]
    fn a_saved_spot_centres_the_bar_on_it() {
        let spot = Spot {
            centre_x: 300.0,
            top: 200.0,
            scale: Some(1.0),
        };
        assert_eq!(spot_origin(spot, SCREEN, 400.0, 48.0), (100.0, 200.0));
    }

    #[test]
    fn a_spot_by_the_edge_keeps_the_bar_on_screen() {
        let spot = Spot {
            centre_x: 1400.0,
            top: 880.0,
            scale: Some(1.0),
        };
        assert_eq!(spot_origin(spot, SCREEN, 400.0, 48.0), (1040.0, 852.0));
    }

    #[test]
    fn the_spot_of_a_placement_is_its_centre_and_top() {
        assert_eq!(
            spot_of((100.0, 41.0, 640.0, 48.0), 1.0),
            Spot {
                centre_x: 420.0,
                top: 41.0,
                scale: Some(1.0),
            }
        );
    }

    #[test]
    fn a_drag_moves_the_spot_with_the_pointer() {
        let from = Spot {
            centre_x: 300.0,
            top: 100.0,
            scale: Some(1.0),
        };
        assert_eq!(
            dragged(from, 50.0, 30.0, &[SCREEN], 400.0, 48.0),
            Spot {
                centre_x: 350.0,
                top: 130.0,
                scale: Some(1.0),
            }
        );
    }

    #[test]
    fn a_drag_near_the_centre_line_snaps_to_it() {
        let from = Spot {
            centre_x: 300.0,
            top: 100.0,
            scale: Some(1.0),
        };
        assert_eq!(dragged(from, 410.0, 0.0, &[SCREEN], 400.0, 48.0).centre_x, 720.0);
        assert_eq!(dragged(from, 400.0, 0.0, &[SCREEN], 400.0, 48.0).centre_x, 700.0);
        assert_eq!(dragged(from, 408.0, 0.0, &[SCREEN], 400.0, 48.0).centre_x, 708.0);
    }

    #[test]
    fn a_drag_past_the_edge_stops_at_it() {
        let from = Spot {
            centre_x: 300.0,
            top: 100.0,
            scale: Some(1.0),
        };
        assert_eq!(
            dragged(from, -500.0, -200.0, &[SCREEN], 400.0, 48.0),
            Spot {
                centre_x: 200.0,
                top: 25.0,
                scale: Some(1.0),
            }
        );
    }

    #[test]
    fn a_drag_onto_a_second_screen_lands_on_it() {
        let from = Spot {
            centre_x: 1300.0,
            top: 100.0,
            scale: Some(1.0),
        };
        let to = dragged(from, 600.0, 0.0, &[SCREEN, RIGHT_SCREEN], 400.0, 48.0);
        assert_eq!(
            to,
            Spot {
                centre_x: 1900.0,
                top: 100.0,
                scale: Some(1.0),
            }
        );
    }

    #[test]
    fn a_point_off_every_screen_belongs_to_the_nearest_one() {
        assert_eq!(nearest_area((700.0, 5.0), &[SCREEN, RIGHT_SCREEN]), Some(SCREEN));
        assert_eq!(
            nearest_area((3000.0, 500.0), &[SCREEN, RIGHT_SCREEN]),
            Some(RIGHT_SCREEN)
        );
        assert_eq!(nearest_area((0.0, 0.0), &[]), None);
    }

    #[test]
    fn a_point_below_two_stacked_screens_belongs_to_the_lower_one() {
        let lower = Area {
            x: 0.0,
            y: 900.0,
            w: 1440.0,
            h: 900.0,
            scale: 1.0,
        };
        assert_eq!(nearest_area((700.0, 1850.0), &[SCREEN, lower]), Some(lower));
    }

    /// A Windows screen as the core sees it, from its place and size in the desktop's pixels.
    fn windows_screen((x, y, w, h): (f64, f64, f64, f64), scale: f64) -> Area {
        Area { x: x / scale, y: y / scale, w: w / scale, h: h / scale, scale }
    }

    const MAIN: (f64, f64, f64, f64) = (0.0, 0.0, 2560.0, 1392.0);
    /// The second screen right of, left of, above and below the main one.
    const SECOND: [(f64, f64, f64, f64); 4] = [
        (2560.0, 0.0, 1920.0, 1080.0),
        (-1920.0, 200.0, 1920.0, 1080.0),
        (300.0, -1080.0, 1920.0, 1080.0),
        (0.0, 1440.0, 1920.0, 1080.0),
    ];
    const SCALES: [f64; 4] = [1.0, 1.25, 1.5, 2.0];
    const BAR: (f64, f64) = (600.0, 92.0);

    /// Every pair of screens: the main one, and the second with its place in the desktop's pixels.
    fn pairs_of_screens() -> Vec<(Area, Area, (f64, f64, f64, f64))> {
        let mut pairs = Vec::new();
        for of_main in SCALES {
            for of_second in SCALES {
                pairs.extend(SECOND.map(|at| (windows_screen(MAIN, of_main), windows_screen(at, of_second), at)));
            }
        }
        pairs
    }

    /// The desktop's pixels the bar covers for a spot, as the app places it: left, top, right, bottom.
    fn bar_on_desktop(spot: Spot, areas: &[Area]) -> (f64, f64, f64, f64) {
        let area = area_of(spot, areas).unwrap();
        let (x, y) = spot_origin(spot, area, BAR.0, BAR.1);
        let ((left, top), (right, bottom)) = (area.on_desktop(x, y), area.on_desktop(x + BAR.0, y + BAR.1));
        (left, top, right, bottom)
    }

    fn inside((left, top, right, bottom): (f64, f64, f64, f64), (x, y, w, h): (f64, f64, f64, f64)) -> bool {
        left >= x - 0.01 && top >= y - 0.01 && right <= x + w + 0.01 && bottom <= y + h + 0.01
    }

    fn after_a_restart(spot: Spot) -> Spot {
        serde_json::from_str(&serde_json::to_string(&spot).unwrap()).unwrap()
    }

    #[test]
    fn a_bar_saved_on_the_second_screen_opens_there_again_at_any_scaling() {
        for (main, second, at) in pairs_of_screens() {
            for (dx, dy) in [(0.5, 0.0), (0.3, 0.5), (0.7, 0.9)] {
                let spot = Spot { centre_x: second.x + second.w * dx, top: second.y + second.h * dy, scale: Some(second.scale) };
                let bar = bar_on_desktop(after_a_restart(spot), &[main, second]);
                assert!(inside(bar, at), "{main:?} {second:?} {bar:?}");
            }
            let middle = Spot { centre_x: second.x + second.w / 2.0, top: second.y + 300.0, scale: Some(second.scale) };
            let (left, top, right, _) = bar_on_desktop(after_a_restart(middle), &[main, second]);
            assert!(((left + right) / 2.0 - (at.0 + at.2 / 2.0)).abs() < 0.01 && (top - at.1 - 300.0 * second.scale).abs() < 0.01);
        }
    }

    #[test]
    fn a_bar_at_the_top_edge_stays_below_the_screen_above() {
        for scale in SCALES {
            let (main, above) = (windows_screen(MAIN, scale), windows_screen(SECOND[2], 1.0));
            for saved in [Some(scale), None] {
                let spot = Spot { centre_x: main.w / 2.0, top: 0.0, scale: saved };
                assert_eq!([area_of(spot, &[main, above]), area_of(spot, &[above, main])], [Some(main); 2]);
            }
        }
    }

    #[test]
    fn a_bar_whose_screen_is_gone_opens_on_the_one_that_is_left() {
        for (main, second, _) in pairs_of_screens() {
            let spot = Spot { centre_x: second.x + second.w * 0.9, top: second.y + second.h * 0.9, scale: Some(second.scale) };
            assert!(inside(bar_on_desktop(after_a_restart(spot), &[main]), MAIN), "{main:?} {second:?}");
        }
    }

    #[test]
    fn a_bar_stays_at_its_place_when_its_screen_gets_another_scale() {
        let spot = Spot { centre_x: 640.0, top: 400.0, scale: Some(2.0) };
        let (left, top, right, _) = bar_on_desktop(spot, &[windows_screen(MAIN, 1.0)]);
        assert_eq!(((left + right) / 2.0, top), (1280.0, 800.0));
    }

    #[test]
    fn a_spot_saved_without_a_scale_opens_wholly_on_one_of_the_screens() {
        for (main, second, at) in pairs_of_screens() {
            for from in [main, second] {
                let spot = Spot { centre_x: from.x + from.w * 0.8, top: from.y + from.h * 0.6, scale: None };
                let bar = bar_on_desktop(spot, &[main, second]);
                assert!(inside(bar, MAIN) || inside(bar, at), "{main:?} {second:?} {bar:?}");
            }
        }
    }

    #[test]
    fn the_same_numbers_on_a_screen_with_another_scale_are_a_move() {
        let (one, other) = (windows_screen(MAIN, 1.0), windows_screen(SECOND[0], 1.5));
        let at = (100.0, 50.0, BAR.0, BAR.1);
        assert_eq!(moved_to(None, at, one), Some((at, 1.0)));
        assert_eq!(moved_to(Some((at, 1.0)), at, one), None);
        assert_eq!(moved_to(Some((at, 1.0)), at, other), Some((at, 1.5)));
    }

    #[test]
    fn a_window_goes_to_a_screen_with_another_scale_before_it_is_sized() {
        let screen = windows_screen(SECOND[1], 1.5);
        assert_eq!(first_stop(screen, 1.5), None);
        let (x, y) = first_stop(screen, 1.0).unwrap();
        assert_eq!(screen.on_desktop(x, y), (-1920.0, 200.0));
    }

    #[test]
    fn a_dragged_bar_is_under_the_pointer_on_a_screen_with_another_scale() {
        for (main, second, at) in pairs_of_screens() {
            let areas = [main, second];
            let start = Spot { centre_x: main.w / 2.0, top: 300.0, scale: Some(main.scale) };
            let began = main.on_desktop(start.centre_x, start.top);
            let drag = Drag { from: start, pointer: Some(began) };
            let pointer = (at.0 + at.2 * 0.4, at.1 + at.3 * 0.5);
            // The page's numbers where both screens have one scale, and wrong ones where they do not count.
            let page = if main.scale == second.scale {
                ((pointer.0 - began.0) / main.scale, (pointer.1 - began.1) / main.scale)
            } else {
                (f64::MAX, f64::MAX)
            };
            let (dx, dy) = drag.travelled(page, Some(pointer), &areas);
            let spot = dragged(start, dx, dy, &areas, BAR.0, BAR.1);
            assert_eq!(spot.scale, Some(second.scale));
            let (left, top, right, bottom) = bar_on_desktop(spot, &areas);
            assert!(inside((left, top, right, bottom), at));
            // Unless it stops at the edge or snaps to the middle, it is where the pointer is.
            let (wanted, half) = (pointer.0, BAR.0 * second.scale / 2.0);
            let free = wanted - half >= at.0 && (at.0 + at.2 / 2.0 - wanted).abs() >= SNAP * second.scale;
            assert!(!free || ((left + right) / 2.0 - wanted).abs() < 0.01, "{main:?} {second:?} {left} {right}");
            assert!((top - pointer.1).abs() < 0.01);
        }
    }

    #[test]
    fn a_drag_goes_by_the_page_where_the_system_does_not_tell_the_pointer() {
        let (main, second) = (windows_screen(MAIN, 1.5), windows_screen(SECOND[0], 1.0));
        let from = Spot { centre_x: 500.0, top: 100.0, scale: Some(1.5) };
        let drag = |pointer| Drag { from, pointer };
        assert_eq!(drag(None).travelled((5.0, 6.0), Some((9.0, 9.0)), &[main, second]), (5.0, 6.0));
        assert_eq!(drag(Some((1.0, 1.0))).travelled((5.0, 6.0), None, &[main, second]), (5.0, 6.0));
        assert_eq!(drag(Some((1.0, 1.0))).travelled((5.0, 6.0), Some((9.0, 9.0)), &[main]), (5.0, 6.0));
    }
}
