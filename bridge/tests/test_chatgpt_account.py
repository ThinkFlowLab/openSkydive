"""Signing in to ChatGPT, as the app asks for it: one JSON line in, JSON lines out. OpenAI and the browser are stand-ins."""

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from ipaddress import ip_address
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import certifi
import httpx
import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from openskydive_bridge import chatgpt_account
from openskydive_bridge.chatgpt_account import SCOPES, client, run

from .test_windows_certificates import failure, windows_stores

HOST = "urn:uuid:7c1d3a54-1c8e-4a55-9a83-0c4a4d3a2f10"
ISSUED = "oaiapp_test"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
FIRST_SIGN_IN = {"do": "sign_in", "host_id": HOST, "client_id": None, "email": None, "subject": None, "consent": False}
LATER_SIGN_IN = {**FIRST_SIGN_IN, "client_id": ISSUED, "email": "ada@example.com", "subject": "user-1"}
RENEW = {"do": "renew", "client_id": ISSUED, "refresh_token": "refresh-old"}
SIGN_OUT = {"do": "sign_out", "client_id": ISSUED, "refresh_token": "refresh-old"}
MODELS = {"do": "models", "access_token": "access-1"}
Json = dict[str, object]


@dataclass
class FakeOpenAI:
    """OpenAI's token, key, sign-out and model addresses. ``nonce`` is what the browser's address asked for."""

    claims: Json = field(default_factory=dict)  # put over the right ones in the ID token
    key: object = KEY
    algorithm: str = "RS256"
    token_answers: list[httpx.Response] = field(default_factory=list)  # given before the usual answer
    sign_out_answers: list[httpx.Response] = field(default_factory=list)
    granted: Json = field(default_factory=dict)  # put over the usual token answer
    models: list[Json] = field(default_factory=list)
    nonce: str = ""
    forms: list[dict[str, str]] = field(default_factory=list)
    lost: bool = False
    keys_answer: httpx.Response | None = None  # in place of the keys

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.lost:
            raise httpx.ConnectError("no route", request=request)
        match request.url.host, request.url.path:
            case "auth.openai.com", "/api/accounts/oauth/token":
                self.forms.append(dict(parse_qsl(request.content.decode())))
                return self.token_answers.pop(0) if self.token_answers else httpx.Response(200, json=self._tokens())
            case "auth.openai.com", "/api/accounts/oauth/revoke":
                self.forms.append(dict(parse_qsl(request.content.decode())))
                return self.sign_out_answers.pop(0) if self.sign_out_answers else httpx.Response(200)
            case "auth.openai.com", "/.well-known/jwks.json" if self.keys_answer is not None:
                return self.keys_answer
            case "auth.openai.com", "/.well-known/jwks.json":
                public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
                return httpx.Response(200, json={"keys": [{**public, "kid": "k1", "use": "sig", "alg": "RS256"}]})
            case "api.openai.com", "/v1/models" if request.headers["authorization"] == "Bearer access-1":
                return httpx.Response(200, json={"models": self.models})
        return httpx.Response(404)

    def _tokens(self) -> Json:
        now = int(time.time())
        claims = {"iss": "https://auth.openai.com", "aud": ISSUED, "sub": "user-1", "email": "ada@example.com",
                  "iat": now, "exp": now + 3600, "nonce": self.nonce, **self.claims}
        signed = jwt.encode({name: value for name, value in claims.items() if value is not None},
                            None if self.algorithm == "none" else self.key, self.algorithm, headers={"kid": "k1"})
        return {"access_token": "access-1", "refresh_token": "refresh-1", "id_token": signed, "token_type": "Bearer",
                "expires_in": 3600, "scope": SCOPES, **self.granted}


@dataclass
class Browser:
    """The person's browser: it takes the address and goes back to the app with ``answers``, one after another."""

    openai: FakeOpenAI
    answers: list[Callable[[dict[str, str]], str | None]]
    asked: dict[str, str] = field(default_factory=dict)
    statuses: list[int] = field(default_factory=list)
    going: threading.Thread | None = None

    def open(self, address: str) -> None:
        self.asked = dict(parse_qsl(urlsplit(address).query))
        self.openai.nonce = self.asked["nonce"]
        self.going = threading.Thread(target=self._go_back, daemon=True)
        self.going.start()

    def _go_back(self) -> None:
        for answer in self.answers:
            if address := answer(self.asked):
                self.statuses.append(httpx.get(address, trust_env=False).status_code)


