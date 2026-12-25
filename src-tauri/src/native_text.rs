//! The words of the menus and window titles, which no page draws: `native` in the interface's language files (src/i18n).

use crate::settings::UiLanguage;
use serde::Deserialize;

#[derive(Debug, Deserialize)]
pub struct NativeText {
    pub menu: MenuText,
    pub windows: WindowText,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MenuText {
    pub open: String,
    pub history: String,
    pub settings: String,
    permissions: String,
    setup: String,
    pub quit: String,
    update: String,
    pub hide_mascot: String,
}

#[derive(Debug, Deserialize)]
pub struct WindowText {
    pub settings: String,
    pub welcome: String,
}

impl MenuText {
    /// What opens the setup window: macOS asks for permissions there.
    pub fn welcome(&self) -> &str {
        if cfg!(target_os = "macos") {
            &self.permissions
        } else {
            &self.setup
        }
    }

    pub fn update(&self, version: &str) -> String {
        self.update.replace("{version}", version)
    }
}

/// The words in this language. The files are built in, and the tests read each of them.
pub fn native_text(language: UiLanguage) -> NativeText {
    #[derive(Deserialize)]
    struct File {
        native: NativeText,
    }
    let file = match language {
        UiLanguage::English => include_str!("../../src/i18n/en.json"),
        UiLanguage::SimplifiedChinese => include_str!("../../src/i18n/zh-CN.json"),
    };
    serde_json::from_str::<File>(file).expect("a language file has the menus' words").native
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every language the picker lists, as the settings keep it.
    fn listed() -> Vec<UiLanguage> {
        let listed: serde_json::Map<String, serde_json::Value> =
            serde_json::from_str(include_str!("../../src/i18n/locales.json")).unwrap();
        listed.keys().map(|tag| serde_json::from_value(serde_json::json!(tag)).unwrap()).collect()
    }

    #[test]
    fn every_language_has_the_menus_words_and_names_the_new_version() {
        assert!(listed().len() > 1);
        for language in listed() {
            let NativeText { menu, windows } = native_text(language);
            for words in [&menu.open, &menu.history, &menu.settings, &menu.quit, &menu.hide_mascot, &windows.settings, &windows.welcome] {
                assert!(!words.trim().is_empty(), "{language:?}");
            }
            assert!(menu.update("9.8.7").contains("9.8.7") && !menu.update("9.8.7").contains('{'), "{language:?}");
        }
    }

    #[test]
    fn each_language_reads_its_own_file() {
        assert_eq!(native_text(UiLanguage::English).menu.quit, "Quit openSkydive");
        assert_eq!(native_text(UiLanguage::SimplifiedChinese).menu.quit, "退出 openSkydive");
    }

    #[test]
    fn the_doctor_names_the_setup_item_as_the_english_menu_does() {
        assert_eq!(native_text(UiLanguage::English).menu.welcome(), crate::permissions::SETUP_ITEM);
    }
}
