"""Opening a website and searching one: which address each sentence opens, and which sentences are for the agent."""

import sys
import webbrowser
from urllib.parse import parse_qs, urlsplit

import pytest
from tests.test_instant import _wait_for
from tests.test_local_answers import Told

from openskydive_bridge import computer_browser
from openskydive_bridge.arbiter import Arbiter
from openskydive_bridge.commands.websites import SITES
from openskydive_bridge.instant import website
from openskydive_bridge.local_agent import BrowserAgent, CommandPreview
from openskydive_bridge.messages import Message
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import OneApp


def opened(words: str) -> str | None:
    result = website(words, None)
    return result.address if result is not None else None


@pytest.mark.parametrize("words, page", (
    ("open YouTube", "https://www.youtube.com/"), ("Please open up GitHub.", "https://github.com/"), ("go to Gmail", "https://mail.google.com/"),
    ("open google maps", "https://www.google.com/maps"), ("open the Wikipedia website", "https://www.wikipedia.org/"), ("visit reddit", "https://www.reddit.com/"),
    ("open Google Calendar", "https://calendar.google.com/"), ("open google drive", "https://drive.google.com/"), ("open google", "https://www.google.com/"),
    ("打开知乎", "https://www.zhihu.com/"), ("打开百度", "https://www.baidu.com/"), ("请打开微博", "https://weibo.com/"), ("打开淘宝网", "https://www.taobao.com/"),
    ("打开 B 站", "https://www.bilibili.com/"), ("打开b站", "https://www.bilibili.com/"), ("open Bilibili", "https://www.bilibili.com/"), ("访问 GitHub 官网", "https://github.com/"),
    ("打开谷歌地图", "https://www.google.com/maps"),
    ("open example.com", "https://example.com/"), ("go to www.example.co.uk", "https://www.example.co.uk/"), ("打开 example.com", "https://example.com/"),
    ("open http://example.org/", "https://example.org/"), ("open https://my-site.dev", "https://my-site.dev/"),
))
def test_a_website_is_opened_over_https(words, page):
    assert opened(words) == page


@pytest.mark.parametrize("words", (
    "open report.zip", "open readme.md", "open main.py", "open setup.sh", "open Notes.app", "open lib.rs", "open script.pl", "open logo.ai", "open model.pt",
    "open notes.txt", "open localhost", "open 192.168.1.1", "open example.com/admin", "open example.com:8080", "open me@example.com", "open -a.com", "open a..com",
    "open javascript:alert(1)", "open file:///etc/hosts", "open Paint.NET", "open battle.net", "open draw.io",
    "open Maps", "open Calendar", "open Google Chrome", "打开百度网盘", "打开日历",
    "open YouTube and play a song", "open youtube.com and example.com", "open YouTube in Safari", "don't open YouTube", "should I open GitHub?", "youtube",
))
def test_files_apps_and_longer_wishes_are_for_the_agent(words):
    assert opened(words) is None


