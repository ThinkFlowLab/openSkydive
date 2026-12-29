//! Local ASR + Chat has its own server. Never use a task key or combine a shell key with a saved address.
use std::net::IpAddr;

use crate::keys::KeyVault;
use crate::said::Said;
use crate::settings::Settings;

pub const BACKEND: &str = "OPENSKYDIVE_LIVE_BACKEND";
pub const BASE: &str = "OPENSKYDIVE_LIVE_CHAT_API_BASE";
pub const MODEL: &str = "OPENSKYDIVE_LIVE_CHAT_MODEL";
pub const KEY: &str = "OPENSKYDIVE_LIVE_CHAT_API_KEY";
pub const VISION: &str = "OPENSKYDIVE_LIVE_CHAT_VISION";
pub const VARIABLES: [&str; 5] = [BACKEND, BASE, MODEL, KEY, VISION];

struct Server {
    local: bool,
    deepseek: bool,
}

// Parse the literal host as well: URL parsers may treat short forms such as 127.1 as loopback.
fn server(address: &str) -> Option<Server> {
    let authority = address.split_once("://")?.1.split('/').next()?;
    if authority.is_empty()
        || authority.contains(['@', '%'])
        || address.contains(['?', '#', '\\'])
        || address.chars().any(|c| c.is_whitespace() || c.is_control())
    {
        return None;
    }
    let url = tauri::Url::parse(address).ok()?;
    let host = if let Some(ip) = authority.strip_prefix('[') {
        ip.split_once(']')?.0
    } else {
        authority.split(':').next()?
    };
    let local = host.trim_end_matches('.').eq_ignore_ascii_case("localhost")
        || host.parse::<IpAddr>().is_ok_and(|ip| ip.to_canonical().is_loopback());
    if url.scheme() != "https" && !(local && url.scheme() == "http") {
        return None;
    }
    Some(Server {
        local,
        deepseek: host.eq_ignore_ascii_case("api.deepseek.com"),
    })
}

pub fn entry(address: &str) -> String {
    format!("{KEY}@{}", address.trim().trim_end_matches('/'))
}

/// A blank address restores shell configuration. A blank key leaves this address's entry alone.
pub fn save(settings: &mut Settings, address: &str, model: &str, key: &str, vault: &dyn KeyVault) -> Result<(), Said> {
    let (address, model, key) = (address.trim(), model.trim(), key.trim());
    if address.is_empty() && model.is_empty() && key.is_empty() {
        settings.voice_chat_address = None;
        settings.voice_chat_model = None;
        return Ok(());
    }
    let target = server(address).ok_or_else(|| said!("core.voice.chatAddress"))?;
    if model.is_empty() && !target.deepseek {
        return Err(said!("core.voice.chatModel"));
    }
    if !key.is_empty() {
        vault.set(&entry(address), key)?;
    } else if !target.local && vault.get(&entry(address)).is_none_or(|key| key.trim().is_empty()) {
        return Err(said!("core.voice.chatKey"));
    }
    settings.voice_chat_address = Some(address.trim_end_matches('/').into());
    settings.voice_chat_model = (!model.is_empty()).then(|| model.into());
    Ok(())
}

