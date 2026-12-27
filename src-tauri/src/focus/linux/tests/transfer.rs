use super::*;

#[test]
fn only_a_persons_request_from_the_focused_bar_transfers_the_window() {
    for kind in ["start", "follow_up", "drive", "stop"] {
        for typed in [true, false] {
            for focused in [true, false] {
                let before = serde_json::json!({"type":kind, "text":"paste", "x11_target":[1,2]});
                let eligible = typed && matches!(kind, "start" | "follow_up");
                let mut called = false;
                let line = for_request(
                    before.to_string(),
                    Some(typed),
                    false,
                    || focused,
                    || {
                        called = true;
                        Some((7, 42))
                    },
                );
                let sent: serde_json::Value = serde_json::from_str(&line).unwrap();
                assert_eq!(called, eligible && focused);
                assert_eq!(sent.get("x11_target").is_some(), eligible);
                assert_eq!(sent["x11_target"], serde_json::json!(called.then_some((7, 42))));
                assert_eq!(sent["text"], "paste");
            }
        }
    }
    let start = r#"{"type":"start"}"#;
    for (marker, remote) in [(Some(true), true), (None, false)] {
        let line = for_request(start.into(), marker, remote, || panic!(), || panic!());
        assert_eq!(line, start);
    }
    let declined = for_request(start.into(), Some(true), false, || true, || None);
    assert!(declined.contains(r#""x11_target":null"#));
}

#[test]
fn only_an_external_window_replaces_the_previous_one() {
    let saved = Some((43, 21));
    assert_eq!(previous(saved, Some((15, std::process::id()))), saved);
    let other = Some((15, std::process::id().wrapping_add(1)));
    assert_eq!(previous(saved, other), other);
    assert_eq!(previous(saved, None), None);
}

#[test]
fn only_a_short_gap_before_the_bar_preserves_the_last_app() {
    let start = std::time::Instant::now();
    let own = Some((15, std::process::id()));
    let saved = Some((42, 17));
    for (elapsed, expected) in [(0, saved), (199, saved), (200, None), (320, None)] {
        let mut gap = Gap::default();
        let at = start + std::time::Duration::from_millis(elapsed);
        assert_eq!(gap.observe(saved, Focus::Between, start), None);
        assert_eq!(gap.observe(None, Focus::Between, at), None);
        assert_eq!(gap.observe(None, Focus::Window(own), at), expected);
    }
    for other in [None, Some((31, std::process::id().wrapping_add(1)))] {
        let mut gap = Gap::default();
        gap.observe(saved, Focus::Between, start);
        assert_eq!(gap.observe(None, Focus::Window(other), start), other);
        assert_eq!(gap.observe(other, Focus::Window(own), start), other);
    }
}

#[test]
fn only_a_visible_window_of_the_remembered_process_can_return() {
    let saved = (42, 17);
    for (on, shown, here) in [
        (Some(0), Some(0), true),
        (Some(1), Some(0), false),
        (Some(u32::MAX), Some(3), true),
        (None, Some(3), false),
        (None, None, false),
        (Some(1), None, false),
    ] {
        for pid in [Some(17), Some(29), None] {
            for hidden in [true, false] {
                assert_eq!(
                    can_return(saved, pid, hidden, on, shown),
                    here && pid == Some(17) && !hidden
                );
            }
        }
    }
}

#[test]
fn the_bar_cannot_restore_an_outdated_window_or_interrupt_another_app() {
    let saved = (42, 17);
    assert!(from_bar(Some(saved), saved, Some(std::process::id())));
    assert!(!from_bar(None, saved, Some(std::process::id())));
    assert!(!from_bar(Some((43, 17)), saved, Some(std::process::id())));
    assert!(!from_bar(Some(saved), saved, Some(17)));
    assert!(!from_bar(Some(saved), saved, None));
}
