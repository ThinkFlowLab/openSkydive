//! What cloud voice needs before it can be turned on: a key for the picked provider and two local speech models.
//! The bridge's Python knows where the models go and fetches them (`openskydive_bridge.voice_models`).

use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

use serde::{Deserialize, Serialize};

use crate::backend::{pump, Invocation};
use crate::keys::{self, key_variable, KeyVault};
use crate::login_env;
use crate::brain::Brain;
use crate::said::{self, Said};
use crate::settings::{Settings, VoiceSource};
use crate::update::hide_console;

const MODELS_TIMEOUT: Duration = Duration::from_secs(30);
/// Longer than the check's own limit (`voice_check.LIMIT_S`), which says more.
const CHECK_TIMEOUT: Duration = Duration::from_secs(45);

pub fn no_answer() -> Said {
    if cfg!(windows) {
        said!("core.voice.noAnswerOnWindows")
    } else {
        said!("core.voice.noAnswer")
    }
}

/// The variables a provider needs. Qwen's say which workspace to reach as well.
pub fn needs(source: VoiceSource) -> &'static [&'static str] {
    match source {
        VoiceSource::Dictation => &[],
        VoiceSource::Gemini => &["GEMINI_API_KEY"],
        VoiceSource::OpenAi | VoiceSource::GptLive => &["OPENAI_API_KEY"],
        VoiceSource::OpenRouter => &["OPENROUTER_API_KEY"],
        VoiceSource::Qwen => &crate::brain::NEEDS,
        VoiceSource::AsrChat => &[crate::voice_chat::BACKEND, crate::voice_chat::BASE],
    }
}

/// Whether the person gave openSkydive this voice's key: pasted here, or in use for tasks. One that is only in the
/// shell may be there for another tool.
fn given(source: VoiceSource, settings: &Settings, vault: &dyn KeyVault) -> bool {
    let task_key = key_variable(&settings.model.provider);
    let streams = source == VoiceSource::Gemini && settings.brain() == Some(Brain::GeminiLive);
    streams || needs(source).iter().all(|name| task_key == Some(*name) || keys::find_key(name, &|_| None, vault).is_some())
}

/// The voice the person picked, or else Gemini once they gave its key, and dictation without it.
pub fn in_use(settings: &Settings, shell: &dyn Fn(&str) -> Option<String>, vault: &dyn KeyVault) -> VoiceSource {
    let gemini = || {
        given(VoiceSource::Gemini, settings, vault)
            && needs(VoiceSource::Gemini).iter().all(|name| keys::find_key(name, shell, vault).is_some())
    };
    match settings.voice_source {
        Some(picked) => picked,
        None if gemini() => VoiceSource::Gemini,
        None => VoiceSource::Dictation,
    }
}

/// Whether these variables hold everything the voice needs.
fn has_all(source: VoiceSource, env: &[(String, String)]) -> bool {
    if source == VoiceSource::AsrChat {
        // resolve() returns all or nothing, with different requirements for local servers and DeepSeek.
        return !env.is_empty();
    }
    needs(source).iter().all(|name| env.iter().any(|(given, _)| given == name))
}

/// The voice in use, where it may start with the bar: one whose switch was left on, or Gemini until its switch is clicked.
fn starting(settings: &Settings, shell: &dyn Fn(&str) -> Option<String>, vault: &dyn KeyVault) -> Option<VoiceSource> {
    let source = in_use(settings, shell, vault);
    let starts = settings.voice_on.unwrap_or(source == VoiceSource::Gemini) && !matches!(source, VoiceSource::Dictation | VoiceSource::GptLive);
    (starts && has_all(source, &credentials(settings, shell, vault))).then_some(source)
}

/// The cloud voice that starts when the person opens the bar (`starting`), with its key and the speech models there.
/// Looking for the models takes a moment in which the person may pick another voice, so `settings` is read again after.
pub fn on_open(
    settings: impl Fn() -> Settings,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
    models: impl FnOnce() -> Result<Models, Said>,
) -> Result<Option<VoiceSource>, Said> {
    let Some(source) = starting(&settings(), shell, vault) else { return Ok(None) };
    let Models { missing_bytes, problem } = models()?;
    let still = starting(&settings(), shell, vault) == Some(source);
    Ok((missing_bytes == 0 && problem.is_none() && still).then_some(source))
}

/// The variables of the voice in use for the bridge, where they were found; none in Private mode or Demo, which keep voice off.
pub fn credentials(
    settings: &Settings,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
) -> Vec<(String, String)> {
    if settings.private_mode || settings.model.is_demo() {
        return vec![];
    }
    let source = in_use(settings, shell, vault);
    if source == VoiceSource::AsrChat {
        return crate::voice_chat::resolve(settings, shell, vault).unwrap_or_default();
    }
    needs(source)
        .iter()
        .filter_map(|name| settings.variable(name, &|name| keys::find_key(name, shell, vault)).map(|value| ((*name).into(), value)))
        .collect()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum KeyState {
    /// The bridge has it.
    Ready,
    /// It is on this computer, and the person has not said voice may use it.
    Found,
    Missing,
}

/// Names only, never a value.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct VoiceKey {
    pub state: KeyState,
    /// The variables that are missing, or else the ones that were found.
    pub variables: Vec<&'static str>,
    /// Demo runs no model, so cloud voice is off in it whatever key there is.
    pub demo: bool,
}

