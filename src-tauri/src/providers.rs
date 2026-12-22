//! The one list of model providers. The bridge and the windows read the same file.

use std::sync::LazyLock;

use serde::Deserialize;

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Provider {
    pub id: String,
    /// The variable that holds its key. Providers that run locally have none.
    pub key_variable: Option<String>,
}

pub static PROVIDERS: LazyLock<Vec<Provider>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../bridge/openskydive_bridge/providers.json"))
        .expect("providers.json lists the providers")
});

pub fn find(id: &str) -> Option<&'static Provider> {
    PROVIDERS.iter().find(|provider| provider.id == id)
}