/// Only a complete configuration can register the backend. Report the missing variable to Settings.
pub fn resolve(
    settings: &Settings,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
) -> Result<Vec<(String, String)>, &'static str> {
    let read = |name| shell(name).map(|v| v.trim().to_owned()).filter(|v| !v.is_empty());
    let saved = settings.voice_chat_address.is_some();
    if !saved && read(BACKEND).as_deref() != Some("asr-chat") {
        return Err(BACKEND);
    }
    let address = settings.voice_chat_address.clone().or_else(|| read(BASE)).ok_or(BASE)?;
    let target = server(&address).ok_or(BASE)?;
    let model = if saved {
        settings.voice_chat_model.clone()
    } else {
        read(MODEL)
    };
    let model = model.filter(|m| !m.trim().is_empty());
    if !target.deepseek && model.is_none() {
        return Err(MODEL);
    }
    let key = if saved { vault.get(&entry(&address)) } else { read(KEY) };
    let key = key.filter(|k| !k.trim().is_empty());
    if !target.local && key.is_none() {
        return Err(KEY);
    }
    let mut env = vec![(BACKEND.into(), "asr-chat".into()), (BASE.into(), address)];
    for (name, value) in [(MODEL, model), (KEY, key), (VISION, read(VISION))] {
        if let Some(value) = value {
            env.push((name.into(), value));
        }
    }
    Ok(env)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::Invocation;
    use crate::model_ref::ModelRef;
    use crate::settings::VoiceSource::AsrChat;
    use crate::voice_setup::{credentials, key, KeyState};
    use std::collections::HashMap;
    use std::sync::Mutex;

    #[derive(Default)]
    struct Vault(Mutex<HashMap<String, String>>);
    impl KeyVault for Vault {
        fn get(&self, name: &str) -> Option<String> {
            self.0.lock().unwrap().get(name).cloned()
        }
        fn set(&self, name: &str, value: &str) -> Result<(), Said> {
            self.0.lock().unwrap().insert(name.into(), value.into());
            Ok(())
        }
    }

    #[test]
    fn same_addresses_as_the_bridge() {
        let examples: Vec<(String, String)> =
            serde_json::from_str(include_str!("../../protocol/voice_chat_addresses.json")).unwrap();
        for (address, expected) in examples {
            let kind = match server(&address) {
                None => "invalid",
                Some(s) if s.local => "local",
                Some(s) if s.deepseek => "deepseek",
                Some(_) => "remote",
            };
            assert_eq!(kind, expected, "{address}");
        }
    }

    #[test]
    fn changing_a_server_does_not_pick_a_voice_or_move_a_key() {
        let vault = Vault::default();
        let mut settings: Settings = serde_json::from_str(r#"{"voiceSource":"asr-chat","voiceOn":false}"#).unwrap();
        let old = settings.clone();
        let a = "https://a.example/v1";
        let b = "https://b.example/v1";
        let shell = |name: &str| match name {
            BACKEND => Some("asr-chat".into()),
            BASE => Some(b.into()),
            KEY | MODEL => Some("shell".into()),
            _ => None,
        };
        let env = |s: &Settings| credentials(s, &shell, &vault).into_iter().collect::<HashMap<_, _>>();
        assert_eq!(env(&old)[KEY], "shell");
        vault
            .set(&format!("{}@{a}", crate::keys::SERVER_KEY), "task-only")
            .unwrap();
        assert!(save(&mut settings, a, "name", "", &vault).is_err());
        assert!(save(&mut settings, a, "", "never-saved", &vault).is_err());
        assert!(vault.get(&entry(a)).is_none());
        save(&mut settings, a, "one", "voice-only", &vault).unwrap();
        assert!(old.restarts_bridge(&settings));
        assert_eq!(settings.voice_on, Some(false));
        assert_eq!(env(&settings)[KEY], "voice-only");
        let text = serde_json::to_string(&settings).unwrap();
        assert!(!text.contains("voice-only"));
        let restored: Settings = serde_json::from_str(&text).unwrap();
        assert_eq!(env(&restored)[MODEL], "one");
        assert!(save(&mut settings, b, "two", "", &vault).is_err());
        assert_eq!(settings, restored);
        settings.voice_chat_address = Some(b.into());
        assert_eq!(key(AsrChat, &settings, &shell, &vault).state, KeyState::Missing);
        assert!(env(&settings).is_empty());
        save(&mut settings, "http://localhost:8000/v1", "local", "", &vault).unwrap();
        assert!(!env(&settings).contains_key(KEY));
        save(&mut settings, "https://api.deepseek.com", "", "voice-two", &vault).unwrap();
        assert!(!env(&settings).contains_key(MODEL));
        assert_eq!(env(&settings)[KEY], "voice-two");
        assert!(env(&Settings {
            private_mode: true,
            ..settings.clone()
        })
        .is_empty());
        assert!(env(&Settings {
            model: ModelRef::demo(),
            ..settings.clone()
        })
        .is_empty());
        save(&mut settings, "", "", "", &vault).unwrap();
        assert_eq!(settings, old);
    }

    #[test]
    fn editing_an_inactive_server_preserves_the_voice_and_survives_a_stale_window() {
        let vault = Vault::default();
        let before: Settings = serde_json::from_str(r#"{"voiceSource":"gemini","voiceOn":false}"#).unwrap();
        let mut settings = before.clone();
        save(&mut settings, "https://chat.example/v1/", "model", "voice-only", &vault).unwrap();
        assert!(!before.restarts_bridge(&settings));
        assert_eq!(before.clone().from_window(&settings), settings);
        assert_eq!(key(AsrChat, &settings, &|_| None, &vault).state, KeyState::Found);
        assert!(credentials(&settings, &|_| None, &vault).is_empty());
        save(&mut settings, "https://chat.example/v1", "other", "", &vault).unwrap();
        assert_eq!(settings.voice_source, before.voice_source);
        assert_eq!(settings.voice_on, Some(false));
        assert_eq!(settings.voice_chat_model.as_deref(), Some("other"));
    }

    #[test]
    fn inherited_values_are_removed_before_applying_the_selected_environment() {
        let mut invocation = Invocation::bridge(std::path::Path::new("."), false, false);
        invocation.env.push((BASE.into(), "http://localhost".into()));
        let cmd = invocation.command();
        let vars = cmd.get_envs().collect::<HashMap<_, _>>();
        for name in VARIABLES {
            let value = vars[std::ffi::OsStr::new(name)];
            assert_eq!(value.is_some(), name == BASE);
        }
    }
}
