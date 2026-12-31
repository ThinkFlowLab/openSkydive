//! The setup report, and the built app binary run with `--doctor` and a stand-in Python in a checkout's `.venv`.

use std::ffi::OsString;

use openskydive_lib::doctor::*;
use openskydive_lib::keys::KeySource;
use openskydive_lib::model_ref::ModelRef;
use openskydive_lib::permissions::Permissions;
use openskydive_lib::said::Said;

fn words(words: &[&str]) -> Vec<OsString> {
    words.iter().map(OsString::from).collect()
}

fn model(provider: &str) -> ModelRef {
    ModelRef {
        provider: provider.into(),
        model: "some/model".into(),
    }
}

fn on() -> LocalModel {
    LocalModel {
        agent: true,
        locate: true,
        watch_and_click: true,
        reason: None,
        stream: None,
    }
}

fn clean() -> Probe {
    Probe {
        runtime: None,
        model: None,
        ping: None,
        local_model: Some(on()),
        packages: None,
    }
}

fn facts() -> Facts {
    Facts {
        desktop: Desktop::MacOs(Ok(Permissions::ALL)),
        model: model("openrouter"),
        key: Some(("OPENROUTER_API_KEY", Some(KeySource::Keychain))),
        plan: None,
        probe: Ok(clean()),
        ping_asked: false,
        checkout: false,
    }
}

fn statuses(facts: &Facts) -> Vec<(Status, String)> {
    lines(facts).into_iter().map(|l| (l.status, l.text.to_string())).collect()
}

fn fixes(facts: &Facts) -> Vec<String> {
    lines(facts).into_iter().filter_map(|l| l.fix).map(|fix| fix.to_string()).collect()
}

#[test]
fn only_the_doctor_flag_starts_the_check_and_ping_is_opt_in() {
    assert_eq!(options(&words(&["--doctor"])), Some(Ok(Options::default())));
    assert_eq!(
        options(&words(&["--doctor", "--ping"])),
        Some(Ok(Options { ping: true, json: false }))
    );
    assert_eq!(options(&words(&["--mcp"])), None);
    assert_eq!(options(&[]), None);
}

#[test]
fn json_is_opt_in_and_combines_with_ping_in_either_order() {
    assert_eq!(
        options(&words(&["--doctor", "--json"])),
        Some(Ok(Options { ping: false, json: true }))
    );
    let both = Some(Ok(Options { ping: true, json: true }));
    assert_eq!(options(&words(&["--doctor", "--ping", "--json"])), both);
    assert_eq!(options(&words(&["--doctor", "--json", "--ping"])), both);
}

#[test]
fn anything_else_after_the_flag_is_refused_with_the_usage() {
    for arguments in [
        vec!["--doctor", "--pong"],
        vec!["--doctor", "--json", "--json"],
        vec!["--doctor", "--ping", "--ping"],
        vec!["--doctor", "--json", "--pong"],
    ] {
        let Some(Err(message)) = options(&words(&arguments)) else {
            panic!("expected a refusal for {arguments:?}");
        };
        assert!(message.contains("--doctor --ping --json"), "{message}");
    }
}

#[test]
fn wayland_is_found_by_session_type_or_by_its_display_even_beside_xwayland() {
    assert_eq!(linux_session(Some("wayland"), None, None), LinuxSession::Wayland);
    assert_eq!(linux_session(Some("x11"), Some("wayland-0"), Some(":0")), LinuxSession::Wayland);
    assert_eq!(linux_session(Some("x11"), Some(""), Some(":0")), LinuxSession::X11);
    assert_eq!(linux_session(None, None, Some("")), LinuxSession::NoDisplay);
}

#[test]
fn a_complete_setup_passes_and_names_where_the_key_was_found_without_its_value() {
    let lines = lines(&facts());
    let (text, healthy) = report(&lines, false);
    assert!(healthy);
    assert!(lines.iter().all(|l| l.status == Status::Ok), "{text}");
    assert!(text.contains("ok       Model key: OPENROUTER_API_KEY found in the keychain"), "{text}");
    assert!(text.contains("ok       Model: openrouter/some/model"), "{text}");
    assert!(text.contains("Everything openSkydive needs is in place."), "{text}");
    assert!(text.contains("Add --ping"), "{text}");
    assert!(!text.contains("To fix"), "{text}");
}

