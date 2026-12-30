//! What cloud voice needs: which keys the bridge gets, what is missing, and how the models' download ends.

use openskydive_lib::brain;
use openskydive_lib::keys::KeyVault;
use openskydive_lib::model_ref::ModelRef;
use openskydive_lib::settings::{QwenRegion, QwenWorkspace, Settings, TaskModel, VoiceSource};
use openskydive_lib::said::Said;
use openskydive_lib::voice_setup::{check_connection, credentials, download, in_use, key, models, on_open, no_answer, KeyState, Models};
use std::sync::Mutex;

struct Vault(&'static [&'static str]);

impl KeyVault for Vault {
    fn get(&self, variable: &str) -> Option<String> {
        self.0.contains(&variable).then(|| "kept".into())
    }
    fn set(&self, _: &str, _: &str) -> Result<(), Said> {
        unreachable!("nothing here stores a key")
    }
}

fn picked(voice_source: VoiceSource) -> Settings {
    Settings { voice_source: Some(voice_source), ..Settings::default() }
}

fn state(source: VoiceSource, settings: &Settings, shell: &dyn Fn(&str) -> Option<String>) -> (KeyState, Vec<&'static str>) {
    let found = key(source, settings, shell, &Vault(&[]));
    (found.state, found.variables)
}

fn everything(_: &str) -> Option<String> {
    Some("set".into())
}

fn nothing(_: &str) -> Option<String> {
    None
}

#[test]
fn only_the_picked_voices_variables_reach_the_bridge() {
    let given = |settings: &Settings| {
        let env = credentials(settings, &everything, &Vault(&[]));
        env.into_iter().map(|(name, _)| name).collect::<Vec<_>>()
    };
    assert!(given(&picked(VoiceSource::Dictation)).is_empty());
    assert_eq!(given(&picked(VoiceSource::Gemini)), ["GEMINI_API_KEY"]);
    assert_eq!(given(&picked(VoiceSource::OpenAi)), ["OPENAI_API_KEY"]);
    assert_eq!(given(&picked(VoiceSource::OpenRouter)), ["OPENROUTER_API_KEY"]);
    assert_eq!(given(&picked(VoiceSource::Qwen)), brain::NEEDS);
    assert!(given(&Settings { private_mode: true, ..picked(VoiceSource::Gemini) }).is_empty());
}

#[test]
fn a_local_chat_server_needs_a_model_but_no_key() {
    let local = |name: &str| match name {
        "OPENSKYDIVE_LIVE_BACKEND" => Some("asr-chat".into()),
        "OPENSKYDIVE_LIVE_CHAT_API_BASE" => Some("http://localhost:11434/v1".into()),
        _ => None,
    };
    let settings = picked(VoiceSource::AsrChat);
    assert_eq!(state(VoiceSource::AsrChat, &settings, &local), (KeyState::Missing, vec!["OPENSKYDIVE_LIVE_CHAT_MODEL"]));
    let local = |name: &str| local(name).or_else(|| (name == "OPENSKYDIVE_LIVE_CHAT_MODEL").then(|| "local".into()));
    assert_eq!(state(VoiceSource::AsrChat, &settings, &local).0, KeyState::Ready);
    assert_eq!(credentials(&settings, &local, &Vault(&[])).len(), 3);
    let names: Vec<_> = credentials(&settings, &|name| local(name).or_else(|| everything(name)), &Vault(&[])).into_iter().map(|(name, _)| name).collect();
    assert!(names.contains(&"OPENSKYDIVE_LIVE_CHAT_API_KEY".to_string()) && names.contains(&"OPENSKYDIVE_LIVE_CHAT_MODEL".to_string()));
    assert_eq!(state(VoiceSource::AsrChat, &settings, &nothing).0, KeyState::Missing);
}

