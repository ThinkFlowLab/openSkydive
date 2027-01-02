//! Tauri wiring: windows, tray, global shortcuts and the commands the web views call.
//! Decisions live in the tested modules; this file only connects them to the OS.

use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::Deserialize;
use tauri::menu::{Menu, MenuBuilder, MenuItem, MenuItemBuilder};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, PhysicalPosition, PhysicalSize, RunEvent, WebviewUrl,
    WebviewWindow, WebviewWindowBuilder, Window, WindowEvent,
};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

use crate::agent::{bridge_dir, Agent};
use crate::backend::{Invocation, PRIVATE_APP};
use crate::bar_spot::SpotFile;
use crate::callers::{self, Callers};
use crate::chatgpt::{self, Entries, Plan};
use crate::esc_esc::EscEsc;
use crate::live_task::LiveTask;
use crate::focus::{system_focus, SystemFocus};
use crate::doctor::Options;
use crate::said::Said;
use crate::hands::{self, Hands, Received};
use crate::history::{History, HistoryEntry};
use crate::key_hold::{self, EscapeOwner, KeyLine};
use crate::keys::{self, key_variable, KeyVault, ServerVault, SystemVault};
use crate::layout::{
    area_of, bar_origin, bar_room_in_css, clamp_size, dragged, first_stop, mascot_area,
    mascot_origin, mascot_shows, chip_placement, moved_to, size_in_logical, spot_of, spot_origin, Area, Chip, Drag,
    MascotAway, Placement, Spot, ToldRoom,
};
use crate::login_env;
use crate::login_item;
use crate::native_text::{native_text, NativeText};
use crate::notes::{self, AppNotes, NotesFile};
use crate::one_copy::{self, Ask, Asks, Running, Start};
use crate::overlay_window;
#[cfg(target_os = "linux")]
use crate::page_zoom::follow_page_zoom;
use crate::page_zoom::page_zoom;
use crate::permissions::{self, Permissions};
use crate::providers::{required_variable, ADDRESS_VARIABLE, PROVIDERS};
use crate::remembered::KEYCHAIN;
use crate::remote::{self, BarInbox, RemoteAction, RemoteHub, Reply};
use crate::ring::{self, Marks, Ring};
use crate::running_apps;
use crate::settings::{FileStore, InForce, OverlayMode, QwenWorkspace, Settings, SettingsStore, UiLanguage, VoicePictures, VoiceSource};
use crate::shortcuts::{self, KeyTrouble, Platform};
use crate::install::{self, Installer, Install};
use crate::update::{self, CheckError, Curl, LastCheck, Os, Update, Version, Wake};
use crate::voice_setup;

const BAR: &str = "bar";
const INK: &str = "ink";
const CHIP: &str = "chip";
const SETTINGS: &str = "settings";
const MASCOT: &str = "mascot";
const HIDE_MASCOT: &str = "hide-mascot";
const WELCOME: &str = "welcome";
const ESCAPE: &str = "Escape";

struct Core {
    agent: Arc<Agent>,
    /// Commands for the bridge, handed to one worker thread so the UI never waits and order is kept.
    commands: Mutex<mpsc::Sender<String>>,
    /// Whether a task runs, so Esc should be held as a global shortcut.
    escape_on: AtomicBool,
    /// Whether the bar's confirmation-level sheet is open, so Esc closes it instead of arming the stop shortcut.
    confirm_sheet_open: AtomicBool,
    /// What the bar last said with `set_voice_busy`.
    voice_busy: AtomicBool,
    /// Whether a step of the agent is pressing keys, so Esc is let go until it is over.
    agent_keys: AtomicBool,
    /// Whether an area agreement holds Esc as its stop key.
    hands_esc: AtomicBool,
    mascot_away: Mutex<MascotAway>,
    /// The area agreement, while the bar lets the agent's clicks through. Used on the main thread only.
    hands: Mutex<Hands>,
    store: FileStore,
    live: Mutex<LiveTask>,
    /// `catch_up` brings an edit of the file by hand into force.
    in_force: InForce,
    history: History,
    notes: NotesFile,
    focus: Mutex<SystemFocus>,
    esc: Mutex<EscEsc>,
    /// Shortcut id to action name.
    bound: Mutex<HashMap<u32, String>>,
    key_trouble: Mutex<KeyTrouble>,
    /// Present while other agents may connect (Settings → Privacy and safety).
    remote: Mutex<Option<RemoteHub>>,
    /// The ChatGPT sign-in, whose tokens the bridge asks for.
    plan: Arc<Plan>,
    /// The client whose run_task or begin is waiting for the overlay to start it.
    /// Another agent's request to start a task, while the overlay has yet to take it up, and how long that agent waits
    /// for the task.
    pending_remote: remote::Waiting<(Reply, Duration)>,
    /// Another agent's request to set the mode, while the overlay has yet to answer it.
    pending_mode: remote::Waiting<Reply>,
    /// The agent the running task is tied to.
    callers: Mutex<Callers>,
    /// Other agents' requests for the bar's page, held until the page listens for them.
    bar_inbox: Mutex<BarInbox>,
    /// Step id to the client that sent the step, until the bridge answers it.
    pending_steps: Mutex<HashMap<String, Reply>>,
    mcp_file: PathBuf,
    timers_file: String,
    /// Where the bar was last put and the scale of that screen, so an unchanged size never touches the window.
    placed: Mutex<Option<(Placement, f64)>>,
    told_room: Mutex<ToldRoom>,
    /// The size the bar's page last asked for, in its CSS pixels.
    asked: Mutex<Option<(f64, f64)>>,
    /// Where the person dragged the bar; none puts it in its default place.
    spot: Mutex<Option<Spot>>,
    /// The current drag, while one is under way.
    drag_from: Mutex<Option<Drag>>,
    spot_file: SpotFile,
    /// Where the person dragged the mascot; none puts it in the corner.
    mascot_spot: Mutex<Option<Spot>>,
    mascot_drag_from: Mutex<Option<Drag>>,
    mascot_spot_file: SpotFile,
    /// The newer release the last check found, for the tray and Settings.
    update: Mutex<Option<Update>>,
    last_check: Mutex<LastCheck>,
    installer: Installer,
    /// An update that was downloaded and waits for another click.
    ready_update: Mutex<Option<install::Package>>,
    /// Wakes the update watcher early: its switch in Settings changed, or a click asks for a check.
    update_nudge: mpsc::Sender<Wake>,
    /// The edge ring and whether the guide ink is up, as last asked by the overlay. Used on the main thread only.
    marks: Mutex<Marks>,
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

/// Milliseconds since the app's first call, on a clock that setting the time cannot move.
fn clock_ms() -> u64 {
    static START: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();
    START.get_or_init(Instant::now).elapsed().as_millis() as u64
}

/// The overlay stays out of screenshots, so the agent never sees itself; a recording
/// made for development (scripts/record-overlay.sh) turns that off.
fn hidden_from_capture() -> bool {
    std::env::var_os("OPENSKYDIVE_RECORDING").is_none()
}

/// True when the scripted demo agent runs instead of a model (scripts/start.sh --demo).
fn demo_from_env() -> bool {
    std::env::var("OPENSKYDIVE_FAKE").is_ok_and(|v| v == "1")
}

fn background_input(settings: &Settings, env_fake: bool) -> bool {
    settings.background_input && !env_fake && !settings.model.is_demo()
}

/// Give the task and the tool availability probe the same policy, including an explicit off value.
pub(crate) fn background_input_env(windows: bool, enabled: bool) -> Option<(String, String)> {
    let value = if enabled { "1" } else { "0" };
    windows.then(|| ("OPENSKYDIVE_BACKGROUND_INPUT".into(), value.into()))
}

/// How to start the bridge for `settings`, before any key is added. Choosing the Demo model
/// starts the scripted agent (`--fake`), as `scripts/start.sh --demo` does: no model, no
/// network and no clicks, so no key is looked up for it.
fn invocation_for(settings: &Settings, dir: &std::path::Path, env_fake: bool, windows: bool) -> Invocation {
    let fake = env_fake || settings.model.is_demo();
    let mut invocation = Invocation::bridge(dir, fake, windows);
    invocation.env.extend(settings.model.env());
    if !settings.confirm_risky {
        invocation.args.push("--no-confirm".into());
    }
    if settings.confirm_all {
        invocation.args.push("--confirm-all".into());
    }
    if let Some(app) = settings.shared_app() {
        invocation.args.extend([PRIVATE_APP.into(), app.into()]);
    }
    let pause = if settings.pause_on_input { "1" } else { "0" };
    invocation.env.push(("OPENSKYDIVE_PAUSE_ON_INPUT".into(), pause.into()));
    invocation
        .env
        .extend(background_input_env(windows, background_input(settings, env_fake)));
    invocation.env.push(crate::brain::choice_env(settings));
    invocation.env.push(("PYTHONUNBUFFERED".into(), "1".into()));
    // Over what the bridge would inherit from the app, whatever runs the tasks. `bridge_invocation` adds the key that is
    // for the server in use after it, and the later value counts.
    invocation.env.push((keys::SERVER_KEY.into(), String::new()));
    invocation
}

fn configured_task_key(settings: &Settings) -> Option<&'static str> {
    if settings.brain().is_some() {
        return None;
    }
    key_variable(&settings.model.provider)
}

fn schedule_path(data: &std::path::Path) -> Option<String> {
    std::path::absolute(data.join("timers.json")).ok()?.into_os_string().into_string().ok()
}

fn desktop_environment(invocation: &mut Invocation, timers: &str) {
    invocation.env.push(("OPENSKYDIVE_BAR".into(), "1".into()));
    invocation.env.push(("OPENSKYDIVE_TIMERS_FILE".into(), timers.into()));
}

fn bridge_invocation(app: &AppHandle) -> Invocation {
    let settings = app.state::<Core>().in_force.get();
    let dir = bridge_dir(app.path().resource_dir().ok());
    let mut invocation = invocation_for(&settings, &dir, demo_from_env(), cfg!(windows));
    let task_key = configured_task_key(&settings);
    // A separate voice provider only needs a Keychain lookup on an explicit preview launch.
    let preview = std::env::var("OPENSKYDIVE_GPT_LIVE").as_deref() == Ok("1")
        && !invocation.args.iter().any(|arg| arg == "--fake")
        && task_key != Some("OPENAI_API_KEY");
    // A task needs them now.
    task_key.into_iter().chain(settings.brain().into_iter().flat_map(|brain| brain.needs()).copied()).for_each(|name| KEYCHAIN.ask_again(name));
    for name in task_key.into_iter().chain(preview.then_some("OPENAI_API_KEY")) {
        invocation.env.extend(server_vault(&settings, None).given(name));
    }
    desktop_environment(&mut invocation, &app.state::<Core>().timers_file);
    invocation.env.extend(settings.address_env(&login_env::lookup));
    invocation.env.extend(crate::brain::credentials(&settings, &key_lookup(&login_env::lookup, &SystemVault)));
    invocation.env.extend(voice_setup::credentials(&settings, &login_env::lookup, &SystemVault));
    invocation
}

/// Starts the bridge ahead of the first command, off the main thread: finding the key may ask the login shell.
// ponytail: after a settings change during a task, the new bridge starts with the next command, not at the task's end
fn start_bridge(app: &AppHandle) {
    let app = app.clone();
    std::thread::spawn(move || {
        let core = app.state::<Core>();
        let settings = core.in_force.get();
        core.agent.start(|invocation| has_what_it_needs(&settings, invocation));
    });
}

/// Whether the bridge gets the key, or the server's address, its agent needs. One started without it would keep
/// failing after the key can be read, such as once the keychain is unlocked.
fn has_what_it_needs(settings: &Settings, invocation: &Invocation) -> bool {
    let given = |needed: &str| invocation.env.iter().any(|(name, _)| name == needed);
    match settings.brain() {
        _ if settings.model.is_demo() => true,
        Some(brain) => brain.needs().iter().all(|needed| given(needed)),
        None => required_variable(&settings.model.provider).is_none_or(given),
    }
}

/// The system keychain as the custom server at `address` sees it, or the one in use (`Settings::server_address`).
fn server_vault<'a>(settings: &'a Settings, address: Option<&'a str>) -> ServerVault<'a> {
    ServerVault { vault: &SystemVault, settings, shell: &login_env::lookup, address }
}

/// Finds a variable as a model's key is found: the environment, the login shell, then the keychain.
fn key_lookup<'a>(
    shell: &'a dyn Fn(&str) -> Option<String>,
    vault: &'a dyn KeyVault,
) -> impl Fn(&str) -> Option<String> + 'a {
    move |name| keys::find_key(name, shell, vault)
}

fn window(app: &AppHandle, label: &str) -> Option<WebviewWindow> {
    app.get_webview_window(label)
}

/// A monitor's work area in logical pixels. On macOS and Linux those are the desktop's coordinates too; on Windows the
/// desktop counts in physical pixels.
pub(crate) fn logical_work_area(monitor: &tauri::Monitor) -> Area {
    let scale = monitor.scale_factor();
    let rect = monitor.work_area();
    Area {
        x: rect.position.x as f64 / scale,
        y: rect.position.y as f64 / scale,
        w: rect.size.width as f64 / scale,
        h: rect.size.height as f64 / scale,
        scale: desktop_scale(scale),
    }
}

/// The desktop's units in a logical pixel of a screen or window with this scale factor.
fn desktop_scale(scale: f64) -> f64 {
    if cfg!(windows) {
        scale
    } else {
        1.0
    }
}

fn work_area(win: &WebviewWindow) -> Option<(Area, f64)> {
    let monitor = win
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| win.primary_monitor().ok().flatten())?;
    Some((logical_work_area(&monitor), monitor.scale_factor()))
}

fn work_areas(win: &WebviewWindow) -> Vec<Area> {
    win.available_monitors()
        .map(|monitors| monitors.iter().map(logical_work_area).collect())
        .unwrap_or_default()
}

fn cover_screen(win: &Window) {
    if let Some(monitor) = win.primary_monitor().ok().flatten() {
        let _ = win.set_position(*monitor.position());
        let _ = win.set_size(*monitor.size());
    }
}

// ---- commands -------------------------------------------------------------

#[tauri::command]
fn send_command(app: AppHandle, core: tauri::State<'_, Core>, line: String, from_bar: Option<bool>) {
    // Only the core answers an area agreement, and a new instruction ends one. A task another agent asked for is
    // started by the overlay while that agent's request waits, and gets no agreement. It is that agent's task only
    // when the overlay's start names the waiting request's id, and the person's when it names none. A start that
    // names a request no longer waited for is neither: it is not made, and the overlay hears so.
    let retried = remote::take_field(line.clone(), "retry_of").1.is_some();
    let Some(line) = line_from_page(line, core.in_force.is_private(&core.store.load()), &core.history) else { return };
    if line.contains("set_live_voice") {
        if let Ok(value) = serde_json::from_str::<serde_json::Value>(&line) {
            if value["type"] == "set_live_voice" {
                if value["on"] == true {
                    core.agent.duplex.request();
                } else {
                    core.agent.duplex.stop();
                }
            }
        }
    }
    let (line, asked) = remote::without_request(line);
    let reply = match remote::asker(&line, asked.as_deref(), &core.pending_remote, Instant::now()) {
        remote::Asker::Person => None,
        remote::Asker::Agent(reply) => Some(reply),
        remote::Asker::Lapsed(to_overlay) => {
            eprintln!("openSkydive: did not start another agent's task: its request was no longer waited for");
            let _ = app.emit_to(BAR, "agent-event", to_overlay);
            return;
        }
    };
    let taken = callers::from_webview(line, move || reply, &core.callers, &core.live, clock_ms(), &hands_on_main(&app));
    let Some(command) = taken else {
        eprintln!("openSkydive: dropped a line that the overlay's page may not send, or a stop already sent, from the overlay's page");
        return;
    };
    // A task another agent started is followed in full by remote clients; one the person started or continued
    // here is theirs, and remote clients learn only where it stands.
    if let Some(task) = remote::task_taken_up(&command.line) {
        if let Some(hub) = core.remote.lock().unwrap().as_ref() {
            hub.started(&task, command.remote.is_some());
        }
    }
    let settings = core.store.load();
    let language = crate::language::for_request(command.remote.is_some(), settings.language);
    let interface = command.remote.is_none().then(|| crate::language::shown(settings.ui_language));
    let line = crate::language::with_language(with_app_notes(&core, command.line), language, interface);
    let line = remote::with_by_user(line, command.remote.is_none() && !retried);
    #[cfg(not(target_os = "linux"))]
    let _ = from_bar;
    #[cfg(target_os = "linux")]
    let line = crate::focus::linux::for_request(
        line,
        from_bar,
        command.remote.is_some(),
        || bar_focused(&app),
        crate::focus::linux::transfer,
    );
    let accepted = command.remote.as_ref().map(|(task, _)| remote::accepted(task, &line));
    let _ = core.commands.lock().unwrap().send(line);
    if let (Some((task, (reply, stays))), Some(accepted)) = (command.remote, accepted) {
        reply.send(&accepted);
        core.callers.lock().unwrap().began(&task, reply.caller, stays, Instant::now());
        end_left_task(&core); // the agent may be gone by now
    }
}

/// Hands on what other agents ask for, but for their leaving, which ends the task of the one that left.
fn with_callers<F>(app: &AppHandle, next: F) -> impl Fn(RemoteAction, Reply) + Send + Sync
where
    F: Fn(RemoteAction, Reply) + Send + Sync,
{
    let app = app.clone();
    move |action, reply| {
        if let Some(action) = callers::note_leaving(action, &reply, || end_left_task(&app.state::<Core>())) {
            next(action, reply);
        }
    }
}

fn end_left_task(core: &Core) {
    let mut callers = core.callers.lock().unwrap();
    let stop = callers.ending(&mut core.live.lock().unwrap(), Instant::now(), clock_ms());
    if let Some(stop) = stop {
        let _ = core.commands.lock().unwrap().send(stop);
    }
}

/// The overlay did not take up another agent's task (it was still showing one): that agent hears so now.
#[tauri::command]
fn remote_declined(core: tauri::State<'_, Core>, request: String) {
    if let Some((reply, _)) = core.pending_remote.take(&request, Instant::now()) {
        reply.send(&remote::rejected(remote::NOT_TAKEN));
    }
}

/// The overlay took the mode another agent asked for, or says why it keeps its own: that agent hears so now.
#[tauri::command]
fn remote_mode_answered(core: tauri::State<'_, Core>, request: String, refusal: Option<String>) {
    if let Some(reply) = core.pending_mode.take(&request, Instant::now()) {
        reply.send(&remote::mode_answer(refusal.as_deref()));
    }
}

/// A line from the overlay's page that may go on to the bridge. History learns of a task it starts, and whether Private
/// mode is on as it does.
fn line_from_page(line: String, private_mode: bool, history: &History) -> Option<String> {
    if !voice_line_allowed(&line, private_mode) {
        eprintln!("openSkydive: dropped a cloud voice line from the overlay's page");
        return None;
    }
    let (line, retried) = remote::take_field(line, "retry_of");
    history.begun(&line, private_mode, retried.as_deref());
    Some(line)
}

/// Whether a line from the overlay's page may go to the bridge as far as cloud voice goes: Private mode is the core's
/// to tell (`private_mode`, never from the page), and cloud voice cannot be turned on while it is chosen.
fn voice_line_allowed(line: &str, private_mode: bool) -> bool {
    use serde_json::Value;
    let Ok(Value::Object(command)) = serde_json::from_str::<Value>(line) else {
        return false; // never accept multiple commands packed into one line
    };
    match command.get("type").and_then(Value::as_str) {
        Some("private_mode" | "voice_pcm" | "voice_device_reopens" | "voice_device_failed") => false,
        Some("set_live_voice") => !private_mode || command.get("on") == Some(&Value::Bool(false)),
        _ => true,
    }
}

/// A request line with the person's app notes for the bridge; without them when the notes file cannot be read.
fn with_app_notes(core: &Core, line: String) -> String {
    let front_app = || {
        // The main thread also takes this lock, and the system may be slow to name an app.
        let focus = *core.focus.lock().unwrap();
        focus.previous_name()
    };
    match notes::line_for_bridge(&line, &core.notes, front_app) {
        Ok(with_notes) => with_notes,
        Err(error) => {
            eprintln!("openSkydive: {error}");
            line
        }
    }
}

/// The work area the bar goes to.
fn bar_area(bar: &WebviewWindow, spot: Option<Spot>) -> Option<Area> {
    spot.and_then(|spot| area_of(spot, &work_areas(bar)))
        .or_else(|| work_area(bar).map(|(area, _)| area))
}