pub fn key(
    source: VoiceSource,
    settings: &Settings,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
) -> VoiceKey {
    if source == VoiceSource::AsrChat {
        let demo = settings.model.is_demo();
        let (state, variables) = match crate::voice_chat::resolve(settings, shell, vault) {
            Err(name) => (KeyState::Missing, vec![name]),
            Ok(_) if in_use(settings, shell, vault) == source => (KeyState::Ready, needs(source).to_vec()),
            Ok(_) => (KeyState::Found, needs(source).to_vec()),
        };
        return VoiceKey { state, variables, demo };
    }
    let find = |name: &str| settings.variable(name, &|name| keys::find_key(name, shell, vault));
    let missing: Vec<&'static str> = needs(source).iter().copied().filter(|name| find(name).is_none()).collect();
    let task_key = key_variable(&settings.model.provider);
    let given = in_use(settings, shell, vault) == source || needs(source).iter().all(|name| task_key == Some(name));
    let (state, variables) = match (missing.is_empty(), given) {
        (false, _) => (KeyState::Missing, missing),
        (true, true) => (KeyState::Ready, needs(source).to_vec()),
        (true, false) => (KeyState::Found, needs(source).to_vec()),
    };
    VoiceKey { state, variables, demo: settings.model.is_demo() }
}

/// What a connection check prints.
#[derive(Deserialize)]
struct Checked {
    problem: Option<Said>,
}

/// Opens one session with this voice and closes it; the error says why none opened. Only a key that voice may use
/// already is sent (`KeyState::Ready`), and none in Private mode or Demo.
pub fn check_connection(
    bridge_dir: &Path,
    source: VoiceSource,
    settings: &Settings,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
) -> Result<(), Said> {
    let env = credentials(settings, shell, vault);
    if in_use(settings, shell, vault) != source || !has_all(source, &env) {
        return Err(said!("core.voice.setUpFirst"));
    }
    check_session(bridge_dir, source.id(), env)
}

pub(crate) fn check_session(bridge_dir: &Path, provider: &str, env: Vec<(String, String)>) -> Result<(), Said> {
    let mut invocation = Invocation::voice_check(bridge_dir, provider, cfg!(windows));
    invocation.env.extend(env);
    let mut command = invocation.command();
    hide_console(&mut command);
    let output = login_env::output_within(command, CHECK_TIMEOUT).ok_or_else(no_answer)?;
    let checked = output.lines().rev().find_map(said::read::<Checked>).ok_or_else(no_answer)?;
    checked.problem.map_or(Ok(()), Err)
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all(serialize = "camelCase"))]
pub struct Models {
    pub missing_bytes: u64,
    /// What a download cannot fix, in words for the person.
    pub problem: Option<Said>,
}

/// Which models are missing, as the bridge's Python sees it.
pub fn models(bridge_dir: &Path) -> Result<Models, Said> {
    let output = login_env::output_within(command(bridge_dir, false), MODELS_TIMEOUT).ok_or_else(no_answer)?;
    output
        .lines()
        .rev()
        .find_map(said::read)
        .ok_or_else(no_answer)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct Progress {
    pub done: u64,
    pub total: u64,
}

/// One line the download prints.
#[derive(Debug, PartialEq, Eq, Deserialize)]
#[serde(untagged)]
enum Printed {
    Progress(Progress),
    Failed { error: Said },
    Finished { ok: bool },
}

/// Fetches the missing models, and returns once they are in place or with why they are not.
pub fn download(bridge_dir: &Path, on_progress: impl Fn(Progress)) -> Result<(), Said> {
    let mut child = command(bridge_dir, true)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .map_err(|error| said!("core.voice.notStarted", error = error.to_string()))?;
    let output = child.stdout.take().ok_or_else(no_answer)?;
    let ended = Mutex::new(Err(said!("core.voice.cutShort")));
    pump(
        output,
        |line| match said::read(&line) {
            Some(Printed::Progress(progress)) => on_progress(progress),
            Some(Printed::Failed { error }) => *ended.lock().unwrap() = Err(said!("core.voice.failed", error = error)),
            Some(Printed::Finished { ok: true }) => *ended.lock().unwrap() = Ok(()),
            Some(Printed::Finished { ok: false }) | None => {}
        },
        || {},
    );
    let _ = child.wait();
    ended.into_inner().unwrap()
}

fn command(bridge_dir: &Path, download: bool) -> Command {
    let mut command = Invocation::voice_models(bridge_dir, download, cfg!(windows)).command();
    hide_console(&mut command);
    command
}
