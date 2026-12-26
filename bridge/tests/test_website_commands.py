"""Opening a website and searching one: which address each sentence opens, and which sentences are for the agent."""

import sys
import webbrowser
from urllib.parse import parse_qs, urlsplit

import pytest
from tests.test_local_commands import FakeSound, computer, run

from openskydive_bridge import computer_browser
from openskydive_bridge.commands.local import CannotDo
from openskydive_bridge.commands.websites import SITES
from openskydive_bridge.instant import match_local


def opened(words: str) -> str | None:
    """The one address that these words open, or None when they are for the agent."""
    pages: list[str] = []
    if (found := match_local(words, None)) is None:
        return None
    command, heard, _ = found
    command.do(heard, computer(FakeSound(), pages))
    assert command.acts and len(pages) == 1
    return pages[0]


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
    assert match_local(words, None) is None


@pytest.mark.parametrize("words, host, query", (
    ("google best pizza in Rome", "www.google.com", "best pizza in rome"), ("Can you google cats?", "www.google.com", "cats"),
    ("google cats for me", "www.google.com", "cats"), ("google cats!", "www.google.com", "cats"),
    ("search the web for flights to Oslo", "www.google.com", "flights to oslo"), ("search for flights on the internet", "www.google.com", "flights"),
    ("search for flights online", "www.google.com", "flights"), ("search online for flights", "www.google.com", "flights"),
    ("search Google for salt & pepper", "www.google.com", "salt & pepper"), ("google rock and roll", "www.google.com", "rock and roll"),
    ("search YouTube for lofi beats", "www.youtube.com", "lofi beats"), ("search for lofi beats on YouTube", "www.youtube.com", "lofi beats"),
    ("look up Ada Lovelace on Wikipedia", "en.wikipedia.org", "ada lovelace"), ("search GitHub for c++ parser", "github.com", "c++ parser"),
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
    assert match_local(words, None) is None


def test_every_site_has_an_address_of_its_own_and_every_name_means_one_site():
    names = [name for site in SITES for name in site.names]
    assert len(names) == len(set(names))
    for site in SITES:
        assert site.home.startswith("https://") and (not site.search or site.search.startswith("https://") and site.search.endswith("="))
        for name in site.names:
            assert opened(f"open {name}") == site.home, name


@pytest.mark.asyncio
async def test_a_page_opens_in_act_mode_only_and_the_answer_names_it():
    pages: list[str] = []
    def with_pages(sound):
        return computer(sound, pages)
    assert await run("open YouTube", FakeSound(), mode="dry", computer_=with_pages) == ("Dry run: Open a website (nothing clicked or pressed).", [])
    assert pages == []
    assert await run("open YouTube", FakeSound(), computer_=with_pages) == ("Opening YouTube in your browser.", [])
    assert await run("在B站搜索猫", FakeSound(), computer_=with_pages) == ("正在浏览器中搜索 Bilibili。", [])
    assert await run("open example.com", FakeSound(), computer_=with_pages) == ("Opening example.com in your browser.", [])
    assert pages == ["https://www.youtube.com/", "https://search.bilibili.com/all?keyword=%E7%8C%AB", "https://example.com/"]


def test_a_computer_without_a_browser_opens_nothing_and_says_so():
    command, heard, _ = match_local("open YouTube", None)
    with pytest.raises(CannotDo):
        command.do(heard, computer(FakeSound(), None))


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