/// Tells the bar's page how much room its screen has, when that changed: the window is cut to it.
fn tell_room(app: &AppHandle) {
    let Some(bar) = window(app, BAR) else { return };
    let core = app.state::<Core>();
    let Some(room) = bar_area(&bar, *core.spot.lock().unwrap()) else {
        return;
    };
    let room = bar_room_in_css(room, page_zoom());
    let news = core.told_room.lock().unwrap().news(room);
    if let Some(room) = news {
        let _ = app.emit_to(BAR, "bar-room", room);
    }
}

/// Sizes and places the bar from the page's CSS pixels; returns the most room it has there in CSS pixels.
#[tauri::command]
fn place_bar(app: AppHandle, width: f64, height: f64) -> Option<(f64, f64)> {
    let bar = window(&app, BAR)?;
    let core = app.state::<Core>();
    let spot = *core.spot.lock().unwrap();
    let area = bar_area(&bar, spot)?;
    *core.asked.lock().unwrap() = Some((width, height));
    let (width, height) = size_in_logical(width, height, page_zoom());
    let (w, h) = clamp_size(area, width, height);
    let (x, y) = spot.map_or_else(|| bar_origin(area, w), |spot| spot_origin(spot, area, w, h));
    move_bar(&bar, &core, (x, y, w, h), area);
    let room = bar_room_in_css(area, page_zoom());
    core.told_room.lock().unwrap().news(room); // the page reads it from this answer
    Some(room)
}

/// Names the button under the pointer in a small window beside the bar, whose own window ends at its edge.
#[tauri::command]
fn show_chip(app: AppHandle, chip: Chip) -> Result<(), String> {
    let (Some(bar), Some(window)) = (window(&app, BAR), app.get_window(CHIP)) else { return Ok(()) };
    let core = app.state::<Core>();
    let placed = *core.placed.lock().unwrap();
    let area = bar_area(&bar, *core.spot.lock().unwrap());
    let (Some((at, _)), Some(area)) = (placed, area) else { return Ok(()) };
    let (x, y, w, h) = chip_placement(at, &chip, area);
    app.emit_to(CHIP, "chip", chip.text).map_err(|e| e.to_string())?;
    window.set_size(LogicalSize::new(w, h)).map_err(|e| e.to_string())?;
    window.set_position(desktop_position(area, x, y)).map_err(|e| e.to_string())?;
    overlay_window::show_passing_clicks(&window).map_err(|e| e.to_string())
}

#[tauri::command]
fn hide_chip(app: AppHandle) {
    if let Some(chip) = app.get_window(CHIP) {
        let _ = chip.hide();
    }
}

fn move_bar(bar: &WebviewWindow, core: &Core, next: Placement, area: Area) {
    let mut last = core.placed.lock().unwrap();
    let Some(moved) = moved_to(*last, next, area) else { return };
    *last = Some(moved);
    hide_chip(bar.app_handle().clone()); // it names a button that is elsewhere now
    let (x, y, w, h) = next;
    if std::env::var_os("OPENSKYDIVE_TRACE_LAYOUT").is_some() {
        eprintln!("openSkydive layout: place_bar {w}x{h} at {x},{y}");
    }
    let window_scale = bar.scale_factor().map_or(area.scale, desktop_scale);
    if let Some((x, y)) = first_stop(area, window_scale) {
        let _ = bar.set_position(desktop_position(area, x, y));
    }
    let _ = bar.set_size(LogicalSize::new(w, h));
    let _ = bar.set_position(desktop_position(area, x, y));
}

/// Where a window goes for a point of `area`. Tauri turns a logical position into pixels by the scale of the screen the
/// window comes from, so on Windows it gets physical ones.
pub(crate) fn desktop_position(area: Area, x: f64, y: f64) -> tauri::Position {
    let (x, y) = area.on_desktop(x, y);
    if cfg!(windows) {
        PhysicalPosition::new(x, y).into()
    } else {
        LogicalPosition::new(x, y).into()
    }
}

/// The pointer in the desktop's coordinates, where the system tells.
fn pointer(app: &AppHandle) -> Option<(f64, f64)> {
    app.cursor_position().ok().map(|at| (at.x, at.y))
}

#[tauri::command]
fn begin_bar_drag(app: AppHandle, core: tauri::State<'_, Core>) {
    let placed = *core.placed.lock().unwrap();
    let drag = placed.map(|(at, scale)| Drag { from: spot_of(at, scale), pointer: pointer(&app) });
    *core.drag_from.lock().unwrap() = drag;
}

/// Moves the bar by the pointer's offset from where the drag began.
#[tauri::command]
fn drag_bar(app: AppHandle, dx: f64, dy: f64) {
    let Some(bar) = window(&app, BAR) else { return };
    let core = app.state::<Core>();
    let drag = *core.drag_from.lock().unwrap();
    let placed = *core.placed.lock().unwrap();
    let (Some(drag), Some(((_, _, w, h), _))) = (drag, placed) else {
        return;
    };
    let areas = work_areas(&bar);
    // WebKitGTK's screen coordinates are already desktop pixels at 1.3 text scaling; no CSS conversion is needed.
    let (dx, dy) = drag.travelled((dx, dy), pointer(&app), &areas);
    let spot = dragged(drag.from, dx, dy, &areas, w, h);
    *core.spot.lock().unwrap() = Some(spot);
    if let Some(area) = area_of(spot, &areas) {
        let (x, y) = spot_origin(spot, area, w, h);
        move_bar(&bar, &core, (x, y, w, h), area);
    }
}

#[tauri::command]
fn end_bar_drag(core: tauri::State<'_, Core>) {
    if core.drag_from.lock().unwrap().take().is_none() {
        return;
    }
    save_spot(&core.spot_file, &core.spot);
}

/// Sends the bar back to its default place, now and after a restart.
#[tauri::command]
fn reset_bar_spot(app: AppHandle) {
    let core = app.state::<Core>();
    *core.spot.lock().unwrap() = None;
    save_spot(&core.spot_file, &core.spot);
    place_again(&app);
}

/// Places the bar again at the size its page last asked for, after something else changed where it goes.
fn place_again(app: &AppHandle) {
    let asked = *app.state::<Core>().asked.lock().unwrap();
    if let Some((width, height)) = asked {
        place_bar(app.clone(), width, height);
    }
}

fn save_spot(file: &SpotFile, spot: &Mutex<Option<Spot>>) {
    let spot = *spot.lock().unwrap();
    if let Err(error) = file.save(spot) {
        eprintln!("openSkydive: could not save where a window was dragged: {error}");
    }
}

fn saved_spot(file: &SpotFile) -> Option<Spot> {
    file.load().unwrap_or_else(|error| {
        eprintln!("openSkydive: ignoring a saved window spot: {error}");
        None
    })
}

#[tauri::command]
fn show_bar(app: AppHandle) {
    tell_room(&app); // the screens may have changed while it was hidden
    if let Some(bar) = window(&app, BAR) {
        let _ = overlay_window::show(&bar.as_ref().window());
    }
}

/// The bar's page listens for other agents' requests: those held for it go now, and the rest as they come. A start
/// held too long is turned down, not sent: its client stopped waiting. One still waited for is checked again, as on
/// its arrival: the app may have become busy, or Private mode been turned on, while it was held.
#[tauri::command]
fn bar_listening(app: AppHandle, core: tauri::State<'_, Core>) {
    show_live_task(&app, &core);
    let now = Instant::now();
    let mut inbox = core.bar_inbox.lock().unwrap();
    let (fresh, old) = inbox.listening(now);
    turn_down(&core, old);
    for held in fresh {
        if let Some(id) = &held.start {
            let settings = core.in_force.get();
            if let Some(line) = remote::rejection(core.agent.refuses_tasks(), settings.shared_app()) {
                if let Some((reply, _)) = core.pending_remote.take(id, now) {
                    reply.send(&line);
                }
                continue;
            }
        }
        let _ = app.emit_to(BAR, "remote", held.request);
    }
    if inbox.open_was_asked() {
        let _ = app.emit_to(BAR, "open-bar", ());
    }
}

/// What the page before this one would have sent as it went away.
const VOICE_OFF_WITH_PAGE: &str = r#"{"dir":"command","type":"set_live_voice","on":false,"why":"closing"}"#;

/// A page loaded in the middle of a task gets that task, before any event that follows, and Esc is held as that needs:
/// the page before it may have left it held for a task that is over. With no task the bar is closed, and Cloud voice goes
/// off: it never listens unseen.
fn show_live_task(app: &AppHandle, core: &Core) {
    core.escape_on.store(core.live.lock().unwrap().runs(), Ordering::SeqCst);
    sync_escape(app);
    let handle = app.clone();
    // From its own thread the task joins the queue that the bridge's lines go through. Sent from the main thread it would
    // pass the lines that wait there, and the page would get those steps twice.
    std::thread::spawn(move || {
        let core = handle.state::<Core>();
        let live = core.live.lock().unwrap();
        if let Some(task) = live.picked_up(clock_ms()) {
            let _ = handle.emit_to(BAR, "live-task", task);
        } else if live.listens_unseen() {
            core.agent.duplex.stop();
            let _ = core.commands.lock().unwrap().send(VOICE_OFF_WITH_PAGE.to_string());
        }
    });
}

/// Turns down the starts with these ids that still wait: the overlay will not see them.
fn turn_down(core: &Core, starts: Vec<String>) {
    for id in starts {
        if let Some((reply, _)) = core.pending_remote.take(&id, Instant::now()) {
            reply.send(&remote::rejected(remote::NOT_TAKEN));
        }
    }
}

/// Opens the bar for the person who started the app again, as its shortcut does. An open bar stays open.
fn open_bar(app: &AppHandle) {
    let core = app.state::<Core>();
    // Sent while the lock is held, so the page cannot begin to listen in between.
    let mut inbox = core.bar_inbox.lock().unwrap();
    if inbox.open() {
        let _ = app.emit_to(BAR, "open-bar", ());
    } else {
        show_bar_for_held_request(app);
    }
}

/// A request is held because the bar's page has not run yet. On Linux it runs only once the window is first
/// shown: show it now, as the page itself would for the request (`show_bar`, no focus), so the page runs and takes the
/// request. Elsewhere a hidden window's page runs anyway and shows the bar itself.
fn show_bar_for_held_request(app: &AppHandle) {
    if !cfg!(target_os = "linux") {
        return;
    }
    match window(app, BAR) {
        Some(bar) => {
            if let Err(error) = overlay_window::show(&bar.as_ref().window()) {
                eprintln!("openSkydive: could not show the bar for a request: {error}");
            }
        }
        None => eprintln!("openSkydive: no bar window for a request"),
    }
}

#[tauri::command]
fn hide_bar(app: AppHandle) {
    if let Some(bar) = window(&app, BAR) {
        let _ = bar.hide();
    }
    hide_chip(app);
}

#[tauri::command]
fn take_focus(app: AppHandle, core: tauri::State<'_, Core>) {
    catch_up(&app, &core);
    core.focus.lock().unwrap().remember();
    if let Some(bar) = window(&app, BAR) {
        let _ = overlay_window::show_with_keyboard(&bar.as_ref().window());
    }
}

#[cfg(target_os = "linux")]
fn bar_focused(app: &AppHandle) -> bool {
    window(app, BAR).and_then(|bar| bar.is_focused().ok()).unwrap_or_default()
}

#[tauri::command]
fn return_focus(app: AppHandle, core: tauri::State<'_, Core>) {
    #[cfg(target_os = "linux")]
    if bar_focused(&app) {
        restore_focus(&core);
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = app;
        restore_focus(&core);
    }
}

fn restore_focus(core: &Core) {
    if !core.focus.lock().unwrap().restore() {
        eprintln!("openSkydive: the system did not give the keyboard back to the app you were in");
    }
}

#[tauri::command]
fn set_escape(app: AppHandle, on: bool) {
    let core = app.state::<Core>();
    core.escape_on.store(on, Ordering::SeqCst);
    if on {
        core.esc.lock().unwrap().reset();
    }
    sync_escape(&app);
}

#[tauri::command]
fn set_confirm_sheet_open(core: tauri::State<'_, Core>, open: bool) {
    core.confirm_sheet_open.store(open, Ordering::SeqCst);
}

/// Whether Esc should be held: for an area agreement always, for a running task unless a step presses keys.
fn esc_wanted(core: &Core) -> bool {
    key_hold::esc_wanted(
        core.escape_on.load(Ordering::SeqCst),
        core.hands_esc.load(Ordering::SeqCst),
        core.agent_keys.load(Ordering::SeqCst),
    )
}

/// Holds Esc or lets it go, as the task and the agent's current step need.
fn sync_escape(app: &AppHandle) {
    if esc_wanted(&app.state::<Core>()) {
        register_escape(app);
    } else if let Ok(shortcut) = ESCAPE.parse::<Shortcut>() {
        let _ = app.global_shortcut().unregister(shortcut);
    }
}

/// The bar window and the Esc shortcut, as the area agreement uses them.
struct HandsHost<'a>(&'a AppHandle);

impl hands::Host for HandsHost<'_> {
    fn hold_esc(&mut self) -> Result<(), String> {
        let core = self.0.state::<Core>();
        if core.agent_keys.load(Ordering::SeqCst) {
            return Err("a step is pressing keys".into());
        }
        let shortcut = ESCAPE.parse::<Shortcut>().map_err(|e| e.to_string())?;
        let registry = self.0.global_shortcut();
        if !registry.is_registered(shortcut) {
            registry.register(shortcut).map_err(|e| e.to_string())?;
        }
        note_key_trouble(self.0, |trouble| trouble.stop = false); // it may stay held for the task afterwards
        core.bound.lock().unwrap().insert(shortcut.id(), "escape".into());
        core.hands_esc.store(true, Ordering::SeqCst);
        Ok(())
    }

    fn release_esc(&mut self) -> Result<(), String> {
        let core = self.0.state::<Core>();
        core.hands_esc.store(false, Ordering::SeqCst);
        if esc_wanted(&core) {
            return Ok(());
        }
        let shortcut = ESCAPE.parse::<Shortcut>().map_err(|e| e.to_string())?;
        let registry = self.0.global_shortcut();
        if registry.is_registered(shortcut) {
            registry.unregister(shortcut).map_err(|e| e.to_string())?;
        }
        Ok(())
    }

    fn show(&mut self, line: &str) -> Result<(), String> {
        self.0.emit_to(BAR, "agent-event", line).map_err(|e| e.to_string())
    }

    // ponytail: Tauri only queues this for the event loop, so an error here means the queue is gone; on Windows and
    // Linux the call has not been tried on a real window.
    fn click_through(&mut self, on: bool) -> Result<(), String> {
        self.step_through(on)?;
        let app = self.0;
        app.state::<Core>().mascot_away.lock().unwrap().step_aside(on);
        place_mascot(app);
        Ok(())
    }

    // ponytail: on Linux tao makes the change a moment after this returns, and leaves a corner pixel that takes clicks.
    fn step_through(&mut self, on: bool) -> Result<(), String> {
        let bar = window(self.0, BAR).ok_or("the bar window is missing")?;
        overlay_window::pass_clicks(&bar.as_ref().window(), on).map_err(|e| e.to_string())
    }

    fn send(&mut self, line: &str) {
        let core = self.0.state::<Core>();
        if core.live.lock().unwrap().sent(line, clock_ms()) {
            let _ = core.commands.lock().unwrap().send(line.to_string());
        }
    }

    fn log(&mut self, message: &str) {
        eprintln!("openSkydive: {message}");
    }

    fn clock_ms(&mut self) -> u64 {
        clock_ms()
    }

    fn put_back_at(&mut self, at_ms: u64) {
        let handle = self.0.clone();
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(at_ms.saturating_sub(clock_ms())));
            on_main_with_hands(&handle, |hands, host| hands.tick(host));
        });
    }
}

