"""Where a step's input goes, read from its code (code_apps.py): each way the model writes it."""

import ast

import pytest

from openskydive_bridge.code_apps import FRONT, UNKNOWN, UNNAMED, App, CodeApps

T = App("Terminal")
OPEN = 'app = computer.app("Terminal")'


def sites(*codes, whole=True, names=None):
    """The input sites of the last call, after the earlier ones ran."""
    apps = CodeApps()
    for code in codes[:-1]:
        apps.allowed(apps.read(code, (names or {}).get))
        apps.ran(code, whole)
    return [(s.method, set(s.apps), s.text) for s in apps.read(codes[-1], (names or {}).get).sites]


@pytest.mark.parametrize("codes", [
    [f'{OPEN}\napp.type_text("ls")'],
    [OPEN, 'app.type_text("ls")'],
    [OPEN, 'app.element(7).type_text("ls")'],
    [OPEN, 'field = app.element(7)', 'field.type_text("ls")'],
    [OPEN, 'x = app\ny = x\ny.type_text("ls")'],
    [OPEN, 'a, b = 1, app\nb.type_text("ls")'],
    [OPEN, 'for w in app.windows():\n    w.type_text("ls")'],
    ['computer.app(name="Terminal").type_text("ls")'],
    ['n = "Terminal"\ncomputer.app(n).type_text(text="ls")'],
    ['(t := computer.app("Terminal")).type_text("ls")'],
    ['c = computer', 'c.app("Terminal").type_text("ls")'],
    ['make = computer.app', 'make("Terminal").type_text("ls")'],
    ['computer.type_text("ls", target=computer.app("Terminal"))'],
])
def test_the_app_is_followed_to_the_typing(codes):
    [(method, apps, text)] = sites(*codes)
    assert method == "type_text" and T in apps and text == "ls"


@pytest.mark.parametrize("codes", [
    [OPEN, 'send = app.type_text', 'send("ls\\n")'],
    [OPEN, 'def run(text):\n    app.type_text(text)', 'run("ls\\n")'],
    ['def run(a, text):\n    a.type_text(text)', 'run(computer.app("Terminal"), "ls\\n")'],
    [OPEN, 'run = lambda t: app.type_text(t)', 'run("ls\\n")'],
    [OPEN, 'getattr(app, "type_text")("ls\\n")'],
    [OPEN, 'list(map(app.type_text, ["ls\\n"]))'],
    [OPEN, 'k = {"t": app.type_text}', 'k["t"]("ls\\n")'],
    [OPEN, 'items = []\nitems.append(app)', 'items[0].type_text("ls")'],
])
def test_a_method_kept_for_later_still_counts(codes):
    assert any(T in apps for _, apps, _ in sites(*codes))


def test_a_name_that_may_be_two_apps_is_both():
    [(_, apps, _)] = sites('app = computer.app("Notes")\nif x:\n    app = computer.app("Terminal")', 'app.type_text("ls")')
    assert apps == {App("Notes"), T}


def test_a_name_given_again_is_the_new_app_only_once_the_call_worked():
    codes = (OPEN, 'app = computer.app("Notes")', 'app.type_text("Milk")')
    assert sites(*codes)[0][1] == {App("Notes")}
    assert sites(*codes, whole=False)[0][1] == {App("Notes"), T}


def test_a_call_before_the_name_changes_uses_the_old_app():
    [(_, first, _), (_, second, _)] = sites(
        OPEN, 'app.type_text("ls")\napp = computer.app("Notes")\napp.type_text("Milk")')
    assert (first, second) == ({T}, {App("Notes")})


def test_a_number_is_the_app_a_list_showed():
    assert sites('computer.app(3).type_text("ls")', names={3: "Terminal"})[0][1] == {T}
    assert sites('computer.app(4).type_text("ls")', names={3: "Terminal"})[0][1] == {UNNAMED}


def test_an_app_picked_as_the_code_runs_is_unnamed_and_an_open_one_afterwards():
    pick = 'app = computer.app(next(a for a in names if "T" in a))'
    assert sites(f'{pick}\napp.type_text("ls")')[0][1] == {UNNAMED}
    assert sites(pick, 'app.type_text("ls")')[0][1] == {UNKNOWN}


def test_keys_through_computer_go_to_the_front_app():
    assert sites('computer.press_key("Enter")') == [("press_key", {FRONT}, "Enter")]


def test_a_name_from_nowhere_is_some_app():
    assert sites('that.type_text("ls")')[0][1] == {UNKNOWN}


def test_a_text_the_code_makes_is_not_shown_as_known():
    for text in ('"l" + x', 'f"l{x}"', '"ls".upper()', 'x', '*x'):
        assert sites(f'{OPEN}\napp.type_text({text})')[0][2] is None, text


@pytest.mark.parametrize("code", [
    'app = computer.app("Terminal")\nprint(app.read())',
    'print(computer.list_apps())',
    'print("type_text", [n * 2 for n in range(3)])',
])
def test_reading_sends_nothing(code):
    assert sites(code) == []


