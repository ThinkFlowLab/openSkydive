use std::sync::Mutex;
use std::time::{Duration, Instant};

use x11rb::connection::Connection;
use x11rb::errors::{ReplyError, ReplyOrIdError};
use x11rb::protocol::xproto::{
    AtomEnum, ChangeWindowAttributesAux, ClientMessageEvent, ConnectionExt, EventMask, Window,
};
use x11rb::protocol::Event;
use x11rb::rust_connection::RustConnection;

use crate::doctor::{linux_session, LinuxSession};

type Owner = (Window, u32);
// A click can give the bar focus before the shell requests the previous window.
static LAST: Mutex<Option<Owner>> = Mutex::new(None);
const ASKED_BY_THE_PERSON: u32 = 2;

enum Focus {
    Between,
    Window(Option<Owner>),
}

#[derive(Default)]
struct Gap(Option<(Owner, Instant)>);

impl Gap {
    fn observe(&mut self, last: Option<Owner>, focus: Focus, now: Instant) -> Option<Owner> {
        match focus {
            Focus::Between => {
                if let Some(owner) = last {
                    self.0 = Some((owner, now));
                }
                None
            }
            Focus::Window(active) => {
                let pending = self
                    .0
                    .take()
                    .filter(|(_, since)| now.duration_since(*since) < Duration::from_millis(200));
                previous(last.or(pending.map(|entry| entry.0)), active)
            }
        }
    }
}

fn previous(last: Option<Owner>, active: Option<Owner>) -> Option<Owner> {
    match active {
        Some((_, pid)) if pid == std::process::id() => last,
        other => other,
    }
}

fn can_return(saved: Owner, pid: Option<u32>, hidden: bool, on: Option<u32>, shown: Option<u32>) -> bool {
    pid == Some(saved.1) && !hidden && (on == Some(u32::MAX) || (on.is_some() && on == shown))
}

fn from_bar(last: Option<Owner>, saved: Owner, active: Option<u32>) -> bool {
    last == Some(saved) && active == Some(std::process::id())
}

x11rb::atom_manager! {
    Atoms: AtomsCookie {
        _NET_ACTIVE_WINDOW, _NET_CURRENT_DESKTOP, _NET_WM_DESKTOP, _NET_WM_PID, _NET_WM_STATE, _NET_WM_STATE_HIDDEN,
    }
}

struct Screen {
    connection: RustConnection,
    root: Window,
    atoms: Atoms,
}

impl Screen {
    fn open() -> Result<Self, Box<dyn std::error::Error>> {
        let (connection, number) = x11rb::connect(None)?;
        let root = connection.setup().roots[number].root;
        let atoms = Atoms::new(&connection)?.reply()?;
        Ok(Self {
            connection,
            root,
            atoms,
        })
    }

    fn numbers(&self, window: Window, property: u32) -> Result<Vec<u32>, ReplyError> {
        let found = self
            .connection
            .get_property(false, window, property, AtomEnum::ANY, 0, 1024)?
            .reply()?;
        Ok(found.value32().map(Iterator::collect).unwrap_or_default())
    }

    fn pid(&self, window: Window) -> Result<Option<u32>, ReplyError> {
        Ok(self
            .numbers(window, self.atoms._NET_WM_PID)?
            .first()
            .copied()
            .filter(|pid| *pid != 0))
    }

    fn active(&self) -> Result<Focus, ReplyError> {
        match self.numbers(self.root, self.atoms._NET_ACTIVE_WINDOW)?.as_slice() {
            [0] => Ok(Focus::Between),
            &[window] => Ok(Focus::Window(self.pid(window)?.map(|pid| (window, pid)))),
            _ => Ok(Focus::Window(None)),
        }
    }

    fn watch(&self) -> Result<(), ReplyOrIdError> {
        let changes = ChangeWindowAttributesAux::new().event_mask(EventMask::PROPERTY_CHANGE);
        self.connection.change_window_attributes(self.root, &changes)?.check()?;
        let mut gap = Gap::default();
        loop {
            let active = self.active().unwrap_or_else(|error| {
                eprintln!("openSkydive: cannot read the active window: {error}");
                Focus::Window(None)
            });
            {
                let mut last = LAST.lock().unwrap();
                *last = gap.observe(*last, active, Instant::now());
            }
            loop {
                if self.focus_changed(self.connection.wait_for_event()?) {
                    break;
                }
            }
        }
    }

