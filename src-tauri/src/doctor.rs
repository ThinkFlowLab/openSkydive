//! `openSkydive --doctor [--ping] [--json]` says what the agent needs, what is missing and how to fix it.
//! The bridge's Python reports on the runtime, the model settings and the ping; this module reads the rest.

use std::ffi::OsString;
use std::fmt::Write as _;
use std::path::Path;
use std::time::Duration;

use serde::{Deserialize, Serialize};

use crate::backend::Invocation;
use crate::keys::{key_variable, KeySource, ServerVault};
use crate::login_env;
use crate::mcp_mode::after_flag;
use crate::model_ref::ModelRef;
use crate::permissions::{self, tcc_services, Permission, Permissions, HELPER_BUNDLE};
use crate::providers::required_variable;
use crate::said::Said;

const FLAG: &str = "--doctor";
const PING: &str = "--ping";
const JSON: &str = "--json";
/// The probe imports every module of the agent, about 16 s warm on Windows; a cold start was not measured.
/// With `--ping` it waits up to 20 s for the model.
const PROBE_TIMEOUT: Duration = Duration::from_secs(90);
const HELPER_APP: &str = "Jiuwen CUA";
/// Where docs/local-model.md says how to add the local model, for an installed app and for a checkout.
const LOCAL_MODEL_INSTALLED: &str =
    "https://github.com/ThinkFlowLab/openSkydive/blob/main/docs/local-model.md#with-the-installed-app";
const LOCAL_MODEL_CHECKOUT: &str = "https://github.com/ThinkFlowLab/openSkydive/blob/main/docs/local-model.md#1-install-a-backend-into-the-bridges-environment-in-a-checkout";

/// What `--doctor` was asked to do: ping the model, and print JSON instead of the text report.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Options {
    pub ping: bool,
    pub json: bool,
}

/// The options asked for, when the command line starts with `--doctor`.
pub fn options(command_line: &[OsString]) -> Option<Result<Options, String>> {
    let arguments = after_flag(FLAG, command_line)?;
    Some(match arguments {
        Ok(arguments) => {
            let mut asked = Options::default();
            for argument in &arguments {
                let slot = match argument.as_str() {
                    PING => &mut asked.ping,
                    JSON => &mut asked.json,
                    _ => return Some(Err(usage(&arguments))),
                };
                if *slot {
                    return Some(Err(usage(&arguments)));
                }
                *slot = true;
            }
            Ok(asked)
        }
        Err(bad) => Err(format!("this argument is not valid Unicode: {bad:?}")),
    })
}

