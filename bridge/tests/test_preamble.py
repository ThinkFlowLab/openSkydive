import pytest

from openskydive_bridge.id_ledger import WINDOW_FOR_KEYS
from openskydive_bridge.delete_item import MOST
from openskydive_bridge.preamble import TEXT_INSIDE, mode_preamble, split_request, with_preamble


def test_acting_asks_for_titles_that_name_risky_actions():
    text = mode_preamble("act")
    # (desktop 12-16 22:15) A Spanish request got the title "Envía el formulario", which the gate's English
    # words did not catch: the word that names the risk is asked for in English, whatever the request's language.
    assert "start its title with that English word, even when the rest of the title is in another language" in text
    # No example in another language: one in the prompt is itself a pull towards that language.
    assert "formulario" not in text
    for verb in ("send", "delete", "pay", "submit", "password"):
        assert verb in text.lower()


def test_guide_tells_the_model_to_show_each_step_as_a_call_that_will_not_run():
    text = mode_preamble("guide")
    assert "must not act" in text
    assert "computer_use call" in text
    assert "short imperative title" in text and '"Click Export, top right"' in text
    assert "will not run" in text and "shown to the user one by one" in text
    assert "continue to the next step" in text
    assert "one-line summary" in text


def test_dry_tells_the_model_its_input_calls_are_recorded_as_the_plan():
    text = mode_preamble("dry")
    assert "click or type will not run" in text
    assert "recorded as the plan" in text
    assert "Plan the whole task" in text
    assert "what you would do" in text


def test_the_two_preambles_differ():
    assert mode_preamble("dry") != mode_preamble("guide")


@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
def test_a_preamble_is_one_paragraph(mode):
    assert "\n" not in mode_preamble(mode)


def test_an_unknown_mode_is_an_error():
    with pytest.raises(ValueError):
        mode_preamble("fly")


def test_the_preamble_goes_before_the_request():
    assert with_preamble("guide", "Export this report") == mode_preamble("guide", "Latin") + "\n\nExport this report"


def test_split_request_requires_a_matching_mode_preamble() -> None:
    assert split_request("guide", with_preamble("act", "Show the inbox")) is None
    assert split_request("act", "Show the inbox") is None


def test_a_request_to_act_gets_the_title_rule_first():
    assert with_preamble("act", "Export this report") == mode_preamble("act", "Latin") + "\n\nExport this report"
    assert mode_preamble("act", "Latin").startswith("Give each computer_use call a short imperative title")


@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
def test_every_mode_answers_in_the_language_of_the_request(mode):
    assert "same language as the request" in mode_preamble(mode)


def test_guide_asks_for_each_spot_as_numbers_so_the_overlay_can_circle_it():
    assert "computer.point((x, y)) with the numbers written " in mode_preamble("guide")


def test_the_language_rule_comes_right_before_the_request():
    """Offline 12-16: with the rule first and the restart paragraph after it, an English request got French
    or Spanish titles in 6 of 20 model calls; with it last, 0 of 20 (a Chinese request: Chinese, 10 of 10)."""
    for mode in ("act", "dry", "guide"):
        text = with_preamble(mode, "Compute 12 times 7.")
        before, _, request = text.rpartition("\n\n")
        assert request == "Compute 12 times 7."
        assert before.rstrip().endswith("even where your other instructions use another language.")


def test_mac_act_batches_predictable_steps_and_keeps_checks(monkeypatch):
    import sys

    monkeypatch.setattr(sys, "platform", "darwin")
    prompt = mode_preamble("act")
    assert "one run_plan" in prompt and "element and label" in prompt
    assert "tree_text" in prompt and "Check every goal" in prompt
    for mode in ("dry", "guide"):
        assert "run_plan" not in mode_preamble(mode)
    monkeypatch.setattr(sys, "platform", "linux")
    assert "run_plan" not in mode_preamble("act")