    fn focus_changed(&self, event: Event) -> bool {
        matches!(event, Event::PropertyNotify(change) if change.atom == self.atoms._NET_ACTIVE_WINDOW)
    }

    fn visible(&self, saved: Owner) -> Result<bool, ReplyError> {
        let window = saved.0;
        let state = self.numbers(window, self.atoms._NET_WM_STATE)?;
        let on = self.numbers(window, self.atoms._NET_WM_DESKTOP)?;
        let shown = self.numbers(self.root, self.atoms._NET_CURRENT_DESKTOP)?;
        let hidden = state.contains(&self.atoms._NET_WM_STATE_HIDDEN);
        Ok(can_return(
            saved,
            self.pid(window)?,
            hidden,
            on.first().copied(),
            shown.first().copied(),
        ))
    }

    fn activate(&self, saved: Owner) -> Result<bool, ReplyError> {
        if !self.visible(saved)? {
            return Ok(false);
        }
        let Focus::Window(current) = self.active()? else {
            return Ok(false);
        };
        if current == Some(saved) {
            return Ok(true);
        }
        if !from_bar(*LAST.lock().unwrap(), saved, current.map(|(_, pid)| pid)) {
            return Ok(false);
        }
        self.request_focus(saved.0)?;
        Ok(true)
    }

    fn request_focus(&self, window: Window) -> Result<(), ReplyError> {
        let request = ClientMessageEvent::new(
            32,
            window,
            self.atoms._NET_ACTIVE_WINDOW,
            [ASKED_BY_THE_PERSON, x11rb::CURRENT_TIME, 0, 0, 0],
        );
        let to_the_manager = EventMask::SUBSTRUCTURE_REDIRECT | EventMask::SUBSTRUCTURE_NOTIFY;
        self.connection
            .send_event(false, self.root, to_the_manager, request)?
            .check()
    }
}

fn on_x11() -> bool {
    let var = |name: &str| std::env::var(name).ok();
    let (session, wayland, display) = (var("XDG_SESSION_TYPE"), var("WAYLAND_DISPLAY"), var("DISPLAY"));
    matches!(
        linux_session(session.as_deref(), wayland.as_deref(), display.as_deref()),
        LinuxSession::X11
    )
}

fn keep_last() {
    let watched = Screen::open().and_then(|screen| Ok(screen.watch()?));
    *LAST.lock().unwrap() = None;
    if let Err(error) = watched {
        eprintln!("openSkydive: cannot tell which app has the keyboard: {error}");
    }
}

pub fn for_request(
    line: String,
    from_bar: Option<bool>,
    remote: bool,
    focused: impl FnOnce() -> bool,
    transfer: impl FnOnce() -> Option<Owner>,
) -> String {
    let Ok(mut command) = serde_json::from_str::<serde_json::Value>(&line) else {
        return line;
    };
    if from_bar == Some(true) && !remote && matches!(command["type"].as_str(), Some("start" | "follow_up")) {
        let target = if focused() { transfer() } else { None };
        command["x11_target"] = serde_json::json!(target);
    } else if command.get("x11_target").is_none() {
        return line;
    } else if let Some(fields) = command.as_object_mut() {
        fields.remove("x11_target");
    }
    command.to_string()
}

pub fn transfer() -> Option<Owner> {
    use super::FrontApp;
    let saved = System.frontmost()?;
    System.activate(saved).then_some(saved)
}

pub fn watch() {
    if on_x11() {
        std::thread::spawn(keep_last);
    }
}

#[derive(Clone, Copy)]
pub struct System;

impl super::FrontApp for System {
    type Handle = Owner;

    fn frontmost(&self) -> Option<Owner> {
        *LAST.lock().unwrap()
    }

