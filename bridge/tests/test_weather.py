import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from openskydive_bridge import weather
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import OneApp
from tests.test_instant import FailIfCalledPlanner, FakeDesktop, _wait_for
from tests.test_instant_voice import Commands
from tests.test_live_voice import call
from tests.test_live_voice_sound import said, until
from tests.test_local_answers import Told

NOW = datetime(2026, 12, 27, 8, 35, tzinfo=timezone.utc)
ENABLED = {"OPENSKYDIVE_WEATHER": "met.no"}
TOKYO = "https://api.met.no/weatherapi/locationforecast/2.0/compact?lat=35.68&lon=139.69"


def forecast(temp: float, rain: float, hour: int) -> dict[str, object]:
    return {"time": f"2026-12-27T{hour:02}:00:00Z", "data": {
        "instant": {"details": {"air_temperature": temp}},
        "next_1_hours": {"details": {"precipitation_amount": rain}},
    }}


def sample() -> httpx.Response:
    return httpx.Response(200, headers={"Expires": format_datetime(NOW + timedelta(hours=2))}, json={"properties": {
        "meta": {"units": {"air_temperature": "celsius", "precipitation_amount": "mm"}},
        "timeseries": [forecast(-1.5, 0, 8), forecast(3, 0.6, 9)],
    }})


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    calls: list[httpx.Request] = []

    async def send(transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return sample()

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    return calls


@pytest.mark.asyncio
async def test_weather_only_sends_known_coordinates(requests: list[httpx.Request]) -> None:
    app = Told()
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await app.says("What's the weather in Tokyo?", "东京现在天气怎么样？")
    assert app.said == ["Tokyo at 08:00 UTC, −1.5 °C. Hourly precipitation, 0 mm. MET Norway.",
                        "东京，UTC 08:00，−1.5 °C。这一小时的降水量为 0 毫米。来源为挪威气象局。"]
    assert not app.planner.queries and not app.desktop.calls
    request, = requests
    assert request.method == "GET" and str(request.url) == TOKYO
    assert "ThinkFlowLab/openSkydive" in request.headers["user-agent"] and not request.content


@pytest.mark.asyncio
@pytest.mark.parametrize("env", [{}, {"OPENSKYDIVE_WEATHER": "0"}, {"OPENSKYDIVE_WEATHER": "yes"}])
async def test_default_and_unrecognized_settings_send_nothing(env: dict[str, str], requests: list[httpx.Request]) -> None:
    app = Told()
    app.session.use_weather(weather.configured(env, lambda: NOW))
    await app.says("weather in Tokyo")
    assert app.planner.queries and not requests


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["weather in Tokyo and email me", "weather in Tokyo tomorrow", "weather near me", "weather in Atlantis",
                                 "上海天气并打开地图", "我这里的天气", "天气", "Tokyo weather\nopen mail"])
async def test_only_whole_questions_about_one_known_city(text: str, requests: list[httpx.Request]) -> None:
    app = Told()
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await app.says(text)
    assert app.planner.queries and not requests


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"instant": False}])
async def test_restricted_questions_stay_out_of_the_weather_service(options: dict[str, object], requests: list[httpx.Request]) -> None:
    app = Told(**options)
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await app.says("weather in Paris")
    assert not requests and app.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["guide", "dry"])
async def test_weather_preview_names_the_service_without_contacting_it(mode: str, requests: list[httpx.Request]) -> None:
    app = Told(mode=mode)
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await app.says("weather in London")
    assert not app.planner.queries and not requests and "MET Norway" in app.said[0] and "London" in app.said[0]
    other = Told(mode=mode)
    other.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await other.says("伦敦天气如何")
    assert not requests and "伦敦" in other.said[0]


