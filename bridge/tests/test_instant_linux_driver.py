"""The text that test_instant_linux.py stands in for is the one that the installed driver writes."""

import pytest

headers = pytest.importorskip("computer_use.interaction.read.presentation.headers")
from tests.test_instant_linux import HI, OTHER, tree_of  # noqa: E402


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