@pytest.mark.parametrize("platform, told", (("darwin", False), ("linux", False), ("win32", True)))
@pytest.mark.parametrize("background", ("0", "1"))
def test_on_windows_the_model_is_told_to_type_a_whole_entry_and_not_to_click_its_keys(
        monkeypatch, platform, told, background):
    """(Windows 12-25) Told only to group its button clicks, the model clicked a sum key by key."""
    monkeypatch.setattr("openskydive_bridge.preamble.sys.platform", platform)
    monkeypatch.setenv("OPENSKYDIVE_BACKGROUND_INPUT", background)
    prompt = mode_preamble("act")
    assert ("type the whole entry at once" in prompt) is told
    assert ("the one that completes it" in prompt) is told
    assert ("field.read()" in prompt) is told
    assert ("only the last part of a long sum" in prompt) is told  # read as a wrong entry, it was entered again
    assert ("which means that every key arrived" in prompt) is told
    assert ("When the result is right, do not clear it or enter it again" in prompt) is told
    if told:  # before the rule that groups clicks, for any window: no app is named
        assert prompt.index("type the whole entry") < prompt.index("button clicks")
        assert "calculator" not in prompt.lower()
    for mode in ("dry", "guide"):
        assert "type the whole entry" not in mode_preamble(mode)


@pytest.mark.parametrize("platform, told", (("darwin", False), ("linux", False), ("win32", True)))
@pytest.mark.parametrize("background", ("0", "1"))
def test_on_windows_the_model_is_told_to_delete_with_the_tool_and_not_in_the_right_click_menu(monkeypatch, platform, told, background):
    """(Windows 2027-01-02) Asked to use the right-click menu, it opened the menu in 2 of 4 tasks; one then stopped at a question."""
    monkeypatch.setattr("openskydive_bridge.preamble.sys.platform", platform)
    monkeypatch.setenv("OPENSKYDIVE_BACKGROUND_INPUT", background)
    assert ("never right-click a file or folder in File Explorer to delete it" in mode_preamble("act")) is told
    assert (f"named each of them and they are in the same folder, at most {MOST}" in mode_preamble("act")) is told
    for mode in ("dry", "guide"):
        assert "right-click" not in mode_preamble(mode)


@pytest.mark.parametrize("platform, told", (("darwin", False), ("linux", False), ("win32", True)))
@pytest.mark.parametrize("background", ("0", "1"))
def test_on_windows_the_model_is_told_to_save_a_new_text_file_from_notepad(monkeypatch, platform, told, background):
    """(Windows 12-26) Made in File Explorer, a file took 122 to 199 s: its hidden ending gave deme.txt.txt."""
    monkeypatch.setattr("openskydive_bridge.preamble.sys.platform", platform)
    monkeypatch.setenv("OPENSKYDIVE_BACKGROUND_INPUT", background)
    prompt = mode_preamble("act")
    assert ("create a plain text file in Notepad" in prompt) is told
    assert ("full path" in prompt) is told
    if told:  # a new tab, so that text the user left open there is not typed over
        assert prompt.index("ctrl+n") < prompt.index("ctrl+s") < prompt.index("full path")
        # Notepad on Windows 10 has no tabs: ctrl+n there closes the open text, after a question about saving it
        assert prompt.index("ctrl+n") < prompt.index("asks whether to save") < prompt.index("type the text")
        # one call with both shortcuts gets no permission for either (test_foreground_shortcut.py)
        assert prompt.index("one run_plan with three steps") < prompt.index("ctrl+n")
        assert "Text of several lines keeps its line breaks in that one step" in prompt
        assert "each step with its window number" in prompt  # without it the plan stopped and ctrl+n was asked about twice
        assert "shows each backslash twice" in prompt
    assert ("Press each shortcut with ctrl or alt as a run_plan step" in prompt) is told
    assert ("If the driver refuses it there too, use the app's menu or button" in prompt) is told  # Background, Private mode
    for mode in ("dry", "guide"):
        assert "Notepad" not in mode_preamble(mode)


