"""Reproduce the live forecast, replay, export, and latency checks."""
import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter
from zoneinfo import ZoneInfo

from api_client import measure_requests, DataError, fetch_air, fetch_forecasts, fetch_weather, find_cities
from app import app
from core import merge_forecasts
from outfit import outfit_advice


def benchmark(city, day, rounds=3):
    def serial(city):
        return fetch_weather(city), fetch_air(city)

    runs = []
    for index in range(rounds):
        elapsed, outputs, requests = {}, {}, {}
        modes = (serial, fetch_forecasts) if index % 2 == 0 else (fetch_forecasts, serial)
        for collect in modes:
            name = "serial" if collect is serial else "parallel"
            started = perf_counter()
            measure_requests(True)
            try:
                forecasts = collect(city)
            finally:
                requests[name] = measure_requests(False)
            elapsed[name] = round((perf_counter() - started) * 1000)
            outputs[name] = [row for row in merge_forecasts(*forecasts) if row["time"].startswith(day)]
        if not all(outputs.values()):
            raise ValueError(f"{day} 没有可对照的逐小时预报")
        runs.append({"requests": requests, "elapsed_ms": elapsed, "matching_merged_rows": outputs["serial"] == outputs["parallel"],
                     "rows": {name: len(rows) for name, rows in outputs.items()}})
    return runs


def save_queries(city, day, folder):
    client = app.test_client()
    common = {"city": "上海", "date": day, "selected_city": city["id"]}
    cases = {"round-trip": {"period": "全天", "activity": "骑行", "departure_hour": 8,
                            "return_hour": 18, "refresh": True},
             "activity-window": {"period": "下午", "activity": "跑步", "duration_hours": 2}}
    results = {}
    for name, query in cases.items():
        forecast = client.post("/api/forecast", json={**common, **query})
        if forecast.status_code != 200:
            raise RuntimeError(forecast.json)
        data = forecast.json
        url = f'/api/history/{data["query_id"]}'
        result = {"query_id": data["query_id"], "source_mode": data["source_mode"],
                  "forecast_server_ms": data["forecast_server_ms"]}
        if name == "round-trip":
            response = client.post(f"{url}/recommendation", json={})
            result.update(ai_status=response.status_code, ai_result=response.json,
                          rule_outfit=outfit_advice(data["rows"], data["query"]["activity"]))
        for kind in ("csv", "json"):
            response = client.get(f"{url}/export.{kind}")
            if response.status_code != 200:
                raise RuntimeError(response.json)
            (folder / f"{name}.{kind}").write_bytes(response.data)
        replay = client.get(url).json
        exported = json.loads((folder / f"{name}.json").read_text("utf-8"))
        for field in ("rows", "recommendation", "activity_window", "trip_evidence"):
            if replay.get(field) != exported.get(field):
                raise RuntimeError(f"回放与导出的 {field} 不一致")
        results[name] = result
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--benchmark", action="store_true", help="再跑三组绕过应用缓存的串并行对照")
    parser.add_argument("--rounds", type=int, choices=range(1, 21), default=3)
    args = parser.parse_args()
    date = datetime.now(ZoneInfo("Asia/Shanghai"))
    day = (date.date() + timedelta(days=1)).isoformat()
    city = next((city for city in find_cities("上海") if city["id"] == 1796236), None)
    if city is None:
        raise SystemExit("未找到上海的预设地点")
    folder = Path(__file__).parent / "data" / f"live-{date:%Y%m%d-%H%M%S-%f}"
    folder.mkdir(parents=True)
    report = {"date": day, "city": city, "queries": save_queries(city, day, folder)}
    report_path = folder / "verification.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.benchmark:
        report["uncached_collection"] = benchmark(city, day, args.rounds)
        from statistics import median
        report["median_ms"] = {mode: median(r["elapsed_ms"][mode] for r in report["uncached_collection"])
                               for mode in ("serial", "parallel")}
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report_path)


if __name__ == "__main__":
    try:
        main()
    except DataError as exc:
        raise SystemExit(f"在线验收未完成：{exc}") from None
