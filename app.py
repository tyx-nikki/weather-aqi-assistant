import json
import os
import sqlite3
import csv
import io
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter
from zoneinfo import ZoneInfo

from flask import Flask, Response, jsonify, render_template, request

from api_client import AIR_FIELDS, WEATHER_FIELDS, DataError, fetch_forecasts, find_cities
from config import CACHE_SECONDS, DATABASE
from weather_alerts import current_alerts
from outfit import trip_hours, outfit_advice
from core import best_hour, evaluate, merge_forecasts, ranked_activity_windows, select_hours
from parser import ModelServiceError, ModelTimeout, auto_parse, model_available, model_parse, rule_parse, trip_parse, validate
from recommendations import generate_recommendation, rule_window_preference, trip_evidence

app = Flask(__name__)


@contextmanager
def db():
    Path(DATABASE).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE, timeout=10)
    try:
        with connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS queries (
                id INTEGER PRIMARY KEY, fetched_at TEXT NOT NULL, city TEXT NOT NULL,
                latitude REAL NOT NULL, longitude REAL NOT NULL, timezone TEXT NOT NULL,
                weather_json TEXT NOT NULL, air_json TEXT NOT NULL, merged_json TEXT NOT NULL,
                response_json TEXT)""")
            if "response_json" not in {row[1] for row in connection.execute("PRAGMA table_info(queries)")}:
                connection.execute("BEGIN IMMEDIATE")
                if "response_json" not in {row[1] for row in connection.execute("PRAGMA table_info(queries)")}:
                    connection.execute("ALTER TABLE queries ADD COLUMN response_json TEXT")
                connection.commit()
            connection.execute("""CREATE TABLE IF NOT EXISTS forecast_cache (
                cache_key TEXT PRIMARY KEY, fetched_at TEXT NOT NULL,
                weather_json TEXT NOT NULL, air_json TEXT NOT NULL)""")
            yield connection
    finally:
        connection.close()


@app.get("/")
def index():
    return render_template("index.html", model_available=model_available())


@app.get("/favicon.ico")
def favicon():
    return "", 204


@app.get("/api/cities")
def cities():
    name = request.args.get("q", "").strip()
    if len(name) < 2 or len(name) > 50:
        return jsonify(error="请输入至少两个字符的城市名称"), 400
    try:
        return jsonify(cities=find_cities(name))
    except DataError as exc:
        return jsonify(error=str(exc)), 502


@app.post("/api/parse")
def parse():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="请求正文须为 JSON 对象"), 400
    if not isinstance(payload.get("text"), str):
        return jsonify(error="出行需求须为文本"), 400
    text = payload["text"].strip()
    if not 2 <= len(text) <= 300:
        return jsonify(error="请输入 2～300 字的出行需求"), 400
    method = payload.get("method", "rule")
    if method not in ("rule", "model", "auto"):
        return jsonify(error="请选择规则、AI或自动解析"), 400
    try:
        trip = trip_parse(text, method)
        if trip is not None:
            return jsonify(**trip, requested_method=method)
        if method == "auto":
            result, used = auto_parse(text)
        else:
            result = model_parse(text) if method == "model" else rule_parse(text)
            used = method
        return jsonify(**result, method=used, requested_method=method)
    except ModelServiceError as exc:
        return jsonify(error=str(exc)), 502
    except ValueError as exc:
        return jsonify(error=str(exc)), 422


def usable_forecast_pair(weather, air, city):
    for source, label in ((weather, "天气"), (air, "空气质量")):
        if not isinstance(source, dict) or source.get("timezone", city["timezone"]) != city["timezone"]:
            raise DataError(f"{label}预报不可用：响应格式或时区异常")
        if not isinstance(source.get("hourly"), dict) or not source["hourly"].get("time"):
            raise DataError(f"{label}预报不可用：缺少逐小时时间")
    try:
        merged = merge_forecasts(weather, air)
    except ValueError as exc:
        raise DataError(f"上游预报校验失败：{exc}") from exc
    for fields, label in ((WEATHER_FIELDS, "天气"), (AIR_FIELDS, "空气质量")):
        if not any(row.get(field) is not None for row in merged for field in fields):
            raise DataError(f"{label}预报不可用：全部小时均缺少有效指标")
    return merged


def requested_rows(merged, value, city, stops):
    if stops:
        by_time = {row["time"]: row for row in merged}
        stamps = [f"{value['date']}T{hour:02}:00" for hour in stops.values()]
        return [by_time.get(stamp, {"time": stamp, "complete": False}) for stamp in stamps]
    return select_hours(merged, value["date"], value["period"], city["timezone"])


def has_overlap(rows):
    return any(any(row.get(field) is not None for field in WEATHER_FIELDS)
               and any(row.get(field) is not None for field in AIR_FIELDS) for row in rows)


def coverage_gap(rows, stops, duration, earliest, require_apparent=False):
    if stops:
        missing = []
        for leg, row in zip(stops, rows):
            fields = [label for key, label in (("temperature_2m", "气温"), ("wind_speed_10m", "风速"),
                      ("precipitation_probability", "降水概率"), ("pm2_5", "PM2.5"),
                      ("european_aqi", "European AQI")) if row.get(key) is None]
            if require_apparent and row.get("apparent_temperature") is None:
                fields.append("体感温度")
            if fields:
                name = "去程" if leg == "departure_hour" else "返程"
                missing.append(f"{name} {row['time'][11:]} 缺少{'、'.join(fields)}")
        return "，".join(missing)
    complete = {datetime.fromisoformat(row["time"]) for row in rows if row["complete"]}
    if any(start >= earliest and all(start + timedelta(hours=i) in complete for i in range(1, duration))
           for start in complete):
        return ""
    return f"所选时段缺少可出发且指标完整的连续 {duration} 小时预报"


@app.post("/api/forecast")
def forecast():
    started = perf_counter()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="请求正文须为 JSON 对象"), 400
    if "refresh" in payload and not isinstance(payload["refresh"], bool):
        return jsonify(error="重新获取选项须为布尔值"), 400
    try:
        value = validate(payload)
        preference = payload.get("preference", "")
        if not isinstance(preference, str) or len(preference) > 200:
            raise ValueError("出行偏好须为 200 字以内的文本")
        if preference.strip():
            value["preference"] = preference.strip()
        duration = payload.get("duration_hours", 1)
        if type(duration) is not int or not 1 <= duration <= 4:
            raise ValueError("活动时长须为 1 至 4 个整小时")
        value["duration_hours"] = duration
        stops = trip_hours(payload)
        if stops:
            value.update(stops)
        city = payload.get("selected_city")
        candidates = find_cities(value["city"])
        if not candidates:
            return jsonify(error="未找到该城市，请检查名称"), 404
        if city is None:
            return jsonify(candidates=candidates, needs_selection=True), 409
        city = next((x for x in candidates if x["id"] == city), None)
        if city is None:
            return jsonify(error="城市候选已失效，请重新选择"), 409
        # Reject out-of-range dates before making either forecast request.
        select_hours([], value["date"], value["period"], city["timezone"])
        today = datetime.now(ZoneInfo(city["timezone"])).date().isoformat()
        cache_key = f"{city['id']}:{city['latitude']}:{city['longitude']}:{city['timezone']}:{today}"
        with db() as connection:
            cached = connection.execute("SELECT fetched_at,weather_json,air_json FROM forecast_cache WHERE cache_key=?", (cache_key,)).fetchone()
        now = datetime.now(ZoneInfo("UTC"))
        earliest = now.astimezone(ZoneInfo(city["timezone"])).replace(tzinfo=None)
        fallback_reason = None
        cached_complete = False
        require_apparent = False
        if cached:
            try:
                cached_pair = json.loads(cached[1]), json.loads(cached[2])
                cached_rows = usable_forecast_pair(*cached_pair, city)
                old = requested_rows(cached_rows, value, city, stops)
                require_apparent = bool(stops and all(row.get("apparent_temperature") is not None for row in old))
                cached_complete = not coverage_gap(old, stops, duration, earliest, require_apparent)
                if not has_overlap(old):
                    cached = None
            except (DataError, ValueError):
                cached = None
        fresh = bool(cached and cached_complete and 0 <= (now-datetime.fromisoformat(cached[0])).total_seconds() < CACHE_SECONDS)
        source_mode = "cache" if fresh and not payload.get("refresh") else "live"
        if source_mode == "cache":
            fetched_at, (weather, air), merged = cached[0], cached_pair, cached_rows
        else:
            try:
                weather, air = fetch_forecasts(city)
                merged = usable_forecast_pair(weather, air, city)
                fetched_at = datetime.now(ZoneInfo("UTC")).isoformat()
                new = requested_rows(merged, value, city, stops)
                overlap = has_overlap(new)
                if not overlap and cached_complete:
                    raise DataError("所选时段内天气与空气质量没有共同可用的整点")
                if cached_complete:
                    gap = coverage_gap(new, stops, duration, earliest, require_apparent)
                    if gap:
                        raise DataError(f"最新预报覆盖不足：{gap}")
                if overlap:
                    with db() as connection:
                        connection.execute("INSERT OR REPLACE INTO forecast_cache VALUES (?,?,?,?)", (cache_key,fetched_at,json.dumps(weather,ensure_ascii=False),json.dumps(air,ensure_ascii=False)))
            except DataError as exc:
                if not cached:
                    raise
                fetched_at, (weather, air), merged = cached[0], cached_pair, cached_rows
                fallback_reason = str(exc)
                source_mode = "stale"
        selected = requested_rows(merged, value, city, stops)
        if not selected:
            return jsonify(error="该时段没有可用预测数据"), 404
        for row in selected:
            row["advice"] = evaluate(row, value["activity"])
        earliest = datetime.now(ZoneInfo(city["timezone"])).replace(tzinfo=None)
        window, candidates = (None, []) if stops else ranked_activity_windows(selected, duration, earliest)
        result = dict(activity_window=window, city=city, fetched_at=fetched_at, rows=selected, query=value,
            snapshot=False, source_mode=source_mode, fallback_reason=fallback_reason, best_hour=None if stops else best_hour([r for r in selected if datetime.fromisoformat(r["time"]) >= earliest and r["advice"]["level"] != "暂不推荐"]),
            units={"temperature_2m": "°C", "apparent_temperature": "°C", "precipitation_probability": "%",
                   "wind_speed_10m": "km/h", "pm2_5": "µg/m³", "european_aqi": "European AQI"},
            sources={"weather": "Open-Meteo Weather Forecast API", "air": "Open-Meteo Air Quality API"})
        if value.get("preference") and not stops:
            result["activity_candidates"] = candidates
        if stops:
            result["trip_evidence"] = trip_evidence(result)
            result["rule_outfit"] = outfit_advice(selected, value["activity"])
        result["recommendation_available"] = model_available()
        if stops or (value.get("preference") and len(candidates) > 1):
            result["recommendation"] = None if stops else rule_window_preference(value["preference"], candidates)
        result["weather_alerts"] = current_alerts(city)
        result["forecast_server_ms"] = round((perf_counter() - started) * 1000)
        with db() as connection:
            cursor = connection.execute("INSERT INTO queries (fetched_at,city,latitude,longitude,timezone,weather_json,air_json,merged_json,response_json) VALUES (?,?,?,?,?,?,?,?,?)",
                (fetched_at, city["name"], city["latitude"], city["longitude"], city["timezone"],
                 json.dumps(weather, ensure_ascii=False), json.dumps(air, ensure_ascii=False),
                 json.dumps(merged, ensure_ascii=False), json.dumps(result, ensure_ascii=False)))
            result["query_id"] = cursor.lastrowid
        return jsonify(result)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except DataError as exc:
        return jsonify(error=str(exc)), 502


@app.post("/api/history/<int:query_id>/recommendation")
def recommend(query_id):
    result = load_snapshot(query_id)
    if result is None:
        return jsonify(error="未找到该次预报快照"), 404
    if result.get("recommendation"):
        return jsonify(result["recommendation"])
    if "recommendation" not in result:
        return jsonify(error="该查询无需生成新建议"), 422
    if not model_available():
        return jsonify(error="未配置模型，AI 建议暂不可用"), 503
    try:
        generated = generate_recommendation(result)
    except ModelTimeout as exc:
        return jsonify(error=str(exc)), 504
    except ModelServiceError as exc:
        return jsonify(error=str(exc)), 502
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        stored = connection.execute("SELECT response_json FROM queries WHERE id=?", (query_id,)).fetchone()
        result = json.loads(stored[0])
        if result.get("recommendation"):
            return jsonify(result["recommendation"])
        result["recommendation"] = generated
        connection.execute("UPDATE queries SET response_json=? WHERE id=?",
                           (json.dumps(result, ensure_ascii=False), query_id))
    return jsonify(generated)


def alert_version(info):
    if not info:
        return None
    notices = tuple(sorted(json.dumps(alert, sort_keys=True, ensure_ascii=False)
                           for alert in info.get("alerts", [])))
    return info.get("status"), notices


@app.get("/api/history")
def history():
    with db() as connection:
        rows = connection.execute("SELECT id,city,fetched_at,response_json FROM queries WHERE response_json IS NOT NULL ORDER BY id DESC LIMIT 100").fetchall()
    items, seen = [], set()
    for row in rows:
        result = json.loads(row[3])
        query = result.get("query", {})
        city_key = result.get("city", {}).get("id", row[1])
        key = (city_key, row[2], query.get("date"), query.get("period"), query.get("activity"),
               query.get("duration_hours", 1), query.get("departure_hour"), query.get("return_hour"),
               query.get("preference"), bool(result.get("recommendation")), alert_version(result.get("weather_alerts")))
        if key in seen:
            continue
        seen.add(key)
        items.append({"id": row[0], "city": row[1], "fetched_at": row[2], "query": query,
                      "alert_status": (result.get("weather_alerts") or {}).get("status")})
        if len(items) == 10:
            break
    return jsonify(items=items)


def load_snapshot(query_id):
    with db() as connection:
        row = connection.execute("SELECT response_json FROM queries WHERE id=?", (query_id,)).fetchone()
    return json.loads(row[0]) if row and row[0] is not None else None


@app.get("/api/history/<int:query_id>")
def replay(query_id):
    result = load_snapshot(query_id)
    if result is None:
        return jsonify(error="未找到可回放的采集快照"), 404
    result.update(snapshot=True, query_id=query_id, original_source_mode=result.get("source_mode"), source_mode="snapshot")
    result.setdefault("best_hour", best_hour(result.get("rows", [])))
    return jsonify(result)


@app.get("/api/history/<int:query_id>/export.<kind>")
def export_query(query_id, kind):
    if kind not in ("csv", "json"):
        return jsonify(error="支持CSV或JSON导出"), 400
    data = load_snapshot(query_id)
    if data is None:
        return jsonify(error="未找到该记录"), 404
    if kind == "json":
        return Response(json.dumps({**data, "query_id": query_id}, ensure_ascii=False), mimetype="application/json",
                        headers={"Content-Disposition": f'attachment; filename="forecast-{query_id}.json"'})
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["城市", "行程", "当地时间", "气温 °C", "体感 °C", "降水概率 %",
                     "风速 km/h", "PM2.5 µg/m³", "European AQI", "提示", "依据", "采集时间 UTC"])
    trip = "departure_hour" in data.get("query", {})
    for index, item in enumerate(data["rows"]):
        leg = ("去程" if index == 0 else "返程") if trip else ""
        writer.writerow([data["city"]["name"], leg,
                         *[item.get(k) for k in ("time", "temperature_2m", "apparent_temperature",
                                                "precipitation_probability", "wind_speed_10m", "pm2_5", "european_aqi")],
                         item["advice"]["level"], "；".join(item["advice"]["reasons"]), data["fetched_at"]])
    return Response("\ufeff"+stream.getvalue(), content_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="forecast-{query_id}.csv"'})


@app.get("/api/health")
def health():
    with db() as connection:
        total = connection.execute("SELECT COUNT(*) FROM queries").fetchone()[0]
    return jsonify(status="ok", model_available=model_available(), stored_queries=total, cache_seconds=CACHE_SECONDS)


@app.get("/ask")
def ask_page():
    return render_template("lab.html", standalone=True, model=model_available())


@app.get("/lab")
def lab():
    from pipeline import CITIES
    return render_template("lab.html", cities=CITIES, model=model_available())


@app.get("/api/monitor")
def monitor():
    from pipeline import CITIES, schema, dashboard, demo
    city = request.args.get("city", "上海")
    if city not in CITIES:
        return jsonify(error="未安排该城市的采集任务"), 400
    batch = request.args.get("batch", type=int)
    if "batch" in request.args and batch is None:
        return jsonify(error="批次编号无效"), 400

    def result(connection, selected):
        try:
            return jsonify(dashboard(connection, selected, batch))
        except ValueError as exc:
            return jsonify(error=str(exc)), 404

    if request.args.get("demo") == "1":
        connection = sqlite3.connect(":memory:")
        try:
            demo(connection)
            return result(connection, "上海")
        finally:
            connection.close()
    with db() as connection:
        schema(connection)
        return result(connection, city)


@app.post("/api/ask")
def ask():
    from knowledge import answer
    from pipeline import schema
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("question"), str):
        return jsonify(error="请输入问题"), 400
    q = payload["question"].strip()
    if not 2 <= len(q) <= 240:
        return jsonify(error="问题长度应为 2～240 字"), 400
    if payload.get("agent") is True:
        from collection_agent import collect
        if not model_available():
            return jsonify(error="智能采集需要先配置模型"), 503

        def confirmed(options):
            exact = [c for c in options if c["name"] in q and c["country"] == "中国"]
            if len(exact) != 1:
                raise ValueError("地点不唯一，请在首页确认具体城市后结合快照提问")
            return exact[0]["id"]

        report = collect(q, choose=confirmed)
        steps = [dict(source=s["tool"], text=str(s.get("location", {}).get("name", ""))+
                      f' · {s.get("elapsed_ms", 0)} ms · {len(s.get("rows", []))} 条预报', url="")
                 for s in report["trace"]]
        return jsonify(answer=report["answer"], mode="Agent · "+report["status"], sources=steps)
    key = payload.get("query_id")
    snapshot = None
    if key is not None:
        if type(key) is not int or not 0 < key < 2**63:
            return jsonify(error="快照编号无效"), 400
        snapshot = load_snapshot(key)
        if not snapshot:
            return jsonify(error="找不到这份快照"), 404
    extra = []
    if ("上海" in q or (snapshot and snapshot["city"]["name"] == "上海")) and any(
            word in q for word in ("报道", "历史", "要闻", "新闻")):
        with db() as connection:
            schema(connection)
            for url, title, day, body in connection.execute(
                    """SELECT url,CASE WHEN filename IS NOT NULL THEN '本地 HTML · ' || title ELSE title END,
                              published,body FROM news LEFT JOIN offline_sources USING(digest)
                       ORDER BY published DESC LIMIT 20"""):
                for paragraph in body.splitlines()[:12]:
                    extra.append((title, f"上海历史报道（{day}） "+paragraph[:240], title, url))
        if not extra:
            return jsonify(answer="尚无上海报道入库，无法核对历史事件。", sources=[], mode="未命中")
        snapshot = None
    return jsonify(answer(q, snapshot, extra))


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG") == "1")
