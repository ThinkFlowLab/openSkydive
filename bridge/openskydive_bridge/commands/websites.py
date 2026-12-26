"""Websites by name or address, and a search on one of them, in the default browser."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote_plus

from ..messages import Message
from .local import CannotDo, Computer, Local, Reply


@dataclass(frozen=True)
class Site:
    title: str
    names: tuple[str, ...]  # in lower case; a space in one may be left out
    home: str
    search: str = ""  # its address up to the words that are looked for


# Names that stand for a website. One that is often an installed app (Maps, Netflix, Notion) is for the agent.
SITES = (
    Site("YouTube", ("youtube", "you tube", "油管"), "https://www.youtube.com/", "https://www.youtube.com/results?search_query="),
    Site("GitHub", ("github", "git hub"), "https://github.com/", "https://github.com/search?q="),
    Site("Gmail", ("gmail", "google mail", "谷歌邮箱"), "https://mail.google.com/"),
    Site("Google Maps", ("google maps", "google map", "谷歌地图", "google 地图"), "https://www.google.com/maps", "https://www.google.com/maps/search/?api=1&query="),
    Site("Google Calendar", ("google calendar", "谷歌日历", "google 日历"), "https://calendar.google.com/"),
    Site("Google Drive", ("google drive", "谷歌云端硬盘"), "https://drive.google.com/"),
    Site("Google Docs", ("google docs", "谷歌文档"), "https://docs.google.com/document/"),
    Site("Google Sheets", ("google sheets", "谷歌表格"), "https://docs.google.com/spreadsheets/"),
    Site("Google Slides", ("google slides", "谷歌幻灯片"), "https://docs.google.com/presentation/"),
    Site("Google Translate", ("google translate", "谷歌翻译"), "https://translate.google.com/"),
    Site("Google", ("google", "谷歌"), "https://www.google.com/", "https://www.google.com/search?q="),
    Site("Bing", ("bing", "必应"), "https://www.bing.com/", "https://www.bing.com/search?q="),
    Site("Wikipedia", ("wikipedia",), "https://www.wikipedia.org/", "https://en.wikipedia.org/w/index.php?search="),
    Site("维基百科", ("维基百科", "维基"), "https://zh.wikipedia.org/", "https://zh.wikipedia.org/w/index.php?search="),
    Site("Reddit", ("reddit",), "https://www.reddit.com/", "https://www.reddit.com/search/?q="),
    Site("Amazon", ("amazon", "亚马逊"), "https://www.amazon.com/", "https://www.amazon.com/s?k="),
    Site("eBay", ("ebay",), "https://www.ebay.com/", "https://www.ebay.com/sch/i.html?_nkw="),
    Site("Stack Overflow", ("stack overflow",), "https://stackoverflow.com/", "https://stackoverflow.com/search?q="),
    Site("Hacker News", ("hacker news",), "https://news.ycombinator.com/"),
    Site("LinkedIn", ("linkedin", "领英"), "https://www.linkedin.com/"),
    Site("Facebook", ("facebook", "脸书"), "https://www.facebook.com/"),
    Site("Bilibili", ("bilibili", "b 站", "哔哩哔哩"), "https://www.bilibili.com/", "https://search.bilibili.com/all?keyword="),
    Site("知乎", ("知乎", "zhihu"), "https://www.zhihu.com/", "https://www.zhihu.com/search?type=content&q="),
    Site("百度", ("百度", "baidu"), "https://www.baidu.com/", "https://www.baidu.com/s?wd="),
    Site("微博", ("微博", "weibo"), "https://weibo.com/", "https://s.weibo.com/weibo?q="),
    Site("淘宝", ("淘宝", "taobao"), "https://www.taobao.com/", "https://s.taobao.com/search?q="),
    Site("京东", ("京东",), "https://www.jd.com/", "https://search.jd.com/Search?keyword="),
    Site("豆瓣", ("豆瓣", "douban"), "https://www.douban.com/", "https://www.douban.com/search?q="),
)
WEB = ["the web", "the internet", "online"]  # searched with Google
_BY_NAME = {name.replace(" ", ""): site for site in SITES for name in site.names}
_BY_NAME |= {name.replace(" ", ""): _BY_NAME["google"] for name in WEB}

# Endings of hosts that are not also endings of files: no .ai, .app, .md, .mov, .pl, .ps, .pt, .py, .rs, .sh or .zip.
ENDINGS = ("com net org edu gov io dev me tv eu asia biz online site shop store blog cloud tech wiki news xyz ar at au be br ca ch cn cz de dk es fi fr gr "
           "hk hu id ie il in it jp kr mx my nl no nz ph ru se sg tr tw ua uk us vn za").split()
_APPS = r"(?:paint\.net|battle\.net|draw\.io)"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ADDRESS = rf"(?!{_APPS}/?$)(?:{_LABEL}\.)+(?:{'|'.join(ENDINGS)})"

# A second wish, something on the screen or a browser by name: the agent hears the whole sentence.
_VERB = ("open|play|click|press|tap|send|copy|paste|download|save|email|write|type|tell|show|give|read|find|make|create|add|buy|order|book|post|share|print|"
         "summari[sz]e|list|compare|pick|select|choose|check|look|search|google|go|watch|message|reply|draft|translate|delete|start|turn|take|scroll|close|put|use")
_MORE = "|".join((
    r"\bthen\b", rf"(?:[,;.!?&]|\band\b)\s*(?:(?:also|please|just)\s+)*(?:{_VERB})\b",
    r"\b(?:first|top) (?:one|result|video|link|hit|item)\b", r"\b(?:this|these|selected|selection|clipboard|copied|on (?:the|my) screen)\b",
    r"\b(?:in|with|using) (?:google chrome|chrome|safari|firefox|(?:microsoft )?edge|brave|opera|vivaldi|incognito|(?:a|an) (?:new|private|incognito) (?:tab|window))$",
    "然后|接着|随后|并且|第[一二三1-3][个条]|这|那[个首些]|选中|剪贴板|屏幕", "(?:并|再|[,;。、])\\s*(?:打开|播放|点|发|复制|下载|保存|告诉|总结|翻译|买|放|看|把)",
))
_PRODUCTS = r"(?!(?:maps?|mail|docs|sheets|slides|drive|calendar|translate|photos|chrome|meet|earth|play|keep|forms|classroom|home|地图|日历)\b)"


def _named(names: list[str]) -> str:
    return "|".join(re.escape(name).replace(r"\ ", " ?") for name in sorted(names, key=len, reverse=True))


_SITE = _named([name for site in SITES for name in site.names])
_SEARCHED = _named([name for site in SITES if site.search for name in site.names] + WEB)
_FIND = "(?:搜索|搜(?!索)|查找|查(?!找))(?:一下)?"


def _host(way: int) -> str:
    return rf"(?:https?://)?(?P<host{way}>{_ADDRESS})/?"


def _query(way: int) -> str:
    return rf"(?!(?:it|that|those|them|him|her)$)(?P<query{way}>\S(?:.*\S)?)"


def _wish(*ways: str) -> re.Pattern[str]:
    """A pattern for the whole sentence, said in one of these ways and with nothing more to do in it."""
    return re.compile(rf"(?!.*(?:{_MORE}))(?:{'|'.join(ways)})")


def _group(heard: re.Match[str], name: str) -> str:
    """What the group was in the way the sentence was said; "" when it was not in it."""
    return next((value for key, value in heard.groupdict().items() if value and key.rstrip("0123456789") == name), "")


def _site(heard: re.Match[str]) -> Site:
    return _BY_NAME[_group(heard, "site").replace(" ", "")]


def _opens(page: Callable[[re.Match[str]], tuple[str, Reply]]) -> Callable[[re.Match[str], Computer], Reply]:
    def do(heard: re.Match[str], computer: Computer) -> Reply:
        address, reply = page(heard)
        if not computer.open_page(address):
            raise CannotDo("no browser took the page")
        return reply
    return do


def _home(heard: re.Match[str]) -> tuple[str, Reply]:
    host = _group(heard, "host")
    address, title = (f"https://{host}/", host) if host else ((site := _site(heard)).home, site.title)
    return address, Reply(Message("done.siteOpened", page=title), f"正在浏览器中打开 {title}。")


def _search(heard: re.Match[str]) -> tuple[str, Reply]:
    site = _site(heard)
    return site.search + quote_plus(_group(heard, "query").removesuffix(" for me").rstrip("?!")), Reply(Message("done.siteSearched", site=site.title), f"正在浏览器中搜索 {site.title}。")


COMMANDS = (
    Local(
        "open_site",
        _wish(rf"(?:open(?: up)?|go to|visit) (?:(?:the )?(?P<site1>{_SITE})(?: (?:website|site|home ?page))?|{_host(1)})",
              rf"(?:打开|访问|进入|去|上)(?:一下)?\s*(?:(?P<site2>{_SITE})\s*(?:网站?|官网|首页|主页)?|{_host(2)})"),
        Reply(Message("step.openSite"), "打开网站"), _opens(_home), acts=True,
    ),
    Local(
        "search_site",
        _wish(rf"(?:search|look) (?:on )?(?P<site1>{_SEARCHED}) for {_query(1)}",
              rf"(?:search for|look up) {_query(2)} (?:on (?P<site2>{_SEARCHED})|(?P<site6>online))",
              rf"(?P<site3>google) {_PRODUCTS}{_query(3)}",
              rf"(?:在|用|去|上|打开)\s*(?P<site4>{_SEARCHED})\s*(?:上|里|中)?\s*{_FIND}\s*{_query(4)}",
              rf"(?P<site5>百度|谷歌)(?:一下|搜索|搜一下)\s*(?!引擎|框|栏|结果|记录|历史){_query(5)}"),
        Reply(Message("step.searchSite"), "搜索网站"), _opens(_search), acts=True,
    ),
)