def allowed(**changed: str | None) -> Callable[[dict[str, str]], str | None]:
    def back(asked: dict[str, str]) -> str:
        given = {"code": "code-1", "state": asked["state"], "client_id": ISSUED, **changed}
        return str(httpx.URL(asked["redirect_uri"], params={name: value for name, value in given.items() if value is not None}))

    return back


def ask(request: Json, openai: FakeOpenAI, browser: Browser | None = None) -> list[Json]:
    said: list[Json] = []

    def tell(line: str) -> None:
        said.append(json.loads(line))
        if "open" in said[-1]:
            assert browser is not None
            browser.open(str(said[-1]["open"]))

    run(json.dumps(request), lambda: httpx.Client(transport=httpx.MockTransport(openai)), tell)
    if browser is not None and browser.going is not None:
        browser.going.join(5)
    return said


def sign_in(request: Json, openai: FakeOpenAI, *answers: Callable[[dict[str, str]], str | None]) -> tuple[Json, Browser]:
    browser = Browser(openai, list(answers))
    return ask(request, openai, browser)[-1], browser


def code_of(answer: Json) -> str:
    return answer["say"]["problem"]["code"]


def test_the_first_sign_in_registers_openskydive():
    before = int(time.time())
    answer, browser = sign_in(FIRST_SIGN_IN, FakeOpenAI(), allowed(iss="https://auth.openai.com"))
    asked = browser.asked
    assert (asked["client_id"], asked["agent_name_hint"], asked["ext_agent_host_id"]) == ("dynamic_agent_client", "openSkydive", HOST)
    assert set(asked["scope"].split()) == {"openid", "profile", "email", "offline_access", "resource.invoke", "chatgpt.tokens.use.direct"}
    assert (asked["response_type"], asked["code_challenge_method"], asked["resource"]) == ("code", "S256", "https://api.openai.com/v1")
    assert asked["redirect_uri"].startswith("http://127.0.0.1:") and asked["redirect_uri"].endswith("/auth/callback")
    assert "login_hint" not in asked and "prompt" not in asked
    assert answer["account"] == {"client_id": ISSUED, "email": "ada@example.com", "subject": "user-1"}
    tokens = answer["tokens"]
    assert (tokens["access_token"], tokens["refresh_token"], tokens["plan"], tokens["not_before"]) == ("access-1", "refresh-1", True, 0)
    assert before + 3600 <= tokens["expires_at"] <= int(time.time()) + 3600


def test_a_later_sign_in_uses_the_issued_id_and_no_name():
    answer, browser = sign_in({**LATER_SIGN_IN, "consent": True}, FakeOpenAI(), allowed(client_id=None))
    assert (browser.asked["client_id"], browser.asked["login_hint"], browser.asked["prompt"]) == (ISSUED, "ada@example.com", "consent")
    assert "agent_name_hint" not in browser.asked
    assert answer["account"]["client_id"] == ISSUED