#[test]
fn gpt_live_uses_openais_key_and_never_starts_with_the_bar() {
    let settings = Settings { voice_on: Some(true), ..picked(VoiceSource::GptLive) };
    assert_eq!(credentials(&settings, &everything, &Vault(&[])), [("OPENAI_API_KEY".to_string(), "set".to_string())]);
    let models = || Ok(Models { missing_bytes: 0, problem: None });
    assert_eq!(on_open(|| settings.clone(), &everything, &Vault(&[]), models), Ok(None));
    let chat = Settings { voice_on: Some(true), voice_chat_address: Some("http://localhost".into()), voice_chat_model: Some("local".into()), ..picked(VoiceSource::AsrChat) };
    assert_eq!(on_open(|| chat.clone(), &everything, &Vault(&[]), models), Ok(Some(VoiceSource::AsrChat)));
}

#[test]
fn a_voice_key_kept_in_the_keychain_reaches_the_bridge() {
    let env = credentials(&picked(VoiceSource::Gemini), &nothing, &Vault(&["GEMINI_API_KEY"]));
    assert_eq!(env, [("GEMINI_API_KEY".to_string(), "kept".to_string())]);
}

#[test]
fn a_key_on_this_computer_waits_for_the_person_to_pick_its_voice() {
    let gemini = vec!["GEMINI_API_KEY"];
    let other = picked(VoiceSource::OpenAi);
    assert_eq!(state(VoiceSource::Gemini, &other, &everything), (KeyState::Found, gemini.clone()));
    assert_eq!(state(VoiceSource::Gemini, &picked(VoiceSource::Gemini), &everything), (KeyState::Ready, gemini.clone()));
    assert_eq!(state(VoiceSource::Gemini, &picked(VoiceSource::Gemini), &nothing), (KeyState::Missing, gemini));
}

#[test]
fn the_task_models_key_is_ready_for_the_same_companys_voice_only() {
    let google = ModelRef { provider: "google".into(), model: "m".into() };
    let settings = Settings { model: google, ..Settings::default() };
    assert_eq!(state(VoiceSource::Gemini, &settings, &everything).0, KeyState::Ready);
    assert_eq!(state(VoiceSource::OpenAi, &settings, &everything).0, KeyState::Found);
}

#[test]
fn only_the_variables_that_are_missing_are_named() {
    let region_only = |name: &str| (name == "DASHSCOPE_REGION").then(|| "cn".to_string());
    let missing = vec!["DASHSCOPE_API_KEY", "DASHSCOPE_WORKSPACE_ID"];
    assert_eq!(state(VoiceSource::Qwen, &Settings::default(), &region_only), (KeyState::Missing, missing));
}

#[test]
fn a_qwen_workspace_saved_in_settings_reaches_the_bridge_with_the_kept_key() {
    let workspace = Some(QwenWorkspace { region: QwenRegion::Singapore, id: "llm-abc1".into() });
    let settings = Settings { qwen_workspace: workspace, ..picked(VoiceSource::Qwen) };
    let vault = Vault(&["DASHSCOPE_API_KEY"]);
    assert_eq!(key(VoiceSource::Qwen, &settings, &nothing, &vault).state, KeyState::Ready);
    let env = credentials(&settings, &nothing, &vault);
    let value = |name: &str| env.iter().find(|(given, _)| given == name).map(|(_, value)| value.as_str());
    assert_eq!(value("DASHSCOPE_API_KEY"), Some("kept"));
    assert_eq!(value("DASHSCOPE_REGION"), Some("ap-southeast-1"));
    assert_eq!(value("DASHSCOPE_WORKSPACE_ID"), Some("llm-abc1"));
    assert!(credentials(&Settings { private_mode: true, ..settings }, &nothing, &vault).is_empty());
}

#[test]
fn demo_is_named_because_cloud_voice_is_off_in_it() {
    let demo = Settings { model: ModelRef { provider: "demo".into(), model: "demo".into() }, ..Settings::default() };
    assert!(key(VoiceSource::Gemini, &demo, &everything, &Vault(&[])).demo);
    assert!(!key(VoiceSource::Gemini, &Settings::default(), &everything, &Vault(&[])).demo);
    assert_eq!(credentials(&Settings { voice_source: Some(VoiceSource::Gemini), ..demo }, &everything, &Vault(&[])), vec![]);
}

