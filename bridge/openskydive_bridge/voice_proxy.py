"""Which proxy a cloud voice connects through."""

from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from .model_config import on_this_computer

WINDOWS_SOCKS = "socks://"


def proxy_for(url: str) -> str | bool | None:
    """None: no proxy. True: websockets' own choice, which refuses the form that Windows gives its SOCKS setting in."""
    if on_this_computer(url):
        return None
    socks = getproxies().get("socks", "")
    if not socks.startswith(WINDOWS_SOCKS) or proxy_bypass(urlsplit(url).netloc):
        return True
    return "socks5h://" + socks.removeprefix(WINDOWS_SOCKS)
