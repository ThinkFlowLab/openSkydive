"""Which proxy a cloud voice connects through."""

from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from .model_config import on_this_computer
from .model_proxy import proxy_url

WINDOWS_SOCKS = "socks://"


def proxy_for(url: str) -> str | bool | None:
    """None: no proxy. True: websockets' own choice, unless we need to handle Windows SOCKS or ALL_PROXY."""
    if on_this_computer(url):
        return None
    parts = urlsplit(url)
    proxies = getproxies()
    socks = proxies.get("socks", "")
    if proxies.get(parts.scheme):
        return True  # a dedicated WS(S) proxy wins even over Windows SOCKS
    if socks.startswith(WINDOWS_SOCKS):
        proxy = proxy_url(socks)
    elif socks or proxies.get("https") or (parts.scheme == "ws" and proxies.get("http")):
        return True
    else:
        proxy = proxy_url(proxies.get("all"))  # websockets ignores ALL_PROXY
    if not proxy:
        return True
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "wss" else 80)
    if proxy_bypass(f"{host}:{port}"):
        return True  # websockets checks this too
    return None if proxy_bypass(host) else proxy  # macOS matches some exceptions only without the port