def test_on_windows_the_model_is_told_to_replace_what_a_focused_address_bar_holds(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.preamble.sys.platform", "win32")
    prompt = mode_preamble("act")
    assert "field.type_text(query, replace=True)" in prompt
    assert "field.type_text(query)" not in prompt
    assert "with no sleep between them" in prompt  # the model waited 2 s there of its own accord


def test_the_plan_the_windows_prompt_describes_runs_without_a_question_about_the_focus():
    from openskydive_bridge.plan_steps import read_plan, unchecked_then_focus

    # The first lines as the driver writes them on Windows (log of 12-25).
    tree = ("Window 0: \"Sums\", App: \"Sums\"; computer.app('application:1').read(window=0).\nCurrent window: unknown\n"
            "Reported input window: unknown\nTree: full\n0 window Sums\n\t4 text 7\n\t9 button Clear")
    plan = read_plan({"app": "Sums", "done": True, "summary": "39,483", "steps": [
        {"kind": "click", "title": "Clear", "element": 9, "label": "button Clear", "expect": {"kind": "screen_change"}},
        {"kind": "type", "title": "Type the sum", "window": 0, "text": "123*321=",
         "expect": {"kind": "tree_text", "text": "text 39,483"}}]}, tree)
    clear, typed = plan.steps
    assert plan.done and not plan.cut and typed.text == "123*321="
    assert not unchecked_then_focus([clear], typed) and typed.risk() is None


@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
def test_the_model_is_told_what_its_code_may_import(mode):
    """(error retries 12-23) The driver's guide says to import SDK types from computer_use when needed, and code_check
    refuses that; its worker has no ``time`` unless the code imports it. Both cost a failed call each time."""
    from openskydive_bridge.code_check import ALLOWED_MODULES

    text = mode_preamble(mode)
    assert "Import nothing from computer_use" in text and "import time before time.sleep" in text
    assert all(module in text for module in ALLOWED_MODULES if "." not in module)


@pytest.mark.parametrize("platform, told", (("darwin", False), ("linux", True), ("win32", True)))
def test_the_model_is_told_where_list_windows_does_not_work(monkeypatch, platform, told):
    monkeypatch.setattr("openskydive_bridge.preamble.sys.platform", platform)
    assert ("computer.list_windows does not work on this system" in mode_preamble("act")) is told


@pytest.mark.parametrize("platform, told", (("darwin", False), ("linux", False), ("win32", True)))
def test_on_windows_the_model_is_told_to_name_the_window_its_keys_go_to(monkeypatch, platform, told):
    # A read without window= leaves the driver on Windows with no input window (54 of 54 reads, 12-23), and the keys
    # after it were refused.
    monkeypatch.setattr("openskydive_bridge.preamble.sys.platform", platform)
    assert all((WINDOW_FOR_KEYS in mode_preamble(mode)) is told for mode in ("act", "dry", "guide"))


@pytest.mark.parametrize("platform, told", (("darwin", False), ("linux", False), ("win32", True)))
def test_on_windows_the_model_is_told_which_number_of_a_button_to_act_on(monkeypatch, platform, told):
    monkeypatch.setattr("openskydive_bridge.preamble.sys.platform", platform)
    assert all((TEXT_INSIDE in mode_preamble(mode)) is told for mode in ("act", "dry", "guide"))


@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
@pytest.mark.parametrize("platform", ["darwin", "win32", "linux"])
def test_a_wait_is_short_and_ends_with_a_look_at_the_picture(monkeypatch, mode, platform):
    monkeypatch.setattr("sys.platform", platform)
    text = mode_preamble(mode)
    assert "wait at most 10 seconds in one call, then look at the window's picture (view='image')" in text
    assert "Never loop in code until a text appears" in text
