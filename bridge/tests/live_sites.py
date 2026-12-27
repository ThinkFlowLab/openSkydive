"""Check the destination of local website requests in an isolated Chrome profile."""

import os
import time
from contextlib import closing

import pytest

from tests import live_path  # noqa: F401
from instant_live import Clock
from instant_pages import Browser
from tests.test_local_answers import Told

CASES = (
    ("open example.com", "https://example.com/"),
    ("打开 GitHub", "https://github.com/"),
    ("search GitHub for Sky Dive", "https://github.com/search?q=Sky+Dive"),
    ("用谷歌搜索 Python 教程", "https://www.google.com/search?q=Python+%E6%95%99%E7%A8%8B"),
)


def confirms_site(before: dict[str, str], after: dict[str, str], expected: str) -> bool:
    fresh = after.keys() - before.keys()
    return before.items() <= after.items() and [after[key] for key in fresh] == [expected]


@pytest.mark.asyncio
async def test_hosted_sites() -> None:
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Requires a GitHub hosted runner")
    flags = ("--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1")
    with closing(Browser(flags, Clock(time.monotonic, time.sleep))) as browser:
        for words, expected in CASES:
            before = browser.addresses()
            print("Requested", expected, "with tabs", before)
            trial = Told()
            trial.session.use_browser(browser.open_address)
            await trial.says(words)
            assert not trial.planner.queries and not trial.desktop.calls and "done" in trial.kinds
            browser.wait_for_site(lambda: confirms_site(before, browser.addresses(), expected))
            print(words, expected)
        browser.quit()