@pytest.mark.parametrize("words, host, query", (
    ("google best pizza in Rome", "www.google.com", "best pizza in Rome"), ("Can you google cats?", "www.google.com", "cats"),
    ("google cats for me", "www.google.com", "cats"), ("google cats!", "www.google.com", "cats"),
    ("search the web for flights to Oslo", "www.google.com", "flights to Oslo"), ("search for flights on the internet", "www.google.com", "flights"),
    ("search for flights online", "www.google.com", "flights"), ("search online for flights", "www.google.com", "flights"),
    ("search Google for salt & pepper", "www.google.com", "salt & pepper"), ("google rock and roll", "www.google.com", "rock and roll"),
    ("search YouTube for lofi beats", "www.youtube.com", "lofi beats"), ("search for lofi beats on YouTube", "www.youtube.com", "lofi beats"),
    ("look up Ada Lovelace on Wikipedia", "en.wikipedia.org", "Ada Lovelace"), ("search GitHub for c++ parser", "github.com", "c++ parser"),
    ("search Amazon for usb-c cable 100% cotton", "www.amazon.com", "usb-c cable 100% cotton"), ("search on Google Maps for cafés", "www.google.com", "cafés"),
    ("search reddit for a=b&c=d#e?f", "www.reddit.com", "a=b&c=d#e?f"),
    ("在 B 站搜索 周杰伦", "search.bilibili.com", "周杰伦"), ("在b站上搜一下周杰伦", "search.bilibili.com", "周杰伦"), ("打开B站搜索猫", "search.bilibili.com", "猫"), ("去淘宝搜手机壳", "s.taobao.com", "手机壳"),
    ("百度一下 天气", "www.baidu.com", "天气"), ("百度搜索天气预报", "www.baidu.com", "天气预报"), ("用谷歌搜索 python 教程", "www.google.com", "python 教程"),
    ("在知乎上查找人工智能", "www.zhihu.com", "人工智能"), ("在维基百科搜索北京", "zh.wikipedia.org", "北京"),
))
def test_a_search_goes_to_the_site_named_with_its_words_encoded(words, host, query):
    page = opened(words)
    parts = urlsplit(page)
    assert (parts.scheme, parts.netloc, parts.fragment) == ("https", host, "")
    assert [query] in parse_qs(parts.query).values()
    assert page.isascii() and " " not in page


@pytest.mark.parametrize("words", (
    "search for cats", "搜索猫", "search", "search YouTube", "search YouTube for", "google", "百度", "百度一下", "在 B 站搜索", "百度搜索引擎", "search my files for cats", "search for a cheap amazon",
    "search the web for how to cook, and send it to Ann", "google cats on the screen", "google this",
    "google cats and open the first link", "google cats, then click images", "search YouTube for lofi and then play it", "google cats. Send me one",
    "search YouTube for lofi, play it", "search Amazon for a lamp and please buy it", "google the first result for cats", "open the first video on YouTube",
    "在B站搜索周杰伦然后播放", "在B站搜索周杰伦，播放第一个", "在B站搜索周杰伦并播放", "百度一下天气再发给妈妈",
    "google this error", "google it", "search the web for the selected text", "百度一下这个", "百度一下选中的文字",
    "google maps", "google docs", "google chrome", "google translate hello", "google cats in Safari", "google cats in a new tab",
    "don't google cats", "how do I google cats", "不要百度一下天气", "google\ncats", "google " + "x" * 90,
))
def test_a_plain_search_a_second_wish_or_something_on_the_screen_is_for_the_agent(words):
    assert opened(words) is None


def test_every_site_has_an_address_of_its_own_and_every_name_means_one_site():
    names = [name for site in SITES for name in site.names]
    assert len(names) == len(set(names))
    for site in SITES:
        assert site.home.startswith("https://") and (not site.search or site.search.startswith("https://") and site.search.endswith("="))
        for name in site.names:
            assert opened(f"open {name}") == site.home, name


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_only_act_opens_the_page(mode: str) -> None:
    pages: list[str] = []
    told = Told(mode=mode)
    told.session.use_browser(lambda url: pages.append(url) is None)
    await told.says("open YouTube", "在B站搜索猫", "open example.com")
    assert not told.planner.queries and not told.desktop.calls
    if mode == "act":
        assert pages == ["https://www.youtube.com/", "https://search.bilibili.com/all?keyword=%E7%8C%AB", "https://example.com/"]
        assert told.said[0] == "Opening YouTube in your browser." and "Bilibili" in told.said[1]
    else:
        assert not pages and "acted" not in told.kinds


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"instant": False}])
async def test_a_restricted_request_cannot_open_an_external_page(options: dict[str, object]) -> None:
    told = Told(**options)
    told.session.use_browser(lambda url: pytest.fail("opened a page"))
    await told.says("search GitHub for OpenSkydive")
    assert told.planner.queries


