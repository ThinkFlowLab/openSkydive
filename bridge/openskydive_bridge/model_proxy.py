"""Which proxy the task's model is reached through."""

from typing import Callable, Protocol
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from .model_config import on_this_computer


class ProxyChoice(Protocol):
    """openJiuwen's UrlUtils."""

    get_proxy_url: Callable[[str], str | None]
    get_global_proxy_url: Callable[[str], str | None]


def give_to(urls: ProxyChoice) -> None:
    """openJiuwen reads proxies in the environment only. An address reached directly gets one here as well: the client
    cannot be made with Windows' form of SOCKS, and what makes it (real_agent._reach) takes the proxy out again."""
    in_environment = urls.get_proxy_url
    urls.get_global_proxy_url = lambda url: in_environment(url) or proxy_of(url)


def direct(address: str) -> bool:
    """Whether no proxy is used: a server on this computer, or one the computer's settings leave out."""
    return on_this_computer(address) or bool(proxy_bypass(urlsplit(address).netloc))


def proxy_of(address: str) -> str | None:
    """The proxy set for such an address, as httpx takes it. Where one takes HTTPS too, that is used before SOCKS."""
    proxies = getproxies()
    found = proxies.get(urlsplit(address).scheme) or proxies.get("all")
    socks = proxies.get("socks")
    # Python gives Windows' SOCKS setting as socks4:// for each scheme too, which httpx refuses.
    if socks and (found is None or found.startswith("socks4://")):
        return "socks5h://" + socks.rpartition("://")[2]
    return found


def socks_of(address: str) -> str | None:
    """``proxy_of``, where it is a SOCKS one that is to be used."""
    found = None if direct(address) else proxy_of(address)
    return found if found and found.startswith("socks") else None
