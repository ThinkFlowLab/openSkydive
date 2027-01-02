"""Websites by name or address, and a search on one of them, in the default browser."""

import re
from dataclasses import dataclass
from urllib.parse import quote_plus

from ..messages import Message
from .answers import Reply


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
# A site or address in quotes, as a typed or pasted one often is, opens as it does without them: open "example.com".
_QUOTE = "[\"'“‘「『]"
_UNQUOTE = "[\"'”’」』]"
_ADDRESS = rf"(?!{_APPS}/?{_UNQUOTE}?$)(?:{_LABEL}\.)+(?:{'|'.join(ENDINGS)})"

# A second wish, something on the screen or a browser by name: the agent hears the whole sentence.
_VERB = ("open|play|click|press|tap|send|call|text|forward|notify|copy|paste|download|save|email|write|type|tell|show|give|read|find|make|create|add|buy|order|book|post|share|print|"
         "summari[sz]e|list|compare|pick|select|choose|check|look|search|google|go|watch|message|reply|draft|translate|delete|start|turn|take|scroll|close|put|use")
_MORE = "|".join((
    r"\b(?:but|do not|don't|never|not|without|except|instead|rather|apart from|other than)\b",
    "不要|别|不含|不能|除外|除了|排除|去掉|禁止|省略|略去|略过|移除|忽略|跳过|省去|而非|舍去|撇开|免去|取代|替换|改成|改为|换成",
    r"\bthen\b",
    r"\b(?:first|top) (?:one|result|video|link|hit|item)\b", r"\b(?:this|these|selected|selection|clipboard|copied|on (?:the|my) screen)\b",
    "然后|接着|随后|并|再|第[一二三1-3][个条]|这|那[个首些]|选中|剪贴板|屏幕",
))
_DIRECTION = re.compile(
    rf"\b(?:{_VERB}|please|also|ping|mail|dm|contact|fax|invite|alert|deliver|submit|pay|transfer|dispatch)\b|"
    r"剪贴簿|螢幕|开啟|点选|儲存|搜尋|查詢|遮蔽|快取|屏幕|查询|启用|开启|储存|剪贴板|清除|清空|推送|"
    r"请|给|告诉|告知|通知|联系|联络|分享|转发|转达|发送|传送|发信|打电话|提醒|回复|打开|播放|点击|复制|下载|保存|总结|翻译|购买|下单|付款|转账|搜索|查找|"
    r"[,;。、]|[.!?]\s|\b(?:my|our|me|no|tracking|history|privacy|"
    r"(?:exclud|omit|leav|avoid|skip|ignor|hid|keep|remov|redact|mask|protect|strip|filter|replac|substitut|disregard|conceal|eras|censor)\w*|"
    r"incognito|inprivate|private(?:ly)?|guest|anonym\w*|confidential\w*|discreet\w*|secret\w*|stealth\w*|"
    r"off[ -]the[ -]record|under the radar|tab|window|engine|mode|profile|session|using|via|browser|"
    r"chrome|chromium|safari|firefox|edge|brave|opera|vivaldi|arc|tor|duck ?duck ?go|startpage|ecosia|yandex|perplexity)\b|"
    r"不|勿|匿名|隐藏|隐去|视窗|删|去除|屏蔽|过滤|脱敏|保密|我的|跟踪|追踪|窗口|改用|换用|模式|会话|游客|悄悄|秘密|"
    r"隐身|无痕|记录|日志|缓存|私密|隐私|浏览器|新标签|历史|访客",
    re.IGNORECASE | re.ASCII,
)


def _named(names: list[str]) -> str:
    return "(?a:" + "|".join(re.escape(name).replace(r"\ ", " ?") for name in names) + ")"


_SITE = _named([name for site in SITES for name in site.names])
_SEARCHED = _named([name for site in SITES if site.search for name in site.names] + WEB)
_ANOTHER_SITE = re.compile(rf"\b(?:on|in|at) +{_SEARCHED}\b|(?:在|用|去|上)\s*{_SEARCHED}", re.IGNORECASE)
_JOIN = re.compile(r"\b(?:and|or)\b|\s&|&\s", re.IGNORECASE)
_PAIR = re.compile(r"[\w'-]+ (?:and|&) [\w'-]+", re.IGNORECASE)
_FIND = "(?:搜索|搜(?!索)|查找|查(?!找))(?:一下)?"


