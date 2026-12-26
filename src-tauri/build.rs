use std::{env, fs, path::Path};

/// The core's sentences are among the pages' texts; it also says some of the bridge's.
const ENGLISH: [&str; 2] = ["../src/i18n/en.json", "../bridge/openskydive_bridge/messages.json"];

fn main() {
    // include_image! embeds these at compile time without telling cargo to watch them.
    println!("cargo:rerun-if-changed=icons");
    let mut arms = String::new();
    for file in ENGLISH {
        println!("cargo:rerun-if-changed={file}");
        let words = serde_json::from_str(&fs::read_to_string(file).expect("the English texts")).expect("they are JSON");
        sentences(&words, "", &mut arms);
    }
    let out = Path::new(&env::var("OUT_DIR").expect("cargo sets OUT_DIR")).join("english.rs");
    fs::write(out, format!("macro_rules! english {{ {arms} }}")).expect("the English texts are written");
    tauri_build::build()
}

/// An arm for each text of the file, from its code to the English: a code the file lacks does not compile.
fn sentences(node: &serde_json::Value, path: &str, arms: &mut String) {
    match node {
        serde_json::Value::String(text) => arms.push_str(&format!("({path:?}) => {{ {text:?} }};\n")),
        serde_json::Value::Object(group) => {
            for (key, inner) in group {
                sentences(inner, &format!("{path}{}{key}", if path.is_empty() { "" } else { "." }), arms);
            }
        }
        _ => {} // a list of texts has no code
    }
}