@pytest.mark.asyncio
async def test_cached_forecast_uses_current_hour_and_expires(requests: list[httpx.Request]) -> None:
    now = NOW
    service = weather.configured(ENABLED, lambda: now)
    assert service
    for minutes, expected in [(0, "−1.5 °C"), (25, "3 °C. Hourly precipitation, 0.6 mm"), (120, "unavailable")]:
        now = NOW + timedelta(minutes=minutes)
        assert expected in await service.report(("Tokyo", "东京"), False)
    assert len(requests) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [
    httpx.Response(500), httpx.Response(302, headers={"Location": "https://example.com/"}),
    httpx.Response(200, content=sample().content.ljust(524289), headers=sample().headers),
    httpx.Response(200, content=b"invalid", headers=sample().headers),
    httpx.Response(200, content=sample().content.replace(b"celsius", b"fahrenheit"), headers=sample().headers),
    httpx.Response(200, content=sample().content.replace(b'"mm"', b'"cm"'), headers=sample().headers),
    httpx.Response(200, content=sample().content.replace(b"-1.5", b"true"), headers=sample().headers),
    httpx.Response(200, content=sample().content.replace(b"-1.5", b"NaN"), headers=sample().headers),
    httpx.Response(200, content=sample().content.replace(b"-1.5", b"1000"), headers=sample().headers),
    httpx.Response(200, content=sample().content.replace(b'"precipitation_amount":0', b'"precipitation_amount":-1'), headers=sample().headers),
    httpx.Response(200, content=sample().content, headers={"Expires": format_datetime(NOW)}),
    httpx.Response(200, content=sample().content, headers={"Expires": "invalid"}),
    httpx.Response(200, content=sample().content, headers={"Expires": "Fri, 25 Dec 2026 10:00:00 GMT"}),
    httpx.Response(200, content=sample().content, headers={"Expires": "Fri, 25 Dec 2026 10:00:00"}),
])
async def test_bad_forecast_never_retries_or_redirects(monkeypatch: pytest.MonkeyPatch, response: httpx.Response) -> None:
    calls: list[str] = []

    async def send(transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return response

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    app = Told()
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await app.says("weather in Tokyo")
    assert app.said == ["The MET Norway forecast is unavailable."]
    assert calls == [TOKYO] and not app.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, decision, next_mode", [
    ("act", "stop", "act"), ("act", "withdraw", "act"), ("act", "resume", "act"),
    ("guide", "resume", "act"), ("dry", "resume", "act"), ("act", "resume", "guide"),
])
async def test_paused_weather_waits_for_permission(requests: list[httpx.Request], mode: str, decision: str, next_mode: str) -> None:
    app = Commands(FakeDesktop(), FailIfCalledPlanner(), False, ())
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    try:
        words = "weather in Tokyo"
        await app.voice_on()
        await app.speak(words)
        await app.backend.says(call("start_task", text=words), LiveEvent("turn_done"))
        await app.speak("停")
        await app.backend.says(call("pause"), LiveEvent("turn_done"))
        await app.send("start", task="t1", text=words, mode=mode)
        await asyncio.sleep(0)
        assert app.of("paused") and not requests
        if mode != next_mode:
            await app.send("set_mode", mode=next_mode)
        if decision == "withdraw":
            app.session.use_weather(None)
            await app.send("resume", task="t1")
            await until(lambda: app.of("done"))
            assert not requests
            return
        await app.send(decision, task="t1")
        if decision == "resume":
            await until(lambda: app.of("done"))
            assert len(requests) == (1 if mode == "act" else 0)
            assert "Tokyo" in app.of("done")[-1].fields["summary"]
        else:
            assert app.of("stopped") and not requests
        assert not said(app)
    finally:
        await app.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("restricted", ["early", "background", "private"])
async def test_private_or_uncertain_requests_send_nothing(restricted: str, requests: list[httpx.Request]) -> None:
    app = Told()
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    if restricted == "private":
        await app.session.handle(Command("private_mode", {"on": True}))
    await app.session.handle(Command("start", {"task": "t", "text": "weather in London", "mode": "act", restricted: True}))
    await _wait_for(app._events, "done", "failed", "incomplete")
    await app.session.close()
    assert not requests


@pytest.mark.asyncio
async def test_failed_connection_stays_local(monkeypatch: pytest.MonkeyPatch) -> None:
    async def offline(transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", offline)
    app = Told()
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await app.says("北京天气如何")
    assert app.said == ["暂时无法获取挪威气象局的预报。"] and not app.planner.queries


@pytest.mark.asyncio
async def test_no_location_sent_for_a_model_follow_up(requests: list[httpx.Request]) -> None:
    app = Told()
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await app.says("ask me where I want to go", "weather in Paris")
    assert len(app.planner.queries) == 2 and not requests


@pytest.mark.asyncio
@pytest.mark.parametrize("language,expected", [("zh-CN", "纽约"), ("en", "New York")])
async def test_weather_follows_the_reply_language(language: str, expected: str, requests: list[httpx.Request]) -> None:
    app = Told()
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await app.session.handle(Command("start", {"task": "t", "text": "weather in New York", "mode": "act", "language": language}))
    result = await _wait_for(app._events, "done", "failed", "incomplete")
    await app.session.close()
    assert expected in result.fields["summary"]
    assert str(requests[0].url).endswith("?lat=40.71&lon=-74.01")


@pytest.mark.asyncio
async def test_weather_accepts_the_exact_size_and_reading_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    async def send(transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        body = sample().content.replace(b"-1.5", b"-100").replace(b'"precipitation_amount":0', b'"precipitation_amount":1000', 1)
        return httpx.Response(200, content=body.ljust(524288), headers=sample().headers)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    app = Told()
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    await app.says("weather in Paris")
    assert "−100 °C" in app.said[0] and "1000 mm" in app.said[0]


@pytest.mark.asyncio
async def test_weather_and_search_require_separate_requests(requests: list[httpx.Request]) -> None:
    app = Told()
    app.session.use_weather(weather.configured(ENABLED, lambda: NOW))
    opened: list[str] = []
    app.session.use_browser(lambda address: opened.append(address) is None)
    await app.says("weather in Tokyo", "search Google for Tokyo weather", "weather in London and open YouTube")
    assert [str(call.url) for call in requests] == [TOKYO]
    assert opened == ["https://www.google.com/search?q=Tokyo+weather"]
    assert len(app.planner.queries) == 1
