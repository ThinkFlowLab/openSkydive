//! Where an API key comes from: the environment, then the login shell, then the system keychain.
//! Keys are never written to a file of ours.

use crate::providers::{self, ADDRESS_VARIABLE, PROVIDERS};
use crate::remembered::KEYCHAIN;
use crate::said::Said;
use crate::settings::Settings;

pub const SERVICE: &str = "dev.thinkflowlab.openskydive";

/// Qwen's key, which no provider of task models uses.
const QWEN_KEY: &str = "DASHSCOPE_API_KEY";

pub trait KeyVault: Send + Sync {
    fn get(&self, variable: &str) -> Option<String>;
    fn set(&self, variable: &str, key: &str) -> Result<(), Said>;
}

/// The key of a custom server, which goes to an address the person enters: the keychain has one for each address.
pub const SERVER_KEY: &str = "OPENSKYDIVE_API_KEY";

/// The keychain as one custom server sees it, so that no server gets the key of another. Other keys pass through.
pub struct ServerVault<'a> {
    pub vault: &'a dyn KeyVault,
    pub settings: &'a Settings,
    pub shell: &'a (dyn Fn(&str) -> Option<String> + Sync),
    /// As `Settings::server_address` takes it.
    pub address: Option<&'a str>,
}

impl ServerVault<'_> {
    fn address(&self) -> String {
        self.settings.server_address(self.address, self.shell)
    }

    /// A variable of the shell, without a custom server's key where the shell names another server or none.
    pub fn from_shell(&self, variable: &str) -> Option<String> {
        if variable == SERVER_KEY && (self.shell)(ADDRESS_VARIABLE).is_none_or(|address| address != self.address()) {
            return None;
        }
        (self.shell)(variable)
    }

    /// The key and where it was found, as `locate_key` looks for it.
    pub fn locate(&self, variable: &str) -> Option<(String, KeySource)> {
        locate_key(variable, &|name| self.from_shell(name), self)
    }

    /// The variable with its key for the bridge. A custom server without one gets it empty: the bridge would otherwise
    /// take the key that the app itself was started with.
    pub fn given(&self, variable: &str) -> Option<(String, String)> {
        let key = self.locate(variable).map(|(key, _)| key);
        key.or_else(|| (variable == SERVER_KEY).then(String::new)).map(|key| (variable.into(), key))
    }
}

impl KeyVault for ServerVault<'_> {
    fn get(&self, variable: &str) -> Option<String> {
        if variable != SERVER_KEY {
            return self.vault.get(variable);
        }
        let address = self.address();
        let named = self.vault.get(&format!("{SERVER_KEY}@{address}"));
        if self.settings.has_unnamed_entry(&address) {
            return named.or_else(|| self.vault.get(variable));
        }
        named
    }

    fn set(&self, variable: &str, key: &str) -> Result<(), Said> {
        if variable != SERVER_KEY {
            return self.vault.set(variable, key);
        }
        let address = self.address();
        if address.is_empty() {
            return Err(said!("core.keys.addressFirst"));
        }
        self.vault.set(&format!("{SERVER_KEY}@{address}"), key)
    }
}

/// The variable that holds each provider's key. Providers that run locally need none.
pub fn key_variable(provider: &str) -> Option<&'static str> {
    providers::find(provider)?.key_variable.as_deref()
}

fn is_known(variable: &str) -> bool {
    variable == QWEN_KEY || PROVIDERS.iter().any(|provider| provider.key_variable.as_deref() == Some(variable))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "lowercase")]
pub enum KeySource {
    /// This process's environment or the login shell's.
    Environment,
    Keychain,
}

/// The key and where it was found: the environment first, then the keychain.
pub fn locate_key(
    variable: &str,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
) -> Option<(String, KeySource)> {
    let from_shell = shell(variable).map(|key| (key, KeySource::Environment));
    from_shell
        .or_else(|| vault.get(variable).map(|key| (key, KeySource::Keychain)))
        .filter(|(key, _)| !key.is_empty())
}

pub fn find_key(variable: &str, shell: &dyn Fn(&str) -> Option<String>, vault: &dyn KeyVault) -> Option<String> {
    locate_key(variable, shell, vault).map(|(key, _)| key)
}

pub fn store_key(vault: &dyn KeyVault, variable: &str, key: &str) -> Result<(), Said> {
    if !is_known(variable) {
        return Err(said!("core.keys.unknown", variable = variable));
    }
    let key = key.trim();
    if key.is_empty() {
        return Err(said!("core.keys.empty"));
    }
    vault.set(variable, key)
}

/// The system keychain: Keychain on macOS, Credential Manager on Windows, Secret Service on Linux.
pub struct SystemVault;

impl KeyVault for SystemVault {
    fn get(&self, variable: &str) -> Option<String> {
        KEYCHAIN.look_up(variable)
    }

