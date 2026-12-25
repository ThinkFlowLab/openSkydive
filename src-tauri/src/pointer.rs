//! Tells where the pointer is over a window that has no keyboard: WebKit tells its page only in the one that has it.

use objc2::rc::Retained;
use objc2::runtime::AnyObject;
use objc2::{define_class, msg_send, AnyThread, DefinedClass};
use objc2_foundation::{NSObject, NSPoint, NSRect};

/// The pointer in pixels from the view's top left corner; none once it has left.
pub type Tell = Box<dyn Fn(Option<(f64, f64)>)>;

/// Entered and exited, moved, whatever window is active, within what is visible.
const OPTIONS: usize = 0x01 | 0x02 | 0x80 | 0x200;

define_class!(
    // SAFETY: NSObject has no subclassing requirements, and this class has no Drop.
    #[unsafe(super(NSObject))]
    #[ivars = Tell]
    struct Follower;

    impl Follower {
        #[unsafe(method(mouseEntered:))]
        fn entered(&self, event: &AnyObject) {
            self.tell(event);
        }

        #[unsafe(method(mouseMoved:))]
        fn moved(&self, event: &AnyObject) {
            self.tell(event);
        }

        #[unsafe(method(mouseExited:))]
        fn exited(&self, _event: &AnyObject) {
            (self.ivars())(None);
        }
    }
);

/// AppKit counts a window's height from its lower edge.
fn from_top_left(place: NSPoint, bounds: NSRect) -> (f64, f64) {
    (place.x, bounds.size.height - place.y)
}

impl Follower {
    fn tell(&self, event: &AnyObject) {
        // SAFETY: AppKit sends these a live mouse event of the window the view is in.
        let at = unsafe {
            let place: NSPoint = msg_send![event, locationInWindow];
            let window: *mut AnyObject = msg_send![event, window];
            if window.is_null() {
                return;
            }
            let content: *mut AnyObject = msg_send![window, contentView];
            let bounds: NSRect = msg_send![content, bounds];
            from_top_left(place, bounds)
        };
        (self.ivars())(Some(at));
    }
}

/// Follows the pointer over the view for as long as the app runs.
///
/// # Safety
/// `view` is a live NSView, and this runs on the main thread.
pub unsafe fn follow(view: *mut AnyObject, tell: Tell) {
    let follower = Follower::alloc().set_ivars(tell);
    // SAFETY: the area does not retain its owner, so the follower is given away for good. The view retains the area.
    unsafe {
        let follower: Retained<Follower> = msg_send![super(follower), init];
        let area: *mut AnyObject = msg_send![objc2::class!(NSTrackingArea), alloc];
        let owner = Retained::into_raw(follower);
        let nothing = std::ptr::null_mut::<AnyObject>();
        let area: *mut AnyObject = msg_send![area, initWithRect: NSRect::ZERO, options: OPTIONS, owner: owner, userInfo: nothing];
        let _: () = msg_send![view, addTrackingArea: area];
        let _: () = msg_send![area, release];
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{cell::RefCell, rc::Rc};

    #[test]
    fn the_page_counts_from_the_top() {
        let bar = NSRect::new(NSPoint::new(0.0, 0.0), objc2_foundation::NSSize::new(400.0, 48.0));
        assert_eq!(from_top_left(NSPoint::new(326.0, 40.0), bar), (326.0, 8.0));
    }

    #[test]
    fn a_view_tells_the_tracking_area_it_was_given_and_the_follower_says_that_the_pointer_left() {
        let told = Rc::new(RefCell::new(Vec::new()));
        let heard = told.clone();
        // SAFETY: a view of its own, on this thread only.
        unsafe {
            let view: *mut AnyObject = msg_send![objc2::class!(NSView), new];
            follow(view, Box::new(move |at| heard.borrow_mut().push(at)));
            let areas: *mut AnyObject = msg_send![view, trackingAreas];
            let count: usize = msg_send![areas, count];
            assert_eq!(count, 1);
            let area: *mut AnyObject = msg_send![areas, objectAtIndex: 0usize];
            let options: usize = msg_send![area, options];
            assert_eq!(options, OPTIONS);
            let owner: *mut AnyObject = msg_send![area, owner];
            let event: *mut AnyObject = msg_send![objc2::class!(NSObject), new];
            let _: () = msg_send![owner, mouseExited: event];
            let _: () = msg_send![event, release];
            let _: () = msg_send![view, release];
        }
        assert_eq!(*told.borrow(), vec![None]);
    }
}
