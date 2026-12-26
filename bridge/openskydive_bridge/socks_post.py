"""One request through a SOCKS proxy, for the model check (doctor.py): urllib cannot take such a proxy."""

from urllib.request import Request

import httpx


def post(request: Request, proxy: str, timeout: float, follow_redirects: bool) -> httpx.Response:
    try:
        return httpx.post(request.full_url, content=request.data, headers=dict(request.header_items()), proxy=proxy,
                          timeout=timeout, follow_redirects=follow_redirects)
    except (httpx.TransportError, httpx.InvalidURL, ValueError) as error:  # ValueError: a kind of proxy httpx has no way for
        raise OSError(str(error)) from error
