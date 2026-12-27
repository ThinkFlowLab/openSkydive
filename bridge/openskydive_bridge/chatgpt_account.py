"""Signs a person in to ChatGPT so that their plan can pay for a task: one request on stdin, the answer on stdout.

The app starts it for one request and keeps what it gets. OpenAI's pages for open-source apps that run locally, read
2026-12-26: https://developers.openai.com/siwc/token-sharing-open-source
"""

import base64
import contextlib
import hashlib
import json
import math
import queue
import re
import secrets
import ssl
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import certifi  # comes with httpx; the bundled Python has no certificates of its own
import httpx
import jwt
from socksio.exceptions import SOCKSError  # comes with httpx[socks], which lets it through as it is

from .messages import Message, with_says
from .model_proxy import direct, proxy_of
from .windows_certificates import windows_certificates

ISSUER = "https://auth.openai.com"
AUTHORIZE = "https://auth.openai.com/api/accounts/authorize"
TOKEN = "https://auth.openai.com/api/accounts/oauth/token"
REVOKE = "https://auth.openai.com/api/accounts/oauth/revoke"
JWKS = "https://auth.openai.com/.well-known/jwks.json"
RESOURCE = "https://api.openai.com/v1"
MODELS = "https://api.openai.com/v1/models"
# Everybody's first sign-in starts with this ID; OpenAI answers with one of the person's own, used from then on.
FIRST_CLIENT = "dynamic_agent_client"
AGENT_NAME = "openSkydive"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
CALLBACK_PATH = "/auth/callback"
SIGN_IN_S = 600.0  # OpenAI asks for at least 10 minutes
HTTP_S = 30.0
CONNECT_S = 10.0  # for each address of OpenAI: the app ends a helper after 120 s, and a renewal that is cut off can lose the sign-in
QUIET_S = 5.0  # a browser opens connections ahead and may send nothing on them
LEEWAY_S = 5.0
SIGN_OUT_WAITS_S = (0.0, 1.0, 2.0)
# The refresh token can no longer be used. Any other trouble may pass, and keeps the sign-in.
ENDED = frozenset({"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
                   "refresh_token_invalidated", "refresh_token_reused"})
_LOST = (httpx.HTTPError, SOCKSError)
_CODE = re.compile(r"[a-z0-9_]{1,60}")
_CLAIMS = ("iss", "aud", "sub", "iat", "exp", "nonce")
_PAGE = b"<!doctype html><meta charset=utf-8><title>openSkydive</title><p>You can close this window and return to openSkydive."


class SignInFailed(Exception):
    """Why the request came to nothing, in words for the person; ``ended``: only a new sign-in helps."""

    def __init__(self, why: Message, ended: bool):
        super().__init__(why)
        self.why = why
        self.ended = ended


@dataclass(frozen=True)
class SignIn:
    host_id: str  # this computer's, chosen by the app
    client_id: str | None  # None before the first sign-in
    email: str | None
    subject: str | None  # the account that is to sign in; None for any
    consent: bool  # ask about plan use again


@dataclass(frozen=True)
class Attempt:
    url: str
    redirect_uri: str
    client_id: str | None
    state: str
    nonce: str
    verifier: str


@dataclass(frozen=True)
class Accepted:
    code: str
    client_id: str


@dataclass(frozen=True)
class Account:
    client_id: str
    subject: str
    email: str | None


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: int  # Unix seconds
    not_before: int  # when OpenAI allows a renewal; 0 when it does not say
    plan: bool | None  # whether plan use is granted; None when OpenAI does not say


def _unchecked() -> SignInFailed:
    return SignInFailed(Message("chatgpt.unchecked"), False)


def _refused(code: str) -> SignInFailed:
    return SignInFailed(Message("chatgpt.refused", code=code), False)


def _unreached() -> SignInFailed:
    return SignInFailed(Message("chatgpt.unreached"), False)


def begin(asked: SignIn, redirect_uri: str) -> Attempt:
    state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = {"client_id": asked.client_id or FIRST_CLIENT, "ext_agent_host_id": asked.host_id, "response_type": "code",
             "redirect_uri": redirect_uri, "scope": SCOPES, "resource": RESOURCE, "state": state, "nonce": nonce,
             "code_challenge_method": "S256", "code_challenge": challenge}
    if asked.client_id is None:
        query["agent_name_hint"] = AGENT_NAME
    if asked.email:
        query["login_hint"] = asked.email
    if asked.consent:
        query["prompt"] = "consent"
    return Attempt(f"{AUTHORIZE}?{urlencode(query, quote_via=quote)}", redirect_uri, asked.client_id, state, nonce, verifier)


