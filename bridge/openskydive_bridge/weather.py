"""Hourly forecasts for known cities from MET Norway."""

import asyncio
import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime

import httpx

from .commands.answers import Reply, city_names
from .messages import Message

_ENDPOINT = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
_HEADERS = {"User-Agent": "openSkydive/1 https://github.com/ThinkFlowLab/openSkydive", "Accept-Encoding": "identity"}
_POINT = {
    "Tokyo": (35.68, 139.69), "Shanghai": (31.23, 121.47), "Beijing": (39.90, 116.41),
    "Hong Kong": (22.32, 114.17), "Taipei": (25.03, 121.57), "Seoul": (37.57, 126.98),
    "Singapore": (1.29, 103.85), "Mumbai": (19.08, 72.88), "Delhi": (28.65, 77.23),
    "London": (51.51, -0.13), "Paris": (48.86, 2.35), "Berlin": (52.52, 13.41),
    "Zurich": (47.38, 8.54), "New York": (40.71, -74.01), "Chicago": (41.88, -87.63),
    "Toronto": (43.65, -79.38), "San Francisco": (37.77, -122.42), "Los Angeles": (34.05, -118.24),
    "Sydney": (-33.87, 151.21), "Auckland": (-36.85, 174.76), "Dubai": (25.20, 55.27), "Nairobi": (-1.29, 36.82),
}
_REQUEST = re.compile(r"(?:(?:what(?:'s| is) the )?weather in (.+?)|(.+?)(?:现在)?天气(?:怎么样|如何)?)\??")


def asked(words: str) -> tuple[str, str] | None:
    if match := _REQUEST.fullmatch(words.casefold()):
        city = city_names(match[1] or match[2])
        if city and city[0] in _POINT:
            return city
    return None


@dataclass(frozen=True)
class Forecast:
    expires: datetime
    hours: dict[datetime, tuple[str, str]]


def preview(city: tuple[str, str], chinese: bool) -> Message:
    english, local = city
    return Reply(Message("done.weatherPreview", city=english), f"预览：向挪威气象局查询{local}的天气。").spoken(chinese)


def _reading(value: object, low: int, high: int) -> str:
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError("invalid weather reading")
    return f"{value:g}".replace("-", "−")


def _forecast(body: bytearray, expires: datetime) -> Forecast:
    source = json.loads(body)["properties"]
    units = source["meta"]["units"]
    if units["air_temperature"] != "celsius" or units["precipitation_amount"] != "mm":
        raise ValueError("unexpected forecast units")
    hours = {}
    for entry in source["timeseries"]:
        data = entry["data"]
        if "next_1_hours" in data:
            temp = _reading(data["instant"]["details"]["air_temperature"], -100, 70)
            rain = _reading(data["next_1_hours"]["details"]["precipitation_amount"], 0, 1000)
            hours[datetime.fromisoformat(entry["time"])] = (temp, rain)
    return Forecast(expires, hours)


async def _fetch(city: str) -> Forecast:
    lat, lon = _POINT[city]
    async with httpx.AsyncClient(headers=_HEADERS) as client:
        async with client.stream("GET", _ENDPOINT, params={"lat": lat, "lon": lon}) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > 524288:
                    raise ValueError("forecast too large")
                body.extend(chunk)
            return _forecast(body, parsedate_to_datetime(response.headers["expires"]))


class Weather:
    def __init__(self, now: Callable[[], datetime]) -> None:
        self._now = now
        self._cities: dict[str, Forecast] = {}

    async def report(self, city: tuple[str, str], chinese: bool) -> Message:
        english, local = city
        try:
            forecast = self._cities.get(english)
            if forecast is None or forecast.expires <= self._now():
                async with asyncio.timeout(5):
                    forecast = await _fetch(english)
                if forecast.expires <= self._now():
                    raise ValueError("expired weather response")
                self._cities[english] = forecast
            hour = self._now().replace(minute=0, second=0, microsecond=0)
            temp, rain = forecast.hours[hour]
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
            logging.getLogger(__name__).warning("MET Norway forecast unavailable (%s)", type(error).__name__)
            return Reply(Message("done.noForecast"), "暂时无法获取挪威气象局的预报。").spoken(chinese)
        clock = f"{hour:%H:%M}"
        return Reply(Message("done.forecast", city=english, clock=clock, temp=temp, rain=rain),
                     f"{local}，UTC {clock}，{temp} °C。这一小时的降水量为 {rain} 毫米。来源为挪威气象局。").spoken(chinese)


def configured(env: Mapping[str, str], now: Callable[[], datetime]) -> Weather | None:
    return Weather(now) if env.get("OPENSKYDIVE_WEATHER") == "met.no" else None
