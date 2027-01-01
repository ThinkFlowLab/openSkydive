//! "My language" in Settings: the language the person speaks and writes to openSkydive in. Automatic, the default,
//! leaves each model to guess as before. A picked language goes to the bridge as `language` on each request (the task
//! model is told to answer in it) and on the cloud voice switch (each voice's speech recognition is told it).
//! The interface's language goes to the bridge on the same lines, as `ui_language`: questions read aloud and step titles
//! are in it.

use crate::settings::UiLanguage;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::OnceLock;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
pub enum Language {
    #[default]
    #[serde(rename = "auto")]
    Auto,
    #[serde(rename = "en")]
    English,
    #[serde(rename = "zh-CN")]
    SimplifiedChinese,
    #[serde(rename = "ja")]
    Japanese,
    #[serde(rename = "ko")]
    Korean,
    #[serde(rename = "es")]
    Spanish,
    #[serde(rename = "fr")]
    French,
    #[serde(rename = "de")]
    German,
}

impl Language {
    /// The tag the bridge reads (`bridge/openskydive_bridge/languages.py`), or None for Automatic.
    pub fn tag(self) -> Option<&'static str> {
        Some(match self {
            Language::Auto => return None,
            Language::English => "en",
            Language::SimplifiedChinese => "zh-CN",
            Language::Japanese => "ja",
            Language::Korean => "ko",
            Language::Spanish => "es",
            Language::French => "fr",
            Language::German => "de",
        })
    }
}

/// The interface's language for a system in the language `tag` (BCP 47): English where the interface has no other. Traditional
/// Chinese is another writing, which it has not.
fn interface_for(tag: &str) -> &'static str {
    let tag = tag.replace('_', "-").to_ascii_lowercase();
    let mut parts = tag.split(['-', '.', '@']);
    let traditional = |part: &str| matches!(part, "hant" | "tw" | "hk" | "mo");
    let simplified = parts.next() == Some("zh") && (tag.contains("-hans") || !parts.any(traditional));
    if simplified {
        "zh-CN"
    } else {
        "en"
    }
}

/// The interface's language while none is picked: the system's, as it was when the app started.
pub fn system() -> &'static str {
    static SYSTEM: OnceLock<&str> = OnceLock::new();
    SYSTEM.get_or_init(|| sys_locale::get_locale().map_or("en", |tag| interface_for(&tag)))
}

/// The tag of the language the interface is in, with this pick.
pub fn shown(picked: UiLanguage) -> &'static str {
    match picked {
        UiLanguage::English => "en",
        UiLanguage::SimplifiedChinese => "zh-CN",
        UiLanguage::System => system(),
    }
}

/// Tells each page the system's language before its own code runs (`src/i18n/index.ts`).
pub fn tell_pages<R: tauri::Runtime>() -> tauri::plugin::TauriPlugin<R> {
    let script = format!("globalThis.openSkydiveSystemLanguage = {};", json!(system()));
    tauri::plugin::Builder::new("system-language")
        .js_init_script(script)
        .build()
}

/// A language this version does not know (a file from a newer one) reads as Automatic, and the rest of the file is
/// kept.
pub fn language_or_auto<'de, D: serde::Deserializer<'de>>(deserializer: D) -> Result<Language, D::Error> {
    let value = Value::deserialize(deserializer)?;
    Ok(serde_json::from_value(value).unwrap_or_default())
}

/// The language a line goes with: the person's pick, but none for a task another agent asked for (MCP, a remote
/// client), which is in that agent's words.
pub fn for_request(from_another_agent: bool, picked: Language) -> Language {
    if from_another_agent {
        Language::Auto
    } else {
        picked
    }
}