fn usage(arguments: &[String]) -> String {
    format!("unknown arguments {arguments:?}. Use {FLAG}, {FLAG} {PING}, {FLAG} {JSON}, or {FLAG} {PING} {JSON}.")
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LinuxSession {
    X11,
    Wayland,
    NoDisplay,
}

/// The session the agent would run in, judged as `scripts/start.sh` does.
pub fn linux_session(session_type: Option<&str>, wayland_display: Option<&str>, display: Option<&str>) -> LinuxSession {
    let set = |value: Option<&str>| value.is_some_and(|v| !v.is_empty());
    if session_type == Some("wayland") || set(wayland_display) {
        LinuxSession::Wayland
    } else if set(display) {
        LinuxSession::X11
    } else {
        LinuxSession::NoDisplay
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Desktop {
    MacOs(Result<Permissions, Said>),
    Linux(LinuxSession),
    Windows,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct Ping {
    pub ok: bool,
    pub reason: String,
}

/// Whether the agent would offer the local model's tools here (the bridge's `local_status`), with no user's
/// folder in the reasons. "Offered" is not "loads": the model loads at its first use.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct LocalModel {
    /// The agent that runs uses them: the default one, not `OPENSKYDIVE_AGENT=classic`. When false, `reason`
    /// says why and the tools say only what this machine could offer.
    pub agent: bool,
    pub locate: bool,
    pub watch_and_click: bool,
    /// Why the first tool missing is not offered.
    pub reason: Option<String>,
    /// What the area mode does without the screen stream, and why there is none.
    pub stream: Option<String>,
}

/// What the bridge's Python found: each field is a problem in plain words, or none.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct Probe {
    pub runtime: Option<String>,
    pub model: Option<String>,
    pub ping: Option<Ping>,
    /// None from a bridge that does not report it, or when its code did not load.
    #[serde(default)]
    pub local_model: Option<LocalModel>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Facts {
    pub desktop: Desktop,
    pub model: ModelRef,
    /// The variable the provider's key lives in, and where it was found.
    pub key: Option<(&'static str, Option<KeySource>)>,
    /// The probe's answer, or why it could not run.
    pub probe: Result<Probe, Said>,
    pub ping_asked: bool,
    /// A checkout sets the runtime up with `scripts/start.sh`; an installed app brings its own.
    pub checkout: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Status {
    Ok,
    Missing,
    Warn,
}

impl Status {
    pub fn name(self) -> &'static str {
        match self {
            Status::Ok => "ok",
            Status::Missing => "missing",
            Status::Warn => "warn",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Line {
    /// A stable name scripts can match on, whatever the wording of `text` becomes.
    pub name: &'static str,
    pub status: Status,
    pub text: Said,
    pub fix: Option<Said>,
    /// Whether the check was made. Its status alone does not say so: a model that nothing asked for a reply is no fault.
    pub tested: bool,
}

pub(crate) fn line(name: &'static str, status: Status, text: Said, fix: Option<Said>) -> Line {
    Line { name, status, text, fix, tested: true }
}

/// A line for a check that was not made; `text` says why.
pub(crate) fn untested(name: &'static str, status: Status, text: Said, fix: Option<Said>) -> Line {
    Line { tested: false, ..line(name, status, text, fix) }
}

/// The menu's item that opens the setup window, as the menu names it.
fn setup_item() -> Said {
    if cfg!(target_os = "macos") {
        said!("native.menu.permissions")
    } else {
        said!("native.menu.setup")
    }
}

fn permission(name: &'static str, label: &str, granted: bool, pane: &str, which: Permission) -> Line {
    if granted {
        return line(name, Status::Ok, format!("{label}: on for the agent's helper, {HELPER_APP}").into(), None);
    }
    let reset: Vec<String> = tcc_services(which)
        .iter()
        .map(|service| format!("tccutil reset {service} {HELPER_BUNDLE}"))
        .collect();
    let fix = format!(
        "Open System Settings → Privacy & Security → {pane} and turn on {HELPER_APP}. \
         The menu bar's Permissions and key… opens it for you. If it is already on, it may belong to \
         another copy of {HELPER_APP}: run `{}`, then turn it on again.",
        reset.join(" && ")
    );
    line(name, Status::Missing, format!("{label}: off for the agent's helper, {HELPER_APP}").into(), Some(fix.into()))
}

fn desktop_lines(desktop: &Desktop) -> Vec<Line> {
    match desktop {
        Desktop::MacOs(Ok(granted)) => vec![
            permission(
                "accessibility_permission",
                "Accessibility",
                granted.accessibility,
                "Accessibility",
                Permission::Accessibility,
            ),
            permission(
                "screen_recording_permission",
                "Screen Recording",
                granted.screen,
                "Screen & System Audio Recording",
                Permission::Screen,
            ),
        ],
        Desktop::MacOs(Err(error)) => vec![untested("permissions", Status::Warn, format!("Permissions: {error}").into(), None)],
        Desktop::Linux(LinuxSession::X11) => {
            vec![line("desktop_session", Status::Ok, "Desktop session: X11".into(), None)]
        }
        Desktop::Linux(LinuxSession::Wayland) => vec![line(
            "desktop_session",
            Status::Missing,
            "Desktop session: Wayland, where the agent can't take screenshots, click or type".into(),
            Some("Log out and pick an X11 session (\"GNOME on Xorg\" or \"Plasma (X11)\") at the login screen.".into()),
        )],
        Desktop::Linux(LinuxSession::NoDisplay) => {
            vec![line(
                "desktop_session",
                Status::Warn,
                "Desktop session: no display found in this terminal".into(),
                None,
            )]
        }
        Desktop::Windows => vec![],
    }
}

fn model_line(model: &ModelRef, probe: &Result<Probe, Said>) -> Line {
    let model = model.to_string();
    match probe.as_ref().ok().and_then(|p| p.model.as_deref()) {
        Some(problem) => line(
            "model",
            Status::Missing,
            said!("core.setup.model.problem", model = model, problem = problem),
            Some(said!("core.setup.model.fix")),
        ),
        None => line("model", Status::Ok, said!("core.setup.model.set", model = model), None),
    }
}

fn key_line(provider: &str, key: Option<(&str, Option<KeySource>)>) -> Line {
    let found = |text| line("model_key", Status::Ok, text, None);
    match key {
        None => found(said!("core.setup.key.notNeeded", provider = provider)),
        Some((variable, Some(KeySource::Environment))) => found(said!("core.setup.key.inEnvironment", variable = variable)),
        Some((variable, Some(KeySource::Keychain))) => found(said!("core.setup.key.inKeychain", variable = variable)),
        Some((variable, None)) if required_variable(provider) != Some(variable) => {
            found(said!("core.setup.key.optional", variable = variable, provider = provider))
        }
        Some((variable, None)) => {
            let fix = if cfg!(target_os = "macos") {
                said!("core.setup.key.fixMenuBar", item = setup_item(), variable = variable)
            } else {
                said!("core.setup.key.fixTray", item = setup_item(), variable = variable)
            };
            line("model_key", Status::Missing, said!("core.setup.key.missing", variable = variable), Some(fix))
        }
    }
}

fn runtime_line(probe: &Result<Probe, Said>, checkout: bool, desktop: &Desktop) -> Line {
    let problem = match probe {
        Err(error) => Some(error.clone()),
        Ok(found) => found.runtime.as_deref().map(Said::from),
    };
    let Some(problem) = problem else {
        return line("agent_runtime", Status::Ok, said!("core.setup.runtime.ready"), None);
    };
    let fix = if checkout && matches!(desktop, Desktop::Windows) {
        said!("core.setup.runtime.fixWindows")
    } else if checkout {
        said!("core.setup.runtime.fixCheckout")
    } else {
        said!("core.setup.runtime.fixInstalled")
    };
    line("agent_runtime", Status::Missing, said!("core.setup.runtime.problem", problem = problem), Some(fix))
}

fn ping_line(model: &ModelRef, probe: &Result<Probe, Said>) -> Line {
    if model.is_demo() {
        return untested("model_reply", Status::Ok, said!("core.setup.reply.demo"), None);
    }
    match probe.as_ref().map(|p| p.ping.as_ref()) {
        Err(_) => untested("model_reply", Status::Warn, said!("core.setup.reply.noRuntime"), None),
        Ok(None) => untested("model_reply", Status::Warn, said!("core.setup.reply.notReady"), None),
        Ok(Some(ping)) if ping.ok => {
            line("model_reply", Status::Ok, said!("core.setup.reply.answered", model = model.to_string()), None)
        }
        Ok(Some(ping)) => {
            let reason = ping.reason.as_str();
            line("model_reply", Status::Missing, said!("core.setup.reply.failed", reason = reason), Some(reason.into()))
        }
    }
}

/// The local model: optional, so it is never "missing"; off is a warning with the way to turn it on.
pub fn local_model_line(probe: &Result<Probe, Said>, checkout: bool) -> Line {
    let Some(found) = probe.as_ref().ok().and_then(|p| p.local_model.as_ref()) else {
        return untested(
            "local_model",
            Status::Warn,
            "Fast local model: not checked, the agent runtime did not start".into(),
            None,
        );
    };
    let reason = found.reason.as_deref().unwrap_or("no reason given");
    // The bridge's reasons name a checkout's commands (bridge/.venv, scripts/…), which an installed app has not.
    let checkout_only = !checkout && (reason.contains("bridge/.venv") || reason.contains("scripts/"));
    let guide = if checkout { LOCAL_MODEL_CHECKOUT } else { LOCAL_MODEL_INSTALLED };
    let fix = Some(if checkout_only {
        format!("The command above is for a checkout. For the installed app, see {guide}").into()
    } else {
        format!("To turn on the fast local model, see {guide}").into()
    });
    if !found.agent {
        return line("local_model", Status::Warn, format!("Fast local model: not used: {reason}.").into(), fix);
    }
    match (found.locate, found.watch_and_click) {
        (true, true) => {
            let stream = found.stream.as_deref().map(|effect| format!("; {effect}")).unwrap_or_default();
            line(
                "local_model",
                Status::Ok,
                format!("Fast local model: on (locate and watch_and_click; the model loads at its first use){stream}.").into(),
                None,
            )
        }
        (true, false) => line(
            "local_model",
            Status::Warn,
            format!("Fast local model: locate is on; watch_and_click is off: {reason}.").into(),
            fix,
        ),
        _ => line("local_model", Status::Warn, format!("Fast local model: off: {reason}.").into(), fix),
    }
}

/// One line per check, in the order the report prints them.
pub fn lines(facts: &Facts) -> Vec<Line> {
    let mut lines = desktop_lines(&facts.desktop);
    lines.push(model_line(&facts.model, &facts.probe));
    lines.push(key_line(&facts.model.provider, facts.key));
    lines.push(runtime_line(&facts.probe, facts.checkout, &facts.desktop));
    lines.push(local_model_line(&facts.probe, facts.checkout));
    if facts.ping_asked {
        lines.push(ping_line(&facts.model, &facts.probe));
    }
    lines
}

/// The printed report, and whether everything the agent needs is in place.
pub fn report(lines: &[Line], ping_asked: bool) -> (String, bool) {
    let mut text = String::from("openSkydive setup check\n");
    for check in lines {
        let _ = writeln!(text, "{:<8} {}", check.status.name(), check.text);
    }
    let fixes: Vec<&Said> = lines.iter().filter_map(|check| check.fix.as_ref()).collect();
    if fixes.is_empty() {
        text.push_str("\nEverything openSkydive needs is in place.\n");
    } else {
        text.push_str("\nTo fix:\n");
        for (number, fix) in fixes.iter().enumerate() {
            let _ = writeln!(text, "{}. {fix}", number + 1);
        }
    }
    if !ping_asked {
        let _ = writeln!(text, "\nAdd {PING} to send the model one short request.");
    }
    (text, healthy(lines))
}

fn healthy(lines: &[Line]) -> bool {
    lines.iter().all(|check| check.status != Status::Missing)
}

/// The same checks as one JSON object for scripts, and whether everything the agent needs is in place.
/// Built from the same lines as the text report, which never carry a key's value, only its name and source.
pub fn json_report(lines: &[Line]) -> (String, bool) {
    let checks: Vec<serde_json::Value> = lines
        .iter()
        .map(|check| {
            serde_json::json!({
                "name": check.name,
                "status": check.status.name(),
                "text": check.text.english(),
                "fix": check.fix.as_ref().map(Said::english),
            })
        })
        .collect();
    let healthy = healthy(lines);
    let mut text = serde_json::json!({ "healthy": healthy, "checks": checks }).to_string();
    text.push('\n');
    (text, healthy)
}

/// The probe's JSON line, among whatever else the runtime printed.
pub fn parse_probe(output: &str) -> Option<Probe> {
    output.lines().rev().find_map(|line| serde_json::from_str(line).ok())
}

fn desktop(bridge_dir: &Path) -> Desktop {
    if cfg!(target_os = "macos") {
        Desktop::MacOs(permissions::check(bridge_dir).map_err(Said::from))
    } else if cfg!(windows) {
        Desktop::Windows
    } else {
        let var = |name: &str| std::env::var(name).ok();
        let (session, wayland, display) = (var("XDG_SESSION_TYPE"), var("WAYLAND_DISPLAY"), var("DISPLAY"));
        Desktop::Linux(linux_session(session.as_deref(), wayland.as_deref(), display.as_deref()))
    }
}

fn probe_invocation(bridge_dir: &Path, model: &ModelRef, ping: bool, windows: bool, background: bool) -> Invocation {
    let mut invocation = Invocation::doctor(bridge_dir, ping, windows);
    invocation.env.extend(model.env());
    invocation
        .env
        .extend(crate::app::background_input_env(windows, background));
    invocation
}

pub fn probe(
    bridge_dir: &Path,
    model: &ModelRef,
    given: Vec<(String, String)>,
    asked: Options,
    background: bool,
) -> Result<Probe, Said> {
    let mut invocation = probe_invocation(bridge_dir, model, asked.ping, cfg!(windows), background);
    invocation.env.extend(given);
    let missing = || said!("core.setup.runtime.notWorking", path = invocation.program.display().to_string());
    let output = login_env::output_within(invocation.command(), PROBE_TIMEOUT).ok_or_else(missing)?;
    parse_probe(&output).ok_or_else(missing)
}

#[test]
fn background_input_reaches_the_windows_tool_probe() {
    let model = crate::settings::Settings::default().model;
    let option = |windows, enabled| {
        probe_invocation(Path::new("/bridge"), &model, false, windows, enabled)
            .env
            .into_iter()
            .find(|(name, _)| name == "OPENSKYDIVE_BACKGROUND_INPUT")
            .map(|(_, value)| value)
    };
    assert_eq!(option(true, true).as_deref(), Some("1"));
    assert_eq!(option(true, false).as_deref(), Some("0"));
    assert_eq!(option(false, true), None);
}

/// Checks the setup for `model` for both Settings and the command-line report.
pub(crate) fn inspect(
    bridge_dir: &Path,
    model: &ModelRef,
    address: Option<(String, String)>,
    vault: &ServerVault,
    asked: Options,
    background: bool,
) -> Vec<Line> {
    let variable = key_variable(&model.provider);
    let found = variable.and_then(|name| vault.locate(name));
    let facts = Facts {
        desktop: desktop(bridge_dir),
        model: model.clone(),
        key: variable.map(|name| (name, found.map(|(_, source)| source))),
        probe: probe(
            bridge_dir,
            model,
            variable
                .and_then(|name| vault.given(name))
                .into_iter()
                .chain(address)
                .collect(),
            asked,
            background,
        ),
        ping_asked: asked.ping,
        checkout: bridge_dir.join(".venv").is_dir(),
    };
    lines(&facts)
}

pub fn check(
    bridge_dir: &Path,
    model: &ModelRef,
    address: Option<(String, String)>,
    vault: &ServerVault,
    asked: Options,
    background: bool,
) -> i32 {
    let checks = inspect(bridge_dir, model, address, vault, asked, background);
    let (text, healthy) = if asked.json { json_report(&checks) } else { report(&checks, asked.ping) };
    print!("{text}");
    if healthy {
        0
    } else {
        1
    }
}
