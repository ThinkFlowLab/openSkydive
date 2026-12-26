"""Which proxy the task's model is reached through."""

import re
from typing import Callable, Protocol
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from .model_config import on_this_computer


class ProxyChoice(Protocol):
    """openJiuwen's UrlUtils."""

    get_proxy_url: Callable[[str], str | None]
    get_global_proxy_url: Callable[[str], str | None]


TAKEN_OUT = "http://127.0.0.1:9"  # never used: real_agent._reach takes it out


def give_to(urls: ProxyChoice) -> None:
    """openJiuwen reads proxies in the environment only. Without one from here, httpx reads the settings itself and takes
    neither the system's SOCKS proxy nor its exceptions."""
    in_environment = urls.get_proxy_url

    def choose(address: str) -> str | None:
        proxy = _for_httpx(in_environment(address)) or proxy_of(address)
        # A client cannot be made with a SOCKS4 proxy, also where it is not to be used.
        return TAKEN_OUT if proxy and proxy.startswith("socks4") and direct(address) else proxy

    urls.get_global_proxy_url = choose


def direct(address: str) -> bool:
    """Whether no proxy is used: a server on this computer, or one the computer's settings leave out."""
    parts = urlsplit(address)
    # macOS compares an exception such as *.local with the port still on.
    return on_this_computer(address) or any(proxy_bypass(host) for host in (parts.netloc, parts.hostname or ""))


def proxy_of(address: str) -> str | None:
    """The proxy set for such an address. Where one takes HTTPS too, that is used before SOCKS."""
    proxies = getproxies()
    found = proxies.get(urlsplit(address).scheme) or proxies.get("all")
    socks = proxies.get("socks")
    # Python gives Windows' SOCKS setting as socks4:// for each scheme too.
    if socks and (found is None or found.startswith("socks4://")):
        found = "socks5h://" + socks.rpartition("://")[2]
    return _for_httpx(found)


def _for_httpx(proxy: str | None) -> str | None:
    """The address in a form httpx takes: with a scheme, and socks:// (GNOME's form) as SOCKS5."""
    if not proxy or "://" in proxy:
        return re.sub(r"^socks://", "socks5h://", proxy) if proxy else None
    return "http://" + proxy


def socks_of(address: str) -> str | None:
    """``proxy_of``, where it is a SOCKS one that is to be used."""
    found = None if direct(address) else proxy_of(address)
    return found if found and found.startswith("socks") else None
