import json
import socket
import urllib.error
import urllib.parse
import urllib.request
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from config import REQUEST_TIMEOUT


class DataError(Exception):
    pass


_city_cache = {}
_cache_lock = Lock()


_timings = []
_timing_enabled = False


def measure_requests(enabled):
    global _timing_enabled
    _timing_enabled = enabled
    with _cache_lock:
        records = list(_timings)
        _timings.clear()
    return records


def network_hint(exc, host):
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, socket.gaierror):
        return "域名解析失败，请检查网络和 DNS 设置"
    if isinstance(reason, TimeoutError):
        proxy = urllib.request.getproxies().get("https")
        if proxy and not urllib.request.proxy_bypass(host):
            return "请求超时，当前使用系统代理。请检查代理服务与端口，或查看历史快照"
        return "直连数据源超时，请检查网络或查看历史快照"
    if isinstance(reason, ConnectionRefusedError):
        return "连接被拒绝，请检查数据源或代理服务是否运行"
    return "数据接口连接失败或响应异常，请重试或查看历史记录"


def get_json(base_url, params):
    url = base_url + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": "course-travel-assistant/1.0"})
    for attempt in range(2):
        started = time.perf_counter()
        meta = dict(host=urllib.parse.urlsplit(base_url).hostname, attempt=attempt+1)
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                meta["headers_ms"] = round((time.perf_counter()-started)*1000)
                data = json.load(response)
                meta["status"] = response.status
            if not isinstance(data, dict) or data.get("error"):
                raise DataError("数据接口返回了无效响应")
            return data
        except urllib.error.HTTPError as exc:
            meta["status"] = exc.code
            if attempt == 0 and (exc.code == 429 or exc.code >= 500):
                time.sleep(.3)
                continue
            raise DataError(f"数据接口请求失败（HTTP {exc.code}），请稍后重试") from None
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            meta["status"] = type(exc).__name__
            if attempt == 0:
                time.sleep(.3)
                continue
            raise DataError(network_hint(exc,meta["host"])) from None
        finally:
            if _timing_enabled:
                with _cache_lock:
                    _timings.append(dict(meta, total_with_backoff_ms=round((time.perf_counter()-started)*1000)))


def find_cities(name):
    with _cache_lock:
        cached = _city_cache.get(name)
        if cached and time.monotonic() - cached[0] < 86400:
            return [dict(item) for item in cached[1]]
    data = get_json("https://geocoding-api.open-meteo.com/v1/search", {
        "name": name, "count": 10, "language": "zh", "format": "json"
    })
    cities = [
        {"id": item["id"], "name": item["name"], "admin1": item.get("admin1", ""),
         "country": item.get("country", ""), "latitude": item["latitude"],
         "longitude": item["longitude"], "timezone": item.get("timezone", "auto")}
        for item in data.get("results", [])
    ]
    with _cache_lock:
        _city_cache[name] = (time.monotonic(), cities)
    return cities


WEATHER_FIELDS = ("temperature_2m", "apparent_temperature", "precipitation_probability", "wind_speed_10m")
AIR_FIELDS = ("pm2_5", "european_aqi")


def _hourly(city, fields, allowed, endpoint, day=None):
    if not fields or any(field not in allowed for field in fields):
        raise ValueError("预测字段为空或不属于该接口")
    params = {"latitude": city["latitude"], "longitude": city["longitude"],
              "timezone": city["timezone"], "hourly": ",".join(fields)}
    if day is None:
        params["forecast_days"] = 5
    else:
        from datetime import date, datetime, timedelta
        from zoneinfo import ZoneInfo
        target = date.fromisoformat(day)
        today = datetime.now(ZoneInfo(city["timezone"])).date()
        if not today <= target <= today + timedelta(days=4):
            raise ValueError("请选择当地日期起未来 5 天内的日期")
        params.update(start_date=day, end_date=day)
    return get_json(endpoint, params)


def fetch_weather(city, fields=WEATHER_FIELDS, day=None):
    return _hourly(city, fields, WEATHER_FIELDS, "https://api.open-meteo.com/v1/forecast", day)


def fetch_air(city, fields=AIR_FIELDS, day=None):
    return _hourly(city, fields, AIR_FIELDS, "https://air-quality-api.open-meteo.com/v1/air-quality", day)


def fetch_forecasts(city):
    with ThreadPoolExecutor(max_workers=2) as executor:
        weather = executor.submit(fetch_weather, city)
        air = executor.submit(fetch_air, city)
        return weather.result(), air.result()