def _host(way: int) -> str:
    return rf"(?:https?://)?(?P<host{way}>{_ADDRESS})/?"


def _query(way: int) -> str:
    return rf"(?P<query{way}>\S(?:.*\S)?)"


def _wish(*ways: str) -> re.Pattern[str]:
    """A pattern for the whole sentence, said in one of these ways and with nothing more to do in it."""
    return re.compile(rf"(?!.*(?:{_MORE}))(?:{'|'.join(ways)})", re.IGNORECASE)


def _group(heard: re.Match[str], name: str) -> str:
    """Return the first participating capture with the given stem."""
    return next((value for key, value in heard.groupdict().items() if value and key.rstrip("0123456789") == name), "")


def _site(heard: re.Match[str]) -> Site:
    return _BY_NAME[_group(heard, "site").casefold().replace(" ", "")]


_OPEN = _wish(rf"(?:open(?: up)?|go to|visit) (?P<quote1>{_QUOTE})?(?:(?:the )?(?P<site1>{_SITE})(?: (?:website|site|home ?page))?|{_host(1)})(?(quote1){_UNQUOTE})",
              rf"(?:打开|访问|进入|去|上)(?:一下)?\s*(?P<quote2>{_QUOTE})?(?:(?P<site2>{_SITE})\s*(?:网站?|官网|首页|主页)?|{_host(2)})(?(quote2){_UNQUOTE})")
_SEARCH = _wish(rf"(?:search|look) (?:on )?(?P<site1>{_SEARCHED}) for {_query(1)}",
              rf"(?:search for|look up) {_query(2)} (?:on (?P<site2>{_SEARCHED})|(?P<site6>online))",
              rf"(?:在|用|去|上|打开)\s*(?P<site4>{_SEARCHED})\s*(?:上|里|中)?\s*{_FIND}\s*{_query(4)}",
              rf"(?P<site5>百度|谷歌)(?:一下|搜索|搜一下)\s*(?!引擎|框|栏|结果|记录|历史){_query(5)}")

@dataclass(frozen=True)
class Page:
    address: str
    title: Message
    result: Message
    chinese: bool


# Compare instruction characters in either script, even in installations without the voice extras.
_INSTRUCTIONS = str.maketrans(
    "個爲買會傳關擊刪別單歷發後復並開錄總換無條標瀏遊濾點電祕籤結給絡緩聯脫視覽記訪訴譯話請賬購貼蹤轉載達過這選隨隱為紀帳併複繫捨覆製誌著",
    "个为买会传关击删别单历发后复并开录总换无条标浏游滤点电秘签结给络缓联脱视览记访诉译话请账购贴踪转载达过这选随隐为记账并复系舍复制志着",
)
_EXTRA_REQUEST = re.compile(_MORE, re.IGNORECASE)


def _search_words(heard: re.Match[str]) -> str | None:
    query = re.sub(r" for me$", "", _group(heard, "query").rstrip("?!"), flags=re.IGNORECASE)
    compared = re.sub(r"(?<=[一-鿿])\s+(?=[一-鿿])", "", query.translate(_INSTRUCTIONS))
    if _DIRECTION.search(compared) or _EXTRA_REQUEST.search(compared):
        return None
    if not query.strip() or query.casefold() in {"it", "that", "those", "them", "him", "her"}:
        return None
    if _ANOTHER_SITE.search(query) or (_JOIN.search(query) and not _PAIR.fullmatch(query)):
        return None
    return query


def destination(sentence: str, original: str, chinese: bool) -> Page | None:
    if heard := _OPEN.fullmatch(sentence):
        host = _group(heard, "host").casefold()
        if host and (not host.isascii() or host not in original.lower()):
            return None
        address, name = (f"https://{host}/", host) if host else (_site(heard).home, _site(heard).title)
        title = Reply(Message("step.openSite"), "打开网站")
        result = Reply(Message("done.siteOpened", page=name), f"正在浏览器中打开 {name}。")
    elif heard := _SEARCH.fullmatch(sentence):
        site = _site(heard)
        query = _search_words(heard)
        if query is None:
            return None
        address = site.search + quote_plus(query)
        title = Reply(Message("step.searchSite"), "搜索网站")
        result = Reply(Message("done.siteSearched", site=site.title), f"正在浏览器中搜索 {site.title}。")
    else:
        return None
    return Page(address, title.spoken(chinese), result.spoken(chinese), chinese)
