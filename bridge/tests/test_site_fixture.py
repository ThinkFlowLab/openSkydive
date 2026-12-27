import pytest

pytest.importorskip("websockets")

from tests.live_sites import CASES, confirms_site, test_hosted_sites as run_sites  # noqa: E402
from tests.test_instant_pages import FakeChrome, opened  # noqa: E402
from tests.test_local_answers import Told  # noqa: E402

EXPECTED = "https://github.com/search?q=Sky+Dive"


@pytest.mark.parametrize("after,ok", [
    ({"1": "prior", "2": EXPECTED}, True),
    ({"1": "prior"}, False),
    ({"1": "prior", "2": EXPECTED.lower()}, False),
    ({"1": EXPECTED, "2": "prior"}, False),
    ({"2": EXPECTED}, False),
    ({"1": "prior", "2": EXPECTED, "3": EXPECTED}, False),
])
def test_one_fresh_tab_must_show_the_exact_address(after: dict[str, str], ok: bool) -> None:
    assert confirms_site({"1": "prior"}, after, EXPECTED) is ok


@pytest.mark.asyncio
@pytest.mark.parametrize("actions,runner", [("false", "github-hosted"), ("true", "self-hosted"), ("", "")])
async def test_the_hosted_probe_never_opens_the_users_browser(monkeypatch: pytest.MonkeyPatch, actions: str, runner: str) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", actions)
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    with pytest.raises(RuntimeError, match="GitHub hosted"):
        await run_sites()


@pytest.mark.asyncio
async def test_site_trials_preserve_capitals_and_encoded_text() -> None:
    for words, expected in CASES:
        trial = Told()
        addresses: list[str] = []
        trial.session.use_browser(lambda address: addresses.append(address) is None)
        await trial.says(words)
        assert not trial.planner.queries and not trial.desktop.calls and addresses == [expected]


def test_addresses_come_from_the_disposable_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    chrome = FakeChrome()
    browser, _ = opened(monkeypatch, chrome)
    try:
        assert browser.open_address(EXPECTED)
        assert chrome.starts[-1][1] == chrome.starts[0][1]
        assert chrome.starts[-1][-1] == EXPECTED
        chrome.pages[:] = [{"id": "test", "url": EXPECTED}, {"id": "tab", "url": "about:blank"}]
        browser.wait_for_site(lambda: browser.addresses() == {"test": EXPECTED, "tab": "about:blank"})
        with pytest.raises(SystemExit, match="Chrome did not show.*2 pages"):
            browser.wait_for_site(lambda: False)
    finally:
        browser.close()
