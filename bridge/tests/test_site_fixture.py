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
        assert browser.wait_for_site(lambda pages: pages.get("test") == EXPECTED) == {"test": EXPECTED, "tab": "about:blank"}
        with pytest.raises(SystemExit, match="Chrome did not show.*2 pages"):
            browser.wait_for_site(lambda pages: False)
    finally:
        browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("blank_after", [1, 2, 3])
async def test_transient_blank_after_a_verified_tab(monkeypatch: pytest.MonkeyPatch, blank_after: int) -> None:
    chrome = FakeChrome()
    browser, _ = opened(monkeypatch, chrome)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setattr("tests.live_sites.Browser", lambda flags, clock: browser)
    seen: set[int] = set()

    def addresses() -> dict[str, str]:
        prior = {"initial": "http://localhost/Other"}
        sites = chrome.starts[2:]
        if len(sites) == blank_after and blank_after in seen:
            seen.remove(blank_after)
            return {**prior, **{str(i): cmd[-1] for i, cmd in enumerate(sites, 1)}, str(blank_after): ""}
        seen.add(len(sites))
        return {**prior, **{str(i): cmd[-1] for i, cmd in enumerate(sites, 1)}}

    monkeypatch.setattr(browser, "addresses", addresses)
    await run_sites()
    assert [cmd[-1] for cmd in chrome.starts[2:]] == [address for _, address in CASES]