def test_text_read_in_one_app_and_typed_in_another_goes_to_the_other():
    [(_, apps, _)] = sites('t = computer.app("Terminal").read()\ncomputer.app("Notes").type_text(t)')
    assert apps == {App("Notes")}


def test_code_that_does_not_parse_counts_its_input():
    assert ("type_text", {UNNAMED}, None) in sites('app.type_text("ls"')


def test_the_number_of_an_element_names_no_other_app():
    code = 'app = computer.app("Calculator")\ndef press(ids):\n    for i in ids:\n        app.element(i).click()\npress([1, 2])'
    assert {app for site in CodeApps().read(code).sites for app in site.apps} == {App("Calculator")}


def test_an_app_given_to_a_helper_still_counts():
    code = 'def press(target, i):\n    target.element(i).click()\npress(computer.app("Terminal"), 3)'
    assert App("Terminal") in {app for site in CodeApps().read(code).sites for app in site.apps}


# --- when the input runs ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("code", [
    "{}", "x = {}", "x: int = {}", "print({}, end={})", "[{}, ({}, {{{}: {}}})]", "print(f'{{{}}}')", "x = {}\nif x:\n    {}\nelse:\n    {}",
    "try:\n    {}\nexcept ValueError:\n    {}\nelse:\n    {}\nfinally:\n    {}", "{} and {}", "{} < {} < {}", "(x := {})", "-{} + {}", "d[1][{}]",
    "{}\nfor l in t:\n    seen.append(l)", "{}\nprint([l for l in t])", "{}\nwhile t:\n    t = 0", "def f(a):\n    return a\nf({})",
    "assert t, 'no'\n{}", "{}\nwith t:\n    pass"])
def test_input_written_in_a_known_way_runs_once_at_most_in_its_order(code):
    assert ordered(code)


@pytest.mark.parametrize("code", [
    # not known to run, or how often
    "assert t, {}", "assert {}", "raise {}", "del d[{}]", "x: {} = 1", "x: {}", "x += {}", "d[{}] += 1", "with {}:\n    pass", "with t:\n    {}",
    "for l in {}:\n    pass", "for l in t:\n    {}", "while {}:\n    pass", "while t:\n    pass\nelse:\n    {}", "[{} for l in t]", "{{{} for l in t}}",
    "[l for l in {}]", "{{l: {} for l in t}}", "list({} for l in t)", "lambda: {}", "lambda a={}: a", "def f():\n    {}", "def f(a={}):\n    pass",
    "def f(a: {}):\n    pass", "def f() -> {}:\n    pass", "@f({})\ndef g():\n    pass", "class A({}):\n    pass", "class A:\n    x = {}",
    "try:\n    pass\nexcept {}:\n    pass", "try:\n    {}\nexcept* ValueError:\n    pass", "match {}:\n    case 1:\n        pass",
    "match t:\n    case 1 if {}:\n        pass", "match t:\n    case 1:\n        {}", "t[{}:1]", "type A = {}",
    # not in the order written
    "print(end={}, *[{}])", "({} if {} else 1)", "d[{}] = {}", "app.type_text({})",
    # one kept or handed on, with a loop or a function somewhere
    "k = app.click\nfor l in t:\n    pass", "f(app.click)\n[l for l in t]", "k = [app.click]\ndef f():\n    pass",
    # what is typed may change later than it is written
    "{}\ndef f():\n    global x\n    x = 1", "{}\ny = (x := l for l in t)", "{}\ndef f(a):\n    a['x'] = 1", "{}\ndef f(a):\n    a |= t"])
def test_input_written_in_any_other_way_is_in_no_known_order(code):
    assert not ordered(code)


def ordered(code):
    count = code.replace("{{", "").count("{}")
    code = "app = computer.app('Terminal')\n" + code.format(*(f"app.press_key('f{at}')" for at in range(1, count + 1)))
    ast.parse(code)
    return CodeApps().read(code).ordered


def test_every_kind_of_syntax_that_can_hold_input_was_looked_at():
    """A new one in a later Python counts as not known until ``_Order`` goes through it."""
    from openskydive_bridge.code_apps import _Order

    unknown = type("New", (ast.stmt,), {"_fields": ("value",)})(value=ast.parse("app.click()").body[0].value)
    method = unknown.value.func
    tree = ast.Module(body=[unknown], type_ignores=[])
    assert not _Order(tree, {id(method)}, False).known


@pytest.mark.parametrize("code, keys", (
    ('app.press_key("a")', {"a"}), ('for k in ("a", "b"):\n    app.press_key(k)', {"a", "b"}), ("app.press_key(app.read().text)", None),
    ('app.press_key("a" if app.read().text else "b")', {"a", "b"}), ('app.type_text("a")', set()), ("app.press_key(", None)))
def test_a_site_says_every_key_it_may_press_or_that_it_cannot(code, keys):
    [site] = CodeApps().read(code).sites
    assert site.keys == keys


def test_a_kept_click_is_no_plain_one_and_code_that_is_no_python_has_no_place():
    kept = CodeApps().read(f"{OPEN}\npress = app.click\npress()").sites
    assert kept and not any(site.plain or site.shared for site in kept)
    assert [site.place for site in CodeApps().read("app.click(").sites] == [(0, 0)]