/// The line for the bridge with the picked language on it: a request (`start`, `follow_up`) or cloud voice turned
/// on; and with the interface's, `ui`, unless another agent asked. Any other line goes as it came, and a language the page
/// put on a line is never trusted: the core's own settings replace it, or take it away.
pub fn with_language(line: String, language: Language, ui: Option<&str>) -> String {
    const TAKE_IT: [&str; 5] = ["\"start\"", "\"follow_up\"", "\"set_live_voice\"", "\"language\"", "\"ui_language\""];
    if !TAKE_IT.iter().any(|word| line.contains(word)) {
        return line; // most lines (each voice_pcm among them) are not parsed at all
    }
    let Ok(Value::Object(mut command)) = serde_json::from_str::<Value>(&line) else { return line };
    let takes = match command.get("type").and_then(Value::as_str) {
        Some("start" | "follow_up") => true,
        Some("set_live_voice") => command.get("on") == Some(&Value::Bool(true)),
        _ => false,
    };
    if !takes {
        return line;
    }
    let mut changed = false;
    for (name, tag) in [("language", language.tag()), ("ui_language", ui)] {
        changed |= command.remove(name).is_some() || tag.is_some();
        if let Some(tag) = tag {
            command.insert(name.into(), json!(tag));
        }
    }
    if changed {
        Value::Object(command).to_string()
    } else {
        line
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parsed(line: &str) -> Value {
        serde_json::from_str(line).unwrap()
    }

    const START: &str = r#"{"dir":"command","type":"start","task":"t1","text":"Export","mode":"act"}"#;

    #[test]
    fn a_request_and_cloud_voice_carry_the_picked_language() {
        let follow_up = r#"{"dir":"command","type":"follow_up","task":"t1","text":"继续"}"#;
        let voice = r#"{"dir":"command","type":"set_live_voice","on":true,"voice_provider":"openai"}"#;
        assert_eq!(parsed(&with_language(START.into(), Language::English, None))["language"], "en");
        assert_eq!(parsed(&with_language(follow_up.into(), Language::SimplifiedChinese, None))["language"], "zh-CN");
        assert_eq!(parsed(&with_language(voice.into(), Language::Japanese, None))["language"], "ja");
        assert_eq!(parsed(&with_language(START.into(), Language::English, None))["text"], "Export");
    }

    #[test]
    fn automatic_sends_no_language_and_the_page_cannot_name_one() {
        assert_eq!(with_language(START.into(), Language::Auto, None), START);
        let named = r#"{"dir":"command","type":"start","task":"t1","text":"x","mode":"act","language":"fr"}"#;
        assert!(parsed(&with_language(named.into(), Language::Auto, None)).get("language").is_none());
        assert_eq!(parsed(&with_language(named.into(), Language::German, None))["language"], "de");
    }

    #[test]
    fn a_request_and_cloud_voice_carry_the_interface_s_language_beside_the_picked_one() {
        let voice = r#"{"dir":"command","type":"set_live_voice","on":true,"voice_provider":"openai","ui_language":"fr"}"#;
        for line in [START, voice] {
            let told = parsed(&with_language(line.into(), Language::Japanese, Some("zh-CN")));
            assert_eq!((&told["language"], &told["ui_language"]), (&json!("ja"), &json!("zh-CN")));
            assert_eq!(parsed(&with_language(line.into(), Language::Auto, Some("en")))["ui_language"], "en");
        }
        assert!(parsed(&with_language(voice.into(), Language::Auto, None)).get("ui_language").is_none());
        let pcm = r#"{"dir":"command","type":"voice_pcm","pcm":"AAA="}"#;
        assert_eq!(with_language(pcm.into(), Language::Auto, Some("zh-CN")), pcm);
    }

    #[test]
    fn a_system_s_language_is_the_interface_s_where_it_has_it() {
        for tag in ["zh-CN", "zh", "zh-Hans", "zh-Hans-CN", "zh-Hans-HK", "zh-SG", "zh_CN.UTF-8"] {
            assert_eq!(interface_for(tag), "zh-CN", "{tag}");
        }
        for tag in ["en-US", "en", "fr-FR", "ja-JP", "zh-TW", "zh-HK", "zh-Hant", "zh-Hant-TW", "zh_TW.UTF-8", "C", "", "za-CN"] {
            assert_eq!(interface_for(tag), "en", "{tag}");
        }
    }

    #[test]
    fn a_picked_interface_language_goes_before_the_system_s() {
        assert_eq!((shown(UiLanguage::English), shown(UiLanguage::SimplifiedChinese)), ("en", "zh-CN"));
        assert_eq!(shown(UiLanguage::System), system());
    }

    #[test]
    fn a_task_another_agent_asked_for_is_not_tagged_with_the_person_s_language() {
        assert_eq!(for_request(true, Language::SimplifiedChinese), Language::Auto);
        assert_eq!(for_request(false, Language::SimplifiedChinese), Language::SimplifiedChinese);
    }

    #[test]
    fn other_lines_go_as_they_came() {
        for line in [
            r#"{"dir":"command","type":"stop","task":"t1"}"#,
            r#"{"dir":"command","type":"set_live_voice","on":false,"why":"switch"}"#,
            r#"{"dir":"command","type":"voice_pcm","pcm":"AAA="}"#,
            "not json",
        ] {
            assert_eq!(with_language(line.into(), Language::English, None), line);
        }
    }

    #[test]
    fn every_language_has_the_tag_the_bridge_reads() {
        let all = [
            (Language::English, "en"),
            (Language::SimplifiedChinese, "zh-CN"),
            (Language::Japanese, "ja"),
            (Language::Korean, "ko"),
            (Language::Spanish, "es"),
            (Language::French, "fr"),
            (Language::German, "de"),
        ];
        for (language, tag) in all {
            assert_eq!(language.tag(), Some(tag));
            assert_eq!(serde_json::to_value(language).unwrap(), tag);
        }
        assert_eq!(Language::Auto.tag(), None);
        let bridge = include_str!("../../bridge/openskydive_bridge/languages.py");
        for (_, tag) in all {
            assert!(bridge.contains(&format!("\"{tag}\": Language(")), "the bridge does not know {tag}");
        }
    }
}
