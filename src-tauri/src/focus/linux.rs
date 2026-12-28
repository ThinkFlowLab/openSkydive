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
#[path = "linux/tests/transfer.rs"]
mod transfer_tests;

#[cfg(test)]
#[path = "linux/tests/wire.rs"]
mod wire;
