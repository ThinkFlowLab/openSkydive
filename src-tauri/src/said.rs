//! What the core says to a person. Its own sentences are texts of src/i18n/en.json, or the bridge's (messages.json): the code goes to the page beside the
//! English, and the page shows it in the interface's language. Logs, the command line and other agents read the English.

use std::collections::BTreeMap;
use std::fmt;

use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

include!(concat!(env!("OUT_DIR"), "/english.rs"));

/// The core's own sentence: `said!("core.setup.model.set", model = name)`. A code that the files lack does not compile.
macro_rules! said {
    ($code:tt $(, $name:ident = $value:expr)* $(,)?) => {
        $crate::said::Said::own($code, english!($code), [$((stringify!($name), $crate::said::Said::from($value))),*])
    };
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Said {
    /// A sentence with its code and values: the core's, or one of the bridge's as it sent it.
    Sentence { text: String, say: Value },
    /// Words from elsewhere, such as an error of the system: shown as they came.
    Theirs(String),
}

impl Said {
    pub(crate) fn own<const N: usize>(code: &'static str, english: &str, values: [(&'static str, Said); N]) -> Self {
        let values = BTreeMap::from(values);
        Said::Sentence { text: filled(english, &values), say: json!({ "code": code, "values": values }) }
    }

    pub fn code(&self) -> Option<&str> {
        match self {
            Said::Sentence { say, .. } => say["code"].as_str(),
            Said::Theirs(_) => None,
        }
    }

    pub fn english(&self) -> &str {
        match self {
            Said::Sentence { text, .. } | Said::Theirs(text) => text,
        }
    }

    /// Puts the English into a field of a line, and which sentence it is beside the fields, as the bridge does (`says` in messages.py).
    pub fn put(&self, line: &mut Value, field: &str) {
        line[field] = self.english().into();
        if let Said::Sentence { say, .. } = self {
            line["say"][field] = say.clone();
        }
    }

    /// The text in a field of a line from the bridge, with its code when the line has one.
    pub fn field(line: &Value, field: &str) -> Option<Self> {
        let text = line.get(field)?.as_str()?.to_string();
        let say = line.get("say").and_then(|says| says.get(field)).filter(|say| say["code"].is_string() && say["values"].is_object());
        Some(match say {
            Some(say) => Said::Sentence { text, say: say.clone() },
            None => Said::Theirs(text),
        })
    }
}

/// What the bridge's Python printed on one line. A text that `say` names beside it is read with its code (`Said::field`).
pub fn read<T: DeserializeOwned>(line: &str) -> Option<T> {
    serde_json::from_value(coded(serde_json::from_str(line).ok()?)).ok()
}

fn coded(line: Value) -> Value {
    let Value::Object(fields) = &line else { return line };
    let read = |name: &String, field: &Value| Said::field(&line, name).map_or_else(|| coded(field.clone()), |said| json!(said));
    fields.iter().map(|(name, field)| (name.clone(), read(name, field))).collect()
}

/// `english` with each `{name}` replaced by its value, as `fill` does for the pages.
fn filled(english: &str, values: &BTreeMap<&'static str, Said>) -> String {
    let mut text = String::new();
    let mut rest = english;
    while let Some((before, name, after)) = rest.split_once('{').and_then(|(before, after)| after.split_once('}').map(|(name, after)| (before, name, after))) {
        debug_assert!(values.contains_key(name), "no value for {{{name}}} in “{english}”");
        text.push_str(before);
        match values.get(name) {
            Some(value) => text.push_str(value.english()),
            None => text.push_str(&format!("{{{name}}}")),
        }
        rest = after;
    }
    text + rest
}

impl fmt::Display for Said {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.english())
    }
}

impl std::error::Error for Said {}

impl From<String> for Said {
    fn from(text: String) -> Self {
        Said::Theirs(text)
    }
}

impl From<&str> for Said {
    fn from(text: &str) -> Self {
        Said::Theirs(text.into())
    }
}

impl From<usize> for Said {
    fn from(number: usize) -> Self {
        Said::Theirs(number.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_sentence_of_the_core_goes_to_the_page_in_english_with_its_code_and_values() {
        let said = said!("core.setup.model.problem", model = "a/b", problem = "HTTP 401");
        assert_eq!((said.english(), said.code()), ("Model: a/b: HTTP 401", Some("core.setup.model.problem")));
        assert_eq!(
            json!(said),
            json!({ "text": "Model: a/b: HTTP 401", "say": { "code": "core.setup.model.problem", "values": { "model": "a/b", "problem": "HTTP 401" } } })
        );
    }

    #[test]
    fn a_sentence_within_another_keeps_its_own_code() {
        let why = said!("core.setup.runtime.notWorking", path = "/x");
        let said = said!("core.setup.runtime.problem", problem = why.clone());
        assert_eq!(said.to_string(), "Agent runtime: not found or not working at /x");
        assert_eq!(json!(said)["say"]["values"]["problem"], json!(why));
    }

    #[test]
    fn words_from_elsewhere_go_as_they_came() {
        let said = Said::from("errno {5} \"x\"");
        assert_eq!((json!(said), said.code()), (json!("errno {5} \"x\""), None));
    }

    #[test]
    fn a_value_is_put_in_as_it_is_whatever_characters_it_has() {
        for odd in ["{problem}", "", "{", "}", "模型 שלום $&"] {
            let said = said!("core.setup.model.problem", model = odd, problem = "p");
            assert_eq!(said.english(), format!("Model: {odd}: p"));
        }
    }

    #[test]
    fn in_an_event_the_code_goes_beside_the_fields_and_comes_back_from_there() {
        let mut line = json!({ "type": "failed" });
        for (field, said) in [("reason", said!("core.task.notStarted", error = "x")), ("detail", said!("after.mayHaveChanged")), ("title", "as is".into())] {
            said.put(&mut line, field);
            assert_eq!(Said::field(&line, field), Some(said));
        }
        assert_eq!(line["say"], json!({
            "reason": { "code": "core.task.notStarted", "values": { "error": "x" } },
            "detail": { "code": "after.mayHaveChanged", "values": {} },
        }));
    }

    #[test]
    fn a_text_from_the_bridge_without_a_code_as_it_should_be_is_only_a_text() {
        for say in [json!(null), json!("x"), json!({}), json!({ "reason": null }), json!({ "reason": { "code": 5, "values": {} } }), json!({ "reason": { "code": "a.b" } })] {
            assert_eq!(Said::field(&json!({ "reason": "why", "say": say }), "reason"), Some("why".into()), "{say}");
        }
        assert_eq!(Said::field(&json!({ "reason": "why" }), "reason"), Some("why".into()), "an older bridge");
        assert_eq!((Said::field(&json!({ "reason": 5 }), "reason"), Said::field(&json!([]), "reason")), (None, None));
    }
}