/// Runs `act` on the area agreement. Only on the main thread, where window and shortcut changes happen: the
/// shortcut calls wait for the main thread, so holding the lock anywhere else could deadlock.
fn with_hands<T>(app: &AppHandle, act: impl FnOnce(&mut Hands, &mut HandsHost<'_>) -> T) -> T {
    let core = app.state::<Core>();
    let mut hands = core.hands.lock().unwrap();
    act(&mut hands, &mut HandsHost(app))
}

/// `on_main_with_hands` as `hands::OnMain`, for the wiring that lives in `hands`.
fn hands_on_main(app: &AppHandle) -> hands::OnMain {
    let handle = app.clone();
    Arc::new(move |act| on_main_with_hands(&handle, move |hands, host| act(hands, host)))
}

/// Runs `act` on the area agreement on the main thread, from any thread.
fn on_main_with_hands(app: &AppHandle, act: impl FnOnce(&mut Hands, &mut HandsHost<'_>) + Send + 'static) {
    let handle = app.clone();
    if let Err(error) = app.run_on_main_thread(move || with_hands(&handle, act)) {
        eprintln!("openSkydive: could not reach the main thread for the area agreement: {error}");
    }
}

/// Handles the bridge's lines about Esc. True when the line is for the core alone.
fn handle_key_line(app: &AppHandle, line: &str) -> bool {
    let core = app.state::<Core>();
    match key_hold::read(line) {
        KeyLine::Hold(task) => {
            core.agent_keys.store(true, Ordering::SeqCst);
            let handle = app.clone();
            // Shortcuts are changed on the main thread; the bridge is told only once Esc is free. While an area
            // agreement holds, Esc stays the stop key and the bridge is not told it is free.
            let _ = app.run_on_main_thread(move || {
                sync_escape(&handle);
                with_hands(&handle, |hands, host| hands.keys_let_go(&task, host));
            });
            true
        }
        seen @ (KeyLine::Free | KeyLine::Ended) => {
            if core.agent_keys.swap(false, Ordering::SeqCst) {
                let handle = app.clone();
                let _ = app.run_on_main_thread(move || {
                    handle.state::<Core>().esc.lock().unwrap().reset();
                    sync_escape(&handle);
                });
            }
            seen == KeyLine::Free
        }
        KeyLine::Other => false,
    }
}

/// `folder`: the system's own settings folder, also where `OPENSKYDIVE_HOME` names another. Every copy of the app shares the
/// keychain, so all of them need the same lock.
fn chatgpt_plan(bridge: PathBuf, folder: &std::path::Path) -> Plan {
    let helper = chatgpt::Helper::new(move || Invocation::chatgpt_account(&bridge, cfg!(windows)));
    Plan::new(KEYCHAIN.clone(), Arc::new(helper), folder.join("chatgpt.lock"), chatgpt::clock)
}

/// Answers the bridge's question for a ChatGPT token. True when the line was one.
fn hand_over_token(app: &AppHandle, line: &str) -> bool {
    let core = app.state::<Core>();
    let agent = core.agent.clone();
    core.plan.hand_over(line, move |answer| agent.tell_if_running(answer))
}

fn register_escape(app: &AppHandle) {
    let Ok(shortcut) = ESCAPE.parse::<Shortcut>() else {
        return;
    };
    let registry = app.global_shortcut();
    let refused = !registry.is_registered(shortcut)
        && registry.register(shortcut).inspect_err(|error| eprintln!("openSkydive: could not bind {ESCAPE}: {error}")).is_err();
    app.state::<Core>()
        .bound
        .lock()
        .unwrap()
        .insert(shortcut.id(), "escape".into());
    note_key_trouble(app, |trouble| trouble.stop = refused);
}

/// Tells the pages when what the system refuses changes.
fn note_key_trouble(app: &AppHandle, change: impl FnOnce(&mut KeyTrouble)) {
    let core = app.state::<Core>();
    let mut trouble = core.key_trouble.lock().unwrap();
    let before = trouble.clone();
    change(&mut trouble);
    let now = trouble.clone();
    drop(trouble);
    if now != before {
        let _ = app.emit("key-trouble", now);
    }
}

#[tauri::command]
fn key_trouble(core: tauri::State<'_, Core>) -> KeyTrouble {
    core.key_trouble.lock().unwrap().clone()
}

#[tauri::command]
fn forward_state(app: AppHandle, state: serde_json::Value, focusable: Option<bool>) {
    #[cfg(windows)]
    if let Some(on) = focusable {
        if let Some(bar) = window(&app, BAR) {
            let _ = overlay_window::focusable(&bar.as_ref().window(), on);
        }
    }
    #[cfg(not(windows))]
    let _ = focusable;
    let _ = app.emit_to(INK, "overlay-state", &state);
    let _ = app.emit_to(MASCOT, "overlay-state", &state);
}

/// The overlay's marks: the edge ring while the agent acts, and the full-screen ink only while a guide shows a mark.
#[tauri::command]
fn set_marks(app: AppHandle, core: tauri::State<'_, Core>, marks: Marks) {
    let mut held = core.marks.lock().unwrap();
    let change = ring::change(*held, marks);
    *held = marks;
    drop(held);
    if let Some(next) = change.ring {
        show_ring(&app, next);
        let_agent_click_past_mascot(&app, next);
    }
    if let Some(wanted) = change.ink {
        if let Some(ink) = app.get_webview_window(INK) {
            let ink = ink.as_ref().window();
            let _ = if wanted && see_through(&ink) { show_ink(&ink) } else { ink.hide() };
        }
    }
}

#[tauri::command]
fn mascot_clicked(app: AppHandle) {
    shortcut_fired(&app, "toggle");
}

/// Opens the mascot's own menu at the pointer.
#[tauri::command]
async fn mascot_menu(app: AppHandle, kept: tauri::State<'_, MascotMenu>) -> Result<(), String> {
    let mascot = window(&app, MASCOT).ok_or("the mascot window is missing")?;
    mascot.popup_menu(&kept.menu).map_err(|e| e.to_string())
}

/// Takes the mascot off the screen until the next start, or until its switch is turned on again.
fn hide_mascot(app: &AppHandle) {
    app.state::<Core>().mascot_away.lock().unwrap().hide();
    place_mascot(app);
}

#[tauri::command]
fn begin_mascot_drag(app: AppHandle, core: tauri::State<'_, Core>) {
    let origin = window(&app, MASCOT).and_then(|mascot| origin_of_mascot(&mascot, &core));
    let drag = origin.map(|(area, (x, y))| Drag {
        from: spot_of((x, y, mascot_size(), mascot_size()), area.scale),
        pointer: pointer(&app),
    });
    *core.mascot_drag_from.lock().unwrap() = drag;
}

/// Moves the mascot by the pointer's offset from where the drag began.
#[tauri::command]
fn drag_mascot(app: AppHandle, core: tauri::State<'_, Core>, dx: f64, dy: f64) {
    let Some(mascot) = window(&app, MASCOT) else { return };
    let Some(drag) = *core.mascot_drag_from.lock().unwrap() else { return };
    let areas = work_areas(&mascot);
    let (dx, dy) = drag.travelled((dx, dy), pointer(&app), &areas);
    let spot = dragged(drag.from, dx, dy, &areas, mascot_size(), mascot_size());
    *core.mascot_spot.lock().unwrap() = Some(spot);
    move_mascot(&mascot, &core);
}

#[tauri::command]
fn end_mascot_drag(core: tauri::State<'_, Core>) {
    if core.mascot_drag_from.lock().unwrap().take().is_some() {
        save_spot(&core.mascot_spot_file, &core.mascot_spot);
    }
}

#[tauri::command]
fn get_settings(app: AppHandle, core: tauri::State<'_, Core>) -> Settings {
    catch_up(&app, &core)
}

/// Puts an edit of the settings file by hand into effect, for the bar, the windows and the agent at once. Asked as the
/// bar or a window opens.
fn catch_up(app: &AppHandle, core: &Core) -> Settings {
    let settings = core.store.load();
    if core.in_force.is_behind(&settings) {
        put_into_effect(app, core, &settings);
    }
    settings
}

/// `remote::judged` on the main thread, which the thread of another agent's request waits for: the bar hears of an edit
/// by hand before that request.
fn judge_on_main(app: &AppHandle) -> Option<String> {
    let (answer, judged) = mpsc::channel();
    let handle = app.clone();
    let queued = app.run_on_main_thread(move || {
        let core = handle.state::<Core>();
        let shared = || catch_up(&handle, &core).shared_app().map(String::from);
        let _ = answer.send(remote::judged(core.agent.refuses_tasks(), shared));
    });
    if let Err(error) = queued {
        eprintln!("openSkydive: could not judge another agent's task: {error}");
    }
    // Without an answer the app is ending.
    judged.recv().unwrap_or_else(|_| Some(remote::rejected("busy")))
}

/// What the bar has yet to say about a settings file that could not be read; asked when the bar can show it.
#[tauri::command]
fn unread_settings(app: AppHandle, core: tauri::State<'_, Core>) -> Option<Said> {
    catch_up(&app, &core);
    core.store.untold_problem().inspect(|problem| eprintln!("openSkydive: {problem}"))
}

#[tauri::command]
fn save_settings(app: AppHandle, core: tauri::State<'_, Core>, settings: Settings) -> Result<(), Said> {
    let settings = settings.from_window(&core.store.load());
    keep_settings(app, core, settings)
}

/// Saves the settings and puts what changed into effect.
fn keep_settings(app: AppHandle, core: tauri::State<'_, Core>, settings: Settings) -> Result<(), Said> {
    let clashes = shortcuts::find_clashes(&shortcuts::resolve(Platform::current(), &settings.shortcuts));
    if let Some(clash) = clashes.first() {
        return Err(said!("settings.shortcuts.usedBy", keys = clash.keys.as_str(), actions = clash.actions.join(" and ")));
    }
    let before = core.store.load();
    settings.check_since(&before)?;
    let settings = settings.with_voice_consent_since(&before).with_unnamed_key_kept(&before).with_model_listed(&before, |each| own_model_is_ready(each, &login_env::lookup, &SystemVault));
    crate::brain::check(&before, &settings, cfg!(target_os = "linux"), &key_lookup(&login_env::lookup, &SystemVault))?;
    core.store.save(&settings).map_err(|e| Said::from(e.to_string()))?;
    put_into_effect(&app, &core, &settings);
    Ok(())
}

/// Brings everything from the settings in force to these, and tells every window.
fn put_into_effect(app: &AppHandle, core: &Core, settings: &Settings) {
    let (before, ended) = core.agent.adopt(&core.in_force, settings);
    if ended {
        // Its steps get no answer any more: whoever sent them heard that the task failed.
        core.pending_steps.lock().unwrap().clear();
    }
    if before.restarts_bridge(settings) {
        start_bridge(app);
    }
    apply_look(app, &before, settings);
    if before.mcp_enabled != settings.mcp_enabled {
        set_remote(app, settings.mcp_enabled);
    }
    if before.ui_language != settings.ui_language {
        refresh_native_text(app, settings.ui_language);
    }
    nudge_update_check(core, &before, settings);
    if before.shortcuts != settings.shortcuts {
        bind_shortcuts(app, settings);
    }
    let _ = app.emit("settings-changed", settings);
}

#[tauri::command]
fn get_bindings(core: tauri::State<'_, Core>) -> shortcuts::Bindings {
    shortcuts::resolve(Platform::current(), &core.store.load().shortcuts)
}

/// The running version, and the newer release the last check found.
#[tauri::command]
fn update_status(app: AppHandle) -> serde_json::Value {
    let core = app.state::<Core>();
    let available = core.update.lock().unwrap().clone();
    let last_check = core.last_check.lock().unwrap().clone();
    serde_json::json!({
        "current": app.package_info().version.to_string(),
        "available": available,
        "lastCheck": last_check,
        "canInstall": available.is_some_and(|update| install::offered(&update, install::here())),
        "install": core.installer.state(),
    })
}

/// A click on Install and restart beside `version`. The page follows it through `update-install` events.
#[tauri::command]
fn install_update(app: AppHandle, version: String) -> Result<(), Said> {
    let core = app.state::<Core>();
    let found = core.update.lock().unwrap().clone();
    let update = install::chosen(found, &version, install::here())?;
    let version = version.trim_start_matches('v').to_string();
    install_from(&app, update.manifest(), version)
}

#[tauri::command]
fn cancel_install(core: tauri::State<'_, Core>) {
    core.installer.cancel();
}

/// For qa/update/in_app.py: installs without a click what the test serves.
#[cfg(feature = "update-test")]
fn install_test_update(app: &AppHandle) {
    let Ok(manifest) = std::env::var("OPENSKYDIVE_TEST_UPDATE") else { return };
    // The test app starts at 0.0.0. The signed target is the unmodified build of this checkout.
    let target = env!("CARGO_PKG_VERSION");
    assert_ne!(app.package_info().version.to_string(), target);
    if let Err(error) = install_from(app, manifest, target.to_string()) {
        eprintln!("openSkydive: update: {error}");
    }
}

/// How long the closed agent's programs may take to end.
const AGENT_ENDS_WITHIN: std::time::Duration = std::time::Duration::from_secs(5);

/// Installs the update `manifest` names, on a thread of its own.
fn install_from(app: &AppHandle, manifest: String, version: String) -> Result<(), Said> {
    let manifest = manifest.parse().map_err(|error| said!("core.update.noAddress", address = format!("{manifest:?}"), error = format!("{error}")))?;
    let exe = std::env::current_exe().map_err(|error| error.to_string())?;
    let core = app.state::<Core>();
    let folder = install::app_folder(&exe);
    let host = InstallHost { app: app.clone(), manifest, version, exe, folder };
    if core.installer.begin() {
        std::thread::spawn(move || {
            let core = host.app.state::<Core>();
            // Locked to the end, so that a quick next click finds what this one leaves.
            let mut ready = core.ready_update.lock().unwrap();
            let kept = ready.take().filter(|kept| kept.is(&host.version));
            *ready = install::run(&host, kept);
        });
    }
    Ok(())
}

#[derive(Clone)]
struct InstallHost {
    app: AppHandle,
    manifest: tauri::Url,
    version: String,
    exe: PathBuf,
    folder: PathBuf,
}

impl install::Host for InstallHost {
    type Package = install::Package;

    fn show(&self, state: Install) {
        if let Install::Ready { why } | Install::Failed { why } = &state {
            eprintln!("openSkydive: update: {why}");
        }
        self.app.state::<Core>().installer.set(state.clone());
        let _ = self.app.emit("update-install", state);
    }

    fn download(&self) -> Result<install::Package, install::Stop> {
        let host = self.clone();
        let progress = move |percent| host.show(Install::Downloading { percent });
        let installer = &self.app.state::<Core>().inner().installer;
        install::download(&self.app, self.manifest.clone(), install::UPDATE_KEY, &self.version, installer, progress)
    }

    fn copy_open(&self) -> Result<bool, Said> {
        crate::programs::runs_from(&self.exe)
    }

    fn commit(&self) -> bool {
        let installer = &self.app.state::<Core>().inner().installer;
        let go = installer.commit();
        if go {
            let _ = self.app.emit("update-install", installer.state());
        }
        go
    }

    fn close(&self) -> bool {
        self.app.state::<Core>().agent.close()
    }

    /// The agent's own programs may take a moment to end after it is closed.
    fn others_open(&self) -> Result<bool, Said> {
        crate::programs::stays(AGENT_ENDS_WITHIN, || crate::programs::runs_from(&self.folder))
    }

    /// On Windows the installer ends this app and starts the new one.
    fn install(&self, package: &install::Package) -> Result<(), Said> {
        package.install()?;
        install::reopen_after_exit(&self.folder, |code| self.app.exit(code)).map_err(|error| {
            said!("core.update.notReopened", error = error.to_string())
        })
    }

    fn reopen(&self) {
        self.app.state::<Core>().agent.open();
    }
}

/// Checks now, also with the daily check off, and returns what the check found.
#[tauri::command]
async fn check_for_update(app: AppHandle) -> Result<serde_json::Value, Said> {
    let wake = app.state::<Core>().update_nudge.clone();
    let checked = tauri::async_runtime::spawn_blocking(move || update::check_now(&wake)).await;
    checked.map_err(|error| error.to_string())??;
    Ok(update_status(app))
}

#[tauri::command]
fn is_forced_demo() -> bool {
    demo_from_env()
}

#[tauri::command]
fn open_key_page(provider: String) -> Result<(), Said> {
    let url = crate::providers::key_page_url(&provider).ok_or_else(|| said!("core.open.noKeyPage", provider = provider))?;
    update::open_link(&url).map_err(|e| said!("core.open.failed", url = url.as_str(), error = e.to_string()))
}

fn may_sign_in(window: &str) -> Result<(), Said> {
    if may_check_model_setup_window(window) { Ok(()) } else { Err(said!("core.checks.reopenSetup")) }
}

/// For the windows with a sign-in button alone. On a thread of its own: a sign-in waits for the person.
async fn with_plan<T: Send + 'static>(window: WebviewWindow, run: impl FnOnce(&AppHandle, &Plan) -> Result<T, Said> + Send + 'static) -> Result<T, Said> {
    may_sign_in(window.label())?;
    let app = window.app_handle().clone();
    let work = move || run(&app, &app.state::<Core>().plan);
    tauri::async_runtime::spawn_blocking(work).await.map_err(|_| said!("core.chatgpt.noAnswer"))?
}

/// The windows read the status again.
fn plan_changed(app: &AppHandle) {
    let _ = app.emit("chatgpt-changed", ());
}

#[tauri::command]
async fn chatgpt_status(window: WebviewWindow, again: bool) -> Result<chatgpt::Status, Said> {
    with_plan(window, move |_, plan| plan.status(again)).await
}

/// False when it was cancelled.
#[tauri::command]
async fn chatgpt_sign_in(window: WebviewWindow, another: bool) -> Result<bool, Said> {
    with_plan(window, move |app, plan| {
        let kept = plan.sign_in(another, &|page| {
            plan_changed(app);
            update::open_link(page)
        });
        plan_changed(app);
        kept
    })
    .await
}

#[tauri::command]
async fn chatgpt_cancel(window: WebviewWindow) -> Result<(), Said> {
    with_plan(window, |app, plan| {
        plan.cancel();
        plan_changed(app);
        Ok(())
    })
    .await
}

/// Whether the bridge can have a token of the plan in its memory.
fn has_plan_token(settings: &Settings) -> bool {
    settings.model.provider == chatgpt::PROVIDER
}

/// After a sign-in or a sign-out that the bridge has not heard of: it gets a new token when it needs one.
fn sign_in_changed(app: &AppHandle) {
    let core = app.state::<Core>();
    if has_plan_token(&core.in_force.get()) {
        core.agent.restart();
        start_bridge(app);
    }
    plan_changed(app);
}

/// Before a line goes to the bridge. True when it starts a task and another copy of the app has signed in or out.
fn starts_after_a_change(plan: &Plan, line: &str) -> bool {
    remote::task_taken_up(line).is_some_and(|_| plan.task_begins())
}

fn send_line(app: &AppHandle, agent: &Agent, line: &str) {
    if starts_after_a_change(&app.state::<Core>().plan, line) {
        sign_in_changed(app);
    }
    agent.send(line);
}

/// Whether a window that shows the sign-in came to the front.
fn sign_in_in_front(label: &str, event: &WindowEvent) -> bool {
    matches!(event, WindowEvent::Focused(true)) && may_sign_in(label).is_ok()
}

/// Another copy of the app may have changed the sign-in while its window was not in front.
fn heed_other_copies(app: &AppHandle, event: &RunEvent) {
    let RunEvent::WindowEvent { label, event, .. } = event else { return };
    if sign_in_in_front(label, event) {
        let app = app.clone();
        std::thread::spawn(move || app.state::<Core>().plan.changed_elsewhere().then(|| sign_in_changed(&app)));
    }
}

/// Whether OpenAI confirmed it.
#[tauri::command]
async fn chatgpt_sign_out(window: WebviewWindow) -> Result<bool, Said> {
    with_plan(window, |app, plan| {
        plan.sign_out(&|| sign_in_changed(app))
    })
    .await
}

#[tauri::command]
async fn chatgpt_models(window: WebviewWindow) -> Result<serde_json::Value, Said> {
    with_plan(window, |_, plan| plan.models()).await
}

#[tauri::command]
fn open_chatgpt_usage() -> Result<(), Said> {
    update::open_link(chatgpt::USAGE_PAGE).map_err(|e| said!("core.open.failed", url = chatgpt::USAGE_PAGE, error = e.to_string()))
}

#[tauri::command]
fn open_repository() -> Result<(), Said> {
    update::open_link(update::LINK_PREFIX).map_err(|e| said!("core.open.gitHub", error = e.to_string()))
}

/// What the running version changed, on GitHub.
#[tauri::command]
fn open_release_notes(app: AppHandle) -> Result<(), Said> {
    let url = format!("{}releases/tag/v{}", update::LINK_PREFIX, app.package_info().version);
    update::open_link(&url).map_err(|e| said!("core.open.gitHub", error = e.to_string()))
}

#[tauri::command]
fn open_update(core: tauri::State<'_, Core>) -> Result<(), Said> {
    let found = core.update.lock().unwrap().clone();
    let update = found.ok_or_else(|| said!("core.update.none"))?;
    update::open_link(&update.url).map_err(|e| said!("core.open.failed", url = update.url.as_str(), error = e.to_string()))
}

#[tauri::command]
fn platform() -> &'static str {
    Platform::current().name()
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct NewEntry {
    task: String,
    request: String,
    mode: String,
    outcome: String,
    summary: String,
    steps: u32,
    #[serde(default)]
    duration_ms: Option<u64>,
}

#[tauri::command]
fn record_history(core: tauri::State<'_, Core>, entry: NewEntry) {
    let settings = core.store.load();
    if core.in_force.hides_history(&settings) {
        return;
    }
    let ended = HistoryEntry {
        at_ms: now_ms(),
        request: entry.request,
        mode: entry.mode,
        outcome: entry.outcome,
        summary: entry.summary,
        steps: entry.steps,
        duration_ms: entry.duration_ms,
    };
    let _ = core.history.record(&entry.task, &ended);
}

#[tauri::command]
fn get_app_notes(core: tauri::State<'_, Core>) -> Result<AppNotes, Said> {
    core.notes.load()
}

#[tauri::command]
fn add_app_note(core: tauri::State<'_, Core>, app: String, note: String) -> Result<AppNotes, Said> {
    core.notes.change(|notes| notes.add(&app, &note))
}

#[tauri::command]
fn remove_app_note(core: tauri::State<'_, Core>, app: String, index: usize) -> Result<AppNotes, Said> {
    core.notes.change(|notes| notes.remove(&app, index))
}

#[tauri::command]
fn set_never_send_notes(core: tauri::State<'_, Core>, on: bool) -> Result<AppNotes, Said> {
    core.notes.change(|notes| {
        notes.never_send = on;
        Ok(())
    })
}

#[tauri::command]
fn list_history(core: tauri::State<'_, Core>) -> Vec<HistoryEntry> {
    core.history.list(200)
}

#[tauri::command]
fn clear_history(core: tauri::State<'_, Core>) -> Result<(), String> {
    core.history.clear().map_err(|e| e.to_string())
}

/// Whether this provider's key was found, chosen in Settings or not. Async, so a slow login shell never holds up the
/// main thread. `server` is a custom server's address, as `Settings::server_address` takes it.
#[tauri::command]
async fn key_status(app: AppHandle, provider: String, server: Option<String>) -> KeyStatus {
    let settings = app.state::<Core>().store.load();
    let vault = server_vault(&settings, server.as_deref());
    key_status_of(&provider, &|name| vault.from_shell(name), &vault)
}

/// Names only, never a value.
#[derive(Debug, PartialEq, serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct KeyStatus {
    variable: Option<&'static str>,
    found: bool,
    /// Where the key is; none without one.
    source: Option<keys::KeySource>,
    /// Whether the shell gives an address for a provider without one of its own.
    address_found: bool,
}

fn key_status_of(provider: &str, shell: &dyn Fn(&str) -> Option<String>, vault: &dyn KeyVault) -> KeyStatus {
    let variable = key_variable(provider);
    let source = variable.and_then(|name| keys::locate_key(name, shell, vault)).map(|(_, source)| source);
    KeyStatus {
        variable,
        found: source.is_some() || variable.is_none() && (provider != chatgpt::PROVIDER || chatgpt::is_ready(vault)),
        source,
        address_found: required_variable(provider) == Some(ADDRESS_VARIABLE) && shell(ADDRESS_VARIABLE).is_some(),
    }
}

/// Looks again for the keys in the person's environment variables, for one set or changed while the app runs. It may ask
/// the login shell, so it runs off the async threads.
#[tauri::command]
async fn recheck_keys(app: AppHandle) -> Result<(), String> {
    KEYCHAIN.look_for_keys_again();
    let changed = tauri::async_runtime::spawn_blocking(|| {
        let mut names: Vec<&str> = PROVIDERS.iter().filter_map(|provider| provider.key_variable.as_deref()).collect();
        names.push(ADDRESS_VARIABLE);
        names.extend(crate::voice_chat::VARIABLES);
        names.extend(crate::brain::NEEDS);
        login_env::recheck(&names)
    })
    .await
    .map_err(|error| error.to_string())?;
    if changed {
        app.state::<Core>().agent.restart();
        start_bridge(&app);
    }
    Ok(())
}