#[test]
fn deepseek_report_names_the_missing_key() {
    let model = ModelRef::parse("deepseek/deepseek-chat").unwrap();
    let key = openskydive_lib::keys::key_variable(&model.provider).map(|name| (name, None));
    let (text, healthy) = report(&lines(&Facts { model, key, ..facts() }), false);
    assert!(!healthy);
    assert!(text.contains("DEEPSEEK_API_KEY"), "{text}");
}

#[test]
fn a_chatgpt_plan_has_a_sign_in_in_place_of_a_key() {
    let with = |plan| report(&lines(&Facts { model: model("chatgpt"), key: None, plan: Some(plan), ..facts() }), false);
    let (text, healthy) = with(Ok(()));
    assert!(healthy && text.contains("ok       ChatGPT plan: signed in"), "{text}");
    let told = serde_json::json!({ "why": "Not signed in", "say": { "why": { "code": "core.chatgpt.signedOut", "values": {} } } });
    let signed_out = Said::field(&told, "why").unwrap();
    let (text, healthy) = with(Err(signed_out.clone()));
    assert!(!healthy && text.contains(&format!("missing  ChatGPT plan: {signed_out}\n")) && text.contains("1. Choose Continue with ChatGPT in "), "{text}");
    let (text, healthy) = with(Err("openSkydive could not reach OpenAI.".into()));
    assert!(!healthy && text.contains("1. openSkydive could not reach OpenAI.\n"), "a new sign-in would not help: {text}");
}

#[test]
fn a_custom_server_without_a_key_is_healthy() {
    let model = ModelRef::parse("custom/my-model").unwrap();
    let key = Some(("OPENSKYDIVE_API_KEY", None));
    let (text, healthy) = report(&lines(&Facts { model, key, ..facts() }), false);
    assert!(healthy, "{text}");
    assert!(text.contains("ok       Model key: OPENSKYDIVE_API_KEY not set for this server, and custom works without one"), "{text}");
}

#[test]
fn the_json_report_is_one_object_with_the_same_checks_and_fixes_as_the_text() {
    let facts = Facts {
        desktop: Desktop::Linux(LinuxSession::NoDisplay),
        key: Some(("OPENROUTER_API_KEY", None)),
        ..facts()
    };
    let checks = lines(&facts);
    let (text, healthy) = json_report(&checks);
    assert!(!healthy);
    assert_eq!(report(&checks, false).1, healthy);
    assert_eq!(text.lines().count(), 1, "{text}");
    let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
    assert_eq!(parsed["healthy"], false);
    let reported = parsed["checks"].as_array().unwrap();
    assert_eq!(reported.len(), checks.len());
    for (reported, check) in reported.iter().zip(&checks) {
        assert_eq!(reported["name"], check.name);
        assert_eq!(reported["text"], check.text.english());
        assert_eq!(reported["fix"], serde_json::json!(check.fix.as_ref().map(|fix| fix.english())));
    }
    let names: Vec<&str> = reported.iter().map(|check| check["name"].as_str().unwrap()).collect();
    assert_eq!(names, ["desktop_session", "model", "model_key", "agent_runtime", "local_model"]);
    let statuses: Vec<&str> = reported.iter().map(|check| check["status"].as_str().unwrap()).collect();
    assert_eq!(statuses, ["warn", "ok", "missing", "ok", "ok"]);
    let key = reported.iter().find(|check| check["name"] == "model_key").unwrap();
    assert!(key["text"].as_str().unwrap().contains("OPENROUTER_API_KEY"), "{key}");
    assert!(key["fix"].as_str().unwrap().contains("set the OPENROUTER_API_KEY environment variable"), "{key}");
    assert_eq!(reported[0]["fix"], serde_json::Value::Null);
}

#[test]
fn a_healthy_json_report_says_so() {
    let (text, healthy) = json_report(&lines(&facts()));
    assert!(healthy);
    let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
    assert_eq!(parsed["healthy"], true);
    let checks = parsed["checks"].as_array().unwrap();
    assert!(checks.iter().all(|check| check["status"] == "ok"), "{text}");
    let names: Vec<&str> = checks.iter().map(|check| check["name"].as_str().unwrap()).collect();
    assert_eq!(
        names,
        [
            "accessibility_permission",
            "screen_recording_permission",
            "model",
            "model_key",
            "agent_runtime",
            "local_model"
        ]
    );
}

