//! How many logical pixels one CSS pixel of a page covers. On Linux, WebKitGTK zooms every page to the system's text
//! size (`Xft.dpi`, GNOME's text scaling, `GDK_DPI_SCALE`), so a window sized for a page's CSS pixels must grow with it.
//! Read where WebKitGTK reads it: a page's `devicePixelRatio` leaves the zoom out before WebKitGTK 2.52.

use std::sync::atomic::{AtomicU64, Ordering};

static ZOOM: AtomicU64 = AtomicU64::new(1.0_f64.to_bits());

/// The zoom last read: 1 until `follow_page_zoom` has run, and always on macOS and Windows.
pub fn page_zoom() -> f64 {
    f64::from_bits(ZOOM.load(Ordering::Relaxed))
}

/// WebKitGTK's zoom at this text resolution: it draws a page at its CSS size within 2% of 96 dpi.
#[cfg(any(target_os = "linux", test))]
fn zoom_at(dpi: f64) -> f64 {
    let zoom = dpi / 96.0;
    let usable = zoom.is_normal() && zoom.is_sign_positive();
    if usable && !(0.98..=1.02).contains(&zoom) { zoom } else { 1.0 }
}

/// Reads the zoom, and again each time the system's text size changes; `changed` runs after such a change.
#[cfg(target_os = "linux")]
pub fn follow_page_zoom(changed: impl Fn() + 'static) {
    use gtk::prelude::GtkSettingsExt;
    let Some(screen) = gtk::gdk::Screen::default() else { return };
    let read = move || ZOOM.store(zoom_at(screen.resolution()).to_bits(), Ordering::Relaxed);
    read();
    if let Some(settings) = gtk::Settings::default() {
        settings.connect_gtk_xft_dpi_notify(move |_| {
            read();
            changed();
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_page_is_zoomed_to_the_text_resolution() {
        assert_eq!(zoom_at(120.0), 1.25, "Xft.dpi: 120");
        assert_eq!(zoom_at(96.0), 1.0);
        assert_eq!(zoom_at(72.0), 0.75);
        assert_eq!(zoom_at(97.0), 1.0, "WebKitGTK leaves out a change this small");
    }

    #[test]
    fn a_screen_without_a_text_resolution_leaves_the_page_as_it_is() {
        assert_eq!(zoom_at(-1.0), 1.0);
        assert_eq!(zoom_at(0.0), 1.0);
        assert_eq!(zoom_at(f64::NAN), 1.0);
    }
}