/// Whether each brain can be picked, and its spending cap, for Settings. Names only, never a value. Async, so a slow
/// login shell never holds up the main thread; its answers are kept for `save_settings`'s own check.
#[tauri::command]
async fn brain_status(app: AppHandle) -> BTreeMap<&'static str, crate::brain::Status> {
    let settings = app.state::<Core>().store.load();
    crate::brain::statuses(&settings, cfg!(target_os = "linux"), &key_lookup(&login_env::lookup, &SystemVault))
}

#[tauri::command]
fn store_key(app: AppHandle, core: tauri::State<'_, Core>, variable: String, key: String, server: Option<String>) -> Result<(), Said> {
    let settings = core.store.load();
    keys::store_key(&server_vault(&settings, server.as_deref()), &variable, &key)?;
    core.agent.restart();
    start_bridge(&app);
    // The windows read which voice is set up when they hear of changed settings, and a key can complete it.
    let _ = app.emit("settings-changed", core.in_force.get());
    Ok(())
}

/// Whether cloud voice can use this provider's key. Async, so a slow login shell never holds up the main thread.
#[tauri::command]
async fn voice_key(app: AppHandle, source: VoiceSource, again: bool) -> voice_setup::VoiceKey {
    let settings = app.state::<Core>().store.load();
    if again {
        ask_for_voice_keys(source, &settings);
    }
    voice_setup::key(source, &settings, &login_env::lookup, &SystemVault)
}

/// The voice the person talks with: the one they picked, or the one their keys decide.
#[tauri::command]
async fn voice_in_use(app: AppHandle) -> VoiceSource {
    voice_setup::in_use(&app.state::<Core>().store.load(), &login_env::lookup, &SystemVault)
}

/// The cloud voice to turn on as the person opens the bar, if any. It may start the bridge's Python (`voice_models`).
#[tauri::command]
async fn voice_on_open(app: AppHandle) -> Result<Option<VoiceSource>, Said> {
    let dir = bridge_dir(app.path().resource_dir().ok());
    tauri::async_runtime::spawn_blocking(move || {
        let settings = || app.state::<Core>().store.load();
        voice_setup::on_open(settings, &login_env::lookup, &SystemVault, || voice_setup::models(&dir))
    })
    .await
    .map_err(|error| error.to_string())?
}

/// Saves one change on top of the settings stored now.
fn change_settings(app: AppHandle, core: tauri::State<'_, Core>, change: impl FnOnce(&mut Settings)) -> Result<(), Said> {
    let mut settings = core.store.load();
    change(&mut settings);
    keep_settings(app, core, settings)
}

/// Keeps the voice the person picked, and with it the consent to use its key.
#[tauri::command]
fn choose_voice(app: AppHandle, core: tauri::State<'_, Core>, source: VoiceSource) -> Result<(), Said> {
    change_settings(app, core, |settings| settings.voice_source = Some(source))
}

/// Tells the bar that the person picked a voice, or ticked one to start with the bar: that ends an earlier stop. A window says
/// so itself, because the app also saves a voice nobody asked for.
#[tauri::command]
fn want_voice(app: AppHandle) {
    let _ = app.emit_to(BAR, "voice-wanted", ());
}

fn may_test_connections(settings: &Settings, demo: bool, busy: bool) -> bool {
    !settings.private_mode && !settings.model.is_demo() && !demo && !busy
}

fn may_check_model_setup_window(label: &str) -> bool {
    matches!(label, SETTINGS | WELCOME)
}

/// Only Settings may ask for full setup and voice network probes. A check never opens the microphone or reads a window.
#[tauri::command]
async fn check_setup(app: AppHandle, window: WebviewWindow, online: bool) -> Result<Vec<crate::doctor::Line>, Said> {
    let core = app.state::<Core>();
    let settings = core.store.load();
    if window.label() != SETTINGS || core.in_force.is_behind(&settings) {
        return Err(said!("core.checks.reopenSettings"));
    }
    if online && !may_test_connections(&settings, demo_from_env(), core.voice_busy.load(Ordering::SeqCst)) {
        return Err(said!("core.checks.busy"));
    }
    let dir = bridge_dir(app.path().resource_dir().ok());
    tauri::async_runtime::spawn_blocking(move || {
        // A previous probe can take several seconds. Recheck before each new connection.
        setup_lines(&dir, &settings, &app.state::<Core>().plan, || {
            let core = app.state::<Core>();
            online && !core.in_force.is_behind(&settings) && !core.voice_busy.load(Ordering::SeqCst)
        })
    })
    .await
    .map_err(|_| said!("core.checks.failed"))
}

/// Welcome (and Settings) check scoped strictly to the saved configured task model: never contacts voice or realtime brain providers.
#[tauri::command]
async fn check_model_setup(app: AppHandle, window: WebviewWindow, online: bool) -> Result<Vec<crate::doctor::Line>, Said> {
    let core = app.state::<Core>();
    let settings = core.store.load();
    if !may_check_model_setup_window(window.label()) || core.in_force.is_behind(&settings) {
        return Err(said!("core.checks.reopenSetup"));
    }
    if online && !may_test_connections(&settings, demo_from_env(), core.voice_busy.load(Ordering::SeqCst)) {
        return Err(said!("core.checks.busy"));
    }
    let dir = bridge_dir(app.path().resource_dir().ok());
    tauri::async_runtime::spawn_blocking(move || {
        model_setup_lines(&dir, &settings, &app.state::<Core>().plan, || {
            let core = app.state::<Core>();
            online && !core.in_force.is_behind(&settings) && !core.voice_busy.load(Ordering::SeqCst)
        })
    })
    .await
    .map_err(|_| said!("core.checks.modelFailed"))
}

fn model_setup_lines(dir: &std::path::Path, settings: &Settings, plan: &Plan, online: impl Fn() -> bool) -> Vec<crate::doctor::Line> {
    let demo = settings.model.is_demo() || demo_from_env();
    model_setup_lines_with(settings, demo, &login_env::lookup, online, |model, address, ping, bg| {
        crate::doctor::inspect(dir, model, address, &server_vault(settings, None), plan, Options { ping, ..Options::default() }, bg)
    })
}

fn model_setup_lines_with(
    settings: &Settings,
    demo: bool,
    shell: &dyn Fn(&str) -> Option<String>,
    online: impl Fn() -> bool,
    inspect_model: impl FnOnce(&crate::model_ref::ModelRef, Option<(String, String)>, bool, bool) -> Vec<crate::doctor::Line>,
) -> Vec<crate::doctor::Line> {
    let runtime_only = crate::model_ref::ModelRef::demo();
    let target = if demo { &runtime_only } else { &settings.model };
    let address = if demo { None } else { settings.address_env(shell) };
    let mut rows = inspect_model(target, address, !demo && online(), background_input(settings, demo));
    rows.retain(|row| row.name != "local_model");
    rows
}

fn setup_lines(dir: &std::path::Path, settings: &Settings, plan: &Plan, online: impl Fn() -> bool) -> Vec<crate::doctor::Line> {
    use crate::doctor::{line, untested, Status};
    let lookup = key_lookup(&login_env::lookup, &SystemVault);
    let demo = settings.model.is_demo() || demo_from_env();
    let brain = settings.brain().filter(|_| !demo);
    // In realtime mode the configured model is inactive. Probe the runtime without its key or address.
    let runtime_only = crate::model_ref::ModelRef::demo();
    let mut rows = crate::doctor::inspect(
        dir,
        if brain.is_some() || demo { &runtime_only } else { &settings.model },
        if brain.is_some() || demo { None } else { settings.address_env(&login_env::lookup) },
        &server_vault(settings, None),
        plan,
        Options { ping: brain.is_none() && online(), json: false },
        background_input(settings, demo),
    );
    // The optional accelerator already has its own section below the model picker.
    rows.retain(|row| row.name != "local_model");
    if let Some(brain) = brain {
        rows.retain(|row| !matches!(row.name, "model" | "model_key"));
        let status = crate::brain::status(brain, settings, cfg!(target_os = "linux"), &lookup);
        let id = brain.id();
        let about = |message: Said| said!("core.setup.realtime", id = id, message = message);
        rows.push(if !status.missing.is_empty() {
            let keys = said!("core.setup.realtimeKeys", variables = status.missing.join(", "));
            line("realtime", Status::Missing, about(keys), None)
        } else if !status.available {
            line("realtime", Status::Missing, about(said!("core.setup.realtimeUnavailable")), None)
        } else {
            let provider = if brain == crate::brain::Brain::GeminiLive { "gemini" } else { "qwen-omni" };
            let opened = online().then(|| voice_setup::check_session(dir, provider, crate::brain::credentials(settings, &lookup)));
            session_line("realtime", about, opened)
        });
    }
    #[cfg(target_os = "macos")]
    rows.push(crate::voice::microphone_check());
    #[cfg(not(target_os = "macos"))]
    rows.push(untested("microphone", Status::Warn, said!("core.microphone.look"), None));
    if demo || settings.private_mode {
        rows.push(untested("voice", Status::Warn, said!("core.setup.voice.off"), None));
        return rows;
    }
    let source = voice_setup::in_use(settings, &login_env::lookup, &SystemVault);
    if source == VoiceSource::Dictation {
        rows.push(line("voice", Status::Ok, said!("core.setup.voice.dictation"), None));
        return rows;
    }
    rows.push(speech_models_line(voice_setup::models(dir).ok()));
    let key = voice_setup::key(source, settings, &login_env::lookup, &SystemVault);
    let id = source.id();
    let about = |message: Said| said!("core.setup.voice.row", id = id, message = message);
    rows.push(if key.state != voice_setup::KeyState::Ready {
        let keys = said!("core.setup.voice.keys", variables = key.variables.join(", "));
        line("voice", Status::Missing, about(keys), None)
    } else if matches!(source, VoiceSource::GptLive | VoiceSource::AsrChat) {
        untested("voice", Status::Warn, about(said!("core.setup.connection.untestable")), None)
    } else {
        let opened = online().then(|| voice_setup::check_connection(dir, source, settings, &login_env::lookup, &SystemVault));
        session_line("voice", about, opened)
    });
    rows
}

fn speech_models_line(found: Option<voice_setup::Models>) -> crate::doctor::Line {
    use crate::doctor::{line, untested, Status};
    match found {
        Some(models) if models.missing_bytes > 0 => line("speech_models", Status::Missing, said!("core.setup.speechModels.missing"), None),
        Some(models) if models.problem.is_none() => line("speech_models", Status::Ok, said!("core.setup.speechModels.installed"), None),
        _ => untested("speech_models", Status::Warn, said!("core.setup.speechModels.unknown"), None),
    }
}

/// The line about one session that was `opened` and closed, or that nobody asked to open. `about` names what it is with.
fn session_line(name: &'static str, about: impl Fn(Said) -> Said, opened: Option<Result<(), impl Into<Said>>>) -> crate::doctor::Line {
    use crate::doctor::{line, untested, Status};
    match opened {
        None => untested(name, Status::Ok, about(said!("core.setup.connection.notTested")), None),
        Some(Ok(())) => line(name, Status::Ok, about(said!("core.setup.connection.ok")), None),
        Some(Err(reason)) => line(name, Status::Missing, about(reason.into()), None),
    }
}

/// The person wants to talk with this voice now, so macOS may ask once more about a key that they refused.
fn ask_for_voice_keys(source: VoiceSource, settings: &Settings) {
    if source == VoiceSource::AsrChat {
        if let Some(address) = &settings.voice_chat_address {
            KEYCHAIN.ask_again(&crate::voice_chat::entry(address));
        }
        return;
    }
    voice_setup::needs(source).iter().for_each(|name| KEYCHAIN.ask_again(name));
}

/// Opens one session with the voice in use and closes it. Rejects with why none opened.
#[tauri::command]
async fn check_voice(app: AppHandle, source: VoiceSource) -> Result<(), Said> {
    let settings = app.state::<Core>().store.load();
    ask_for_voice_keys(source, &settings);
    let dir = bridge_dir(app.path().resource_dir().ok());
    tauri::async_runtime::spawn_blocking(move || {
        voice_setup::check_connection(&dir, source, &settings, &login_env::lookup, &SystemVault)
    })
    .await
    .map_err(|error| error.to_string())?
}

/// Editing a server must not pick a voice or undo a stop.
#[tauri::command]
fn save_voice_chat(app: AppHandle, core: tauri::State<'_, Core>, address: String, model: String, key: String) -> Result<(), Said> {
    let before = core.store.load();
    let mut settings = before.clone();
    crate::voice_chat::save(&mut settings, &address, &model, &key, &SystemVault)?;
    let replace_key = !key.trim().is_empty() && settings.voice_source == Some(VoiceSource::AsrChat)
        && !before.restarts_bridge(&settings);
    keep_settings(app.clone(), core, settings)?;
    if replace_key {
        app.state::<Core>().agent.restart();
        start_bridge(&app);
    }
    Ok(())
}

/// Keeps the workspace Qwen is reached in, for its voice and for tasks.
#[tauri::command]
fn save_qwen_workspace(app: AppHandle, core: tauri::State<'_, Core>, workspace: QwenWorkspace) -> Result<(), Said> {
    workspace.check()?;
    change_settings(app, core, |settings| settings.qwen_workspace = Some(workspace))
}

/// Whether a voice is on or a task runs, as the bar says. Settings locks its Voice page meanwhile.
#[tauri::command]
fn set_voice_busy(app: AppHandle, core: tauri::State<'_, Core>, on: bool) {
    core.voice_busy.store(on, Ordering::SeqCst);
    let _ = app.emit_to(SETTINGS, "voice-busy", on);
}

#[tauri::command]
fn voice_busy(core: tauri::State<'_, Core>) -> bool {
    core.voice_busy.load(Ordering::SeqCst)
}

/// Keeps where the person left cloud voice's switch, for the next time they open the bar: on with `source`, or off.
#[tauri::command]
fn keep_voice_on(app: AppHandle, core: tauri::State<'_, Core>, source: Option<VoiceSource>) -> Result<(), Said> {
    let settings = core.store.load().with_voice_on(source)?;
    if let Some(source) = source {
        ask_for_voice_keys(source, &settings);
    }
    keep_settings(app, core, settings)
}

/// Keeps the mode the person picked in the overlay, for the next start.
#[tauri::command]
fn keep_mode(app: AppHandle, core: tauri::State<'_, Core>, mode: OverlayMode) -> Result<(), Said> {
    change_settings(app, core, |settings| settings.mode = mode)
}

/// The three effective confirmation levels the bar offers. Confirm-all includes risky actions.
#[derive(Deserialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
enum ConfirmLevel {
    Off,
    Risky,
    All,
}

/// Writes the two switches for one level; confirm-all keeps risky confirmations as its base.
fn apply_confirmation(settings: &mut Settings, level: ConfirmLevel) {
    let (risky, all) = match level {
        ConfirmLevel::Off => (false, false),
        ConfirmLevel::Risky => (true, false),
        ConfirmLevel::All => (true, true),
    };
    settings.confirm_risky = risky;
    settings.confirm_all = all;
}

/// Keeps the confirmation level picked on the bar, changing only its two switches.
#[tauri::command]
fn set_confirmation(app: AppHandle, core: tauri::State<'_, Core>, level: ConfirmLevel) -> Result<(), Said> {
    change_settings(app, core, |settings| apply_confirmation(settings, level))
}

/// Keeps the picture boxes ticked for one provider.
#[tauri::command]
fn keep_voice_pictures(
    app: AppHandle,
    core: tauri::State<'_, Core>,
    source: VoiceSource,
    pictures: VoicePictures,
) -> Result<(), Said> {
    change_settings(app, core, |settings| {
        settings.voice_pictures.insert(source, pictures);
    })
}

/// Which speech models are missing. It starts the bridge's Python, so it runs off the async threads.
#[tauri::command]
async fn voice_models(app: AppHandle) -> Result<voice_setup::Models, Said> {
    let dir = bridge_dir(app.path().resource_dir().ok());
    tauri::async_runtime::spawn_blocking(move || voice_setup::models(&dir))
        .await
        .map_err(|error| error.to_string())?
}

/// Fetches the missing speech models, telling every window how far it is, and `null` when it ends. The bridge looks for
/// them once, when it starts, so it starts again after.
#[tauri::command]
async fn download_voice_models(app: AppHandle) -> Result<(), Said> {
    static ONE_AT_A_TIME: tauri::async_runtime::Mutex<()> = tauri::async_runtime::Mutex::const_new(());
    let _busy = ONE_AT_A_TIME.try_lock().map_err(|_| said!("core.voice.downloading"))?;
    let dir = bridge_dir(app.path().resource_dir().ok());
    let teller = app.clone();
    let ended = tauri::async_runtime::spawn_blocking(move || {
        voice_setup::download(&dir, |progress| {
            let _ = teller.emit("voice-models", progress);
        })
    })
    .await;
    let _ = app.emit("voice-models", ());
    ended.map_err(|error| error.to_string())??;
    app.state::<Core>().agent.restart();
    start_bridge(&app);
    Ok(())
}

/// How long Settings shows the last answer instead of asking again: opening the Models pane twice in a row does
/// not start the bridge's Python twice, and a backend installed meanwhile shows within a minute.
const LOCAL_MODEL_FRESH: std::time::Duration = std::time::Duration::from_secs(60);

/// The last answer and when it came. Held across the check, so calls that arrive meanwhile wait for its answer
/// instead of starting their own.
static LOCAL_MODEL_LAST: tauri::async_runtime::Mutex<Option<LocalModelAnswer>> =
    tauri::async_runtime::Mutex::const_new(None);

struct LocalModelAnswer {
    when: std::time::Instant,
    background: bool,
    answer: crate::doctor::Line,
}

impl LocalModelAnswer {
    fn fresh_for(&self, background: bool) -> bool {
        self.background == background && self.when.elapsed() < LOCAL_MODEL_FRESH
    }
}

/// Whether the fast local model is on, or why not, for Settings: the `--doctor` check's line, from the bridge's
/// own checks. Answered to this window only: MCP clients never get it. The probe starts the bridge's Python and
/// takes several seconds, so it runs off the async threads, one at a time, and its answer is kept for a minute.
#[tauri::command]
async fn local_model_status(app: AppHandle) -> crate::doctor::Line {
    let mut last = LOCAL_MODEL_LAST.lock().await;
    let settings = app.state::<Core>().store.load();
    let background = cfg!(windows) && background_input(&settings, demo_from_env());
    if let Some(found) = last.as_ref().filter(|found| found.fresh_for(background)) {
        return found.answer.clone();
    }
    let dir = bridge_dir(app.path().resource_dir().ok());
    let line = tauri::async_runtime::spawn_blocking(move || {
        let probe = crate::doctor::probe(&dir, &settings.model, Vec::new(), Options::default(), background);
        crate::doctor::local_model_line(&probe, dir.join(".venv").is_dir())
    })
    .await;
    match line {
        Ok(answer) => {
            *last = Some(LocalModelAnswer {
                when: std::time::Instant::now(),
                background,
                answer: answer.clone(),
            });
            answer
        }
        Err(error) => {
            let text = said!("settings.models.localUnchecked", reason = error.to_string());
            crate::doctor::untested("local_model", crate::doctor::Status::Warn, text, None)
        }
    }
}

/// Whether the system has openSkydive's login item switched on. The system is the only place that holds it.
#[tauri::command]
fn start_at_login(app: AppHandle) -> Result<bool, String> {
    login_item::for_app(&app)?
        .is_enabled()
        .map_err(|error| error.to_string())
}

/// Adds or removes openSkydive's login item. The item passes no argument: a start at login is an ordinary start.
#[tauri::command]
fn set_start_at_login(app: AppHandle, on: bool) -> Result<(), String> {
    let item = login_item::for_app(&app)?;
    let done = if on { item.enable() } else { item.disable() };
    done.map_err(|error| error.to_string())
}

/// Async: listing starts the helper, which takes a moment.
#[tauri::command]
async fn list_running_apps(app: AppHandle) -> Result<Vec<String>, Said> {
    running_apps::list(&bridge_dir(app.path().resource_dir().ok()))
}

/// Async: the check starts the helper, which takes a moment.
#[tauri::command]
async fn permission_status(app: AppHandle) -> Result<Permissions, Said> {
    permissions::check(&bridge_dir(app.path().resource_dir().ok()))
}

