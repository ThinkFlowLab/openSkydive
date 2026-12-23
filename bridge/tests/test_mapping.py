from openskydive_bridge.mapping import MAX_TITLE, EventMapper
from openskydive_bridge.protocol import Event


def mapper():
    return EventMapper(task="t1")


def call(title, code="app.read()"):
    return ("tool_call", {"name": "computer_use", "arguments": {"code": code, "title": title}})


def test_a_tool_call_becomes_a_numbered_step_with_its_title():
    assert mapper().map(*call("Clicking Export")) == [
        Event("step", {"task": "t1", "n": 1, "title": "Clicking Export", "dry": False})
    ]


def test_steps_count_up():
    m = mapper()
    m.map(*call("Reading the window"))
    assert m.map(*call("Clicking Export"))[0].fields["n"] == 2


def test_a_call_without_a_title_gets_a_plain_one():
    assert mapper().map("tool_call", {"name": "computer_use", "arguments": {"code": "x"}})[0].fields["title"] == "Working"


def test_a_title_reaches_the_overlay_whole_so_the_panel_can_show_it():
    long = "Clicking the very long export button in the toolbar of the window"
    assert mapper().map(*call(long))[0].fields["title"] == long


def test_only_a_runaway_title_is_cut():
    title = mapper().map(*call("word " * 100))[0].fields["title"]
    assert len(title) <= 160 and title.endswith("…")


def test_a_finished_tool_call_means_the_model_is_thinking_again():
    assert mapper().map("tool_result", {"name": "computer_use", "result": {}}) == [Event("thinking", {"task": "t1"})]


def test_desktop_pause_becomes_a_pause_only_the_agent_can_end():
    assert mapper().map("desktop_paused", {}) == [
        Event(
            "paused",
            {"task": "t1", "reason": "Waiting until you stop using the mouse and keyboard", "resumable": False},
        )
    ]


def test_a_transport_error_is_a_failure_that_says_state_may_have_changed():
    events = mapper().map("tool_error", {"name": "computer_use", "error": "driver exited", "effect": "possible"})
    assert events == [
        Event("failed", {"task": "t1", "reason": "driver exited", "detail": "something may have changed; check the app"})
    ]


def test_unknown_kinds_are_ignored():
    assert mapper().map("desktop_check", {}) == []


def test_step_count_is_available_for_the_summary():
    m = mapper()
    m.map(*call("One"))
    m.map(*call("Two"))
    assert m.steps == 2


GUIDE = {"n": 1, "total": 2, "title": "Click Export, top right", "shape": "circle",
         "x": 1088, "y": 295, "w": 116, "h": 56, "label": "1 · Click here"}


def test_a_guide_hint_is_forwarded_with_its_placement():
    assert mapper().map("guide", GUIDE) == [Event("guide", {"task": "t1", **GUIDE})]


def test_a_guide_hint_carries_nothing_but_its_known_fields():
    assert mapper().map("guide", {**GUIDE, "debug": "x"}) == [Event("guide", {"task": "t1", **GUIDE})]


def test_a_guide_hint_missing_its_placement_is_ignored():
    assert mapper().map("guide", {"n": 1, "title": "Click Export"}) == []


def test_a_dry_step_is_numbered_like_any_other():
    m = mapper()
    m.map(*call("Reading the window"))
    assert m.dry_step("Clicking Export") == Event("step", {"task": "t1", "n": 2, "title": "Clicking Export", "dry": True})


def test_the_desktop_becoming_idle_again_becomes_resumed():
    assert mapper().map("desktop_resumed", {}) == [Event("resumed", {"task": "t1"})]


def test_a_step_shown_as_guidance_has_no_place_on_screen_and_an_unknown_total():
    assert mapper().guide_step("Click Export, top right") == Event(
        "guide",
        {"task": "t1", "n": 1, "total": 0, "title": "Click Export, top right", "shape": "none",
         "x": 0, "y": 0, "w": 0, "h": 0, "label": "Click Export, top right"},
    )


def test_guidance_steps_count_up_on_their_own():
    m = mapper()
    m.map(*call("Reading the window"))
    m.guide_step("Click File")
    assert m.guide_step("Click Export").fields["n"] == 2 and m.steps == 1


def test_a_note_after_a_guide_step_s_title_is_never_cut():
    title = mapper().guide_step("x" * 500, note=" (there)").fields["title"]
    assert title.endswith("… (there)") and len(title) == MAX_TITLE
    whole = "x" * (MAX_TITLE - len(" (there)"))
    assert mapper().guide_step(whole, note=" (there)").fields["title"] == whole + " (there)"