@pytest.mark.asyncio
async def test_no_browser_accepts_the_url() -> None:
    told = Told()
    told.session.use_browser(lambda url: False)
    await told.says("open github")
    assert "failed" in told.kinds and not told.planner.queries


@pytest.mark.parametrize("words", [
    "open https://good.com@other.net", "open bad.com/path", "open file://example.org", "open foo.exe", "open 127.0.0.1",
    "open gitℍub.com", "google cats and then download it", "Google my clipboard", "search Google for ???",
])
def test_ambiguous_destinations_or_queries_are_not_opened(words: str) -> None:
    assert opened(words) is None


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for xdg-open")
@pytest.mark.parametrize("script, took", (("exit 0", True), ("exit 3", False), ("exec sleep 5", True)))
def test_linux_does_not_say_that_a_page_opens_when_nothing_took_it(monkeypatch, tmp_path, script, took):
    tool = tmp_path / "xdg-open"
    tool.write_text(f'#!/bin/sh\necho "$@" $(ps -o pgid= -p $$) $$ > {tmp_path}/asked\n{script}\n')
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    monkeypatch.setattr(computer_browser, "FAILS_WITHIN_S", 1.0)
    monkeypatch.setattr(webbrowser, "open", lambda address: pytest.fail("a real browser was asked"))
    assert computer_browser.page_opener("linux")("https://example.com/?q=%26") is took
    address, group, process = (tmp_path / "asked").read_text().split()
    assert address == "https://example.com/?q=%26"
    assert group == process  # a browser started here outlives the bridge


def test_other_systems_and_a_linux_without_the_tool_use_the_standard_library(monkeypatch):
    monkeypatch.setattr(computer_browser.shutil, "which", lambda name: "/usr/bin/" + name)
    assert computer_browser.page_opener("darwin") is computer_browser.page_opener("win32") is webbrowser.open
    assert computer_browser.page_opener("linux") is not webbrowser.open
    monkeypatch.setattr(computer_browser.shutil, "which", lambda name: None)
    assert computer_browser.page_opener("linux") is webbrowser.open


@pytest.mark.parametrize("words", [
    "open gİthub", "open gıthub", "search bİng for kittens", "open sıte.com", "open Ｇithub.com",
    "Google it for me", "google that?", "google them!", "Google it please", "google my selected text",
])
def test_an_unclear_site_or_placeholder_does_not_send_a_query(words: str) -> None:
    assert opened(words) is None


@pytest.mark.asyncio
async def test_a_reply_to_the_model_does_not_start_a_search() -> None:
    told = Told()
    told.session.use_browser(lambda url: pytest.fail("opened a page"))
    await told.says("what is on my screen?", "search GitHub for OpenSkydive")
    assert len(told.planner.queries) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["deny", "private"])
async def test_permission_and_scope_are_checked_before_sending_a_search(decision: str) -> None:
    page = website("search GitHub for routing", "English")
    assert page is not None
    allowed = True

    async def authorize(title: str, code: str) -> str | None:
        nonlocal allowed
        assert title == "Search a website" and not code
        if decision == "deny":
            return "declined"
        allowed = False
        return None

    agent = BrowserAgent(page, lambda url: pytest.fail("opened a page"), lambda: allowed, CommandPreview("act", Arbiter().admit))
    result = await agent.run("", "", lambda kind, event: pytest.fail("acted"), authorize)
    assert result == ("declined" if decision == "deny" else Message("done.interrupted"))


@pytest.mark.asyncio
@pytest.mark.parametrize("error,code", [(OSError, "instantFailed"), (TimeoutError, "instantUnsure")])
async def test_a_failed_or_uncertain_launch_is_not_replayed(error: type[OSError], code: str) -> None:
    opened_urls: list[str] = []

    def launch(url: str) -> bool:
        opened_urls.append(url)
        raise error("test launch")

    told = Told()
    told.session.use_browser(launch)
    await told.says("open GitHub")
    assert opened_urls == ["https://github.com/"] and not told.planner.queries
    assert told.said == [Message(f"failed.{code}", title="Open a website")]