    fn activate(&self, saved: Owner) -> bool {
        Screen::open()
            .and_then(|screen| Ok(screen.activate(saved)?))
            .inspect_err(|error| eprintln!("openSkydive: cannot return focus on X11: {error}"))
            .unwrap_or_default()
    }

    fn name(&self, _: Owner) -> Option<String> {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_persons_request_from_the_focused_bar_transfers_the_window() {
        for kind in ["start", "follow_up", "drive", "stop"] {
            for typed in [true, false] {
                for focused in [true, false] {
                    let before = serde_json::json!({"type":kind, "text":"paste", "x11_target":[1,2]});
                    let eligible = typed && matches!(kind, "start" | "follow_up");
                    let mut called = false;
                    let line = for_request(
                        before.to_string(),
                        Some(typed),
                        false,
                        || focused,
                        || {
                            called = true;
                            Some((7, 42))
                        },
                    );
                    let sent: serde_json::Value = serde_json::from_str(&line).unwrap();
                    assert_eq!(called, eligible && focused);
                    assert_eq!(sent.get("x11_target").is_some(), eligible);
                    assert_eq!(sent["x11_target"], serde_json::json!(called.then_some((7, 42))));
                    assert_eq!(sent["text"], "paste");
                }
            }
        }
        let start = r#"{"type":"start"}"#;
        for (marker, remote) in [(Some(true), true), (None, false)] {
            let line = for_request(start.into(), marker, remote, || panic!(), || panic!());
            assert_eq!(line, start);
        }
        let declined = for_request(start.into(), Some(true), false, || true, || None);
        assert!(declined.contains(r#""x11_target":null"#));
    }

    #[test]
    fn only_an_external_window_replaces_the_previous_one() {
        let saved = Some((43, 21));
        assert_eq!(previous(saved, Some((15, std::process::id()))), saved);
        let other = Some((15, std::process::id().wrapping_add(1)));
        assert_eq!(previous(saved, other), other);
        assert_eq!(previous(saved, None), None);
    }

    #[test]
    fn only_a_short_gap_before_the_bar_preserves_the_last_app() {
        let start = std::time::Instant::now();
        let own = Some((15, std::process::id()));
        let saved = Some((42, 17));
        for (elapsed, expected) in [(0, saved), (199, saved), (200, None), (320, None)] {
            let mut gap = Gap::default();
            let at = start + std::time::Duration::from_millis(elapsed);
            assert_eq!(gap.observe(saved, Focus::Between, start), None);
            assert_eq!(gap.observe(None, Focus::Between, at), None);
            assert_eq!(gap.observe(None, Focus::Window(own), at), expected);
        }
        for other in [None, Some((31, std::process::id().wrapping_add(1)))] {
            let mut gap = Gap::default();
            gap.observe(saved, Focus::Between, start);
            assert_eq!(gap.observe(None, Focus::Window(other), start), other);
            assert_eq!(gap.observe(other, Focus::Window(own), start), other);
        }
    }

    #[test]
    fn only_a_visible_window_of_the_remembered_process_can_return() {
        let saved = (42, 17);
        for (on, shown, here) in [
            (Some(0), Some(0), true),
            (Some(1), Some(0), false),
            (Some(u32::MAX), Some(3), true),
            (None, Some(3), false),
            (None, None, false),
            (Some(1), None, false),
        ] {
            for pid in [Some(17), Some(29), None] {
                for hidden in [true, false] {
                    assert_eq!(
                        can_return(saved, pid, hidden, on, shown),
                        here && pid == Some(17) && !hidden
                    );
                }
            }
        }
    }

    #[test]
    fn the_bar_cannot_restore_an_outdated_window_or_interrupt_another_app() {
        let saved = (42, 17);
        assert!(from_bar(Some(saved), saved, Some(std::process::id())));
        assert!(!from_bar(None, saved, Some(std::process::id())));
        assert!(!from_bar(Some((43, 17)), saved, Some(std::process::id())));
        assert!(!from_bar(Some(saved), saved, Some(17)));
        assert!(!from_bar(Some(saved), saved, None));
    }
}

#[cfg(test)]
#[path = "linux/tests/wire.rs"]
mod wire;
