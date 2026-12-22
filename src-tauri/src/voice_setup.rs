//! What cloud voice needs before it can be turned on: a key for the picked provider and two local speech models.
//! The bridge's Python knows where the models go (`openskydive_bridge.voice_models`).

use std::path::Path;
use std::time::Duration;

use serde::{Deserialize, Serialize};

use crate::backend::Invocation;
use crate::keys::{self, key_variable, KeyVault};
use crate::login_env;
use crate::settings::{Settings, VoiceSource};
use crate::update::hide_console;

const MODELS_TIMEOUT: Duration = Duration::from_secs(30);
pub const NO_ANSWER: &str = "The agent's runtime did not answer. Reinstall openSkydive, or run scripts/start.sh in a checkout.";

/// The variables a provider needs. Qwen's say which workspace to reach as well.
fn needs(source: VoiceSource) -> &'static [&'static str] {
    match source {
        VoiceSource::Dictation => &[],
        VoiceSource::Gemini => &["GEMINI_API_KEY"],
        VoiceSource::OpenAi => &["OPENAI_API_KEY"],
        VoiceSource::Qwen => &crate::brain::NEEDS,
    }
}

/// The picked voice's variables for the bridge, where they were found; none in Private mode, which keeps voice off.
pub fn credentials(
    settings: &Settings,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
) -> Vec<(String, String)> {
    if settings.private_mode {
        return vec![];
    }
    needs(settings.voice_source)
        .iter()
        .filter_map(|name| keys::find_key(name, shell, vault).map(|value| ((*name).into(), value)))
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
    let missing: Vec<&'static str> =
        needs(source).iter().copied().filter(|name| keys::find_key(name, shell, vault).is_none()).collect();
    let task_key = key_variable(&settings.model.provider);
    let given = settings.voice_source == source || needs(source).iter().all(|name| task_key == Some(name));
    let (state, variables) = match (missing.is_empty(), given) {
        (false, _) => (KeyState::Missing, missing),
        (true, true) => (KeyState::Ready, needs(source).to_vec()),
        (true, false) => (KeyState::Found, needs(source).to_vec()),
    };
    VoiceKey { state, variables, demo: settings.model.is_demo() }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all(serialize = "camelCase"))]
pub struct Models {
    pub missing_bytes: u64,
    /// What fetching the models cannot fix, in words for the person.
    pub problem: Option<String>,
}

/// Which models are missing, as the bridge's Python sees it.
pub fn models(bridge_dir: &Path) -> Result<Models, String> {
    let mut command = Invocation::voice_models(bridge_dir, cfg!(windows)).command();
    hide_console(&mut command);
    let output = login_env::output_within(command, MODELS_TIMEOUT).ok_or(NO_ANSWER)?;
    output
        .lines()
        .rev()
        .find_map(|line| serde_json::from_str(line).ok())
        .ok_or_else(|| NO_ANSWER.into())
}