#[test]
fn every_json_check_has_a_stable_name_scripts_can_match_on() {
    let with_ping = Facts {
        ping_asked: true,
        ..facts()
    };
    let (text, _) = json_report(&lines(&with_ping));
    let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
    let names: Vec<&str> = parsed["checks"]
        .as_array()
        .unwrap()
        .iter()
        .map(|check| check["name"].as_str().unwrap())
        .collect();
    assert_eq!(
        names,
        [
            "accessibility_permission",
            "screen_recording_permission",
            "model",
            "model_key",
            "agent_runtime",
            "local_model",
            "model_reply"
        ]
    );
    let unchecked = Facts {
        desktop: Desktop::MacOs(Err("Couldn't check permissions.".into())),
        ..facts()
    };
    assert_eq!(lines(&unchecked)[0].name, "permissions");
}

#[test]
fn each_missing_macos_permission_names_its_settings_page() {
    let facts = Facts {
        desktop: Desktop::MacOs(Ok(Permissions {
            accessibility: false,
            screen: false,
        })),
        ..facts()
    };
    let fixes = fixes(&facts);
    assert!(fixes[0].contains("Privacy & Security → Accessibility"), "{fixes:?}");
    assert!(fixes[1].contains("Privacy & Security → Screen & System Audio Recording"), "{fixes:?}");
    assert!(
        fixes[0].contains("run `tccutil reset Accessibility com.openjiuwen.cua && tccutil reset PostEvent com.openjiuwen.cua`"),
        "{fixes:?}"
    );
    assert!(fixes[1].contains("run `tccutil reset ScreenCapture com.openjiuwen.cua`"), "{fixes:?}");
    assert!(!report(&lines(&facts), false).1);
}

#[test]
fn a_permission_check_that_cannot_run_warns_without_failing() {
    let facts = Facts {
        desktop: Desktop::MacOs(Err("Couldn't check permissions.".into())),
        ..facts()
    };
    assert_eq!(statuses(&facts)[0], (Status::Warn, "Permissions: Couldn't check permissions.".into()));
    assert!(report(&lines(&facts), false).1);
}

#[test]
fn wayland_fails_and_says_how_to_switch_while_x11_passes() {
    let wayland = Facts {
        desktop: Desktop::Linux(LinuxSession::Wayland),
        ..facts()
    };
    assert!(fixes(&wayland)[0].contains("X11 session"));
    assert!(!report(&lines(&wayland), false).1);
    let x11 = Facts {
        desktop: Desktop::Linux(LinuxSession::X11),
        ..facts()
    };
    assert_eq!(statuses(&x11)[0], (Status::Ok, "Desktop session: X11".into()));
}

#[test]
fn windows_has_no_desktop_line() {
    let facts = Facts {
        desktop: Desktop::Windows,
        ..facts()
    };
    assert!(statuses(&facts)[0].1.starts_with("Model:"));
}

#[test]
fn a_missing_key_names_its_variable_and_both_ways_to_add_it() {
    let facts = Facts {
        key: Some(("OPENROUTER_API_KEY", None)),
        ..facts()
    };
    let (text, healthy) = report(&lines(&facts), false);
    assert!(!healthy);
    assert!(text.contains("missing  Model key: OPENROUTER_API_KEY not found"), "{text}");
    let place = if cfg!(target_os = "macos") { "menu bar's Permissions and key…" } else { "tray menu's Setup and keys…" };
    assert!(text.contains(&format!("1. Paste a key in the {place}")), "{text}");
    assert!(text.contains("set the OPENROUTER_API_KEY environment variable"), "{text}");
}

#[test]
fn a_key_from_the_environment_says_so_and_a_local_model_needs_none() {
    let from_env = Facts {
        key: Some(("OPENROUTER_API_KEY", Some(KeySource::Environment))),
        ..facts()
    };
    assert!(statuses(&from_env)[3].1.ends_with("found in the environment"));
    let local = Facts {
        model: model("ollama"),
        key: None,
        ..facts()
    };
    assert_eq!(statuses(&local)[3], (Status::Ok, "Model key: ollama needs none".into()));
}

