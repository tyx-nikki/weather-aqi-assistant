"""Replay two reference tool sequences. These are scripted, not model decisions."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter
from zoneinfo import ZoneInfo

from api_client import AIR_FIELDS, WEATHER_FIELDS, fetch_air, fetch_forecasts, fetch_weather, find_cities


def run(warm_geocoding=False):
    day = (datetime.now(ZoneInfo("Asia/Shanghai")).date() + timedelta(days=1)).isoformat()
    cases = [
        ("上海明早骑车上课会下雨吗", [("上海", 1796236)], range(6, 12),
         [(fetch_weather, ("precipitation_probability",))]),
        ("上海和杭州明天下午哪里更适合跑步", [("上海", 1796236), ("杭州", 1808926)], range(12, 18),
         [(fetch_weather, WEATHER_FIELDS), (fetch_air, AIR_FIELDS)]),
        ("明天适合跑步吗", [], range(0), []),
    ]
    if warm_geocoding:
        for name in ("上海", "杭州"):
            find_cities(name)
    report = {"mode": "scripted_reference", "date": day, "cases": [],
              "cache_condition": "地点查询已预热，预报绕过应用缓存" if warm_geocoding else "预报绕过应用缓存"}
    for question, locations, hours, calls in cases:
        trace, full_trace = [], []
        case = {"question": question, "trace": trace, "full_trace": full_trace,
                "requested_hours": [f"{day}T{hour:02}:00" for hour in hours],
                "expected_status": "finish" if locations else "clarify"}
        report["cases"].append(case)
        case_started = perf_counter()
        places = []
        for name, city_id in locations:
            start = perf_counter()
            choices = find_cities(name)
            city = next((x for x in choices if x["id"] == city_id), None)
            if city is None:
                raise ValueError(f"未找到预设演示地点 {name}")
            places.append(city)
            trace.append(dict(tool="find_cities", city=name, selected_id=city_id,
                              elapsed_ms=round((perf_counter()-start)*1000)))
            for tool, fields in calls:
                start = perf_counter()
                raw_response = tool(city, fields, day)
                data = raw_response["hourly"]
                rows = [{field: data[field][i] if i < len(data.get(field, [])) else None
                         for field in ("time", *fields)}
                        for i, stamp in enumerate(data["time"])
                        if datetime.fromisoformat(stamp).hour in hours]
                trace.append(dict(tool=tool.__name__, city=name, fields=fields, rows=rows, raw_response=raw_response,
                                  elapsed_ms=round((perf_counter()-start)*1000)))
        case["elapsed_ms"] = round((perf_counter()-case_started)*1000)
        full_started = perf_counter()
        for city in places:
            weather, air = fetch_forecasts(city)
            for tool, response, fields in (("fetch_weather", weather, WEATHER_FIELDS),
                                           ("fetch_air", air, AIR_FIELDS)):
                full_trace.append(dict(tool=tool, city=city["name"], fields=fields, raw_response=response))
        case["full_forecast_ms"] = round((perf_counter()-full_started)*1000)
    path = Path(__file__).parent / "data" / "collection_reference.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(path)
    return report


if __name__ == "__main__":
    run()