/// A bridge folder whose Python prints `lines` when it runs with `arguments` and nothing otherwise, and exits with `code`.
#[cfg(unix)]
fn runtime(arguments: &str, lines: &str, code: i32) -> tempfile::TempDir {
    use std::os::unix::fs::PermissionsExt;
    let dir = tempfile::tempdir().unwrap();
    let bin = dir.path().join("runtime/bin");
    std::fs::create_dir_all(&bin).unwrap();
    let python = bin.join("python3");
    std::fs::write(&python, format!(
        "#!/bin/sh\n[ \"$*\" = \"-B -s -E -m openskydive_bridge.{arguments}\" ] && cat <<'END'\n{lines}\nEND\nexit {code}\n"
    )).unwrap();
    std::fs::set_permissions(&python, std::fs::Permissions::from_mode(0o755)).unwrap();
    dir
}

#[cfg(unix)]
#[test]
fn the_models_answer_is_read_past_other_output() {
    let dir = runtime("voice_models", "a warning\n{\"missing_bytes\": 5, \"problem\": null}", 0);
    assert_eq!(models(dir.path()), Ok(Models { missing_bytes: 5, problem: None }));
    assert_eq!(models(runtime("voice_models", "a warning", 0).path()), Err(no_answer()));
    assert_eq!(models(tempfile::tempdir().unwrap().path()), Err(no_answer()));
}