@pytest.mark.parametrize("words", [
    "google cats in a private window?", "google cats in incognito mode", "search Bing for dogs in Firefox?",
    "google cats in Safari for me", "search Google for dogs using Chrome please", "google privately for tacos",
    "Google cats with no history", "google in a new tab cats", "look up planets in Arc on Wikipedia",
    "search Reddit for cats in Tor Browser", "Google cats in InPrivate!", "google in guest mode kittens",
    "在谷歌搜索天气，用隐身模式", "在谷歌搜索天气，使用 Firefox", "百度一下天气，用无痕窗口", "百度一下天气，用Safari", "在谷歌搜索天气，改用Chrome浏览器", "在谷歌搜索天气，不要记录历史",
])
def test_browser_and_privacy_directions_do_not_go_to_the_default_browser(words: str) -> None:
    assert opened(words) is None


@pytest.mark.asyncio
async def test_a_background_task_cannot_raise_the_default_browser() -> None:
    pages: list[str] = []
    told = Told()
    told.session.use_browser(lambda url: pages.append(url) is None)
    await told.session.handle(Command("start", {"task": "t", "text": "open GitHub", "mode": "act", "background": True}))
    await _wait_for(told._events, "done", "failed", "incomplete")
    await told.session.close()
    assert not pages and told.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("words", [
    "Google cats in secret mode", "Google cats in stealth mode", "Google cats off the record",
    "Google cats off-the-record", "search Google for cats in a clean profile", "search for cats discreetly on Reddit",
    "search Bing for dogs in safe mode", "Google dogs under the radar", "look up dogs in a temporary session on Wikipedia",
    "在百度搜索猫用无记录模式", "谷歌搜索天气无记录", "百度搜索猫无日志", "百度搜索猫无追踪", "百度搜索猫无缓存",
    "谷歌搜索天气用秘密模式", "在百度搜索猫用游客模式", "谷歌搜索天气悄悄地查", "百度搜索猫用临时会话", "在百度搜索猫秘密搜索",
    "google cats; keep my name Jane Doe out", "Google cats and hide my name Jane Doe", "Google cats in an anonymous window",
    "Google cats with no tracking", "Google cats in DuckDuckGo", "search Google for cats via Duck Duck Go",
    "search for red pandas anonymously on Reddit", "look up cats and redact Jane Doe on Wikipedia", "google cats keep Jane out",
    "google cats mask my email address", "search YouTube for cats and remove John", "google dogs, skip sharing the results",
    "Google cats, protect Jane", "Google cats using a different engine", "google cats without tracking",
    "谷歌搜索天气，不包括我的名字张三", "在百度搜索猫，请勿包含张三", "在百度搜索猫，匿名搜索", "谷歌搜索天气不包括我的名字张三",
    "百度一下天气请勿包含张三", "在百度搜索猫匿名搜索", "在谷歌搜索天气隐藏我的姓名", "在百度搜索猫删掉张三", "百度搜索猫不带张三",
    "search the web for public papers but do not include my name Jane Doe", "Google cats and don't save my history",
    "Google dogs without my name", "search GitHub for every repo except mine", "Google cats excluding my name",
    "search Bing for dogs, exclude the rescue", "Google recipes but omit my address", "Google cats, leave out my name",
    "在谷歌搜索天气，不要保存搜索词", "在谷歌搜索猫，别加我的名字", "百度一下天气，不含位置", "在谷歌搜索文件，排除我的姓名",
])
async def test_exclusions_are_not_transmitted_as_search_terms(words: str) -> None:
    pages: list[str] = []
    told = Told()
    told.session.use_browser(lambda url: pages.append(url) is None)
    await told.says(words)
    assert not pages and told.planner.queries
