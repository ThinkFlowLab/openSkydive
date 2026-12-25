//! The one list of model providers. The bridge and the windows read the same file.

use std::sync::LazyLock;

use serde::Deserialize;

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Provider {
    pub id: String,
    /// The variable that holds its key. Providers that run locally have none.
    pub key_variable: Option<String>,
    /// Its server, or none when the person gives the address.
    pub address: Option<String>,
    /// Where to get a key, as a host/path without scheme, or none when the app cannot say.
    pub key_page: Option<String>,
}

pub static PROVIDERS: LazyLock<Vec<Provider>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../bridge/openskydive_bridge/providers.json"))
        .expect("providers.json lists the providers")
});

/// The variable that gives the bridge the address of a server of the person's own.
pub const ADDRESS_VARIABLE: &str = "OPENSKYDIVE_API_BASE";

/// The variable that gives the bridge another address for a server that needs no key (Ollama, LM Studio). It is not
/// `ADDRESS_VARIABLE`, which a shell may set for a custom server.
pub const SERVER_VARIABLE: &str = "OPENSKYDIVE_SERVER_URL";

/// The variable a task cannot start without: the key, or the address of a server of the person's own, whose key is
/// optional. None for a provider that runs locally.
pub fn required_variable(id: &str) -> Option<&'static str> {
    let provider = find(id)?;
    if provider.address.is_none() {
        return Some(ADDRESS_VARIABLE);
    }
    provider.key_variable.as_deref()
}

pub fn find(id: &str) -> Option<&'static Provider> {
    PROVIDERS.iter().find(|provider| provider.id == id)
}

/// The HTTPS address where a person gets a key for a listed provider, or none when the provider has none.
pub fn key_page_url(id: &str) -> Option<String> {
    let page = find(id)?.key_page.as_deref()?;
    if page.is_empty() || page.contains("://") {
        return None;
    }
    Some(format!("https://{page}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn key_page_url_returns_https_only_for_listed_providers_with_a_key_page() {
        assert_eq!(key_page_url("openrouter").as_deref(), Some("https://openrouter.ai/keys"));
        assert_eq!(key_page_url("openai").as_deref(), Some("https://platform.openai.com/api-keys"));
        assert_eq!(key_page_url("ollama"), None);
        assert_eq!(key_page_url("custom"), None);
        assert_eq!(key_page_url("https://evil.example"), None);
    }
}