def test_the_code_goes_with_the_verifier_of_this_attempt():
    openai = FakeOpenAI()
    _, browser = sign_in(FIRST_SIGN_IN, openai, allowed())
    form = openai.forms[0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert challenge == browser.asked["code_challenge"]
    assert {name: form[name] for name in ("grant_type", "client_id", "code", "redirect_uri", "resource")} == {
        "grant_type": "authorization_code", "client_id": ISSUED, "code": "code-1",
        "redirect_uri": browser.asked["redirect_uri"], "resource": "https://api.openai.com/v1"}


def test_every_attempt_has_secrets_of_its_own():
    first, second = (sign_in(FIRST_SIGN_IN, FakeOpenAI(), allowed())[1].asked for _ in range(2))
    assert all(first[name] != second[name] for name in ("state", "nonce", "code_challenge"))


def test_a_callback_with_another_state_is_ignored_and_the_right_one_still_counts():
    elsewhere = lambda asked: asked["redirect_uri"].replace("/auth/callback", "/favicon.ico")  # noqa: E731
    denied_by_a_stranger = allowed(state="guessed", code=None, error="access_denied")
    answer, browser = sign_in(FIRST_SIGN_IN, FakeOpenAI(), elsewhere, denied_by_a_stranger, allowed())
    assert browser.statuses == [404, 400, 200]
    assert answer["tokens"]["access_token"] == "access-1"


def test_a_connection_that_says_nothing_does_not_hold_up_the_sign_in():
    silent: list[socket.socket] = []

    def beside_a_silent_one(asked: dict[str, str]) -> str:
        silent.append(socket.create_connection(("127.0.0.1", urlsplit(asked["redirect_uri"]).port)))
        return allowed()(asked)

    began = time.monotonic()
    answer, _ = sign_in(FIRST_SIGN_IN, FakeOpenAI(), beside_a_silent_one)
    assert "tokens" in answer and time.monotonic() - began < 3
    silent[0].close()


@pytest.mark.parametrize(("request_", "back"), [
    (FIRST_SIGN_IN, allowed(iss="https://elsewhere.example")),
    (FIRST_SIGN_IN, allowed(client_id=None)),
    (FIRST_SIGN_IN, allowed(client_id="dynamic_agent_client")),
    (FIRST_SIGN_IN, allowed(code=None)),
    (LATER_SIGN_IN, allowed(client_id="oaiapp_another")),
], ids=["another issuer", "no issued ID", "the ID everybody starts with", "no code", "another client ID"])
def test_a_callback_that_does_not_fit_is_refused_and_its_code_never_used(request_, back):
    openai = FakeOpenAI()
    answer, _ = sign_in(request_, openai, back)
    assert code_of(answer) == "chatgpt.unchecked" and openai.forms == []


@pytest.mark.parametrize(("error", "code"), [("access_denied", "chatgpt.denied"), ("server_error", "chatgpt.refused")])
def test_a_refusal_in_the_browser_ends_the_sign_in(error, code):
    openai = FakeOpenAI()
    answer, _ = sign_in(FIRST_SIGN_IN, openai, allowed(code=None, error=error))
    assert (code_of(answer), answer["sign_in_again"], openai.forms) == (code, False, [])


def test_nobody_finishing_the_sign_in_ends_it(monkeypatch):
    monkeypatch.setattr(chatgpt_account, "SIGN_IN_S", 0.2)
    answer, _ = sign_in(FIRST_SIGN_IN, FakeOpenAI())
    assert (code_of(answer), answer["sign_in_again"]) == ("chatgpt.late", False)


@pytest.mark.parametrize("wrong", [
    {"key": OTHER_KEY}, {"algorithm": "none"}, {"key": "a shared secret that is long enough!", "algorithm": "HS256"},
    {"claims": {"iss": "https://elsewhere.example"}}, {"claims": {"aud": "oaiapp_another"}},
    {"claims": {"exp": int(time.time()) - 60}}, {"claims": {"nonce": "another"}}, {"claims": {"nonce": None}},
    {"claims": {"sub": ""}}, *({"claims": {name: None}} for name in ("iss", "aud", "sub", "iat", "exp")), {"granted": {"id_token": None}}, {"granted": {"id_token": "not a token"}},
], ids=str)
def test_a_wrong_id_token_is_refused(wrong):
    answer, _ = sign_in(FIRST_SIGN_IN, FakeOpenAI(**wrong), allowed())
    assert code_of(answer) == "chatgpt.unchecked" and "tokens" not in answer


@pytest.mark.parametrize("wrong", [{"claims": {"nonce": "another"}}, {"claims": {"sub": "user-2"}}], ids=["not verified", "another account"])
def test_a_sign_in_that_nobody_keeps_is_ended_at_openai_too(wrong):
    openai = FakeOpenAI(**wrong, sign_out_answers=[httpx.Response(503)])
    sign_in(LATER_SIGN_IN, openai, allowed())
    [_, ended] = openai.forms  # tried once: the person is waiting for the reason
    assert ended == {"token": "refresh-1", "token_type_hint": "refresh_token", "client_id": ISSUED}


def test_a_code_is_not_used_while_openais_keys_cannot_be_read():
    openai = FakeOpenAI(keys_answer=httpx.Response(503))
    answer, _ = sign_in(FIRST_SIGN_IN, openai, allowed())
    assert code_of(answer) == "chatgpt.refused" and openai.forms == []


def test_a_clock_a_few_seconds_off_is_fine():
    assert "tokens" in sign_in(FIRST_SIGN_IN, FakeOpenAI(claims={"iat": int(time.time()) + 3}), allowed())[0]


def test_another_account_does_not_take_the_place_of_the_one_signed_in():
    answer, _ = sign_in(LATER_SIGN_IN, FakeOpenAI(claims={"sub": "user-2"}), allowed())
    assert (code_of(answer), answer["sign_in_again"]) == ("chatgpt.otherAccount", False) and "tokens" not in answer


@pytest.mark.parametrize("granted", [{"refresh_token": None}, {"refresh_token": ""}, {"access_token": ""}, {"access_token": 7}, {"expires_in": "soon"}], ids=str)
def test_an_answer_without_usable_tokens_is_refused(granted):
    assert code_of(sign_in(FIRST_SIGN_IN, FakeOpenAI(granted=granted), allowed())[0]) == "chatgpt.unchecked"


@pytest.mark.parametrize(("scope", "plan"), [("openid email offline_access", False), (None, None), ("", None), (7, None)], ids=str)
def test_whether_plan_use_is_granted_is_told_only_when_openai_says_so(scope, plan):
    assert sign_in(FIRST_SIGN_IN, FakeOpenAI(granted={"scope": scope}), allowed())[0]["tokens"]["plan"] is plan
    assert ask(RENEW, FakeOpenAI(granted={"scope": scope}))[0]["tokens"]["plan"] is plan


def test_a_browser_that_leaves_before_the_page_comes_does_not_lose_the_sign_in(monkeypatch):
    read, left, judge = threading.Event(), threading.Event(), chatgpt_account.accepted

    def accepted(*brought):
        read.set()
        assert left.wait(5)  # the page is sent to a browser that has gone, every time
        return judge(*brought)

    def leave(asked: dict[str, str]) -> None:
        back = urlsplit(allowed()(asked))
        read.clear(), left.clear()
        with socket.create_connection(("127.0.0.1", back.port)) as gone:
            gone.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # closes with a reset
            gone.sendall(f"GET {back.path}?{back.query} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            if sys.platform == "win32":  # Windows drops what a reset finds unread: no program can get it back
                assert read.wait(5)
        left.set()

    monkeypatch.setattr(chatgpt_account, "accepted", accepted)
    monkeypatch.setattr(chatgpt_account, "SIGN_IN_S", 2.0)
    assert all("tokens" in sign_in(FIRST_SIGN_IN, FakeOpenAI(), leave)[0] for _ in range(10))


@pytest.mark.parametrize(("given", "told"), [(1790032532, 1790032532), (1790032532.2, 1790032533), (None, 0), ("soon", 0)], ids=str)
def test_the_earliest_renewal_is_told_in_whole_seconds_and_never_too_early(given, told):
    [answer] = ask(RENEW, FakeOpenAI(granted={"earliest_refresh_at": given}))
    assert answer["tokens"]["not_before"] == told


def test_a_renewal_gives_both_new_tokens():
    openai = FakeOpenAI(granted={"access_token": "access-2", "refresh_token": "refresh-2", "earliest_refresh_at": 1790032532})
    [answer] = ask(RENEW, openai)
    assert openai.forms == [{"grant_type": "refresh_token", "client_id": ISSUED, "refresh_token": "refresh-old",
                             "resource": "https://api.openai.com/v1"}]
    tokens = answer["tokens"]
    assert (tokens["access_token"], tokens["refresh_token"], tokens["not_before"]) == ("access-2", "refresh-2", 1790032532)


@pytest.mark.parametrize("shape", [lambda code: {"error": code}, lambda code: {"error": {"code": code, "message": "x"}}],
                         ids=["OAuth's shape", "the API's shape"])
@pytest.mark.parametrize("code", ["invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
                                  "refresh_token_invalidated", "refresh_token_reused"])
def test_a_dead_refresh_token_asks_to_sign_in_again(shape, code):
    [answer] = ask(RENEW, FakeOpenAI(token_answers=[httpx.Response(400, json=shape(code))]))
    assert (code_of(answer), answer["sign_in_again"]) == ("chatgpt.signInAgain", True)


@pytest.mark.parametrize("answer", [
    httpx.Response(500), httpx.Response(503, text="<html>busy</html>"), httpx.Response(400, json={"error": "invalid_client"}),
    httpx.Response(429, json=["odd"]), httpx.Response(200, text="not JSON"),
], ids=["500", "503", "invalid_client", "429", "not JSON"])
def test_any_other_trouble_keeps_the_sign_in(answer):
    [said] = ask(RENEW, FakeOpenAI(token_answers=[answer]))
    assert said["sign_in_again"] is False


def test_a_lost_connection_keeps_the_sign_in_and_confirms_no_sign_out(monkeypatch):
    monkeypatch.setattr(chatgpt_account, "SIGN_OUT_WAITS_S", (0.0, 0.0, 0.0))
    [said] = ask(RENEW, FakeOpenAI(lost=True))
    assert (code_of(said), said["sign_in_again"]) == ("chatgpt.unreached", False)
    assert ask(SIGN_OUT, FakeOpenAI(lost=True)) == [{"revoked": False}]


def test_a_code_of_openai_is_named_and_its_words_are_not():
    refused = httpx.Response(400, json={"error": "invalid_client", "error_description": "ada@example.com is blocked"})
    [said] = ask(RENEW, FakeOpenAI(token_answers=[refused]))
    assert "invalid_client" in said["problem"] and "ada" not in json.dumps(said)
    [odd] = ask(RENEW, FakeOpenAI(token_answers=[httpx.Response(400, json={"error": "Token refresh-old is odd"})]))
    assert "refresh-old" not in json.dumps(odd) and "http_400" in odd["problem"]


@pytest.mark.parametrize(("answers", "revoked", "tries"), [
    ([], True, 1), ([httpx.Response(503), httpx.Response(500)], True, 3), ([httpx.Response(503)] * 3, False, 3),
    ([httpx.Response(400)], False, 1),
], ids=["at once", "at the third try", "never", "refused"])
def test_signing_out_tries_three_times_and_says_whether_it_worked(monkeypatch, answers, revoked, tries):
    monkeypatch.setattr(chatgpt_account, "SIGN_OUT_WAITS_S", (0.0, 0.0, 0.0))
    openai = FakeOpenAI(sign_out_answers=list(answers))
    assert ask(SIGN_OUT, openai) == [{"revoked": revoked}]
    assert openai.forms == [{"token": "refresh-old", "token_type_hint": "refresh_token", "client_id": ISSUED}] * tries


def test_only_listed_models_are_offered_in_openais_order_and_a_refusal_is_told():
    listed = [{"slug": "gpt-b", "display_name": "B", "visibility": "list"}, {"slug": "gpt-x", "display_name": "X", "visibility": "hide"},
              {"slug": "gpt-a", "visibility": "list"}, {"display_name": "nameless", "visibility": "list"}]
    assert ask(MODELS, FakeOpenAI(models=listed)) == [{"models": [{"id": "gpt-b", "name": "B"}, {"id": "gpt-a", "name": "gpt-a"}]}]
    [refused] = ask({**MODELS, "access_token": "old"}, FakeOpenAI())
    assert (code_of(refused), refused["sign_in_again"]) == ("chatgpt.refused", False)


@pytest.mark.parametrize("claims", [{}, {"nonce": "another"}], ids=["signed in", "refused"])
def test_no_secret_is_printed_beside_the_answer(capfd, claims):
    openai = FakeOpenAI(claims=claims)
    sign_in(FIRST_SIGN_IN, openai, allowed())
    printed = "".join(capfd.readouterr())
    assert not any(secret in printed for secret in ("code-1", "access-1", "refresh-1", openai.nonce))


def test_a_request_it_does_not_know_is_an_error():
    with pytest.raises(ValueError, match="not a request"):
        ask({"do": "sign_in", "host_id": 7}, FakeOpenAI())


@contextmanager
def serving(server: HTTPServer) -> Iterator[None]:
    with server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield
        server.shutdown()


@pytest.fixture
def not_a_proxy() -> Iterator[str]:
    """Answers every connection with something no SOCKS proxy says."""
    server = HTTPServer(("127.0.0.1", 0), _Elsewhere)
    server.RequestHandlerClass = lambda request, *_: request.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
    with serving(server):
        yield f"socks5h://127.0.0.1:{server.server_port}"


@pytest.mark.parametrize("proxy", ["http://127.0.0.1:9", "socks4://127.0.0.1:9", "ftp://127.0.0.1:9", "http://127.0.0.1:port", "not_a_proxy"])
def test_the_program_answers_one_line_whatever_the_computers_proxy_is(proxy, request):
    """Nothing at these addresses is a proxy, so no request leaves this computer."""
    proxy = request.getfixturevalue(proxy) if proxy == "not_a_proxy" else proxy
    env = {name: value for name, value in os.environ.items() if name.lower() not in ("no_proxy", "all_proxy", "http_proxy")}
    env = {**env, "https_proxy": proxy, "HTTPS_PROXY": proxy}
    ended = subprocess.run([sys.executable, "-m", "openskydive_bridge.chatgpt_account"], input=json.dumps(RENEW) + "\n", env=env,
                           capture_output=True, text=True, timeout=30)
    [line] = ended.stdout.splitlines()
    assert (ended.returncode, code_of(json.loads(line)), ended.stderr) == (0, "chatgpt.unreached", "")


class _Elsewhere(BaseHTTPRequestHandler):
    """Sends every request on to another address."""

    def log_message(self, *_: object) -> None:
        return

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(307)
        self.send_header("Location", "/elsewhere")
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def company_server(tmp_path) -> Iterator[tuple[str, Path]]:
    """A server whose certificate only this computer's own settings trust, and that certificate."""
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "company")])
    now = datetime.now(UTC)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(KEY.public_key()).serial_number(1)
                   .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
                   .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=False)
                   .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(KEY.public_key()), critical=False)
                   .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
                   .sign(KEY, hashes.SHA256()))
    trusted, key = tmp_path / "trusted.pem", tmp_path / "key.pem"
    trusted.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(trusted, key)
    server = HTTPServer(("127.0.0.1", 0), _Elsewhere)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    with serving(server):
        yield f"https://127.0.0.1:{server.server_port}/token", trusted