#[tauri::command]
async fn open_permission_guide(app: AppHandle) -> Result<(), Said> {
    permissions::request(&bridge_dir(app.path().resource_dir().ok()))
}

#[tauri::command]
async fn reset_permission(permission: permissions::Permission) -> Result<(), Said> {
    permissions::reset(permission)
}

#[tauri::command]
fn close_welcome(app: AppHandle, open: Option<bool>) {
    if let Some(welcome) = window(&app, WELCOME) {
        let _ = welcome.close();
    }
    if open == Some(true) {
        open_bar(&app);
    }
}

/// Whether the welcome window should open: the agent is missing a permission or what its model needs, or the person has
/// not seen the window's instructions yet (Windows and Linux).
fn needs_welcome(app: &AppHandle) -> bool {
    let granted = || permissions::check(&bridge_dir(app.path().resource_dir().ok())).is_ok_and(|given| given.all());
    let settings = app.state::<Core>().store.load();
    setup_is_needed(&settings, cfg!(target_os = "macos"), &login_env::lookup, &SystemVault, granted)
}

/// Demo clicks nothing and calls no model, so it needs neither permission nor a key.
fn setup_is_needed(
    settings: &Settings,
    mac: bool,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
    granted: impl FnOnce() -> bool,
) -> bool {
    let unseen = !mac && !settings.setup_seen;
    unseen || (!settings.model.is_demo() && !(model_is_ready(settings, shell, vault) && granted()))
}

/// Whether the model in use has its key, or its address when it is a server of the person's own.
fn model_is_ready(settings: &Settings, shell: &dyn Fn(&str) -> Option<String>, vault: &dyn KeyVault) -> bool {
    if let Some(brain) = settings.brain() {
        let lookup = key_lookup(shell, vault);
        return brain.needs().iter().all(|name| settings.variable(name, &lookup).is_some_and(|v| !v.is_empty()));
    }
    own_model_is_ready(settings, shell, vault)
}

/// The same for the model the person set, whether or not a realtime model runs the tasks.
fn own_model_is_ready(settings: &Settings, shell: &dyn Fn(&str) -> Option<String>, vault: &dyn KeyVault) -> bool {
    match required_variable(&settings.model.provider) {
        None => settings.model.provider != chatgpt::PROVIDER || chatgpt::is_ready(vault),
        Some(ADDRESS_VARIABLE) => settings.address_env(shell).is_some(),
        Some(key) => keys::find_key(key, shell, vault).is_some(),
    }
}

/// The window that opens by itself as the app starts.
#[derive(Debug, PartialEq, Eq)]
enum FirstWindow {
    Welcome,
    /// Settings, which says that a newer version runs: nothing else shows it after Install and restart.
    Updated,
}

/// Only one opens. What a task still misses comes before the news of an update.
fn first_window(demo: bool, needs_welcome: impl FnOnce() -> bool, updated: bool) -> Option<FirstWindow> {
    if !demo && needs_welcome() {
        return Some(FirstWindow::Welcome);
    }
    updated.then_some(FirstWindow::Updated)
}

/// The check starts the helper and may ask the login shell for the key: off the main thread.
fn open_first_window(app: AppHandle, updated: bool) {
    std::thread::spawn(move || {
        let Some(first) = first_window(demo_from_env(), || needs_welcome(&app), updated) else { return };
        let shown = app.clone();
        let _ = app.run_on_main_thread(move || match first {
            FirstWindow::Welcome => show_welcome(&shown),
            FirstWindow::Updated => show_settings(&shown, "updated"),
        });
    });
}

fn show_welcome(app: &AppHandle) {
    if let Some(existing) = window(app, WELCOME) {
        let _ = existing.show();
        let _ = existing.set_focus();
        return;
    }
    let url = WebviewUrl::App("index.html?view=welcome".into());
    let shown = WebviewWindowBuilder::new(app, WELCOME, url)
        .title(native_text_now(app).windows.welcome)
        .browser_accelerator_keys(RELOADS)
        .inner_size(520.0, 680.0)
        .resizable(false)
        .center()
        .build()
        .map(|w| w.set_focus());
    let core = app.state::<Core>();
    if !cfg!(target_os = "macos") && shown.is_ok() && !core.store.load().setup_seen {
        if let Err(error) = core.store.mark_setup_seen() {
            eprintln!("openSkydive: could not note that setup was shown: {error}");
        }
    }
}

/// What prerequisites are still missing for running a real task with the current settings.
#[derive(Debug, Clone, Default, PartialEq, Eq, serde::Serialize)]
struct SetupGaps {
    model: bool,
    accessibility: bool,
    screen: bool,
}

fn compute_setup_gaps(
    settings: &Settings,
    mac: bool,
    env_fake: bool,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
    perms: impl FnOnce() -> Permissions,
) -> SetupGaps {
    if env_fake || settings.model.is_demo() {
        return SetupGaps::default();
    }
    let model = match settings.brain() {
        Some(brain) => !crate::brain::status(brain, settings, !mac && cfg!(target_os = "linux"), &key_lookup(shell, vault)).available,
        None => !model_is_ready(settings, shell, vault),
    };
    let (accessibility, screen) = if mac {
        let given = perms();
        (!given.accessibility, !given.screen)
    } else {
        (false, false)
    };
    SetupGaps { model, accessibility, screen }
}

/// Reports what the person's current usage mode is missing before a real task can run (never flags unused cloud voice).
#[tauri::command]
async fn setup_gaps(app: AppHandle) -> SetupGaps {
    let settings = app.state::<Core>().store.load();
    let dir = bridge_dir(app.path().resource_dir().ok());
    let env_fake = demo_from_env();
    tauri::async_runtime::spawn_blocking(move || {
        compute_setup_gaps(&settings, cfg!(target_os = "macos"), env_fake, &login_env::lookup, &SystemVault, || {
            permissions::check(&dir).unwrap_or(Permissions { accessibility: true, screen: true })
        })
    })
    .await
    .unwrap_or_default()
}

/// Switches the saved model to Demo from the overlay panel so a person who skipped setup can try it safely.
#[tauri::command]
fn use_demo_model(app: AppHandle, core: tauri::State<'_, Core>) -> Result<(), Said> {
    change_settings(app, core, |settings| settings.model = crate::model_ref::ModelRef::demo())
}

/// Async: building a window from a sync command can deadlock on Windows.
#[tauri::command]
async fn open_welcome(app: AppHandle) {
    show_welcome(&app);
}

/// Async: building a window from a sync command can deadlock on Windows.
#[tauri::command]
async fn open_settings(app: AppHandle, pane: Option<String>) {
    show_settings(&app, pane.as_deref().unwrap_or("models"));
}

// ---- windows, tray, shortcuts ---------------------------------------------

/// Whether the browser's own keys, F5 and Ctrl+R among them, work in our windows on Windows: only while developing. A
/// page loaded again loses what it shows. `keepPage` (src/ui/keepPage.ts) does the same for the menu, on every system.
const RELOADS: bool = cfg!(debug_assertions);

fn show_settings(app: &AppHandle, pane: &str) {
    if let Some(existing) = window(app, SETTINGS) {
        let _ = existing.emit("show-pane", pane);
        let _ = existing.show();
        let _ = existing.set_focus();
        return;
    }
    let url = WebviewUrl::App(format!("index.html?view=settings&pane={pane}").into());
    let _ = WebviewWindowBuilder::new(app, SETTINGS, url)
        .title(native_text_now(app).windows.settings)
        .browser_accelerator_keys(RELOADS)
        .inner_size(860.0, 620.0)
        .min_inner_size(720.0, 520.0)
        .build()
        .map(|w| w.set_focus());
}

/// Native glass behind the bar: vibrancy on macOS. It is square here; `round_corners` clips the whole window,
/// anti-aliased. On Windows `round_corners` draws the glass itself (glass.rs).
#[cfg(target_os = "macos")]
fn glass_effect() -> tauri::utils::config::WindowEffectsConfig {
    use tauri::window::{Effect, EffectState, EffectsBuilder};
    EffectsBuilder::new().effect(Effect::HudWindow).state(EffectState::Active).build()
}

/// Kept: on Linux the menu must outlive the call that opens it.
struct MascotMenu {
    hide: MenuItem<tauri::Wry>,
    menu: Menu<tauri::Wry>,
}

fn hides_mascot(menu_choice: &str) -> bool {
    menu_choice == HIDE_MASCOT
}

fn build_mascot_menu(app: &AppHandle) -> tauri::Result<()> {
    let hide = MenuItemBuilder::with_id(HIDE_MASCOT, native_text_now(app).menu.hide_mascot).build(app)?;
    let menu = MenuBuilder::new(app).item(&hide).build()?;
    app.manage(MascotMenu { hide, menu });
    // This hears every menu's choices, the tray's too.
    app.on_menu_event(|app, event| {
        if hides_mascot(event.id.as_ref()) {
            hide_mascot(app);
        }
    });
    Ok(())
}

fn build_desktop(app: &AppHandle, timers: Option<String>) -> tauri::Result<()> {
    build_overlay_windows(app)?;
    if let Some(path) = timers {
        crate::alarm_window::start(app, PathBuf::from(path))?;
    } else {
        eprintln!("openSkydive: timers are unavailable because the profile path cannot be passed to the bridge");
    }
    build_tray(app)
}

/// Sizes the bar and the mascot again for the page zoom the system has now.
#[cfg(target_os = "linux")]
fn fit_page_zoom(app: &AppHandle) {
    tell_room(app);
    place_again(app);
    if let Some(mascot) = window(app, MASCOT) {
        let _ = mascot.set_size(LogicalSize::new(mascot_size(), mascot_size()));
        move_mascot(&mascot, &app.state::<Core>());
    }
}

fn build_overlay_windows(app: &AppHandle) -> tauri::Result<()> {
    #[cfg(target_os = "linux")]
    {
        let zoomed = app.clone();
        follow_page_zoom(move || fit_page_zoom(&zoomed));
    }
    let bar = WebviewWindowBuilder::new(app, BAR, WebviewUrl::App("index.html?view=bar".into()))
        .title("openSkydive")
        .transparent(true)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .shadow(false)
        .visible(false)
        .visible_on_all_workspaces(true)
        // Kept out of screen captures, so the agent never sees the overlay in its screenshots.
        .content_protected(hidden_from_capture())
        .accept_first_mouse(true)
        .browser_accelerator_keys(RELOADS)
        .inner_size(600.0, 92.0);
    #[cfg(target_os = "macos")]
    let bar = bar.effects(glass_effect());
    // On Linux a window that is not resizable stays at least 200 pixels tall (GTK), as the edge ring's strips did:
    // the bar's pill (48 px while a task acts) kept a 200 px window, and its clear lower part lay over the window
    // being worked on, so the screen stream counted that window as covered. The bar has no frame to drag it larger.
    #[cfg(target_os = "linux")]
    let bar = bar.resizable(true);
    let bar = bar.build()?;
    round_corners(&bar);
    follow_pointer(&bar);
    let told = app.clone();
    bar.on_window_event(move |event| {
        use tauri::WindowEvent::{Moved, ScaleFactorChanged};
        if matches!(event, Moved(_) | ScaleFactorChanged { .. }) {
            tell_room(&told);
        }
    });
    // Windows that only show something: they never take a click or the keyboard.
    let passive = |label: &str, page: &str| WebviewWindowBuilder::new(app, label, WebviewUrl::App(page.into()))
        .transparent(true)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .shadow(false)
        .focused(false)
        .focusable(false)
        .visible_on_all_workspaces(true)
        .visible(false)
        // Kept out of screen captures, so the agent never sees the overlay in its screenshots.
        .content_protected(hidden_from_capture());
    let ink = passive(INK, "index.html?view=ink").title("openSkydive ink").build()?;
    // On Linux the bar's buttons have the system's tooltips.
    #[cfg(not(target_os = "linux"))]
    above_the_dock(&passive(CHIP, "index.html?view=chip").title("openSkydive names").build()?.as_ref().window());
    WebviewWindowBuilder::new(app, MASCOT, WebviewUrl::App("index.html?view=mascot".into()))
        .title("openSkydive mascot")
        .transparent(true)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        // As for the bar: GTK keeps a window that is not resizable at least 200 pixels tall.
        .resizable(cfg!(target_os = "linux"))
        .shadow(false)
        .focused(false)
        .visible_on_all_workspaces(true)
        // Kept out of screen captures, so the agent never sees the overlay in its screenshots.
        .content_protected(hidden_from_capture())
        .accept_first_mouse(true)
        .inner_size(mascot_size(), mascot_size())
        .visible(false)
        .build()?;
    build_mascot_menu(app)?;
    let ink = ink.as_ref().window();
    above_the_dock(&ink);
    overlay_window::keep_passing_clicks(&ink);
    follow_compositor(&ink);
    for side in ring::SIDES {
        let strip = build_strip(app, side)?;
        above_the_dock(&strip);
        overlay_window::keep_passing_clicks(&strip);
    }
    Ok(())
}

/// One of the screen's edges, hidden. It is built smaller than its place (ring::BUILT_PX), so that it is never seen, or
/// pushed inside the screen's edge on Linux, at the default 800 by 600.
pub(crate) fn build_strip(app: &AppHandle, side: &str) -> tauri::Result<Window> {
    tauri::window::WindowBuilder::new(app, side)
        .title("openSkydive ring")
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        // On Linux a strip that is not resizable stays at least 200 pixels thick (GTK).
        .resizable(cfg!(target_os = "linux"))
        .inner_size(ring::BUILT_PX, ring::BUILT_PX)
        .shadow(false)
        .focused(false)
        .focusable(false)
        .visible_on_all_workspaces(true)
        // Kept out of screen captures, so the agent never sees the overlay in its screenshots.
        .content_protected(hidden_from_capture())
        .visible(false)
        .build()
}

/// Tells the bar's page where the pointer is: the small bar never has the keyboard.
#[cfg(target_os = "macos")]
fn follow_pointer(bar: &WebviewWindow) {
    let app = bar.app_handle().clone();
    let asked = bar.with_webview(move |webview| {
        let view = webview.inner().cast::<objc2::runtime::AnyObject>();
        if view.is_null() {
            return;
        }
        let tell = move |at: Option<(f64, f64)>| {
            let _ = app.emit_to(BAR, "bar-pointer", at);
        };
        // SAFETY: the window's live web view, and Tauri runs this on the main thread.
        unsafe { crate::pointer::follow(view, Box::new(tell)) };
    });
    if let Err(error) = asked {
        eprintln!("openSkydive: the bar cannot follow the pointer: {error}");
    }
}

#[cfg(not(target_os = "macos"))]
fn follow_pointer(_bar: &WebviewWindow) {}

/// Shows the four edge strips in the ring's colour, or hides them. A strip is a plain window with no web view.
fn show_ring(app: &AppHandle, next: Ring) {
    let strips: Vec<Window> = ring::SIDES.iter().filter_map(|side| app.get_window(side)).collect();
    let Some(color) = next.color() else {
        for strip in &strips {
            let _ = strip.hide();
        }
        return;
    };
    let Some(screen) = strips.first().and_then(|strip| strip.primary_monitor().ok().flatten()) else {
        return;
    };
    let (at, size) = (screen.position(), screen.size());
    let rects = ring::strips(at.x, at.y, size.width, size.height, screen.scale_factor());
    for (strip, rect) in strips.iter().zip(rects) {
        let _ = strip.set_background_color(Some(color.into()));
        show_strip(strip, rect);
    }
}

pub(crate) fn show_strip(strip: &Window, rect: ring::Rect) {
    let place = || {
        let _ = strip.set_position(PhysicalPosition::new(rect.x, rect.y));
        let _ = strip.set_size(PhysicalSize::new(rect.w, rect.h));
    };
    if cfg!(windows) {
        place();
    }
    if !strip.is_visible().unwrap_or(false) {
        let _ = overlay_window::show_passing_clicks(strip);
    }
    // Also once it is up: at this level, showing it on a Mac moves it off the top of the screen.
    place();
}

fn show_ink(ink: &Window) -> tauri::Result<()> {
    overlay_window::show_passing_clicks(ink)?;
    // Placed once it is up: at this level, showing it moves it off the top of the screen.
    cover_screen(ink);
    Ok(())
}

/// Without a compositor, X draws the see-through ink as a black screen over everything, so it stays hidden there.
#[cfg(target_os = "linux")]
fn see_through(ink: &Window) -> bool {
    use gtk::prelude::WidgetExt;
    ink.gtk_window()
        .is_ok_and(|window| window.screen().is_some_and(|screen| screen.is_composited()))
}

#[cfg(not(target_os = "linux"))]
fn see_through(_ink: &Window) -> bool {
    true
}

/// The compositor can stop or start while the app runs: the ink hides with it and comes back with it, if a guide
/// mark still wants it. The edge strips are solid, so they need no compositor.
#[cfg(target_os = "linux")]
fn follow_compositor(ink: &Window) {
    use gtk::prelude::WidgetExt;
    let Some(screen) = ink.gtk_window().ok().and_then(|window| window.screen()) else {
        return;
    };
    let ink = ink.clone();
    screen.connect_composited_changed(move |screen| {
        if screen.is_composited() && ink.state::<Core>().marks.lock().unwrap().ink {
            let _ = show_ink(&ink);
        } else {
            let _ = ink.hide();
        }
        place_mascot(ink.app_handle());
    });
}

#[cfg(not(target_os = "linux"))]
fn follow_compositor(_ink: &Window) {}

/// macOS window levels: the Dock draws at 20, so the ink must sit higher to mark a Dock icon.
const DOCK_LEVEL: isize = 20;
/// NSStatusWindowLevel: above the Dock, below menus and system alerts.
const INK_LEVEL: isize = 25;
/// NSPopUpMenuWindowLevel: menus must still open over the ink.
const POP_UP_MENU_LEVEL: isize = 101;
const _: () = assert!(INK_LEVEL > DOCK_LEVEL && INK_LEVEL < POP_UP_MENU_LEVEL);

/// Raises the ink and the edge strips above the Dock, so a guide circle around a Dock icon is not hidden under it.
#[cfg(target_os = "macos")]
fn above_the_dock(window: &Window) {
    let Ok(ns_window) = window.ns_window() else { return };
    let ns_window = ns_window.cast::<objc2::runtime::AnyObject>();
    if ns_window.is_null() {
        return;
    }
    // SAFETY: Tauri hands back this window's live NSWindow, and setup runs on the main thread.
    unsafe {
        let _: () = objc2::msg_send![ns_window, setLevel: INK_LEVEL];
    }
}

#[cfg(not(target_os = "macos"))]
fn above_the_dock(_window: &Window) {}

/// Matches `--radius` in glass.css, so the window's edge and the CSS border share one curve.
#[cfg(any(windows, target_os = "macos"))]
pub(crate) const BAR_RADIUS: f64 = 24.0;

/// Rounds the bar by clipping its content view's layer, which Core Animation anti-aliases at any scale.
#[cfg(target_os = "macos")]
fn round_corners(window: &WebviewWindow) {
    let Ok(ns_window) = window.ns_window() else { return };
    let ns_window = ns_window.cast::<objc2::runtime::AnyObject>();
    if ns_window.is_null() {
        return;
    }
    // SAFETY: Tauri hands back this window's live NSWindow, setup runs on the main thread, and a
    // window always has a content view.
    unsafe {
        let view: *mut objc2::runtime::AnyObject = objc2::msg_send![ns_window, contentView];
        clip_view(view);
    }
}

/// Makes the view layer-backed and clips it, and everything drawn inside it, to `BAR_RADIUS`.
///
/// # Safety
/// `view` must be a live NSView.
#[cfg(target_os = "macos")]
unsafe fn clip_view(view: *mut objc2::runtime::AnyObject) {
    let _: () = objc2::msg_send![view, setWantsLayer: true];
    let layer: *mut objc2::runtime::AnyObject = objc2::msg_send![view, layer];
    if layer.is_null() {
        return;
    }
    let _: () = objc2::msg_send![layer, setCornerRadius: BAR_RADIUS];
    let _: () = objc2::msg_send![layer, setMasksToBounds: true];
}

#[cfg(windows)]
use crate::glass::round_corners;

#[cfg(not(any(windows, target_os = "macos")))]
fn round_corners(_window: &WebviewWindow) {}

/// As `.mascot` in glass.css: the picture and its shadow, no larger, since the window takes clicks everywhere it covers.
const MASCOT_PX: f64 = 136.0;

/// The mascot window's side in logical pixels.
fn mascot_size() -> f64 {
    let (side, _) = size_in_logical(MASCOT_PX, MASCOT_PX, page_zoom());
    side
}

