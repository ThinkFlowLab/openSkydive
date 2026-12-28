"""The page in the browser: back, forward, again, and finding something."""

from .shortcut import CHROMIUM, OPERA, Shortcut, by_system, ctrl_or_cmd, sentence

COMMANDS = (
    Shortcut(
        "go_back",
        sentence(r"(?:go )?back(?: (?:a|one) page)?", r"后退|返回上一页|回到上一页"),
        by_system("cmd+[", "alt+left"),
        step="goBack", step_zh="返回上一页", done="goBack", done_zh="已返回上一页。",
        retitles=True,
    ),
    Shortcut(
        "go_forward",
        sentence(r"go forward(?: (?:a|one) page)?|forward (?:a|one) page", r"前进|前进一页"),
        by_system("cmd+]", "alt+right"),
        step="goForward", step_zh="前进一页", done="goForward", done_zh="已前进一页。",
        retitles=True,
    ),
    Shortcut(
        "reload",
        sentence(r"(?:reload|refresh)(?: (?:the|this) (?:page|tab|site|website)| it)?", r"刷新(?:页面|网页|当前页面?|这个页面|一下)?|重新加载(?:页面|网页)?"),
        ctrl_or_cmd("r"),
        step="reload", step_zh="刷新页面", done="reload", done_zh="已刷新页面。",
    ),
    Shortcut(
        "home_page",
        sentence(r"(?:go to |open )?(?:the|my) browser(?:'s)? home ?page", r"(?:打开|回到|去)?浏览器(?:的)?主页"),
        by_system("cmd+shift+h", "alt+home"),
        step="homePage", step_zh="打开主页", done="homePage", done_zh="已打开主页。",
        retitles=True,
        only_in=CHROMIUM,
    ),
    Shortcut(
        "address_bar",
        sentence(r"(?:go to |focus |click )?(?:the )?(?:address|url) bar", r"(?:切?到|点击|选中)?地址栏"),
        ctrl_or_cmd("l"),
        step="addressBar", step_zh="切到地址栏", done="addressBar", done_zh="已切到地址栏。",
    ),
    Shortcut(
        "find_on_page",
        sentence(r"(?:find|search) (?:on|in) (?:the|this) page|open find", r"(?:在)?页(?:面)?内(?:查找|搜索)|在页面(?:中|里|上)(?:查找|搜索)"),
        ctrl_or_cmd("f"),
        keys_in=dict.fromkeys(OPERA, {"win32": "ctrl+f", "linux": "ctrl+f"}),  # Opera for Mac does nothing at Cmd+F
        step="findOnPage", step_zh="打开页内查找", done="findOnPage", done_zh="已打开页内查找。",
    ),
    Shortcut(
        "bookmark",
        sentence(r"bookmark (?:this|the|this page|the page|it)|bookmark(?: this)? (?:page|tab|site)", r"收藏(?:这个?|当前)?(?:页面?|网页)|把这页加入书签|(?:给这页)?添加书签"),
        ctrl_or_cmd("d"),
        step="bookmark", step_zh="收藏此页面", done="bookmark", done_zh="已收藏此页面。",
        may_mean_the_answer=True,
        only_in=CHROMIUM | {"safari", "safari浏览器", "safari technology preview", "firefox", "mozilla firefox"},  # Arc pins the tab with these keys
    ),
    Shortcut(
        "downloads",
        sentence(r"(?:show|open|go to) (?:the )?(?:browser(?:'s)? downloads|downloads page)", r"(?:打开|显示|查看)(?:浏览器(?:的)?下载(?:内容|记录)?|下载(?:页面?|记录))"),
        by_system("cmd+shift+j", "ctrl+j"),
        step="downloads", step_zh="显示下载内容", done="downloads", done_zh="已显示下载内容。",
        retitles=True,
        only_in=CHROMIUM,
    ),
    Shortcut(
        "history",
        sentence(r"(?:show|open|go to) (?:my |the )?(?:browser |browsing )?history", r"(?:打开|显示|查看)(?:浏览)?历史(?:记录)?"),
        by_system("cmd+y", "ctrl+h"),
        step="history", step_zh="显示历史记录", done="history", done_zh="已显示历史记录。",
        retitles=True,
        only_in=CHROMIUM,
    ),
)