#[test]
fn a_model_problem_from_the_bridge_is_shown_with_where_to_pick_another() {
    let facts = Facts {
        probe: Ok(Probe {
            model: Some("Set OPENSKYDIVE_API_BASE to use the custom provider.".into()),
            ..clean()
        }),
        ..facts()
    };
    assert_eq!(statuses(&facts)[2].0, Status::Missing);
    assert!(fixes(&facts)[0].contains("Settings → Models"));
}

#[test]
fn a_missing_runtime_points_a_checkout_at_start_sh_and_an_installed_app_at_a_reinstall() {
    let installed = Facts {
        probe: Err("not found at /x/python3".into()),
        ..facts()
    };
    assert_eq!(
        statuses(&installed)[4],
        (Status::Missing, "Agent runtime: not found at /x/python3".into())
    );
    assert!(fixes(&installed)[0].contains("Reinstall"));
    let checkout = Facts {
        probe: Ok(Probe {
            runtime: Some("computer_use_agent does not load".into()),
            ..clean()
        }),
        checkout: true,
        ..facts()
    };
    assert!(fixes(&checkout)[0].contains("scripts/start.sh"));
    let windows = Facts { desktop: Desktop::Windows, ..checkout };
    assert!(fixes(&windows)[0].contains("scripts/setup-agent.ps1"));
}

#[test]
fn a_linux_without_a_package_the_agent_needs_is_not_ready_and_the_fix_says_where_they_are_listed() {
    let cannot = Facts {
        desktop: Desktop::Linux(LinuxSession::X11),
        probe: Ok(Probe {
            packages: Some("cannot pause: libXss.so.1 not found".into()),
            ..clean()
        }),
        ..facts()
    };
    let found = lines(&cannot);
    let packages = found.iter().find(|line| line.name == "linux_packages").unwrap();
    assert_eq!((packages.status, packages.text.to_string().as_str()), (Status::Missing, "cannot pause: libXss.so.1 not found"));
    assert!(packages.fix.as_ref().unwrap().to_string().contains("docs/linux.md#other-distributions"));
    assert!(!report(&found, false).1);
    assert!(lines(&facts()).iter().all(|line| line.name != "linux_packages"));
}

#[test]
fn a_ping_reports_the_answer_or_the_plain_reason_it_failed() {
    let answered = Facts {
        probe: Ok(Probe {
            ping: Some(Ping {
                ok: true,
                reason: "".into(),
            }),
            ..clean()
        }),
        ping_asked: true,
        ..facts()
    };
    let (text, healthy) = report(&lines(&answered), true);
    assert!(healthy && text.contains("ok       Model reply: openrouter/some/model answered"), "{text}");
    assert!(!text.contains("Add --ping"), "{text}");
    let refused = Facts {
        probe: Ok(Probe {
            ping: Some(Ping {
                ok: false,
                reason: "Your model account is out of credits.".into(),
            }),
            ..clean()
        }),
        ping_asked: true,
        ..facts()
    };
    let (text, healthy) = report(&lines(&refused), true);
    assert!(!healthy);
    assert!(text.contains("missing  Model reply: Your model account is out of credits."), "{text}");
    assert!(text.contains("1. Your model account is out of credits."), "{text}");
}

#[test]
fn a_ping_that_could_not_be_tried_warns() {
    let not_set = Facts {
        ping_asked: true,
        ..facts()
    };
    assert_eq!(statuses(&not_set)[6].0, Status::Warn);
    let no_runtime = Facts {
        probe: Err("not found".into()),
        ping_asked: true,
        ..facts()
    };
    assert!(statuses(&no_runtime)[6].1.contains("runtime did not start"));
}

#[test]
fn the_probe_line_is_found_among_other_output() {
    let output = "warning: noise\n{\"runtime\":null,\"model\":null,\"ping\":{\"ok\":true,\"reason\":\"\"}}\n";
    assert_eq!(
        parse_probe(output),
        Some(Probe {
            ping: Some(Ping {
                ok: true,
                reason: "".into()
            }),
            local_model: None,
            ..clean()
        })
    );
    assert_eq!(parse_probe("Traceback (most recent call last):"), None);
}