/// Shows or hides the mascot, only when its own setting changed.
fn apply_look(app: &AppHandle, before: &Settings, after: &Settings) {
    if before.switches_mascot(after) {
        app.state::<Core>().mascot_away.lock().unwrap().switched();
        place_mascot(app);
    }
}

/// The screen the mascot goes to, and its place there.
fn origin_of_mascot(mascot: &WebviewWindow, core: &Core) -> Option<(Area, (f64, f64))> {
    let (home, _) = work_area(mascot)?;
    let spot = *core.mascot_spot.lock().unwrap();
    let areas = work_areas(mascot);
    Some((mascot_area(spot, home, &areas), mascot_origin(spot, home, &areas, mascot_size())))
}

fn move_mascot(mascot: &WebviewWindow, core: &Core) {
    if let Some((area, (x, y))) = origin_of_mascot(mascot, core) {
        let _ = mascot.set_position(desktop_position(area, x, y));
    }
}

/// Shows the mascot in its corner or where it was dragged, or hides it, as its switch, its menu and the desktop ask.
fn place_mascot(app: &AppHandle) {
    let Some(mascot) = window(app, MASCOT) else { return };
    let core = app.state::<Core>();
    let can_draw = see_through(&mascot.as_ref().window());
    let away = *core.mascot_away.lock().unwrap();
    if mascot_shows(core.store.load().show_mascot, can_draw, away) {
        move_mascot(&mascot, &core);
        let _ = overlay_window::show(&mascot.as_ref().window());
        // Queued after the show, which Linux needs (tao#1409); asked here, a window just shown may still say hidden.
        let ring = core.marks.lock().unwrap().ring;
        let_clicks_past(&mascot, ring.agent_clicks());
    } else {
        let _ = mascot.hide();
    }
}

/// The agent's clicks go through the mascot while it acts; yours land on it the rest of the time.
fn let_agent_click_past_mascot(app: &AppHandle, ring: Ring) {
    let Some(mascot) = window(app, MASCOT) else { return };
    if mascot.is_visible().is_ok_and(|shown| shown) {
        let_clicks_past(&mascot, ring.agent_clicks());
    }
}

fn let_clicks_past(mascot: &WebviewWindow, on: bool) {
    if let Err(error) = overlay_window::pass_clicks(&mascot.as_ref().window(), on) {
        eprintln!("openSkydive: could not change whether the mascot takes clicks: {error}");
    }
}

/// The menu bar glyph: one colour, drawn as a template so macOS tints it for light and dark menu bars.
const TRAY_GLYPH: tauri::image::Image<'static> = tauri::include_image!("icons/tray-template.png");
/// The app icon, shown beside the name at the top of the tray menu.
const MENU_ICON: tauri::image::Image<'static> = tauri::include_image!("icons/32x32.png");

const TRAY: &str = "main";

/// The menus' and windows' words, in the interface's language now.
fn native_text_now(app: &AppHandle) -> NativeText {
    native_text(app.state::<Core>().store.load().ui_language)
}

/// Puts the menus and the open windows' titles in the language picked just now.
fn refresh_native_text(app: &AppHandle, language: UiLanguage) {
    refresh_tray(app);
    let words = native_text(language);
    let renamed = app.state::<MascotMenu>().hide.set_text(words.menu.hide_mascot);
    let titles = [(SETTINGS, words.windows.settings), (WELCOME, words.windows.welcome)];
    let titled = titles.iter().filter_map(|(label, title)| window(app, label).map(|open| open.set_title(title)));
    for failed in std::iter::once(renamed).chain(titled).filter_map(Result::err) {
        eprintln!("openSkydive: could not change a menu or title to the new language: {failed}");
    }
}

fn tray_menu(app: &AppHandle, update: Option<&Update>) -> tauri::Result<Menu<tauri::Wry>> {
    let words = native_text_now(app).menu;
    let menu = MenuBuilder::new(app).icon("about", "openSkydive", MENU_ICON);
    let menu = match update {
        Some(update) => menu.text("update", words.update(&update.version)),
        None => menu,
    };
    menu.separator()
        .text("open", &words.open)
        .text("history", &words.history)
        .text("settings", &words.settings)
        .text("welcome", words.welcome())
        .separator()
        .text("quit", &words.quit)
        .build()
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let tray = TrayIconBuilder::with_id(TRAY)
        .menu(&tray_menu(app, None)?)
        .tooltip("openSkydive")
        .show_menu_on_left_click(false);
    // macOS menu bars take a template glyph; Windows trays show the full-colour app icon.
    let tray = if cfg!(target_os = "macos") {
        tray.icon_templated(TRAY_GLYPH)
    } else {
        match app.default_window_icon() {
            Some(icon) => tray.icon(icon.clone()),
            None => tray,
        }
    };
    tray.on_tray_icon_event(|tray, event| {
        if let TrayIconEvent::Click {
            button: MouseButton::Left,
            button_state: MouseButtonState::Up,
            ..
        } = event
        {
            shortcut_fired(tray.app_handle(), "toggle");
        }
    })
    .on_menu_event(|app, event| match event.id.as_ref() {
        "open" | "about" => shortcut_fired(app, "toggle"),
        "history" => show_settings(app, "history"),
        "settings" => show_settings(app, "models"),
        "welcome" => show_welcome(app),
        "update" => {
            if let Err(error) = open_update(app.state::<Core>()) {
                eprintln!("openSkydive: {error}");
            }
        }
        "quit" => app.exit(0),
        _ => {}
    })
    .build(app)?;
    Ok(())
}

/// Keeps what the last check found and shows it in the tray menu.
fn set_update(app: &AppHandle, found: Option<Update>) {
    *app.state::<Core>().update.lock().unwrap() = found;
    refresh_tray(app);
}

fn refresh_tray(app: &AppHandle) {
    let handle = app.clone();
    let shown = app.run_on_main_thread(move || {
        let found = handle.state::<Core>().update.lock().unwrap().clone();
        let menu = tray_menu(&handle, found.as_ref());
        match (handle.tray_by_id(TRAY), menu) {
            (Some(tray), Ok(menu)) => {
                if let Err(error) = tray.set_menu(Some(menu)) {
                    eprintln!("openSkydive: could not update the tray menu: {error}");
                }
            }
            (None, _) => eprintln!("openSkydive: the tray icon is missing"),
            (_, Err(error)) => eprintln!("openSkydive: could not build the tray menu: {error}"),
        }
    });
    if let Err(error) = shown {
        eprintln!("openSkydive: could not update the tray menu: {error}");
    }
}

struct UpdateHost(AppHandle);

impl update::Host for UpdateHost {
    fn checks_on(&self) -> bool {
        self.0.state::<Core>().store.load().check_updates
    }
    fn now(&self) -> SystemTime {
        SystemTime::now()
    }
    fn show(&self, update: Option<Update>) {
        set_update(&self.0, update);
    }
    fn checked(&self, outcome: LastCheck) {
        *self.0.state::<Core>().last_check.lock().unwrap() = outcome;
    }
    fn log(&self, error: &CheckError) {
        eprintln!("openSkydive: update check: {}", error.said());
    }
}

/// Checks for a newer release at launch and every day after, while the Settings switch is on.
fn watch_updates(app: AppHandle, nudges: mpsc::Receiver<Wake>) {
    let running = app.package_info().version.to_string();
    match Version::parse(&running) {
        Some(current) => update::watch(&UpdateHost(app), &Curl, current, Os::current(), &nudges, update::DAILY),
        None => eprintln!("openSkydive: not checking for updates, {running} is not a release version"),
    }
}

fn nudge_update_check(core: &Core, before: &Settings, after: &Settings) {
    if let Err(error) = update::nudge_on_change(&core.update_nudge, before.check_updates, after.check_updates) {
        eprintln!("openSkydive: the update check is not running: {error}");
    }
}

/// Sends another agent's request to the bar's page, or holds it until the page listens. `id`: the one its reply waits under.
fn ask_page(app: &AppHandle, action: &RemoteAction, id: Option<String>) {
    let Some(mut request) = action.overlay_request() else { return };
    // The overlay names this id when it starts the task or answers about the mode, or tells the core it could not.
    if let Some(id) = &id {
        request["request"] = id.clone().into();
    }
    let core = app.state::<Core>();
    // Sent while the lock is held, so a request never overtakes the ones handed over when the page listens.
    let mut inbox = core.bar_inbox.lock().unwrap();
    let (now_sent, dropped) = inbox.take(request, id.filter(|_| action.starts_task()), Instant::now());
    turn_down(&core, dropped);
    match now_sent {
        Some(request) => {
            let _ = app.emit_to(BAR, "remote", request);
        }
        None if action.starts_task() => show_bar_for_held_request(app),
        None => {}
    }
}

/// Opens or closes the door for other agents. The token changes every time it opens.
fn set_remote(app: &AppHandle, on: bool) {
    let core = app.state::<Core>();
    let mut remote = core.remote.lock().unwrap();
    *remote = None;
    // A request from before belongs to a door that is closed now; its client is gone with it.
    core.pending_remote.clear();
    core.pending_mode.clear();
    core.bar_inbox.lock().unwrap().clear();
    let _ = std::fs::remove_file(&core.mcp_file);
    if !on {
        return;
    }
    let token = remote::new_token();
    let handle = app.clone();
    let hub = RemoteHub::start(token.clone(), with_callers(app, move |action, reply| {
        let core = handle.state::<Core>();
        if core.remote.lock().unwrap().is_none() {
            return;
        }
        if let Some(line) = action.bridge_line() {
            if let RemoteAction::Step { id, .. } = &action {
                core.pending_steps.lock().unwrap().insert(id.clone(), reply);
            }
            let _ = core.commands.lock().unwrap().send(line);
            return;
        }
        let mut request_id = None;
        if action.starts_task() {
            if let Some(line) = judge_on_main(&handle) {
                return reply.send(&line);
            }
            match core.pending_remote.hold((reply, action.stays()), Instant::now()) {
                Ok(id) => request_id = Some(id),
                Err((reply, _)) => return reply.send(&remote::rejected("busy")),
            }
        } else if let RemoteAction::SetMode(_) = action {
            match core.pending_mode.hold(reply, Instant::now()) {
                Ok(id) => request_id = Some(id),
                Err(reply) => return reply.send(&remote::mode_answer(Some(remote::MODE_WAITS))),
            }
        }
        // New work taken from another agent, or a stop, ends any area agreement; a task turned down leaves it.
        if action.starts_task() || action == RemoteAction::Stop {
            on_main_with_hands(&handle, |hands, host| hands.remote_instruction(host));
        }
        ask_page(&handle, &action, request_id);
    }));
    match hub {
        Ok(hub) => {
            if remote::write_connection_file(&core.mcp_file, hub.port(), &token).is_ok() {
                *remote = Some(hub);
            }
        }
        Err(error) => eprintln!("openSkydive: could not open the MCP socket: {error}"),
    }
}

fn bind_shortcuts(app: &AppHandle, settings: &Settings) {
    let registry = app.global_shortcut();
    let _ = registry.unregister_all();
    let core = app.state::<Core>();
    let mut bound = core.bound.lock().unwrap();
    bound.clear();
    let resolved = shortcuts::resolve(Platform::current(), &settings.shortcuts);
    let second = shortcuts::second_open_key(Platform::current(), &resolved);
    let both = second.map(|keys| ("toggle".to_string(), keys.to_string()));
    let mut refused = vec![];
    for (action, keys) in shortcuts::global_bindings(&resolved).into_iter().chain(both) {
        match keys.parse::<Shortcut>() {
            Ok(shortcut) if registry.register(shortcut).is_ok() => {
                bound.insert(shortcut.id(), action);
            }
            _ => {
                eprintln!("openSkydive: could not bind {keys} for {action}");
                refused.push(keys);
            }
        }
    }
    drop(bound);
    note_key_trouble(app, |trouble| trouble.open = shortcuts::open_key_lost(&resolved, second, &refused));
    if esc_wanted(&core) {
        register_escape(app);
    }
}

fn shortcut_fired(app: &AppHandle, action: &str) {
    match action {
        "escape" => {
            let core = app.state::<Core>();
            let bar_focused = window(app, BAR).and_then(|bar| bar.is_focused().ok()).unwrap_or(false);
            if key_hold::escape_owner(
                core.confirm_sheet_open.load(Ordering::SeqCst),
                bar_focused,
                core.hands_esc.load(Ordering::SeqCst),
            ) == EscapeOwner::Sheet
            {
                let _ = app.emit_to(BAR, "shortcut", "confirm-sheet-escape");
                return;
            }
            // While the bar lets clicks through, Esc is the stop key the pill names: one press puts the bar back and
            // stops the bridge from here; the overlay hears it too, to show the stop.
            let handle = app.clone();
            on_main_with_hands(app, move |hands, host| {
                let press_twice = || handle.state::<Core>().esc.lock().unwrap().press(Instant::now());
                if hands.esc_pressed(press_twice, host) {
                    let _ = handle.emit_to(BAR, "shortcut", "stop");
                }
            });
        }
        other => {
            let _ = app.emit_to(BAR, "shortcut", other);
        }
    }
}

/// Runs the MCP server instead of the app when the command line starts with `--mcp`.
fn serve_mcp_if_asked(package: &tauri::PackageInfo) {
    let command_line: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    match crate::mcp_mode::arguments(&command_line) {
        Some(Ok(arguments)) if crate::mcp_mode::print_config_asked(&arguments) => {
            std::process::exit(crate::mcp_mode::print_config());
        }
        Some(Ok(arguments)) if crate::mcp_mode::print_config_with_other_arguments(&arguments) => {
            std::process::exit(crate::mcp_mode::print_config_usage_error());
        }
        Some(Ok(arguments)) => {
            let resources = tauri::utils::platform::resource_dir(package, &tauri::Env::default());
            std::process::exit(crate::mcp_mode::serve(&bridge_dir(resources.ok()), &arguments));
        }
        Some(Err(argument)) => {
            eprintln!("openSkydive --mcp: this argument is not valid Unicode: {argument:?}");
            std::process::exit(2);
        }
        None => {}
    }
}

/// Checks the setup and exits instead of starting the app when the command line starts with `--doctor`.
fn check_setup_if_asked(context: &tauri::Context) {
    let command_line: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    let asked = match crate::doctor::options(&command_line) {
        None => return,
        Some(Ok(asked)) => asked,
        Some(Err(message)) => {
            eprintln!("openSkydive --doctor: {message}");
            std::process::exit(2);
        }
    };
    let store = FileStore::new(config_folder(context).join("settings.json"));
    let settings = store.load();
    if let Some(place) = store.problem() {
        eprintln!("openSkydive --doctor: settings.json could not be read in full ({place}). These checks may not use your model.");
    }
    let resources = tauri::utils::platform::resource_dir(context.package_info(), &tauri::Env::default());
    let background = background_input(&settings, demo_from_env());
    let dir = bridge_dir(resources.ok());
    std::process::exit(crate::doctor::check(
        &dir,
        &settings.model,
        settings.address_env(&login_env::lookup),
        &server_vault(&settings, None),
        &chatgpt_plan(dir.clone(), &system_folder(context)),
        asked,
        background,
    ));
}

/// The folder the app's path resolver gives as its config folder, which needs a running app.
fn config_folder(context: &tauri::Context) -> PathBuf {
    let platform = system_folder(context);
    let home = std::env::var(crate::dev_home::VARIABLE).ok();
    let (config, _) = crate::dev_home::folders(home.as_deref(), platform.clone(), platform);
    config
}

/// The same, whatever `OPENSKYDIVE_HOME` says.
fn system_folder(context: &tauri::Context) -> PathBuf {
    dirs::config_dir().unwrap_or_default().join(&context.config().identifier)
}

/// How long a copy that does not answer gets to end, such as one that an installer has just closed.
const ENDS_WITHIN: Duration = Duration::from_secs(5);

/// Claims the settings folder for this copy. When another copy runs on it, that one opens its bar and this one ends.
/// None on macOS, which itself opens an installed app once, and when it cannot be told whether another copy runs.
fn only_copy(context: &tauri::Context) -> Option<(Running, Asks)> {
    if cfg!(target_os = "macos") {
        return None;
    }
    let folder = config_folder(context);
    match one_copy::start(&folder, ENDS_WITHIN) {
        Ok(Start::First(running, asks)) => Some((running, asks)),
        Ok(Start::Second) => std::process::exit(one_copy::say_it_runs(&folder)),
        Err(error) => {
            eprintln!("openSkydive: could not tell whether it already runs, so it starts: {error}");
            None
        }
    }
}

/// Opens the bar for each later start of the app. On the main thread: when that hangs, no bar opens and the later start
/// must not end.
fn open_bar_when_asked(app: AppHandle, asks: Option<Asks>) {
    let Some(asks) = asks else { return };
    let take_up = move |ask: Ask| {
        let opening = app.clone();
        let _ = app.run_on_main_thread(move || {
            open_bar(&opening);
            ask.taken_up();
        });
    };
    std::thread::spawn(move || asks.each(take_up));
}

/// The bridge gives itself 3 s (server.CLOSE_SECONDS).
const BRIDGE_ENDS_WITHIN: Duration = Duration::from_secs(4);

/// The end of the app. A restart starts the next copy right after it, while this process still runs.
fn end_app(app: &AppHandle, running: Option<&Running>) {
    let close = || {
        close_windows(app);
        if let Some(Err(error)) = running.map(Running::end) {
            eprintln!("openSkydive: could not give up its settings folder: {error}");
        }
    };
    match app.try_state::<Core>() {
        Some(core) => wind_down(&core.plan, &core.agent, close),
        None => close(),
    }
}

/// In this order: once the windows are gone nobody can stop a task or cloud voice, so the bridge ends before them. The wait for
/// a renewal of the sign-in comes last: a second or two, and up to two minutes when OpenAI is slow.
fn wind_down(plan: &Plan, agent: &Arc<Agent>, close: impl FnOnce()) {
    plan.cancel(); // its helper would wait for the browser for minutes
    plan.end_renewals();
    agent.end(BRIDGE_ENDS_WITHIN);
    close();
    if let Err(why) = plan.settle(chatgpt::OTHERS_END_WITHIN) {
        eprintln!("openSkydive: {why}");
    }
}

/// At once, although the event loop has ended.
fn close_windows(app: &AppHandle) {
    for window in app.windows().values() {
        let _ = window.hide();
        #[cfg(target_os = "linux")] // where `hide` waits for the event loop
        if let Ok(window) = window.gtk_window() {
            gtk::prelude::WidgetExt::hide(&window);
        }
    }
    #[cfg(target_os = "linux")]
    if let Some(display) = gtk::gdk::Display::default() {
        display.flush();
    }
    drop(app.remove_tray_by_id(TRAY));
}

