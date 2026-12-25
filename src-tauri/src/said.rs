//! What the core says to a person. Its own sentences are texts of src/i18n/en.json: the code goes to the page beside the
//! English, and the page shows it in the interface's language. Logs, the command line and other agents read the English.

use std::collections::BTreeMap;
use std::fmt;

use serde::Serialize;

include!(concat!(env!("OUT_DIR"), "/english.rs"));

/// The core's own sentence: `said!("core.setup.model.set", model = name)`. A code that en.json lacks does not compile.
macro_rules! said {
    ($code:tt $(, $name:ident = $value:expr)* $(,)?) => {
        $crate::said::Said::own($code, english!($code), [$((stringify!($name), $crate::said::Said::from($value))),*])
    };
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(untagged)]
pub enum Said {
    Own(Sentence),
    /// Words from elsewhere, such as an error of the system: shown as they came.
    Theirs(String),
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Sentence {
    text: String,
    say: Say,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
struct Say {
    code: &'static str,
    values: BTreeMap<&'static str, Said>,
}

impl Said {
    pub(crate) fn own<const N: usize>(code: &'static str, english: &str, values: [(&'static str, Said); N]) -> Self {
        let values = BTreeMap::from(values);
        Said::Own(Sentence { text: filled(english, &values), say: Say { code, values } })
    }

    /// The code of the core's own sentence.
    pub fn code(&self) -> Option<&'static str> {
        match self {
            Said::Own(sentence) => Some(sentence.say.code),
            Said::Theirs(_) => None,
        }
    }

    pub fn english(&self) -> &str {
        match self {
            Said::Own(sentence) => &sentence.text,
            Said::Theirs(text) => text,
        }
    }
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
    use serde_json::json;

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
}