#[cfg(unix)]
mod common;

#[cfg(unix)]
mod binary {
    use super::common::write_script;
    use std::path::Path;
    use std::process::{Command, Output};

    const APP: &str = env!("CARGO_BIN_EXE_openskydive");
    const GRANTED: &str = r#"{"accessibility":true,"input":true,"screenCapture":true}"#;

    /// A bridge whose Python answers the permission check and, for the probe, records what it was given.
    fn bridge(probe: &str) -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        let bin = dir.path().join(".venv").join("bin");
        std::fs::create_dir_all(&bin).unwrap();
        let seen = dir.path().join("seen");
        let script = format!(
            "#!/bin/sh\ncase \"$*\" in\n*openskydive_bridge.doctor*)\n  \
             echo \"$* $OPENSKYDIVE_PROVIDER $OPENSKYDIVE_MODEL ${{OPENROUTER_API_KEY:+key}}\" > '{}'\n  \
             echo '{probe}';;\n*) echo '{GRANTED}';;\nesac\n",
            seen.display()
        );
        write_script(&bin.join("python"), &script);
        dir
    }

    fn doctor(bridge: &Path, arguments: &[&str]) -> Output {
        let home = bridge.join("home");
        std::fs::create_dir_all(&home).unwrap();
        std::fs::write(
            home.join("settings.json"),
            r#"{"model":{"provider":"openrouter","model":"a/b"}}"#,
        )
        .unwrap();
        Command::new(APP)
            .args(arguments)
            .env("OPENSKYDIVE_BRIDGE_DIR", bridge)
            .env("OPENSKYDIVE_HOME", &home)
            .env("OPENROUTER_API_KEY", "sk-never-printed")
            .output()
            .unwrap()
    }

    #[test]
    fn a_complete_setup_exits_zero_and_hands_the_probe_the_chosen_model_and_key() {
        let bridge = bridge(r#"{"runtime":null,"model":null,"ping":{"ok":true,"reason":""}}"#);
        let output = doctor(bridge.path(), &["--doctor", "--ping"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(0), "{text}");
        assert!(text.contains("ok       Model: openrouter/a/b"), "{text}");
        assert!(text.contains("OPENROUTER_API_KEY found in the environment"), "{text}");
        assert!(text.contains("ok       Model reply: openrouter/a/b answered"), "{text}");
        assert!(!text.contains("sk-never-printed"), "{text}");
        let seen = std::fs::read_to_string(bridge.path().join("seen")).unwrap();
        assert_eq!(seen.trim(), "-m openskydive_bridge.doctor --ping openrouter a/b key");
    }

    #[test]
    fn a_missing_runtime_exits_non_zero_with_a_numbered_fix() {
        let bridge = bridge(r#"{"runtime":"computer_use_agent does not load","model":null,"ping":null}"#);
        let output = doctor(bridge.path(), &["--doctor"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(1), "{text}");
        assert!(text.contains("missing  Agent runtime: computer_use_agent does not load"), "{text}");
        assert!(text.contains("1. Run scripts/start.sh once to set up the agent."), "{text}");
    }

    #[test]
    fn a_bridge_without_python_is_a_missing_runtime() {
        let bridge = tempfile::tempdir().unwrap();
        let output = doctor(bridge.path(), &["--doctor"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(1), "{text}");
        assert!(text.contains("missing  Agent runtime: not found or not working at"), "{text}");
        assert!(text.contains("Reinstall openSkydive"), "{text}");
    }

    #[test]
    fn json_prints_one_object_exits_zero_and_never_prints_the_key() {
        let bridge = bridge(r#"{"runtime":null,"model":null,"ping":{"ok":true,"reason":""}}"#);
        let output = doctor(bridge.path(), &["--doctor", "--json", "--ping"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(0), "{text}");
        assert_eq!(text.lines().count(), 1, "{text}");
        assert!(!text.contains("sk-never-printed"), "{text}");
        let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
        assert_eq!(parsed["healthy"], true);
        let checks = parsed["checks"].as_array().unwrap();
        assert!(checks.iter().all(|check| check["status"] != "missing"), "{text}");
        assert!(
            checks.iter().all(|check| check["name"].as_str().is_some_and(|name| !name.is_empty())),
            "{text}"
        );
        let key = checks.iter().find(|check| check["name"] == "model_key").unwrap();
        assert_eq!(key["text"], "Model key: OPENROUTER_API_KEY found in the environment");
        let reply = checks.iter().find(|check| check["name"] == "model_reply").unwrap();
        assert_eq!(reply["text"], "Model reply: openrouter/a/b answered");
        let seen = std::fs::read_to_string(bridge.path().join("seen")).unwrap();
        assert_eq!(seen.trim(), "-m openskydive_bridge.doctor --ping openrouter a/b key");
    }

    #[test]
    fn json_exits_non_zero_with_the_fix_when_something_is_missing() {
        let bridge = bridge(r#"{"runtime":"computer_use_agent does not load","model":null,"ping":null}"#);
        let output = doctor(bridge.path(), &["--doctor", "--json"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(1), "{text}");
        assert!(!text.contains("sk-never-printed"), "{text}");
        let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
        assert_eq!(parsed["healthy"], false);
        let runtime = parsed["checks"]
            .as_array()
            .unwrap()
            .iter()
            .find(|check| check["name"] == "agent_runtime")
            .unwrap();
        assert_eq!(runtime["status"], "missing");
        assert_eq!(runtime["text"], "Agent runtime: computer_use_agent does not load");
        assert_eq!(runtime["fix"], "Run scripts/start.sh once to set up the agent.");
    }

    #[test]
    fn an_unknown_argument_exits_with_the_usage() {
        let bridge = bridge("{}");
        let output = doctor(bridge.path(), &["--doctor", "--pong"]);
        assert_eq!(output.status.code(), Some(2));
        assert!(String::from_utf8(output.stderr).unwrap().contains("--doctor --ping"));
    }
}

fn with_local_model(found: Option<LocalModel>, checkout: bool) -> Line {
    let probe = Ok(Probe {
        local_model: found,
        ..clean()
    });
    local_model_line(&probe, checkout)
}

#[test]
fn the_local_model_on_is_ok_says_it_loads_at_first_use_and_what_the_area_mode_does() {
    let line = with_local_model(Some(on()), false);
    assert_eq!((line.name, line.status), ("local_model", Status::Ok));
    assert_eq!(
        line.text.english(),
        "Fast local model: on (locate and watch_and_click; the model loads at its first use)."
    );
    let without_stream = with_local_model(
        Some(LocalModel {
            stream: Some("the area mode (region) does not run: no X11".into()),
            ..on()
        }),
        false,
    );
    assert!(without_stream.text.english().ends_with("first use); the area mode (region) does not run: no X11."));
}

#[test]
fn the_local_model_off_is_a_warning_with_its_reason_and_the_guide_for_this_install() {
    let off = LocalModel {
        locate: false,
        watch_and_click: false,
        reason: Some("PyTorch is not installed (torch missing)".into()),
        ..on()
    };
    let installed = with_local_model(Some(off.clone()), false);
    assert_eq!(installed.status, Status::Warn);
    assert_eq!(installed.text.english(), "Fast local model: off: PyTorch is not installed (torch missing).");
    assert!(installed.fix.unwrap().english().ends_with("docs/local-model.md#with-the-installed-app"));
    let checkout = with_local_model(Some(off), true);
    assert!(checkout.fix.unwrap().english().ends_with("#1-install-a-backend-into-the-bridges-environment-in-a-checkout"));
}

#[test]
fn a_checkout_command_in_the_reason_is_said_to_be_for_a_checkout_in_an_installed_app() {
    let no_ocr = LocalModel {
        watch_and_click: false,
        reason: Some(
            "the driver has no text recognition here, and RapidOCR is not installed (ModuleNotFoundError); install \
             it with uv pip install --python bridge/.venv -e \"bridge[local-ocr]\""
                .into(),
        ),
        ..on()
    };
    let installed = with_local_model(Some(no_ocr.clone()), false);
    assert_eq!(installed.status, Status::Warn);
    assert!(installed.text.english().starts_with("Fast local model: locate is on; watch_and_click is off: the driver has no text"));
    assert!(installed.fix.unwrap().english().starts_with("The command above is for a checkout. For the installed app, see "));
    let checkout = with_local_model(Some(no_ocr), true);
    assert!(checkout.fix.unwrap().english().starts_with("To turn on the fast local model, see "));
}

#[test]
fn the_classic_agent_is_a_warning_first_even_with_both_tools_there() {
    let line = with_local_model(
        Some(LocalModel {
            agent: false,
            reason: Some(
                "the classic agent is chosen (OPENSKYDIVE_AGENT=classic); only the default agent, jiuwen, uses the \
                 local model"
                    .into(),
            ),
            ..on()
        }),
        false,
    );
    assert_eq!(line.status, Status::Warn);
    assert_eq!(
        line.text.english(),
        "Fast local model: not used: the classic agent is chosen (OPENSKYDIVE_AGENT=classic); only the default \
         agent, jiuwen, uses the local model."
    );
    assert!(line.fix.is_some());
}

#[test]
fn the_local_model_unknown_is_a_warning_never_missing_so_the_setup_stays_healthy() {
    let line = with_local_model(None, false);
    assert_eq!(line.status, Status::Warn);
    assert_eq!(line.text.english(), "Fast local model: not checked, the agent runtime did not start");
    let facts = Facts {
        probe: Ok(Probe {
            local_model: None,
            ..clean()
        }),
        ..facts()
    };
    assert!(report(&lines(&facts), false).1);
}

#[test]
fn an_older_bridge_without_the_local_model_still_parses() {
    let probe = parse_probe(r#"{"runtime": null, "model": null, "ping": null}"#).unwrap();
    assert_eq!(probe.local_model, None);
}

/// One setup for each thing a check can find.
fn every_setup() -> Vec<Facts> {
    let probed = |change: fn(&mut Probe)| {
        let mut probe = clean();
        change(&mut probe);
        Facts { probe: Ok(probe), ping_asked: true, ..facts() }
    };
    let on_linux = |session| Facts { desktop: Desktop::Linux(session), ..facts() };
    let with_key = |provider, key| Facts { model: model(provider), key, ..facts() };
    let without_runtime = |desktop, checkout| Facts { desktop, checkout, probe: Err("not found".into()), ping_asked: true, ..facts() };
    let off = Permissions { accessibility: false, screen: false };
    vec![
        facts(),
        Facts { desktop: Desktop::MacOs(Ok(off)), ..facts() },
        Facts { desktop: Desktop::MacOs(Err("Couldn't check.".into())), ..facts() },
        on_linux(LinuxSession::X11),
        on_linux(LinuxSession::Wayland),
        on_linux(LinuxSession::NoDisplay),
        with_key("openrouter", Some(("OPENROUTER_API_KEY", Some(KeySource::Environment)))),
        with_key("openrouter", Some(("OPENROUTER_API_KEY", None))),
        with_key("custom", Some(("OPENSKYDIVE_API_KEY", None))),
        with_key("ollama", None),
        without_runtime(Desktop::Windows, true),
        without_runtime(Desktop::Linux(LinuxSession::X11), true),
        without_runtime(Desktop::Windows, false),
        Facts { model: ModelRef::demo(), key: None, ..probed(|_| {}) },
        probed(|probe| probe.model = Some("Pick {model} again.".into())),
        probed(|probe| probe.ping = Some(Ping { ok: true, reason: "".into() })),
        probed(|probe| probe.ping = Some(Ping { ok: false, reason: "HTTP 401".into() })),
        probed(|probe| probe.local_model = Some(LocalModel { stream: Some("no area mode".into()), ..on() })),
        probed(|probe| probe.local_model = Some(LocalModel { watch_and_click: false, reason: Some("run scripts/x".into()), ..on() })),
        probed(|probe| probe.local_model = Some(LocalModel { locate: false, reason: None, ..on() })),
        probed(|probe| probe.local_model = Some(LocalModel { agent: false, reason: Some("classic".into()), ..on() })),
    ]
}

#[test]
fn the_text_and_json_reports_print_exactly_this() {
    let place = if cfg!(target_os = "macos") { "menu bar's Permissions and key…" } else { "tray menu's Setup and keys…" };
    let printed: String = every_setup()
        .iter()
        .map(|facts| {
            let checks = lines(facts);
            format!("{}{}\n", report(&checks, facts.ping_asked).0, json_report(&checks).0)
        })
        .collect();
    let printed = printed.replace(&format!("Paste a key in the {place}"), "Paste a key in the <setup item>");
    assert_eq!(printed, include_str!("doctor_reports.txt").replace("\r\n", "\n"));
}

#[test]
fn each_check_goes_to_the_page_with_the_codes_of_its_sentences() {
    let codes = |said: &Said, prefix: &str| said.code().is_some_and(|code| code.starts_with(prefix));
    for facts in every_setup() {
        for check in lines(&facts) {
            assert!(codes(&check.text, "core.setup."), "{check:?}");
            let bridge_said_it = check.name == "model_reply";
            assert!(bridge_said_it || check.fix.iter().all(|fix| codes(fix, "core.setup.")), "{check:?}");
        }
    }
    let no_key = Facts { key: Some(("OPENROUTER_API_KEY", None)), ..facts() };
    let sent = serde_json::json!(lines(&no_key)[3]);
    assert_eq!(sent["text"]["say"], serde_json::json!({ "code": "core.setup.key.missing", "values": { "variable": "OPENROUTER_API_KEY" } }));
    let item = &sent["fix"]["say"]["values"]["item"]["say"]["code"];
    assert_eq!(item, if cfg!(target_os = "macos") { "native.menu.permissions" } else { "native.menu.setup" });
}

#[test]
fn a_check_says_whether_it_was_made_whatever_its_status() {
    let reply = |facts: &Facts| lines(facts).pop().map(|line| (line.status, line.tested)).unwrap();
    let demo = Facts { model: ModelRef::demo(), key: None, ping_asked: true, ..facts() };
    assert_eq!(reply(&demo), (Status::Ok, false));
    assert_eq!(reply(&Facts { ping_asked: true, ..facts() }), (Status::Warn, false));
    let no_runtime = Facts { probe: Err("not found".into()), ping_asked: true, ..facts() };
    assert_eq!(reply(&no_runtime), (Status::Warn, false));
    let answered = |ok| {
        let ping = Some(Ping { ok, reason: "HTTP 401".into() });
        Facts { probe: Ok(Probe { ping, ..clean() }), ping_asked: true, ..facts() }
    };
    assert_eq!((reply(&answered(true)), reply(&answered(false))), ((Status::Ok, true), (Status::Missing, true)));
}

#[test]
fn the_codes_of_the_bridge_go_on_to_the_page_and_change_nothing_that_is_printed() {
    let say = |code: &str| serde_json::json!({ "code": code, "values": {} });
    let plain = serde_json::json!({
        "runtime": "r", "model": "m", "ping": { "ok": false, "reason": "p" },
        "local_model": { "agent": true, "locate": true, "watch_and_click": false, "reason": "l", "stream": null },
    });
    let mut coded = plain.clone();
    coded["say"] = serde_json::json!({ "runtime": say("failed.unpatched"), "model": say("failed.setKey") });
    coded["ping"]["say"] = serde_json::json!({ "reason": say("failed.notAvailable") });
    coded["local_model"]["say"] = serde_json::json!({ "reason": say("setup.onCpu") });
    let checks = |line: &serde_json::Value| lines(&Facts { probe: Ok(parse_probe(&format!("noise\n{line}\n")).unwrap()), ping_asked: true, ..facts() });
    let (old, new) = (checks(&plain), checks(&coded));
    assert_eq!((report(&old, true), json_report(&old)), (report(&new, true), json_report(&new)));
    let codes = |name: &str, value: &str| {
        let row = serde_json::json!(new.iter().find(|line| line.name == name).unwrap());
        row["text"]["say"]["values"][value]["say"]["code"].clone()
    };
    assert_eq!(codes("agent_runtime", "problem"), "failed.unpatched");
    assert_eq!(codes("model", "problem"), "failed.setKey");
    assert_eq!(codes("model_reply", "reason"), "failed.notAvailable");
    assert_eq!(codes("local_model", "reason"), "setup.onCpu");
    assert_eq!(new.last().unwrap().fix.as_ref().and_then(Said::code), Some("failed.notAvailable"));
}
