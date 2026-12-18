"""Run a bounded, model-directed forecast collection session."""
import argparse
import json
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter
from zoneinfo import ZoneInfo

from api_client import AIR_FIELDS, WEATHER_FIELDS, DataError, fetch_air, fetch_weather, find_cities
from config import MODEL_API_KEY, MODEL_BASE_URL, MODEL_NAME, MODEL_TIMEOUT
from parser import _CLOCK, _clock_hour, explicit_date, model_available


def decide(messages):
    if not model_available():
        raise ValueError("请在当前终端配置 MODEL_BASE_URL、MODEL_NAME 和 MODEL_API_KEY")
    body = dict(model=MODEL_NAME, messages=messages, temperature=0,
                response_format={"type": "json_object"}, max_tokens=900)
    if MODEL_BASE_URL.startswith("https://api.deepseek.com"):
        body["thinking"] = {"type": "disabled"}
    req = urllib.request.Request(MODEL_BASE_URL + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + MODEL_API_KEY})
    with urllib.request.urlopen(req, timeout=MODEL_TIMEOUT) as response:
        choice = json.load(response)["choices"][0]
    if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
        raise ValueError("模型输出未正常结束")
    return json.loads(choice["message"]["content"])


FIELD_LABELS = {
    "precipitation_probability": ("降水概率", "%"),
    "temperature_2m": ("气温", "°C"),
    "apparent_temperature": ("体感温度", "°C"),
    "wind_speed_10m": ("风速", "km/h"),
    "pm2_5": ("PM2.5", "µg/m³"),
    "european_aqi": ("European AQI", ""),
}

EXPLANATIONS = {
    "rain": "降水概率反映该时段出现降水的可能性。",
    "compare": "比较同一当地时段的天气与空气质量时，可逐项查看以下预报。",
    "forecast": "本次引用的逐小时预报如下。",
}


def comparison_hours(question, today):
    normalized = question.replace("明早", "明天早上").replace("明晚", "明天晚上")
    try:
        day = explicit_date(normalized, today)
    except ValueError:
        return set()
    if not day:
        return set()
    if _CLOCK.search(question):
        hour = _clock_hour(question)
        hours = [] if hour is None else [hour]
    else:
        periods = [(("上午", "早上", "明早"), range(6, 12)), (("下午",), range(12, 18)),
                   (("晚上", "明晚"), range(18, 24)), (("全天",), range(24))]
        matches = [hours for words, hours in periods if any(word in question for word in words)]
        hours = matches[0] if len(matches) == 1 else []
    return {f"{day}T{hour:02}:00" for hour in hours}


RUNNING_COMPARISON_FIELDS = (
    "temperature_2m", "precipitation_probability", "wind_speed_10m", "pm2_5", "european_aqi",
)


def comparison_gaps(evidence, cities, hours, require_running_fields=False):
    if len(cities) < 2:
        return ["需要至少两个已确认地点"]
    if hours is not None and not hours:
        return ["请明确比较日期和当地整点或时段"]
    cited = {city: {(item["time"], item["field"], item["unit"]) for item in evidence
                    if item["city_id"] == city} for city in cities}
    shared = set.intersection(*cited.values())
    if require_running_fields:
        if not hours:
            return ["请明确比较日期和当地整点或时段"]
        gaps = []
        for stamp in sorted(hours):
            missing = [FIELD_LABELS[field][0] for field in RUNNING_COMPARISON_FIELDS
                       if (stamp, field, FIELD_LABELS[field][1]) not in shared]
            if missing:
                gaps.append(f"{stamp} 缺少可比依据：{'、'.join(missing)}")
        return gaps
    shared_hours = {stamp for stamp, field, unit in shared}
    if hours is None:
        return [] if shared else ["各地缺少同一整点、同指标且同单位的引用"]
    return [f"{stamp} 缺少各地可比的同指标、同单位引用" for stamp in sorted(hours - shared_hours)]


def _grounded_result(action, trace, cities, hours):
    available = {}
    for entry in trace:
        for row in entry.get("rows", []):
            city_id = entry["args"]["city_id"]
            for field in entry["args"]["fields"]:
                if row.get(field) is not None:
                    available[city_id, row["time"], field] = (
                        row[field], entry["units"].get(field, FIELD_LABELS[field][1]))
    references = action.get("evidence")
    if not isinstance(references, list) or not references:
        raise ValueError("回答须注明已采集的城市、时刻和字段")
    evidence = []
    explanation = EXPLANATIONS.get(action.get("explanation"), EXPLANATIONS["forecast"])
    lines = [explanation]
    for ref in references:
        if not isinstance(ref, dict):
            raise ValueError("引用格式错误")
        key = ref.get("city_id"), ref.get("time"), ref.get("field")
        if key not in available:
            raise ValueError("回答引用了未采集或缺测的字段")
        city_id, stamp, field = key
        value, unit = available[key]
        evidence.append(dict(city_id=city_id, time=stamp, field=field, value=value, unit=unit))
        lines.append(f"{cities[city_id]['name']} {stamp.replace('T', ' ')} · {FIELD_LABELS[field][0]} {value}{unit}")
    preferred = action.get("preferred_city_id")
    if preferred is not None or action.get("explanation") == "compare":
        gaps = comparison_gaps(evidence, cities, hours, require_running_fields=preferred is not None)
        if preferred is not None and preferred not in cities:
            gaps.append("优选地点未经确认")
        if gaps:
            preferred = None
            lines.insert(0, "比较依据不足：" + "；".join(gaps) + "。")
        elif preferred is not None:
            lines.insert(0, f"根据所选时段的预报，模型更推荐在{cities[preferred]['name']}跑步。")
    return "\n".join(lines), evidence, preferred