    fn set(&self, variable: &str, key: &str) -> Result<(), Said> {
        let entry = keyring::Entry::new(SERVICE, variable).map_err(|e| Said::from(e.to_string()))?;
        entry.set_password(key).map_err(|e| Said::from(e.to_string()))?;
        KEYCHAIN.written(variable, key);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use keyring::credential::CredentialPersistence;
    use std::collections::HashMap;
    use std::sync::Mutex;

    #[test]
    fn the_default_keyring_backend_persists_keys() {
        // keyring falls back to an in-memory store on a platform it has no backend feature for.
        let persistence = keyring::default::default_credential_builder().persistence();
        assert!(matches!(persistence, CredentialPersistence::UntilDelete));
    }

    #[derive(Default)]
    struct MemoryVault(Mutex<HashMap<String, String>>);

    impl KeyVault for MemoryVault {
        fn get(&self, variable: &str) -> Option<String> {
            self.0.lock().unwrap().get(variable).cloned()
        }
        fn set(&self, variable: &str, key: &str) -> Result<(), Said> {
            self.0.lock().unwrap().insert(variable.into(), key.into());
            Ok(())
        }
    }

    fn none(_: &str) -> Option<String> {
        None
    }

    #[test]
    fn each_provider_keeps_its_own_key() {
        let vault = MemoryVault::default();
        let variables: Vec<_> = PROVIDERS.iter().filter_map(|provider| key_variable(&provider.id)).collect();
        for variable in &variables {
            store_key(&vault, variable, &format!("key for {variable}")).unwrap();
        }
        for variable in variables {
            assert_eq!(find_key(variable, &none, &vault), Some(format!("key for {variable}")));
        }
    }

    #[test]
    fn each_provider_names_its_key_variable() {
        let expected = [
            ("openrouter", Some("OPENROUTER_API_KEY")),
            ("anthropic", Some("ANTHROPIC_API_KEY")),
            ("openai", Some("OPENAI_API_KEY")),
            ("google", Some("GEMINI_API_KEY")),
            ("deepseek", Some("DEEPSEEK_API_KEY")),
            ("ollama", None),
            ("lmstudio", None),
            ("custom", Some("OPENSKYDIVE_API_KEY")),
        ];
        for (provider, variable) in expected {
            assert_eq!(key_variable(provider), variable, "{provider}");
        }
    }

    #[test]
    fn the_shell_wins_over_the_keychain() {
        let vault = MemoryVault::default();
        vault.set("OPENROUTER_API_KEY", "from-keychain").unwrap();
        let shell = |_: &str| Some("from-shell".to_string());
        assert_eq!(
            find_key("OPENROUTER_API_KEY", &shell, &vault),
            Some("from-shell".into())
        );
    }

    #[test]
    fn the_keychain_is_used_when_the_shell_has_nothing() {
        let vault = MemoryVault::default();
        vault.set("OPENROUTER_API_KEY", "from-keychain").unwrap();
        assert_eq!(
            find_key("OPENROUTER_API_KEY", &none, &vault),
            Some("from-keychain".into())
        );
    }

    #[test]
    fn where_the_key_was_found_is_named() {
        let vault = MemoryVault::default();
        vault.set("OPENROUTER_API_KEY", "from-keychain").unwrap();
        let shell = |_: &str| Some("from-shell".to_string());
        assert_eq!(
            locate_key("OPENROUTER_API_KEY", &shell, &vault),
            Some(("from-shell".into(), KeySource::Environment))
        );
        assert_eq!(
            locate_key("OPENROUTER_API_KEY", &none, &vault),
            Some(("from-keychain".into(), KeySource::Keychain))
        );
    }

    #[test]
    fn nothing_anywhere_is_none() {
        assert_eq!(find_key("OPENROUTER_API_KEY", &none, &MemoryVault::default()), None);
    }

    #[test]
    fn an_empty_stored_key_counts_as_none() {
        let vault = MemoryVault::default();
        vault.set("OPENROUTER_API_KEY", "").unwrap();
        assert_eq!(find_key("OPENROUTER_API_KEY", &none, &vault), None);
    }

    #[test]
    fn the_demo_provider_needs_no_key() {
        assert_eq!(key_variable("demo"), None);
    }

    #[test]
    fn only_known_variables_can_be_stored() {
        assert!(store_key(&MemoryVault::default(), "PATH", "x").is_err());
        let refused = store_key(&MemoryVault::default(), "PATH", "sk-secret").unwrap_err();
        assert_eq!((refused.code(), refused.english()), (Some("core.keys.unknown"), "PATH is not a key openSkydive uses"));
        assert!(!serde_json::to_string(&refused).unwrap().contains("sk-secret"));
        assert!(store_key(&MemoryVault::default(), "OPENROUTER_API_KEY", "sk").is_ok());
    }

    #[test]
    fn qwens_key_can_be_stored_and_its_region_cannot() {
        assert!(store_key(&MemoryVault::default(), "DASHSCOPE_API_KEY", "sk").is_ok());
        assert!(store_key(&MemoryVault::default(), "DASHSCOPE_REGION", "cn-beijing").is_err());
    }

    #[test]
    fn an_empty_key_is_refused() {
        assert!(store_key(&MemoryVault::default(), "OPENROUTER_API_KEY", "  ").is_err());
    }
}