def accepted(attempt: Attempt, query: Mapping[str, str]) -> Accepted | None:
    """What the browser brought back; None when it is not about this attempt."""
    if not secrets.compare_digest(query.get("state", "").encode(), attempt.state.encode()):
        return None
    if query.get("iss", ISSUER) != ISSUER:
        raise _unchecked()
    if query.get("error") == "access_denied":
        raise SignInFailed(Message("chatgpt.denied"), False)
    if "error" in query:
        raise _refused(named(query["error"], "error"))
    client_id = query.get("client_id", attempt.client_id)
    if client_id in (None, FIRST_CLIENT) or attempt.client_id not in (None, client_id) or not query.get("code"):
        raise _unchecked()
    return Accepted(query["code"], client_id)


class _Listener(ThreadingTCPServer):
    """Waits on this computer for the browser to come back. Not an HTTPServer: that one lets another program on Windows
    listen at the same port."""

    daemon_threads = True
    attempt: Attempt

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Callback)
        self.came: queue.SimpleQueue[Accepted | SignInFailed] = queue.SimpleQueue()

    def wait(self, seconds: float) -> Accepted:
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}).start()
        try:
            came = self.came.get(timeout=seconds)
        except queue.Empty:
            raise SignInFailed(Message("chatgpt.late"), False) from None
        finally:
            self.shutdown()
        if isinstance(came, SignInFailed):
            raise came
        return came


class _Callback(BaseHTTPRequestHandler):
    server: _Listener
    timeout = QUIET_S

    def log_message(self, *_: object) -> None:
        """Nothing: the address has the sign-in's code."""

    def do_GET(self) -> None:
        address = urlsplit(self.path)
        if address.path != CALLBACK_PATH:
            return self._show(404, b"")
        try:
            came: Accepted | SignInFailed | None = accepted(self.server.attempt, dict(parse_qsl(address.query)))
        except SignInFailed as failed:
            came = failed
        if came is None:
            return self._show(400, b"")
        self._show(200, _PAGE)
        self.server.came.put(came)

    def _show(self, status: int, page: bytes) -> None:
        with contextlib.suppress(OSError):  # the browser may have gone already, and what it brought still counts
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)


def named(code: object, otherwise: str) -> str:
    """OpenAI's code when it looks like one: any other text may name the account."""
    return code if isinstance(code, str) and _CODE.fullmatch(code) else otherwise


def _json(answer: httpx.Response) -> dict[str, object]:
    try:
        body = answer.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _asked(http: httpx.Client, request: httpx.Request) -> dict[str, object]:
    try:
        answer = http.send(request)
    except _LOST:
        raise _unreached() from None
    if answer.status_code == 200:
        return _json(answer)
    error = _json(answer).get("error")
    code = error.get("code") if isinstance(error, dict) else error  # OAuth's shape or the API's: OpenAI's pages do not say
    raise _refused(named(code, f"http_{answer.status_code}"))


def _tokens(given: Mapping[str, object], now: float) -> Tokens:
    match given:
        case {"access_token": str(access), "refresh_token": str(refresh), "expires_in": int(seconds)} if access and refresh:
            earliest = given.get("earliest_refresh_at")  # OpenAI's pages do not say whether it is a whole number
            scope = given.get("scope")
            plan = PLAN_SCOPE in scope.split() if isinstance(scope, str) and scope else None
            return Tokens(access, refresh, int(now + seconds), math.ceil(earliest) if isinstance(earliest, int | float) else 0, plan)
    raise _unchecked()


def _account(id_token: object, client_id: str, nonce: str, keys: Mapping[str, object]) -> Account:
    try:
        key = jwt.PyJWKSet.from_dict(dict(keys))[jwt.get_unverified_header(str(id_token))["kid"]]
        claims = jwt.decode(str(id_token), key, algorithms=["RS256"], audience=client_id, issuer=ISSUER, leeway=LEEWAY_S,
                            options={"require": list(_CLAIMS)})
    except (jwt.PyJWTError, KeyError):
        raise _unchecked() from None
    if claims["nonce"] != nonce or not claims["sub"]:
        raise _unchecked()
    email = claims.get("email")
    return Account(client_id, claims["sub"], email if isinstance(email, str) else None)