@pytest.mark.parametrize("trust", [lambda patch, path: patch.setenv("SSL_CERT_FILE", str(path)),
                                   lambda patch, path: patch.setattr(certifi, "where", lambda: str(path))], ids=["the computer's", "certifi's"])
def test_the_certificates_of_this_computer_and_of_certifi_are_trusted(monkeypatch, company_server, trust):
    address, trusted = company_server
    with client(address) as http, pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
        http.post(address)
    trust(monkeypatch, trusted)
    with client(address) as http:
        assert http.post(address).status_code == 307


@pytest.mark.parametrize("source", ["CA", "ROOT", "SSL_CERT_FILE"])
def test_fallback_keeps_private_roots(
    source: str, company_server: tuple[str, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    address, trusted = company_server
    root = ssl.PEM_cert_to_DER_cert(trusted.read_text(encoding="ascii"))
    if source == "SSL_CERT_FILE":
        monkeypatch.setenv(source, str(trusted))

    def certificates(name: str) -> list[tuple[bytes, str, bool]]:
        if name == source:
            return [(root, "x509_asn", True)]
        raise failure(-2146881269)

    def post(request: object, http: httpx.Client, opened: Callable[[str], None]) -> dict[str, int]:
        return {"status": http.post(address).status_code}

    monkeypatch.setattr(chatgpt_account, "ISSUER", address)
    monkeypatch.setattr(chatgpt_account, "_answer", post)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(b"{}")))
    with windows_stores() as stores:
        stores.side_effect = certificates
        assert chatgpt_account.main() == 0
    assert json.loads(capsys.readouterr().out) == {"status": 307}


