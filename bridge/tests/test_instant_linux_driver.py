"""The text that test_instant_linux.py stands in for is the one that the installed driver writes."""

from types import SimpleNamespace

import pytest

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