def sign_in(asked: SignIn, http: httpx.Client, opened: Callable[[str], None]) -> tuple[Account, Tokens]:
    with _Listener() as listener:
        attempt = listener.attempt = begin(asked, f"http://127.0.0.1:{listener.server_address[1]}{CALLBACK_PATH}")
        opened(attempt.url)
        came = listener.wait(SIGN_IN_S)
    keys = _asked(http, http.build_request("GET", JWKS))  # before the code is used up
    given = _asked(http, http.build_request("POST", TOKEN, data={
        "grant_type": "authorization_code", "client_id": came.client_id, "code": came.code,
        "code_verifier": attempt.verifier, "redirect_uri": attempt.redirect_uri, "resource": RESOURCE}))
    tokens = _tokens(given, time.time())
    try:
        return _expected(_account(given.get("id_token"), came.client_id, attempt.nonce, keys), asked.subject), tokens
    except SignInFailed:
        sign_out(http, came.client_id, tokens.refresh_token, (0.0,))  # nobody keeps this sign-in
        raise


def _expected(account: Account, subject: str | None) -> Account:
    if subject not in (None, account.subject):
        raise SignInFailed(Message("chatgpt.otherAccount"), False)
    return account


def renew(http: httpx.Client, client_id: str, refresh_token: str) -> Tokens:
    try:
        return _tokens(_asked(http, http.build_request("POST", TOKEN, data={
            "grant_type": "refresh_token", "client_id": client_id, "refresh_token": refresh_token, "resource": RESOURCE})), time.time())
    except SignInFailed as failed:
        if failed.why.values.get("code") in ENDED:
            raise SignInFailed(Message("chatgpt.signInAgain"), True) from None
        raise


def sign_out(http: httpx.Client, client_id: str, refresh_token: str, waits: tuple[float, ...]) -> bool:
    """Whether OpenAI confirmed that the sign-in is over."""
    for wait in waits:
        time.sleep(wait)
        try:
            status = http.post(REVOKE, data={"token": refresh_token, "token_type_hint": "refresh_token", "client_id": client_id}).status_code
        except _LOST:
            continue
        if status < 500:
            return status == 200
    return False


def models(http: httpx.Client, access_token: str) -> list[dict[str, str]]:
    """The models this account may use, in OpenAI's order."""
    listed = _asked(http, http.build_request("GET", MODELS, headers={"Authorization": f"Bearer {access_token}"})).get("models")
    found = []
    for model in listed if isinstance(listed, list) else []:
        match model:
            case {"slug": str(slug), "visibility": "list"}:
                found.append({"id": slug, "name": str(model.get("display_name") or slug)})
    return found


def _answer(request: object, http: httpx.Client, opened: Callable[[str], None]) -> dict[str, object]:
    match request:
        case {"do": "sign_in", "host_id": str(host), "client_id": str() | None as client, "email": str() | None as email,
              "subject": str() | None as subject, "consent": bool(consent)}:
            account, tokens = sign_in(SignIn(host, client, email, subject, consent), http, opened)
            return {"account": asdict(account), "tokens": asdict(tokens)}
        case {"do": "renew", "client_id": str(client), "refresh_token": str(refresh)}:
            return {"tokens": asdict(renew(http, client, refresh))}
        case {"do": "sign_out", "client_id": str(client), "refresh_token": str(refresh)}:
            return {"revoked": sign_out(http, client, refresh, SIGN_OUT_WAITS_S)}
        case {"do": "models", "access_token": str(access)}:
            return {"models": models(http, access)}
    raise ValueError("not a request")


def run(line: str, connect: Callable[[], httpx.Client], tell: Callable[[str], None]) -> None:
    """Answers one request. The last line told says what came of it, also of a failure."""
    try:
        with connect() as http:
            answer = _answer(json.loads(line), http, lambda url: tell(json.dumps({"open": url})))
    except SignInFailed as failed:
        answer = with_says({"problem": failed.why, "sign_in_again": failed.ended}, str)
    tell(json.dumps(answer))


def client(address: str) -> httpx.Client:
    """The connection to OpenAI: through the proxy that the task's model is reached through, trusting what this computer trusts."""
    trusted = ssl.create_default_context()
    trusted.load_verify_locations(certifi.where())
    # ponytail: one proxy choice for both of OpenAI's hosts; choose per host if someone's proxy leaves out only one of them.
    try:
        return httpx.Client(proxy=None if direct(address) else proxy_of(address), trust_env=False, follow_redirects=False,
                            timeout=httpx.Timeout(HTTP_S, connect=CONNECT_S), verify=trusted)
    except (ValueError, httpx.InvalidURL):  # a kind of proxy httpx has no way for
        raise _unreached() from None


@windows_certificates()
def main() -> int:
    run(sys.stdin.buffer.readline().decode("utf-8"), lambda: client(ISSUER), lambda line: print(line, flush=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
