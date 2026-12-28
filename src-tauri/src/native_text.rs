//! The words of the menus and window titles, which no page draws: `native` in the interface's language files (src/i18n).

use crate::settings::UiLanguage;
use serde::Deserialize;
use serde_json::Value;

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

/// The words in this language, in English where its file has none, as the pages do. The files are built in.
pub fn native_text(language: UiLanguage) -> NativeText {
    let own = match language {
        UiLanguage::English => "{}",
        UiLanguage::SimplifiedChinese => include_str!("../../src/i18n/zh-CN.json"),
    };
    over_english(own)
}

fn over_english(own: &str) -> NativeText {
    let read = |file: &str| -> Value { serde_json::from_str(file).expect("a language file is JSON") };
    let mut words = read(include_str!("../../src/i18n/en.json"))["native"].take();
    put_over(&mut words, read(own)["native"].take());
    serde_json::from_value(words).expect("en.json has the menus' words")
}

fn put_over(words: &mut Value, own: Value) {
    match (words, own) {
        (Value::Object(words), Value::Object(own)) => {
            for (key, text) in own {
                put_over(words.entry(key).or_insert(Value::Null), text);
            }
        }
        (_, Value::Null) => {}
        (words, own) => *words = own,
    }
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
    fn a_text_a_language_has_not_is_in_english() {
        let words = over_english(r#"{"native":{"menu":{"quit":"Beenden"}}}"#);
        assert_eq!((words.menu.quit.as_str(), words.menu.open.as_str()), ("Beenden", "Open openSkydive"));
        assert_eq!(over_english("{}").windows.welcome, "Welcome to openSkydive");
    }

    #[test]
    fn each_language_reads_its_own_file() {
        assert_eq!(native_text(UiLanguage::English).menu.quit, "Quit openSkydive");
        assert_eq!(native_text(UiLanguage::SimplifiedChinese).menu.quit, "退出 openSkydive");
    }

    #[test]
    fn the_setup_item_names_the_permissions_only_where_there_are_some() {
        let item = if cfg!(target_os = "macos") { "Permissions and key…" } else { "Setup and keys…" };
        assert_eq!(native_text(UiLanguage::English).menu.welcome(), item);
    }

    /// The texts of an InfoPlist.strings by their key.
    fn strings(file: &str) -> std::collections::BTreeMap<String, String> {
        let entry = |line: &str| {
            let (key, text) = line.strip_suffix(';')?.split_once(" = ")?;
            Some((key.into(), serde_json::from_str(text).ok()?))
        };
        file.lines().map(|line| entry(line).unwrap_or_else(|| panic!("not a text: {line}"))).collect()
    }

    #[test]
    fn macos_asks_for_a_permission_in_each_language() {
        let folder = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
        let read = |path: &str| std::fs::read_to_string(folder.join(path)).unwrap_or_else(|error| panic!("{path}: {error}"));
        let plist = read("Info.plist");
        let mut asked: Vec<&str> = plist.split("<key>").filter_map(|rest| rest.split_once("</key>")).map(|(key, _)| key).collect();
        asked.retain(|key| key.ends_with("UsageDescription"));
        asked.sort_unstable();
        assert_eq!(asked, ["NSAppleEventsUsageDescription", "NSMicrophoneUsageDescription", "NSSpeechRecognitionUsageDescription"]);
        let bundled = &serde_json::from_str::<Value>(&read("tauri.macos.conf.json")).unwrap()["bundle"]["resources"];
        for language in listed().into_iter().filter(|language| *language != UiLanguage::English) {
            let tag = serde_json::to_value(language).unwrap();
            let lproj = format!("{}.lproj", tag.as_str().unwrap());
            let texts = strings(&read(&format!("macos/{lproj}/InfoPlist.strings")));
            assert_eq!(texts.keys().map(String::as_str).collect::<Vec<_>>(), asked, "{lproj}");
            assert!(texts.values().all(|text| !text.trim().is_empty() && !plist.contains(text.as_str())), "{texts:?}");
            assert_eq!(bundled[format!("macos/{lproj}")], lproj, "macOS looks for it at the top of Contents/Resources");
        }
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn macos_can_read_the_prompts() {
        for entry in std::fs::read_dir(concat!(env!("CARGO_MANIFEST_DIR"), "/macos")).unwrap() {
            let file = entry.unwrap().path().join("InfoPlist.strings");
            let lint = std::process::Command::new("/usr/bin/plutil").arg("-lint").arg(&file).output().unwrap();
            assert!(lint.status.success(), "{lint:?}");
        }
    }
}