def test_a_token_is_not_sent_on_and_a_proxy_is_used_only_where_the_computer_says_so(monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # not for an address on this computer
    server = HTTPServer(("127.0.0.1", 0), _Elsewhere)
    address = f"http://127.0.0.1:{server.server_port}/token"
    with serving(server), client(address) as http:
        assert http.post(address, data={"refresh_token": "refresh-old"}).status_code == 307


def test_the_address_to_open_is_told_while_the_program_waits():
    request = json.dumps({**LATER_SIGN_IN, "email": "jürgen@example.com"}, ensure_ascii=False)
    windows = {**os.environ, "PYTHONIOENCODING": "cp1252"}  # a code page that the app does not write
    with subprocess.Popen([sys.executable, "-m", "openskydive_bridge.chatgpt_account"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, encoding="utf-8", env=windows) as waiting:
        try:
            waiting.stdin.write(request + "\n")
            waiting.stdin.flush()
            told: list[str] = []
            reading = threading.Thread(target=lambda: told.append(waiting.stdout.readline()), daemon=True)
            reading.start()
            reading.join(15)
            assert told and json.loads(told[0])["open"].startswith("https://auth.openai.com/api/accounts/authorize?") and waiting.poll() is None
            assert "login_hint=j%C3%BCrgen%40example.com" in told[0]
        finally:
            waiting.kill()


def test_an_address_that_does_not_answer_is_given_up_long_before_the_app_ends_the_helper():
    with chatgpt_account.client(chatgpt_account.ISSUER) as http:
        assert (http.timeout.connect, http.timeout.read) == (10.0, 30.0)