pub fn run() {
    let context = tauri::generate_context!();
    serve_mcp_if_asked(context.package_info());
    check_setup_if_asked(&context);
    let (running, asks) = only_copy(&context).unzip();
    let shortcut_plugin = tauri_plugin_global_shortcut::Builder::new()
        .with_handler(|app, shortcut, event| {
            if event.state() != ShortcutState::Pressed {
                return;
            }
            let action = app.state::<Core>().bound.lock().unwrap().get(&shortcut.id()).cloned();
            if let Some(action) = action {
                shortcut_fired(app, &action);
            }
        })
        .build();

    tauri::Builder::default()
        .plugin(shortcut_plugin)
        .plugin(crate::language::tell_pages())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(move |app| {
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            let home = std::env::var(crate::dev_home::VARIABLE).ok();
            let system_config = app.path().app_config_dir()?;
            let (config, data) = crate::dev_home::folders(
                home.as_deref(),
                system_config.clone(),
                app.path().app_data_dir()?,
            );
            let handle = app.handle().clone();
            let sink_handle = handle.clone();
            let sink = Arc::new(move |line: String| {
                if sink_handle.state::<Core>().agent.duplex.takes_over(&line) {
                    sink_handle.state::<crate::voice::Voice>().stop();
                }
                if [handle_key_line, hand_over_token].iter().any(|answers| answers(&sink_handle, &line)) {
                    return;
                }
                // A step's answer may carry screenshots: it goes to its sender only, never to the overlay.
                if let Some(id) = remote::reply_id(&line) {
                    let sender = sink_handle.state::<Core>().pending_steps.lock().unwrap().remove(&id);
                    if let Some(reply) = sender {
                        reply.send(&line);
                    }
                    return;
                }
                sink_handle.state::<Core>().callers.lock().unwrap().heard(&line);
                if let Some(hub) = sink_handle.state::<Core>().remote.lock().unwrap().as_ref() {
                    // Cut down to what remote clients may learn; see remote::for_remote.
                    hub.relay(&line);
                }
                let core = sink_handle.state::<Core>();
                // Held until the line is in the queue: a page loading now gets a step with the task (`show_live_task`) or
                // after it, once.
                let mut live = core.live.lock().unwrap();
                live.received(&line);
                if hands::concerns(&line) {
                    drop(live);
                    // The bar takes clicks again before the overlay shows what ended the agreement. Both this and
                    // a direct emit go through the event loop's one queue, so the order of lines is kept.
                    let shown = sink_handle.clone();
                    on_main_with_hands(&sink_handle, move |hands, host| {
                        if hands.received(&line, now_ms(), host) == Received::Forward {
                            let _ = shown.emit_to(BAR, "agent-event", line);
                        }
                    });
                    return;
                }
                let _ = sink_handle.emit_to(BAR, "agent-event", line);
            });
            let invocation_handle = handle.clone();
            let invocation = move || bridge_invocation(&invocation_handle);
            let agent = Arc::new(hands::new_agent(invocation, sink, hands_on_main(&handle)));
            let (commands, queue) = mpsc::channel::<String>();
            let worker = agent.clone();
            let tasks = handle.clone();
            std::thread::spawn(move || queue.iter().for_each(|line| send_line(&tasks, &worker, &line)));
            let spot_file = SpotFile::new(config.join("bar-spot.json"));
            let mascot_spot_file = SpotFile::new(config.join("mascot-spot.json"));
            let (nudge, nudges) = mpsc::channel();
            app.manage(crate::voice::Voice::default());
            let store = FileStore::new(config.join("settings.json"));
            // First, as the next two may write the file that tells an update from a new installation.
            let updated = store.note_version(&app.package_info().version.to_string());
            store.move_work_in_background();
            store.note_unnamed_entry(&login_env::lookup);
            let in_force = InForce::new(store.load());
            let timers = schedule_path(&data);
            app.manage(Core {
                agent,
                commands: Mutex::new(commands),
                escape_on: AtomicBool::new(false),
                confirm_sheet_open: AtomicBool::new(false),
                voice_busy: AtomicBool::default(),
                agent_keys: AtomicBool::new(false),
                hands_esc: AtomicBool::new(false),
                mascot_away: Mutex::default(),
                hands: Mutex::new(Hands::new()),
                store,
                live: Mutex::default(),
                in_force,
                history: History::new(data.join("history.jsonl")),
                notes: NotesFile::new(data.join("app-notes.json")),
                focus: Mutex::new(system_focus()),
                esc: Mutex::new(EscEsc::new()),
                bound: Mutex::new(HashMap::new()),
                key_trouble: Mutex::default(),
                remote: Mutex::new(None),
                plan: Arc::new(chatgpt_plan(bridge_dir(app.path().resource_dir().ok()), &system_config)),
                pending_remote: remote::Waiting::default(),
                pending_mode: remote::Waiting::default(),
                callers: Mutex::default(),
                bar_inbox: Mutex::new(BarInbox::default()),
                pending_steps: Mutex::new(HashMap::new()),
                placed: Mutex::new(None),
                told_room: Mutex::default(),
                asked: Mutex::new(None),
                spot: Mutex::new(saved_spot(&spot_file)),
                drag_from: Mutex::new(None),
                spot_file,
                mascot_spot: Mutex::new(saved_spot(&mascot_spot_file)),
                mascot_drag_from: Mutex::new(None),
                mascot_spot_file,
                update: Mutex::new(None),
                last_check: Mutex::new(LastCheck::NotYet),
                installer: Installer::default(),
                ready_update: Mutex::new(None),
                update_nudge: nudge,
                timers_file: timers.clone().unwrap_or_default(),
                mcp_file: std::env::var_os("OPENSKYDIVE_MCP_FILE")
                    .map(PathBuf::from)
                    .unwrap_or(data.join("mcp.json")),
                marks: Mutex::new(Marks::default()),
            });
            build_desktop(&handle, timers)?;
            let settings = handle.state::<Core>().store.load();
            bind_shortcuts(&handle, &settings);
            set_remote(&handle, settings.mcp_enabled);
            let watcher = handle.clone();
            std::thread::spawn(move || watch_updates(watcher, nudges));
            #[cfg(feature = "update-test")]
            install_test_update(&handle);
            place_mascot(&handle);
            start_bridge(&handle);
            open_bar_when_asked(handle.clone(), asks);
            open_first_window(handle.clone(), updated);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            send_command,
            remote_declined,
            remote_mode_answered,
            place_bar,
            show_chip,
            hide_chip,
            begin_bar_drag,
            drag_bar,
            end_bar_drag,
            reset_bar_spot,
            show_bar,
            bar_listening,
            hide_bar,
            take_focus,
            return_focus,
            set_escape,
            set_confirm_sheet_open,
            permission_status,
            list_running_apps,
            local_model_status,
            start_at_login,
            set_start_at_login,
            open_permission_guide,
            reset_permission,
            close_welcome,
            forward_state,
            set_marks,
            mascot_clicked,
            mascot_menu,
            begin_mascot_drag,
            drag_mascot,
            end_mascot_drag,
            get_settings,
            unread_settings,
            keep_mode,
            set_confirmation,
            save_settings,
            get_bindings,
            key_trouble,
            platform,
            record_history,
            list_history,
            clear_history,
            get_app_notes,
            add_app_note,
            remove_app_note,
            set_never_send_notes,
            key_status,
            recheck_keys,
            brain_status,
            store_key,
            voice_key,
            choose_voice,
            want_voice,
            check_voice,
            check_setup,
            check_model_setup,
            setup_gaps,
            use_demo_model,
            save_qwen_workspace,
            save_voice_chat,
            set_voice_busy,
            voice_busy,
            voice_in_use,
            voice_on_open,
            keep_voice_on,
            keep_voice_pictures,
            voice_models,
            download_voice_models,
            open_welcome,
            open_settings,
            update_status,
            check_for_update,
            install_update,
            cancel_install,
            open_update,
            is_forced_demo,
            open_key_page,
            chatgpt_status,
            chatgpt_sign_in,
            chatgpt_cancel,
            chatgpt_sign_out,
            chatgpt_models,
            open_chatgpt_usage,
            open_repository,
            open_release_notes,
            crate::voice::voice_status,
            crate::voice::voice_start,
            crate::voice::voice_stop,
            crate::alarm_window::ringing,
            crate::alarm_window::answer_alarm,
        ])
        .build(context)
        .expect("openSkydive failed to start")
        .run(move |app, event| {
            heed_other_copies(app, &event);
            if let RunEvent::Exit = event {
                end_app(app, running.as_ref());
            }
        });
}

#[cfg(test)]
mod tests {
    #[test]
    fn setup_connections_require_idle_non_private_non_demo_settings() {
        let normal = Settings::default();
        assert!(may_test_connections(&normal, false, false));
        assert!(!may_test_connections(&normal, true, false));
        assert!(!may_test_connections(&normal, false, true));
        let private = Settings { private_mode: true, ..Settings::default() };
        assert!(!may_test_connections(&private, false, false));
        let demo = Settings { model: crate::model_ref::ModelRef::demo(), ..Settings::default() };
        assert!(!may_test_connections(&demo, false, false));
    }

    #[test]
    fn setup_says_whether_a_session_was_opened_and_reports_a_failed_one_as_a_missing_requirement() {
        let row = |opened: Option<Result<(), &str>>| {
            let about = |message: Said| said!("core.setup.voice.row", id = "openai", message = message);
            serde_json::to_value(session_line("voice", about, opened)).unwrap()
        };
        let read = |row: &serde_json::Value| (row["status"].clone(), row["tested"].clone(), row["text"]["text"].clone());
        let said = |status: &str, tested: bool, text: &str| (status.into(), tested.into(), text.into());
        assert_eq!(read(&row(None)), said("ok", false, "Voice (openai): Configured. Connection not tested."));
        assert_eq!(read(&row(Some(Ok(())))), said("ok", true, "Voice (openai): Connected and closed."));
        let failed = row(Some(Err("Check your key.")));
        assert_eq!(read(&failed), said("missing", true, "Voice (openai): Check your key."));
        assert_eq!(failed["text"]["say"]["values"]["message"], "Check your key.");
    }

    #[test]
    fn setup_counts_the_speech_models_as_missing_only_when_a_download_would_help() {
        let row = |missing_bytes, problem: Option<&str>| {
            speech_models_line(Some(voice_setup::Models { missing_bytes, problem: problem.map(Said::from) })).text
        };
        assert_eq!([row(0, None), row(1, None), row(1, Some("p"))].map(|text| text.code().unwrap().rsplit('.').next().unwrap().to_string()), ["installed", "missing", "missing"]);
        assert_eq!([row(0, Some("p")), speech_models_line(None).text].map(|text| text.code().map(String::from)), [Some("core.setup.speechModels.unknown".into()), Some("core.setup.speechModels.unknown".into())]);
    }

    #[test]
    fn only_its_own_menu_choice_hides_the_mascot() {
        assert!(hides_mascot(HIDE_MASCOT));
        assert!(!hides_mascot("quit"));
    }

