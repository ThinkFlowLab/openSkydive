use std::{env, fs, path::Path};

const ENGLISH: &str = "../src/i18n/en.json";

fn main() {
    // include_image! embeds these at compile time without telling cargo to watch them.
    println!("cargo:rerun-if-changed=icons");
    println!("cargo:rerun-if-changed={ENGLISH}");
    let words = serde_json::from_str(&fs::read_to_string(ENGLISH).expect("the English texts")).expect("en.json is JSON");
    let mut arms = String::new();
    sentences(&words, "", &mut arms);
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
