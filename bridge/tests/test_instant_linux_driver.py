"""The text that test_instant_linux.py stands in for is the one that the installed driver writes."""

from types import SimpleNamespace

import pytest

from openskydive_bridge.aimed_agent import _linux_read
from openskydive_bridge.instant import plan
from openskydive_bridge.scope import EveryApp
from .test_instant_linux import CHROME, HI, OTHER, LinuxApp, tree_of

headers = pytest.importorskip("computer_use.interaction.read.presentation.headers")


@pytest.mark.parametrize("titles", ([HI], [HI, OTHER], ["新标签页 😀", HI, HI]))
def test_the_driver_names_the_windows_of_an_app_like_this(titles):
    alone = len(titles) == 1
    windows = tuple(headers.MemberHeading(
        ref=ref, title=title, native_window=str(ref), main=False, current=False, reported_input=False, parent=None, parent_state="none",
        modal=False, in_scope=True, expanded=alone) for ref, title in enumerate(titles))
    written = headers.interface_header(headers.InterfaceHeader(
        application="Google-chrome", scope="application", scope_root=None, current=0, reported_input=0, input_state="member", windows=windows,
        directory_gaps=(), directory={"application": "Google-chrome"}))
    assert written == tree_of(titles)

@pytest.mark.parametrize("code", ["element_not_found", "ambiguous_target"])
def test_linux_only_tries_a_second_spelling_when_no_app_matched(code: str) -> None:
    error = pytest.importorskip("computer_use").ComputerUseError
    def missing(*, view: str, full: bool) -> None:
        raise error(dict(code=code, effect="none", target="application", detail="Application selector has no unique match"))
    app = LinuxApp([HI], [HI], 0)
    apps = {"Google-chrome": SimpleNamespace(read=missing), "Google Chrome": app}
    worker = {"ComputerUseError": error, "computer": SimpleNamespace(app=apps.__getitem__)}
    step = plan("zoom in", target=CHROME, scope=EveryApp(), platform="linux")
    if code == "element_not_found":
        exec(step.code, worker)
        assert app.sent == [("ctrl+=", 0)]
    else:
        with pytest.raises(error):
            exec(step.code, worker)
        assert app.sent == []

@pytest.mark.parametrize("title_in_tree", [True, False])
@pytest.mark.parametrize("current, reported, state, allowed", [
    (0, None, "unknown", True), (1, None, "unknown", False), (0, 1, "member", False), (0, 0, "member", False),
])
def test_scoped_read_checks_the_driver_focus_header(title_in_tree: bool, current: int, reported: int | None, state: str, allowed: bool) -> None:
    windows = tuple(headers.MemberHeading(
        ref=ref, title=title, native_window=str(ref), main=False, current=current == ref, reported_input=reported == ref,
        parent=None, parent_state="none", modal=False, in_scope=ref == 0, expanded=ref == 0) for ref, title in enumerate(("商店", "Other")))
    header = headers.InterfaceHeader(
        application="Google-chrome", scope="window", scope_root=0, current=current, reported_input=reported, input_state=state,
        windows=windows, directory_gaps=(), directory={"application": "application:1"})
    written = headers.interface_header(header, name_in_body=title_in_tree)
    page = f"{written}\nTree: full\n0 window 商店\n4 button Save"
    seen, marker = _linux_read("INSTANT_APP Google-chrome window=0\n" + page, "商店")
    assert (seen == page and marker is not None) is allowed
    assert _linux_read("INSTANT_APP Google-chrome window=0\n" + page, "other") == ("", None)
