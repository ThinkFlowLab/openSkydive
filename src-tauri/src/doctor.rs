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
use crate::chatgpt::{self, Plan};
use crate::mcp_mode::after_flag;
use crate::model_ref::ModelRef;
use crate::permissions::{self, tcc_services, Permission, Permissions, HELPER_BUNDLE};
use crate::providers::required_variable;
use crate::said::{self, Said};

const FLAG: &str = "--doctor";
const PING: &str = "--ping";
const JSON: &str = "--json";
/// The probe imports every module of the agent, about 16 s warm on Windows; a cold start was not measured.
/// With `--ping` it waits up to 20 s for the model.
const PROBE_TIMEOUT: Duration = Duration::from_secs(90);
const HELPER_APP: &str = "Jiuwen CUA";
const LINUX_PACKAGES: &str = "https://github.com/ThinkFlowLab/openSkydive/blob/main/docs/linux.md#other-distributions";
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
    pub reason: Said,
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
    pub reason: Option<Said>,
    /// What the area mode does without the screen stream, and why there is none.
    pub stream: Option<Said>,
}

/// What the bridge's Python found: each field is a problem in plain words, or none.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct Probe {
    pub runtime: Option<Said>,
    pub model: Option<Said>,
    pub ping: Option<Ping>,
    /// None from a bridge that does not report it, or when its code did not load.
    #[serde(default)]
    pub local_model: Option<LocalModel>,
    /// What this Linux lacks of the packages that apt installs with the .deb.
    #[serde(default)]
    pub packages: Option<Said>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Facts {
    pub desktop: Desktop,
    pub model: ModelRef,
    /// The variable the provider's key lives in, and where it was found.
    pub key: Option<(&'static str, Option<KeySource>)>,
    /// For a ChatGPT plan, which has no key: that it can be used, or why not.
    pub plan: Option<Result<(), Said>>,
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

fn permission(which: Permission, granted: bool) -> Line {
    let (name, on, off, pane) = match which {
        Permission::Accessibility => (
            "accessibility_permission",
            said!("core.setup.accessibility.on", helper = HELPER_APP),
            said!("core.setup.accessibility.off", helper = HELPER_APP),
            said!("core.setup.pane.accessibility"),
        ),
        Permission::Screen => (
            "screen_recording_permission",
            said!("core.setup.screen.on", helper = HELPER_APP),
            said!("core.setup.screen.off", helper = HELPER_APP),
            said!("core.setup.pane.screen"),
        ),
    };
    if granted {
        return line(name, Status::Ok, on, None);
    }
    let reset: Vec<String> = tcc_services(which)
        .iter()
        .map(|service| format!("tccutil reset {service} {HELPER_BUNDLE}"))
        .collect();
    let item = said!("native.menu.permissions");
    let fix = said!("core.setup.permissionFix", pane = pane, helper = HELPER_APP, item = item, command = reset.join(" && "));
    line(name, Status::Missing, off, Some(fix))
}

fn desktop_lines(desktop: &Desktop) -> Vec<Line> {
    let session = |status, text, fix| vec![line("desktop_session", status, text, fix)];
    match desktop {
        Desktop::MacOs(Ok(granted)) => vec![
            permission(Permission::Accessibility, granted.accessibility),
            permission(Permission::Screen, granted.screen),
        ],
        Desktop::MacOs(Err(error)) => {
            vec![untested("permissions", Status::Warn, said!("core.setup.permissions", error = error.clone()), None)]
        }
        Desktop::Linux(LinuxSession::X11) => session(Status::Ok, said!("core.setup.session.x11"), None),
        Desktop::Linux(LinuxSession::Wayland) => {
            session(Status::Missing, said!("core.setup.session.wayland"), Some(said!("core.setup.session.waylandFix")))
        }
        Desktop::Linux(LinuxSession::NoDisplay) => session(Status::Warn, said!("core.setup.session.noDisplay"), None),
        Desktop::Windows => vec![],
    }
}

fn model_line(model: &ModelRef, probe: &Result<Probe, Said>) -> Line {
    let model = model.to_string();
    match probe.as_ref().ok().and_then(|p| p.model.clone()) {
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

fn plan_line(plan: &Result<(), Said>) -> Line {
    match plan {
        Ok(()) => line("model_key", Status::Ok, said!("core.setup.plan.ready"), None),
        Err(why) => {
            let helps = matches!(why.code(), Some("core.chatgpt.signedOut" | "core.chatgpt.planOff" | "core.chatgpt.damaged" | "core.chatgpt.notSaved" | "chatgpt.signInAgain"));
            let fix = if helps { said!("core.setup.plan.fix", item = setup_item()) } else { why.clone() };
            line("model_key", Status::Missing, said!("core.setup.plan.problem", why = why.clone()), Some(fix))
        }
    }
}

fn runtime_line(probe: &Result<Probe, Said>, checkout: bool, desktop: &Desktop) -> Line {
    let problem = match probe {
        Err(error) => Some(error.clone()),
        Ok(found) => found.runtime.clone(),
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

/// Shown only when something is missing, as it can be where no package manager installed openSkydive.
fn packages_line(probe: &Result<Probe, Said>) -> Option<Line> {
    let problem = probe.as_ref().ok()?.packages.clone()?;
    Some(line("linux_packages", Status::Missing, problem, Some(said!("core.setup.packages.fix", guide = LINUX_PACKAGES))))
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
            let reason = ping.reason.clone();
            line("model_reply", Status::Missing, said!("core.setup.reply.failed", reason = reason.clone()), Some(reason))
        }
    }
}

/// The local model: optional, so it is never "missing"; off is a warning with the way to turn it on.
pub fn local_model_line(probe: &Result<Probe, Said>, checkout: bool) -> Line {
    const NAME: &str = "local_model";
    let Some(found) = probe.as_ref().ok().and_then(|p| p.local_model.as_ref()) else {
        return untested(NAME, Status::Warn, said!("core.setup.localModel.noRuntime"), None);
    };
    let given = found.reason.as_ref().map(Said::english);
    let reason = found.reason.clone().unwrap_or_else(|| said!("core.setup.localModel.noReason"));
    // The bridge's reasons name a checkout's commands (bridge/.venv, scripts/…), which an installed app has not.
    let names_checkout = given.is_some_and(|reason| reason.contains("bridge/.venv") || reason.contains("scripts/"));
    let fix = Some(if checkout {
        said!("core.setup.localModel.fix", guide = LOCAL_MODEL_CHECKOUT)
    } else if names_checkout {
        said!("core.setup.localModel.fixInstalled", guide = LOCAL_MODEL_INSTALLED)
    } else {
        said!("core.setup.localModel.fix", guide = LOCAL_MODEL_INSTALLED)
    });
    if !found.agent {
        return line(NAME, Status::Warn, said!("core.setup.localModel.notUsed", reason = reason), fix);
    }
    match (found.locate, found.watch_and_click, found.stream.clone()) {
        (true, true, None) => line(NAME, Status::Ok, said!("core.setup.localModel.on"), None),
        (true, true, Some(effect)) => line(NAME, Status::Ok, said!("core.setup.localModel.onWith", effect = effect), None),
        (true, false, _) => line(NAME, Status::Warn, said!("core.setup.localModel.locateOnly", reason = reason), fix),
        _ => line(NAME, Status::Warn, said!("core.setup.localModel.off", reason = reason), fix),
    }
}

/// One line per check, in the order the report prints them.
pub fn lines(facts: &Facts) -> Vec<Line> {
    let mut lines = desktop_lines(&facts.desktop);
    lines.push(model_line(&facts.model, &facts.probe));
    lines.push(facts.plan.as_ref().map_or_else(|| key_line(&facts.model.provider, facts.key), plan_line));
    lines.push(runtime_line(&facts.probe, facts.checkout, &facts.desktop));
    lines.extend(packages_line(&facts.probe));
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
    output.lines().rev().find_map(said::read)
}

fn desktop(bridge_dir: &Path) -> Desktop {
    if cfg!(target_os = "macos") {
        Desktop::MacOs(permissions::check(bridge_dir))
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

/// The token for the one request, when the plan can be used and a request was asked for. Without one, only the keychain is read.
fn plan_token(plan: &Plan, model: &ModelRef, ping: bool) -> Option<Result<Option<(String, String)>, Said>> {
    let given = |access: chatgpt::Access| Some((chatgpt::TOKEN_VARIABLE.into(), access.token));
    (model.provider == chatgpt::PROVIDER).then(|| if ping { plan.token().map(given) } else { plan.check().map(|()| None) })
}

/// Checks the setup for `model` for both Settings and the command-line report.
pub(crate) fn inspect(
    bridge_dir: &Path,
    model: &ModelRef,
    address: Option<(String, String)>,
    vault: &ServerVault,
    plan: &Plan,
    asked: Options,
    background: bool,
) -> Vec<Line> {
    let variable = key_variable(&model.provider);
    let found = variable.and_then(|name| vault.locate(name));
    let plan = plan_token(plan, model, asked.ping);
    let token = plan.clone().and_then(Result::ok).flatten();
    let facts = Facts {
        desktop: desktop(bridge_dir),
        model: model.clone(),
        key: variable.map(|name| (name, found.map(|(_, source)| source))),
        plan: plan.map(|token| token.map(|_| ())),
        probe: probe(
            bridge_dir,
            model,
            variable
                .and_then(|name| vault.given(name))
                .into_iter()
                .chain(address)
                .chain(token)
                .collect(),
            asked,
            background,
        ),
        ping_asked: asked.ping,
        checkout: bridge_dir.join(".venv").is_dir(),
    };
    lines(&facts)
}

/// The checks of a program that ends with them: a sign-in that they renewed is saved now, or the line about the plan says that it is lost.
pub fn last_checks(
    bridge_dir: &Path,
    model: &ModelRef,
    address: Option<(String, String)>,
    vault: &ServerVault,
    plan: &Plan,
    asked: Options,
    background: bool,
) -> Vec<Line> {
    let mut checks = inspect(bridge_dir, model, address, vault, plan, asked, background);
    if let Err(why) = plan.settle(chatgpt::OTHERS_END_WITHIN) {
        let lost = plan_line(&Err(why));
        checks.iter_mut().filter(|line| line.name == lost.name).for_each(|line| *line = lost.clone());
    }
    checks
}

pub fn check(
    bridge_dir: &Path,
    model: &ModelRef,
    address: Option<(String, String)>,
    vault: &ServerVault,
    plan: &Plan,
    asked: Options,
    background: bool,
) -> i32 {
    let checks = last_checks(bridge_dir, model, address, vault, plan, asked, background);
    let (text, healthy) = if asked.json { json_report(&checks) } else { report(&checks, asked.ping) };
    print!("{text}");
    if healthy {
        0
    } else {
        1
    }
}