#[cfg(unix)]
#[test]
fn a_connection_check_says_what_the_bridge_found() {
    let check = |line: &str| {
        let dir = runtime("voice_check openai", line, 0);
        check_connection(dir.path(), VoiceSource::OpenAi, &picked(VoiceSource::OpenAi), &everything, &Vault(&[]))
    };
    assert_eq!(check("a warning\n{\"problem\": null}"), Ok(()));
    assert_eq!(check("{\"problem\": \"OpenAI refused the key.\"}"), Err("OpenAI refused the key.".into()));
    assert_eq!(check("a warning"), Err(no_answer()));
    let coded = check(r#"{"problem": "x", "say": {"problem": {"code": "voiceLink.badKey", "values": {}}}}"#).unwrap_err();
    assert_eq!((coded.english(), coded.code()), ("x", Some("voiceLink.badKey")));
}

#[cfg(unix)]
#[test]
fn a_connection_check_sends_no_key_the_voice_may_not_use() {
    let dir = runtime("voice_check openai", "{\"problem\": null}", 0);
    let check = |settings: &Settings, shell: &dyn Fn(&str) -> Option<String>| {
        check_connection(dir.path(), VoiceSource::OpenAi, settings, shell, &Vault(&[])).map_err(|why| why.code().map(String::from))
    };
    let refused = Err(Some("core.voice.setUpFirst".to_string()));
    assert_eq!(check(&picked(VoiceSource::Gemini), &everything), refused);
    assert_eq!(check(&picked(VoiceSource::OpenAi), &nothing), refused);
    // Its own voice is picked and has its key, but another one is asked about.
    let other = check_connection(dir.path(), VoiceSource::Gemini, &picked(VoiceSource::OpenAi), &everything, &Vault(&[]));
    assert_eq!(other.map_err(|why| why.code().map(String::from)), refused);
    assert_eq!(check(&Settings { private_mode: true, ..picked(VoiceSource::OpenAi) }, &everything), refused);
}

#[test]
fn a_file_keeps_the_picked_voice_and_an_unknown_one_reads_as_dictation() {
    let read = |text: &str| serde_json::from_str::<Settings>(text).unwrap();
    assert_eq!(read(r#"{"privateMode":true}"#).voice_source, None);
    assert_eq!(read(r#"{"voiceSource":"dictation"}"#).voice_source, Some(VoiceSource::Dictation));
    let unpicked = serde_json::to_string(&Settings::default()).unwrap();
    assert_eq!(read(&unpicked).voice_source, None);
    let newer = read(r#"{"voiceSource":"someday","privateMode":true}"#);
    assert_eq!((newer.voice_source, newer.private_mode), (Some(VoiceSource::Dictation), true));
    let kept = serde_json::to_string(&picked(VoiceSource::OpenAi)).unwrap();
    assert!(kept.contains(r#""voiceSource":"openai""#));
    assert_eq!(read(&kept).voice_source, Some(VoiceSource::OpenAi));
}

#[test]
fn another_voice_needs_a_new_bridge_to_get_its_key() {
    let gemini = picked(VoiceSource::Gemini);
    assert!(Settings::default().restarts_bridge(&gemini));
    assert!(!gemini.restarts_bridge(&gemini.clone()));
}

#[cfg(unix)]
#[test]
fn a_download_tells_its_progress_and_how_it_ended() {
    let run = |lines: &str, code| {
        let seen = Mutex::new(vec![]);
        let ended = download(runtime("voice_models --download", lines, code).path(), |p| seen.lock().unwrap().push((p.done, p.total)));
        (seen.into_inner().unwrap(), ended.map_err(|why| (why.code().unwrap().to_string(), why.to_string())))
    };
    assert_eq!(run("{\"done\": 1, \"total\": 2}\n{\"ok\": true}", 0), (vec![(1, 2)], Ok(())));
    let failed = run("{\"done\": 1, \"total\": 2}\n{\"error\": \"disk full\"}", 1);
    assert_eq!(failed, (vec![(1, 2)], Err(("core.voice.failed".into(), "Couldn't download the models: disk full".into()))));
    let cut = run("{\"done\": 1, \"total\": 2}", 0);
    assert_eq!(cut.1, Err(("core.voice.cutShort".into(), "The download stopped before it finished. Try again.".into())));
}

fn google() -> Settings {
    Settings { model: ModelRef { provider: "google".into(), model: "m".into() }, ..Settings::default() }
}

const PASTED: Vault = Vault(&["GEMINI_API_KEY"]);
const EMPTY: Vault = Vault(&[]);

#[test]
fn gemini_is_the_voice_once_its_key_was_given_to_the_app_and_dictation_otherwise() {
    let streaming = Settings { task_model: TaskModel::GeminiLive, ..Settings::default() };
    assert_eq!(in_use(&Settings::default(), &nothing, &PASTED), VoiceSource::Gemini);
    assert_eq!(in_use(&google(), &everything, &EMPTY), VoiceSource::Gemini);
    assert_eq!(in_use(&streaming, &everything, &EMPTY), VoiceSource::Gemini);
    assert_eq!(in_use(&google(), &nothing, &EMPTY), VoiceSource::Dictation);
    // A key set in the shell for another tool is no wish to talk to Gemini.
    assert_eq!(in_use(&Settings::default(), &everything, &EMPTY), VoiceSource::Dictation);
}

#[test]
fn a_picked_voice_stays_whatever_key_there_is() {
    for source in [VoiceSource::Dictation, VoiceSource::OpenAi] {
        assert_eq!(in_use(&picked(source), &everything, &PASTED), source);
    }
}

#[test]
fn the_default_voices_key_is_ready_and_reaches_the_bridge() {
    let settings = Settings::default();
    assert_eq!(key(VoiceSource::Gemini, &settings, &nothing, &PASTED).state, KeyState::Ready);
    assert_eq!(credentials(&settings, &nothing, &PASTED), [("GEMINI_API_KEY".to_string(), "kept".to_string())]);
}

#[test]
fn only_gemini_with_its_key_and_the_models_starts_with_the_bar() {
    let there = || Ok(Models { missing_bytes: 0, problem: None });
    let starts = |settings: &Settings, vault: &Vault| on_open(|| settings.clone(), &nothing, vault, there);
    assert_eq!(starts(&Settings::default(), &PASTED), Ok(Some(VoiceSource::Gemini)));
    assert_eq!(starts(&picked(VoiceSource::Gemini), &PASTED), Ok(Some(VoiceSource::Gemini)));
    assert_eq!(starts(&picked(VoiceSource::Gemini), &EMPTY), Ok(None));
    assert_eq!(starts(&picked(VoiceSource::Dictation), &PASTED), Ok(None));
    assert_eq!(starts(&picked(VoiceSource::OpenAi), &Vault(&["OPENAI_API_KEY"])), Ok(None));
    assert_eq!(starts(&Settings { private_mode: true, ..Settings::default() }, &PASTED), Ok(None));
    let demo = ModelRef { provider: "demo".into(), model: "demo".into() };
    assert_eq!(starts(&Settings { model: demo, ..Settings::default() }, &PASTED), Ok(None));
}

#[test]
fn a_voice_left_on_starts_with_the_bar_and_one_turned_off_does_not() {
    let starts = |settings: &Settings, vault: &Vault| {
        on_open(|| settings.clone(), &nothing, vault, || Ok(Models { missing_bytes: 0, problem: None })).unwrap()
    };
    let left = |on, settings| Settings { voice_on: Some(on), ..settings };
    let keys = Vault(&["GEMINI_API_KEY", "OPENAI_API_KEY", "DASHSCOPE_API_KEY"]);
    assert_eq!(starts(&left(true, picked(VoiceSource::OpenAi)), &keys), Some(VoiceSource::OpenAi));
    assert_eq!(starts(&left(true, Settings::default()), &keys), Some(VoiceSource::Gemini));
    assert_eq!(starts(&left(false, picked(VoiceSource::OpenAi)), &keys), None);
    assert_eq!(starts(&left(false, Settings::default()), &keys), None);
    assert_eq!(starts(&left(true, picked(VoiceSource::Dictation)), &keys), None);
    assert_eq!(starts(&left(true, picked(VoiceSource::Qwen)), &keys), None, "its workspace is missing");
    assert_eq!(starts(&Settings { private_mode: true, ..left(true, picked(VoiceSource::OpenAi)) }, &keys), None);
}

#[test]
fn gemini_does_not_start_with_the_bar_without_the_speech_models() {
    let with = |models: Result<Models, Said>| on_open(Settings::default, &nothing, &PASTED, || models);
    assert_eq!(with(Ok(Models { missing_bytes: 5, problem: None })), Ok(None));
    assert_eq!(with(Ok(Models { missing_bytes: 0, problem: Some("no package".into()) })), Ok(None));
    assert_eq!(with(Err(no_answer())), Err(no_answer()));
}

#[test]
fn a_voice_picked_while_the_models_are_looked_for_wins() {
    let now = Mutex::new(Settings::default());
    let starts = on_open(|| now.lock().unwrap().clone(), &nothing, &PASTED, || {
        *now.lock().unwrap() = picked(VoiceSource::Dictation);
        Ok(Models { missing_bytes: 0, problem: None })
    });
    assert_eq!(starts, Ok(None));
}

#[cfg(unix)]
#[test]
fn only_a_ready_chat_voice_can_send_a_connection_test() {
    let dir = runtime("voice_check asr-chat", r#"{"problem":null}"#, 0);
    let check = |settings: &Settings| {
        check_connection(dir.path(), VoiceSource::AsrChat, settings, &nothing, &Vault(&[]))
            .map_err(|why| why.code().map(String::from))
    };
    let mut settings = Settings {
        voice_chat_address: Some("http://localhost:8080/v1".into()),
        voice_chat_model: Some("local".into()),
        ..picked(VoiceSource::AsrChat)
    };
    assert_eq!(check(&settings), Ok(()));
    let refused = Err(Some("core.voice.setUpFirst".to_string()));
    assert_eq!(check(&Settings { private_mode: true, ..settings.clone() }), refused);
    assert_eq!(check(&Settings { voice_source: Some(VoiceSource::Gemini), ..settings.clone() }), refused);
    settings.voice_chat_address = Some("https://remote.example/v1".into());
    assert_eq!(check(&settings), refused);
}