def grounded_answer(action, trace, cities, hours=None):
    answer, evidence, _ = _grounded_result(action, trace, cities, hours)
    return answer, evidence


def choose_city(candidates):
    for item in candidates:
        print(item["id"], item["name"], item["admin1"], item["country"])
    return int(input("请输入目标地点编号："))


def collect(question, choose=choose_city, planner=decide):
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    prompt = f"""今天为北京时间{today}，明天为{today+timedelta(days=1)}。根据原句和已有结果逐步选择下一动作，每次只给一个 JSON。
可用动作：
{{"tool":"find_cities","city":"城市名"}}。使用返回的已确认地点编号。
{{"tool":"fetch_weather","city_id":整数,"day":"YYYY-MM-DD","start":整点,"end":结束整点不含,"fields":字段数组}}。合法字段 {WEATHER_FIELDS}。
fetch_air 参数相同，合法字段 {AIR_FIELDS}。上午6至12，下午12至18。
降雨问题只取降水概率，比较跑步条件要比较各城市同一时间的全部天气和空气指标。最多8次工具调用。
采集充分后输出 {{"tool":"finish","explanation":"rain、compare 或 forecast，选择一个解释类型","evidence":[{{"city_id":整数,"time":"当地逐小时原始时间","field":"实际引用字段"}}]}}。
evidence 列出回答中实际引用的城市、整点和字段。只引用已经返回且值非空的单元格。
比较城市适宜度时，finish 可附 preferred_city_id（优选城市编号），仅用于跑步条件比较。给出优选城市时，须在问题要求的每个整点引用两地的气温、降水概率、风速、PM2.5 和 European AQI，且单位一致；条件相近或依据不足时可省略。
问题有歧义时输出 {{"tool":"clarify","message":"需补充的信息"}}。"""
    messages = [dict(role="system", content=prompt), dict(role="user", content=question)]
    cities, seen, trace = {}, set(), []
    started = perf_counter()
    status, answer = "error", ""
    entry = None
    evidence = []
    recommended_city_id = None
    try:
        for _ in range(9):
            action = planner(messages)
            if not isinstance(action, dict):
                raise ValueError("动作须为 JSON 对象")
            name = action.get("tool")
            if name in ("finish", "clarify"):
                if name == "finish":
                    comparing = action.get("preferred_city_id") is not None or action.get("explanation") == "compare"
                    hours = comparison_hours(question, today) if comparing else None
                    answer, evidence, recommended_city_id = _grounded_result(action, trace, cities, hours)
                else:
                    answer = action.get("message")
                    if not isinstance(answer, str) or not answer.strip():
                        raise ValueError("模型未给出澄清问题")
                status = name
                break
            key = json.dumps(action, sort_keys=True)
            if len(trace) >= 8 or key in seen:
                raise ValueError("已达调用上限或出现重复调用")
            seen.add(key)
            begin = perf_counter()
            entry = dict(tool=name, args=action)
            trace.append(entry)
            if name == "find_cities":
                city = action.get("city")
                if not isinstance(city, str) or not 1 <= len(city.strip()) <= 50:
                    raise ValueError("无效城市")
                options = find_cities(city)
                entry["raw_candidates"] = options
                if not options:
                    raise ValueError("没有匹配地点，请补充城市名称")
                selected = options[0]["id"] if len(options) == 1 else choose(options)
                place = next((x for x in options if x["id"] == selected), None)
                if place is None:
                    raise ValueError("地点编号不在候选列表")
                cities[selected] = place
                entry["location"] = place
            elif name in ("fetch_weather", "fetch_air"):
                place = cities.get(action.get("city_id"))
                start, end, fields = action.get("start"), action.get("end"), action.get("fields")
                if not place or type(start) is not int or type(end) is not int or not 0 <= start < end <= 24:
                    raise ValueError("地点未确认或时段无效")
                if not isinstance(fields, list) or not fields or not all(isinstance(f,str) for f in fields) or len(set(fields)) != len(fields):
                    raise ValueError("字段须为非空且无重复的名称列表")
                if not isinstance(action.get("day"), str):
                    raise ValueError("缺少预测日期")
                if name == "fetch_weather":
                    tool = fetch_weather
                else:
                    tool = fetch_air
                result = tool(place, fields, action["day"])
                entry["raw_response"] = result
                hourly = result["hourly"]
                entry["units"] = result.get("hourly_units", {})
                entry["rows"] = [
                    {"time": stamp, **{f: hourly.get(f, [])[i] if i < len(hourly.get(f, [])) else None for f in fields}}
                    for i, stamp in enumerate(hourly["time"])
                    if stamp[:10] == action["day"] and start <= int(stamp[11:13]) < end]
            else:
                raise ValueError("未知工具")
            entry["elapsed_ms"] = round((perf_counter()-begin)*1000)
            context = {key: value for key, value in entry.items() if key not in ("raw_response", "raw_candidates")}
            entry = None
            messages.extend([dict(role="assistant", content=key),
                             dict(role="user", content=json.dumps(context, ensure_ascii=False))])
    except (ValueError, TypeError, KeyError, IndexError, OSError, DataError, EOFError) as exc:
        status, answer = "error", str(exc)
        if entry is not None:
            entry.update(error=answer, elapsed_ms=round((perf_counter()-begin)*1000))
    return dict(question=question, model=MODEL_NAME, date=today.isoformat(), status=status, answer=answer,
                trace=trace, cited_evidence=evidence, recommended_city_id=recommended_city_id,
                elapsed_ms=round((perf_counter()-started)*1000))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    args = parser.parse_args()
    report = collect(args.question)
    path = Path(__file__).parent / "data" / f"agent-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print(report["answer"], path, sep="\n")
    raise SystemExit(int(report["status"] == "error"))