    #[test]
    fn a_task_the_page_starts_reaches_the_bridge_and_only_one_begun_outside_private_mode_reaches_history() {
        let dir = tempfile::tempdir().unwrap();
        let history = super::History::new(dir.path().join("history.jsonl"));
        let start = |task: &str| format!(r#"{{"dir":"command","type":"start","task":"{task}","text":"x","mode":"act"}}"#);
        for (task, private) in [("t1", true), ("t2", false)] {
            assert_eq!(super::line_from_page(start(task), private, &history), Some(start(task)));
            let entry = serde_json::json!({
                "atMs": 1, "request": task, "mode": "act", "outcome": "done", "summary": "ok", "steps": 1
            });
            history.record(task, &serde_json::from_value(entry).unwrap()).unwrap();
        }
        let requests: Vec<_> = history.list(10).into_iter().map(|entry| entry.request).collect();
        assert_eq!(requests, ["t2"]);
        let again = |task: &str, of: &str| format!(r#"{{"dir":"command","type":"start","task":"{task}","text":"x","mode":"act","retry_of":"{of}"}}"#);
        let write = |task: &str| {
            let entry = serde_json::json!({"atMs": 1, "request": task, "mode": "act", "outcome": "done", "summary": "ok", "steps": 1});
            history.record(task, &serde_json::from_value(entry).unwrap()).unwrap();
            history.list(1)[0].request.clone()
        };
        let sent = super::line_from_page(again("t3", "t1"), false, &history).unwrap();
        assert!(!sent.contains("retry_of"), "the bridge does not hear of it: {sent}");
        assert_eq!(write("t3"), "t2", "a private task tried again after Private mode is off");
        super::line_from_page(again("t4", "t2"), false, &history).unwrap();
        assert_eq!(write("t4"), "t4", "an ordinary one");
        let follow_up = again("t4", "t4").replace("start", "follow_up");
        let sent = super::line_from_page(follow_up, false, &history).unwrap();
        assert!(sent.contains("follow_up") && !sent.contains("retry_of"), "nor for a follow-up: {sent}");
        let voice = r#"{"dir":"command","type":"set_live_voice","on":true}"#;
        assert_eq!(super::line_from_page(voice.into(), true, &history), None);
        assert!(super::line_from_page(voice.into(), false, &history).is_some());
    }

    #[test]
    fn the_page_cannot_say_private_mode_or_turn_cloud_voice_on_in_it() {
        let on = r#"{"dir":"command","type":"set_live_voice","on":true}"#;
        let off = r#"{"dir":"command","type":"set_live_voice","on":false}"#;
        let private = r#"{"dir":"command","type":"private_mode","on":false}"#;
        assert!(super::voice_line_allowed(on, false) && super::voice_line_allowed(off, true));
        assert!(!super::voice_line_allowed(on, true));
        for kind in ["voice_pcm", "voice_device_reopens", "voice_device_failed"] {
            let frame = serde_json::json!({"type":kind,"dir":"command"}).to_string();
            assert!(!super::voice_line_allowed(&frame, false));
            assert!(!super::voice_line_allowed(&format!("{off}\n{frame}"), false));
        }
        assert!(!super::voice_line_allowed(private, false) && !super::voice_line_allowed("private_mode{", false));
        assert!(super::voice_line_allowed(r#"{"type":"pause"}"#, true));
    }

    use super::*;

    /// The highest alpha among the four corner pixels, and whether any pixel is fully drawn.
    fn corner_and_mark(image: &tauri::image::Image<'_>) -> (u8, bool) {
        let (w, h, rgba) = (image.width() as usize, image.height() as usize, image.rgba());
        let alpha = |x: usize, y: usize| rgba[(y * w + x) * 4 + 3];
        let corners = [alpha(0, 0), alpha(w - 1, 0), alpha(0, h - 1), alpha(w - 1, h - 1)];
        (corners.into_iter().max().unwrap(), rgba.chunks(4).any(|pixel| pixel[3] == 255))
    }

    #[test]
    fn desktop_schedule_is_absolute_when_the_bridge_changes_directory() {
        let path = schedule_path(std::path::Path::new("profile")).unwrap();
        let mut invocation = invocation_for(&Settings::default(), std::path::Path::new("bridge"), false, false);
        desktop_environment(&mut invocation, &path);
        let variable = invocation.env.iter().find(|(k, _)| k == "OPENSKYDIVE_TIMERS_FILE").unwrap();
        assert_eq!(invocation.cwd.join(&variable.1), std::env::current_dir().unwrap().join("profile/timers.json"));
    }

    #[cfg(unix)]
    #[test]
    fn desktop_schedule_disables_timers_for_an_unrepresentable_folder() {
        use std::os::unix::ffi::OsStrExt;
        let home = std::path::Path::new(std::ffi::OsStr::from_bytes(b"/profile/\xff"));
        assert!(schedule_path(home).is_none());
    }

    #[test]
    fn desktop_schedule_and_bridge_share_the_local_data_folder() {
        let home = tempfile::tempdir().unwrap();
        let data = home.path().join("我的 timers");
        std::fs::create_dir(&data).unwrap();
        let path = data.join("timers.json");
        let mut invocation = invocation_for(&Settings::default(), home.path(), false, false);
        desktop_environment(&mut invocation, path.to_str().unwrap());
        let variable = |key: &str| invocation.env.iter().find(|(k, _)| k == key).unwrap().1.clone();
        assert_eq!(variable("OPENSKYDIVE_BAR"), "1");
        let bridge = PathBuf::from(variable("OPENSKYDIVE_TIMERS_FILE"));
        assert_eq!(bridge, path);
        std::fs::write(&bridge, r#"{"version":1,"timers":[{"id":"a","kind":"timer","due":1}]}"#).unwrap();
        let mut alarm = crate::timers::display::Alarm::new(path);
        assert!(alarm.look(&crate::timers::Now::read().unwrap()));
        let shown = serde_json::to_value(alarm.shown()).unwrap();
        assert_eq!(shown["rings"][0]["late"], true);
        assert_eq!(shown["rings"][0]["id"], "a");
        alarm.answer(crate::timers::display::Answer::Stop, 1, &crate::timers::Now::read().unwrap()).unwrap();
        assert!(!bridge.exists());
    }

    #[test]
    fn choosing_demo_starts_the_bridge_with_fake_and_no_key_variable() {
        let settings = Settings {
            model: crate::model_ref::ModelRef::demo(),
            ..Settings::default()
        };
        let invocation = invocation_for(&settings, std::path::Path::new("/bridge"), false, false);
        assert!(invocation.args.iter().any(|arg| arg == "--fake"), "{:?}", invocation.args);
        assert!(invocation
            .env
            .contains(&("OPENSKYDIVE_PROVIDER".to_string(), "demo".to_string())));
        assert_eq!(key_variable(&settings.model.provider), None);
    }

    #[test]
    fn normal_mode_is_the_default_and_safe_mode_asks() {
        let args = |settings: &Settings| invocation_for(settings, std::path::Path::new("/bridge"), false, false).args;
        assert!(args(&Settings::default()).iter().any(|arg| arg == "--no-confirm"));
        let safe = Settings { confirm_risky: true, ..Settings::default() };
        assert!(!args(&safe).iter().any(|arg| arg == "--no-confirm"));
    }

    #[test]
    fn confirmation_levels_write_only_the_two_switches() {
        let mut settings = Settings { mode: crate::settings::OverlayMode::Dry, ..Settings::default() };
        apply_confirmation(&mut settings, ConfirmLevel::Risky);
        assert!(settings.confirm_risky && !settings.confirm_all);
        assert_eq!(settings.mode, crate::settings::OverlayMode::Dry);
        apply_confirmation(&mut settings, ConfirmLevel::All);
        assert!(settings.confirm_risky && settings.confirm_all);
        apply_confirmation(&mut settings, ConfirmLevel::Off);
        assert!(!settings.confirm_risky && !settings.confirm_all);
        assert_eq!(settings.mode, crate::settings::OverlayMode::Dry);
    }

    #[test]
    fn the_bridge_is_not_told_at_launch_whether_to_work_in_the_background() {
        // Each task says so with its mode (the overlay's Background mode), not the bridge's environment.
        let invocation = invocation_for(&Settings::default(), std::path::Path::new("/bridge"), false, false);
        assert!(!invocation.env.iter().any(|(name, _)| name == "OPENSKYDIVE_WORK_IN_BACKGROUND"));
    }

    #[test]
    fn changing_background_input_invalidates_the_local_tool_status() {
        let old = LocalModelAnswer {
            when: std::time::Instant::now(),
            background: false,
            answer: crate::doctor::line("local_model", crate::doctor::Status::Ok, "on".into(), None),
        };
        assert!(old.fresh_for(false));
        assert!(!old.fresh_for(true));
    }

    #[test]
    fn background_input_is_opt_in_for_real_windows_tasks_only() {
        let background = |settings: &Settings, fake, windows| {
            invocation_for(settings, std::path::Path::new("/bridge"), fake, windows)
                .env
                .into_iter()
                .find(|(name, _)| name == "OPENSKYDIVE_BACKGROUND_INPUT")
                .map(|(_, value)| value)
        };
        let picked: Settings = serde_json::from_str(r#"{"backgroundInput":true}"#).unwrap();
        assert_eq!(background(&Settings::default(), false, true).as_deref(), Some("0"));
        assert_eq!(background(&picked, false, true).as_deref(), Some("1"));
        assert_eq!(background(&picked, true, true).as_deref(), Some("0"));
        assert_eq!(background(&picked, false, false), None);
    }

    #[test]
    fn welcome_checks_the_active_qwen_workspace_without_the_fallback_provider() {
        let settings = Settings { task_model: crate::settings::TaskModel::QwenOmni, ..Settings::default() };
        let shell = |name: &str| {
            assert_ne!(Some(name), key_variable(&settings.model.provider));
            crate::brain::NEEDS.contains(&name).then(|| "provided".into())
        };
        assert!(!setup_is_needed(&settings, true, &shell, &OneKey(""), || true));
        assert!(setup_is_needed(&settings, true, &|_| None, &OneKey("OPENROUTER_API_KEY"), || true));
    }

    #[test]
    fn realtime_tasks_skip_the_configured_vault_key_except_in_private_mode() {
        use crate::settings::TaskModel;
        let mut settings = Settings::default();
        let configured = configured_task_key(&settings);
        assert!(configured.is_some());
        for model in [TaskModel::QwenOmni, TaskModel::GeminiLive] {
            settings.task_model = model;
            assert_eq!(configured_task_key(&settings), None);
            settings.private_mode = true;
            assert_eq!(configured_task_key(&settings), configured);
            settings.private_mode = false;
        }
    }

    #[test]
    fn a_bridge_is_started_early_only_with_the_key_its_agent_needs() {
        use crate::settings::TaskModel;
        let ready = |settings: &Settings, key: Option<&str>| {
            let mut invocation = invocation_for(settings, std::path::Path::new("/bridge"), false, false);
            invocation
                .env
                .extend(key.map(|name| (name.to_string(), "test-key".to_string())));
            has_what_it_needs(settings, &invocation)
        };
        let openrouter = Settings::default();
        assert!(ready(&openrouter, Some("OPENROUTER_API_KEY")));
        assert!(!ready(&openrouter, None));
        assert!(!ready(&openrouter, Some("OPENAI_API_KEY")));
        let local: Settings = serde_json::from_str(r#"{"model":{"provider":"ollama","model":"qwen"}}"#).unwrap();
        assert!(ready(&local, None));
        // A server of the person's own needs its address; its key is optional.
        let custom: Settings = serde_json::from_str(r#"{"model":{"provider":"custom","model":"m"}}"#).unwrap();
        assert!(ready(&custom, Some("OPENSKYDIVE_API_BASE")));
        assert!(!ready(&custom, Some("OPENSKYDIVE_API_KEY")));
        // A brain replaces the configured provider: its own key counts, and the configured model's does not.
        let streaming = Settings { task_model: TaskModel::GeminiLive, ..Settings::default() };
        assert!(ready(&streaming, Some("GEMINI_API_KEY")));
        assert!(!ready(&streaming, Some("OPENROUTER_API_KEY")));
        assert!(!ready(&Settings { task_model: TaskModel::QwenOmni, ..Settings::default() }, Some("DASHSCOPE_API_KEY")));
        assert!(ready(&Settings { model: crate::model_ref::ModelRef::demo(), ..streaming }, None));
    }

    #[test]
    fn a_gemini_key_kept_in_the_keychain_is_enough_for_streaming() {
        use crate::settings::TaskModel;
        let streaming = Settings { task_model: TaskModel::GeminiLive, ..Settings::default() };
        let vault = OneKey("GEMINI_API_KEY");
        let lookup = key_lookup(&|_| None, &vault);
        assert_eq!(crate::brain::check(&Settings::default(), &streaming, false, &lookup), Ok(()));
        let given = crate::brain::credentials(&streaming, &lookup);
        assert!(given.contains(&("GEMINI_API_KEY".into(), "test-key".into())), "{given:?}");
    }

    /// A keychain that has one key and stores nothing.
    struct OneKey(&'static str);

    impl KeyVault for OneKey {
        fn get(&self, variable: &str) -> Option<String> {
            (variable == self.0).then(|| "test-key".into())
        }
        fn set(&self, _: &str, _: &str) -> Result<(), Said> {
            Err("not in this test".into())
        }
    }

    fn address_in_shell(name: &str) -> Option<String> {
        (name == ADDRESS_VARIABLE).then(|| "http://from-shell/v1".into())
    }

    #[test]
    fn no_bridge_inherits_a_custom_servers_key_from_the_app() {
        let custom = r#"{"model":{"provider":"custom","model":"m"},"customAddress":"https://my-server/v1"}"#;
        let streaming = r#"{"model":{"provider":"custom","model":"m"},"customAddress":"https://my-server/v1","taskModel":"gemini-live"}"#;
        for json in ["{}", custom, streaming] {
            let settings: Settings = serde_json::from_str(json).unwrap();
            let mut invocation = invocation_for(&settings, std::path::Path::new("/bridge"), false, false);
            let value = |invocation: &Invocation| {
                let command = invocation.command();
                let found = command.get_envs().find(|(name, _)| *name == "OPENSKYDIVE_API_KEY");
                found.and_then(|(_, value)| value).map(|value| value.to_string_lossy().into_owned())
            };
            assert_eq!(value(&invocation).as_deref(), Some(""), "{json}");
            invocation.env.push(("OPENSKYDIVE_API_KEY".into(), "for-this-server".into()));
            assert_eq!(value(&invocation).as_deref(), Some("for-this-server"));
        }
    }

    #[test]
    fn the_key_status_names_the_providers_variable_and_what_was_found() {
        let status = |provider, shell: &dyn Fn(&str) -> Option<String>| {
            serde_json::to_value(key_status_of(provider, shell, &OneKey("OPENAI_API_KEY"))).unwrap()
        };
        let expected = |variable: Option<&str>, found: bool, address_found: bool| {
            let source = (found && variable.is_some()).then_some("keychain");
            serde_json::json!({ "variable": variable, "found": found, "source": source, "addressFound": address_found })
        };
        let in_shell = |name: &str| (name == "OPENAI_API_KEY").then(|| "test-key".to_string());
        assert_eq!(status("openai", &in_shell)["source"], "environment");
        assert_eq!(status("openai", &address_in_shell), expected(Some("OPENAI_API_KEY"), true, false));
        assert_eq!(status("anthropic", &|_| None), expected(Some("ANTHROPIC_API_KEY"), false, false));
        assert_eq!(status("ollama", &|_| None), expected(None, true, false));
        assert_eq!(status("custom", &address_in_shell), expected(Some("OPENSKYDIVE_API_KEY"), false, true));
        assert_eq!(status("custom", &|_| None), expected(Some("OPENSKYDIVE_API_KEY"), false, false));
    }

    /// The keychain of somebody who signed in to ChatGPT and, or not, allowed the use of the plan.
    struct SignedIn(bool);

    impl KeyVault for SignedIn {
        fn get(&self, variable: &str) -> Option<String> {
            match variable {
                chatgpt::ENTRY => Some(serde_json::json!({ "plan": self.0, "refresh": "refresh-1" }).to_string()),
                _ => None,
            }
        }
        fn set(&self, _: &str, _: &str) -> Result<(), Said> {
            Err("not in this test".into())
        }
    }

    #[cfg(unix)]
    #[test]
    fn the_bridge_has_ended_before_the_windows_close_and_the_app_waits_for_the_sign_in() {
        let folder = tempfile::tempdir().unwrap();
        let ended = folder.path().join("ended");
        let script = format!("echo up; while read -r line; do :; done; sleep 0.2; echo x > '{}'", ended.display());
        let bridge = move || Invocation { program: "/bin/sh".into(), args: vec!["-c".into(), script.clone()], cwd: "/".into(), env: vec![] };
        let (tell, told) = mpsc::channel();
        let tell = Mutex::new(tell);
        let agent = Arc::new(Agent::new(bridge, Arc::new(move |line| tell.lock().unwrap().send(line).unwrap())));
        agent.start(|_| true);
        assert_eq!(told.recv_timeout(Duration::from_secs(10)).unwrap(), "up");
        let lock = folder.path().join("chatgpt.lock");
        let renewal = std::fs::File::create(&lock).unwrap();
        renewal.lock().unwrap(); // another program renews, which the end waits for
        let plan = Plan::new(Arc::new(chatgpt::Keychain), Arc::new(chatgpt::Helper::new(|| unreachable!())), lock, chatgpt::clock);
        let mut closed = false;
        wind_down(&plan, &agent, || {
            closed = ended.is_file();
            renewal.unlock().unwrap();
        });
        assert!(closed, "a task could go on with nobody to stop it");
    }

    #[test]
    fn another_copys_sign_out_is_noticed_as_a_task_starts_or_the_sign_in_comes_to_the_front() {
        let folder = tempfile::tempdir().unwrap();
        let plan = Plan::new(Arc::new(chatgpt::Keychain), Arc::new(chatgpt::Helper::new(|| unreachable!())), folder.path().join("chatgpt.lock"), chatgpt::clock);
        let start = r#"{"dir":"command","type":"start","task":"t1","text":"x"}"#;
        assert!(!starts_after_a_change(&plan, start));
        std::fs::write(folder.path().join("chatgpt.mark"), "another").unwrap();
        assert!(!starts_after_a_change(&plan, r#"{"dir":"command","type":"stop","task":"t1"}"#));
        assert_eq!([start, start].map(|line| starts_after_a_change(&plan, line)), [true, false]);
        assert!(sign_in_in_front("settings", &WindowEvent::Focused(true)));
        assert!(!sign_in_in_front("settings", &WindowEvent::Focused(false)) && !sign_in_in_front("bar", &WindowEvent::Focused(true)));
    }

    #[test]
    fn a_chatgpt_plan_is_ready_once_the_person_signed_in_and_allowed_it() {
        let settings: Settings = serde_json::from_str(r#"{"model":{"provider":"chatgpt","model":"m"}}"#).unwrap();
        let in_shell = |_: &str| Some("sk-billed-by-the-call".to_string());
        let vaults: [(&dyn KeyVault, bool); 3] = [(&SignedIn(true), true), (&SignedIn(false), false), (&OneKey("OPENAI_API_KEY"), false)];
        for (vault, ready) in vaults {
            assert_eq!(model_is_ready(&settings, &in_shell, vault), ready);
            let status = key_status_of("chatgpt", &in_shell, vault);
            assert_eq!((status.found, status.variable, status.source.is_some()), (ready, None, false));
        }
        assert!(key_status_of("ollama", &in_shell, &SignedIn(false)).found);
        assert!(has_plan_token(&settings) && !has_plan_token(&Settings::default()), "a sign-out leaves another provider's bridge alone");
        assert_eq!(settings.address_env(&in_shell), None);
    }

    /// A keychain that counts what is read, with a sign-in and other keys.
    struct Counting(Mutex<Vec<String>>);

    impl chatgpt::Entries for Counting {
        fn read(&self, name: &str) -> Result<Option<String>, Said> {
            self.0.lock().unwrap().push(name.into());
            let sign_in = serde_json::json!({ "client_id": "c", "plan": true, "refresh": "r", "access": "a", "expires_at": u64::MAX });
            Ok(match name {
                chatgpt::ENTRY => Some(sign_in.to_string()),
                "OPENAI_API_KEY" | "OPENROUTER_API_KEY" => Some("sk-billed-by-the-call".into()),
                _ => None,
            })
        }
        fn write(&self, _: &str, _: &str) -> Result<(), Said> {
            unreachable!("nothing changes")
        }
        fn delete(&self, _: &str) -> Result<(), Said> {
            unreachable!("nothing changes")
        }
        fn splits(&self) -> bool {
            false
        }
        fn ask_again(&self, _: &str) {}
        fn forget(&self) {}
    }

    struct Known(Arc<crate::remembered::Remembered>);

    impl KeyVault for Known {
        fn get(&self, variable: &str) -> Option<String> {
            self.0.look_up(variable)
        }
        fn set(&self, _: &str, _: &str) -> Result<(), Said> {
            Err("not in this test".into())
        }
    }

    #[test]
    fn a_start_settings_three_tasks_and_a_check_read_the_sign_in_once_and_no_other_key() {
        let counting = Arc::new(Counting(Mutex::default()));
        let vault = Known(Arc::new(crate::remembered::Remembered::new(counting.clone())));
        let folder = tempfile::tempdir().unwrap();
        let nobody = chatgpt::Helper::new(|| unreachable!("OpenAI is not asked"));
        let plan = Plan::new(vault.0.clone(), Arc::new(nobody), folder.path().join("chatgpt.lock"), chatgpt::clock);
        let settings: Settings = serde_json::from_str(r#"{"model":{"provider":"chatgpt","model":"m"},"savedModels":[{"model":{"provider":"openai","model":"m"}}]}"#).unwrap();
        let none = |_: &str| None;
        let granted = || Permissions { accessibility: true, screen: true };

        assert!(!setup_is_needed(&settings, true, &none, &vault, || true));
        assert_eq!(compute_setup_gaps(&settings, true, false, &none, &vault, granted), SetupGaps::default());
        assert!(key_status_of("chatgpt", &none, &vault).found && plan.status(false).unwrap().signed_in);
        for _ in 0..3 {
            assert!(crate::brain::credentials(&settings, &key_lookup(&none, &vault)).is_empty());
            assert!(voice_setup::credentials(&settings, &none, &vault).is_empty());
            assert_eq!(plan.access(0).unwrap().token, "a");
        }
        assert!(plan.check().is_ok() && plan.token().is_ok());

        let mut read = counting.0.lock().unwrap().clone();
        assert_eq!(read.iter().filter(|name| *name == chatgpt::ENTRY).count(), 1);
        read.retain(|name| name != chatgpt::ENTRY && name != "GEMINI_API_KEY"); // Gemini's key, once given, turns its voice on
        assert_eq!(read, Vec::<String>::new());
    }

    #[test]
    fn a_model_is_ready_with_its_key_or_the_address_of_a_persons_own_server() {
        let settings = |json: &str| serde_json::from_str::<Settings>(json).unwrap();
        let ready = |json, shell: &dyn Fn(&str) -> Option<String>, key| model_is_ready(&settings(json), shell, &OneKey(key));
        let custom = r#"{"model":{"provider":"custom","model":"m"}}"#;
        let entered = r#"{"model":{"provider":"custom","model":"m"},"customAddress":"https://my-server/v1"}"#;
        assert!(ready("{}", &|_| None, "OPENROUTER_API_KEY"));
        assert!(!ready("{}", &address_in_shell, "OPENAI_API_KEY"));
        assert!(ready(r#"{"model":{"provider":"ollama","model":"m"}}"#, &|_| None, ""));
        assert!(!ready(custom, &|_| None, "OPENSKYDIVE_API_KEY"));
        assert!(ready(custom, &address_in_shell, ""));
        assert!(ready(entered, &|_| None, ""));
    }

    #[test]
    fn setup_opens_without_a_permission_or_a_ready_model_and_never_in_demo() {
        let needed = |settings: &Settings, granted: bool, key| {
            setup_is_needed(settings, true, &|_| None, &OneKey(key), || granted)
        };
        let openrouter = Settings::default();
        assert!(!needed(&openrouter, true, "OPENROUTER_API_KEY"));
        assert!(needed(&openrouter, false, "OPENROUTER_API_KEY"));
        assert!(needed(&openrouter, true, ""));
        let demo = Settings {
            model: crate::model_ref::ModelRef::demo(),
            ..Settings::default()
        };
        assert!(!needed(&demo, false, ""));
    }

    #[test]
    fn one_window_opens_at_the_start_and_what_is_missing_comes_before_the_news_of_an_update() {
        assert_eq!(first_window(false, || false, false), None);
        assert_eq!(first_window(false, || false, true), Some(FirstWindow::Updated));
        assert_eq!(first_window(false, || true, true), Some(FirstWindow::Welcome));
        assert_eq!(first_window(false, || true, false), Some(FirstWindow::Welcome));
        assert_eq!(first_window(true, || panic!("demo asks for no permission"), true), Some(FirstWindow::Updated));
        assert_eq!(first_window(true, || true, false), None);
    }

    #[test]
    fn setup_opens_once_off_the_mac_even_with_a_key() {
        let needed = |settings: &Settings, mac: bool, key| setup_is_needed(settings, mac, &|_| None, &OneKey(key), || true);
        let new = Settings::default();
        let seen = Settings { setup_seen: true, ..Settings::default() };
        assert!(needed(&new, false, "OPENROUTER_API_KEY"));
        assert!(!needed(&new, true, "OPENROUTER_API_KEY"));
        assert!(!needed(&seen, false, "OPENROUTER_API_KEY"));
        assert!(needed(&seen, false, ""));
    }

    #[test]
    fn the_bridge_runs_the_brain_only_when_settings_pick_it_outside_private_mode() {
        use crate::settings::TaskModel;
        let brain = |settings: &Settings| {
            invocation_for(settings, std::path::Path::new("/bridge"), false, false)
                .env
                .into_iter()
                .filter(|(name, _)| name == "OPENSKYDIVE_BRAIN")
                .map(|(_, value)| value)
                .collect::<Vec<_>>()
        };
        // Always set, so a value the app was started with never turns it on.
        assert_eq!(brain(&Settings::default()), [""]);
        let picked = Settings { task_model: TaskModel::QwenOmni, ..Settings::default() };
        assert_eq!(brain(&picked), ["qwen-omni"]);
        assert_eq!(brain(&Settings { private_mode: true, ..picked }), [""]);
        let streaming = Settings { task_model: TaskModel::GeminiLive, ..Settings::default() };
        assert_eq!(brain(&streaming), ["gemini-live"]);
        assert_eq!(brain(&Settings { private_mode: true, ..streaming }), [""]);
    }

    #[test]
    fn model_setup_check_window_allows_settings_and_welcome_only() {
        assert!(may_check_model_setup_window(SETTINGS));
        assert!(may_check_model_setup_window(WELCOME));
        assert!(!may_check_model_setup_window(BAR));
        assert!(!may_check_model_setup_window(INK));
        assert!(may_sign_in(SETTINGS).is_ok() && may_sign_in(WELCOME).is_ok() && may_sign_in(BAR).is_err() && may_sign_in(CHIP).is_err());
    }

    #[test]
    fn model_setup_lines_only_contacts_the_saved_model_provider_and_ignores_brain_and_voice() {
        let settings = Settings {
            model: crate::model_ref::ModelRef { provider: "custom".into(), model: "saved-model".into() },
            custom_address: Some("http://127.0.0.1:18081/v1".into()),
            task_model: crate::settings::TaskModel::GeminiLive,
            voice_source: Some(VoiceSource::OpenAi),
            ..Settings::default()
        };
        let mut contacted: Vec<(String, String, Option<String>, bool)> = Vec::new();
        let rows = model_setup_lines_with(&settings, false, &|_| None, || true, |model, address, ping, _| {
            contacted.push((
                model.provider.clone(),
                model.model.clone(),
                address.map(|(_, value)| value),
                ping,
            ));
            vec![
                crate::doctor::line("model", crate::doctor::Status::Ok, "Model: custom/saved-model".into(), None),
                crate::doctor::line("model_reply", crate::doctor::Status::Ok, "Model reply: custom/saved-model answered".into(), None),
                crate::doctor::line("local_model", crate::doctor::Status::Warn, "Fast local model: off".into(), None),
            ]
        });
        assert_eq!(
            contacted,
            vec![("custom".into(), "saved-model".into(), Some("http://127.0.0.1:18081/v1".into()), true)]
        );
        let names: Vec<&str> = rows.iter().map(|row| row.name).collect();
        assert_eq!(names, vec!["model", "model_reply"]);
        assert!(!names.contains(&"realtime"));
        assert!(!names.contains(&"voice"));
        assert!(!names.contains(&"microphone"));

        // Local-only check must not request a network ping.
        let mut local_ping = None;
        model_setup_lines_with(&settings, false, &|_| None, || false, |_, _, ping, _| {
            local_ping = Some(ping);
            vec![]
        });
        assert_eq!(local_ping, Some(false));
    }

    #[test]
    fn setup_gaps_reports_missing_model_and_mac_permissions_and_clears_in_demo() {
        let missing_all = compute_setup_gaps(
            &Settings::default(),
            true,
            false,
            &|_| None,
            &OneKey(""),
            || Permissions { accessibility: false, screen: false },
        );
        assert_eq!(missing_all, SetupGaps { model: true, accessibility: true, screen: true });

        let win_missing_model = compute_setup_gaps(
            &Settings::default(),
            false,
            false,
            &|_| None,
            &OneKey(""),
            || Permissions { accessibility: false, screen: false },
        );
        assert_eq!(win_missing_model, SetupGaps { model: true, accessibility: false, screen: false });

        let forced_demo = compute_setup_gaps(
            &Settings::default(),
            true,
            true,
            &|_| None,
            &OneKey(""),
            || Permissions { accessibility: false, screen: false },
        );
        assert_eq!(forced_demo, SetupGaps::default());

        let ready = compute_setup_gaps(
            &Settings::default(),
            true,
            false,
            &|name| (name == "OPENROUTER_API_KEY").then(|| "sk-test".into()),
            &OneKey(""),
            || Permissions { accessibility: true, screen: true },
        );
        assert_eq!(ready, SetupGaps::default());
    }

    #[test]
    fn a_real_model_does_not_start_the_bridge_with_fake() {
        let invocation = invocation_for(&Settings::default(), std::path::Path::new("/bridge"), false, false);
        assert!(!invocation.args.iter().any(|arg| arg == "--fake"), "{:?}", invocation.args);
        let from_env = invocation_for(&Settings::default(), std::path::Path::new("/bridge"), true, false);
        assert!(from_env.args.iter().any(|arg| arg == "--fake"));
    }

    #[test]
    fn the_tray_glyph_is_see_through_around_the_mark() {
        assert_eq!(corner_and_mark(&TRAY_GLYPH), (0, true));
    }

    #[test]
    fn the_app_icons_have_see_through_corners() {
        let large = tauri::include_image!("icons/icon.png");
        assert_eq!(corner_and_mark(&MENU_ICON), (0, true));
        assert_eq!(corner_and_mark(&large), (0, true));
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn a_clipped_view_draws_inside_the_bar_radius() {
        use objc2::runtime::AnyObject;
        // SAFETY: the view is created here, used only here and released at the end. It runs on a test
        // thread, which AppKit does not promise to allow for NSView; it never joins a window or draws.
        unsafe {
            let view: *mut AnyObject = objc2::msg_send![objc2::class!(NSView), new];
            clip_view(view);
            let layer: *mut AnyObject = objc2::msg_send![view, layer];
            let radius: f64 = objc2::msg_send![layer, cornerRadius];
            let clipped: bool = objc2::msg_send![layer, masksToBounds];
            let _: () = objc2::msg_send![view, release];
            assert_eq!((radius, clipped), (BAR_RADIUS, true));
        }
    }
}
