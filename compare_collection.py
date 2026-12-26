"""Compare the two live agent runs with the scripted reference on the same day."""
import json
from collections import Counter
from pathlib import Path

from collection_agent import collect
from collection_reference import run
from core import evaluate, hour_rank, merge_forecasts
from parser import model_available


def cells(rows, city_id, tool):
    return {(city_id, tool, row["time"], field) for row in rows for field, value in row.items()
            if field != "time" and value is not None}


def returned_cells(trace):
    return sum(len(values) for entry in trace for name, values
               in entry.get("raw_response", {}).get("hourly", {}).items()
               if name != "time" and isinstance(values, list))


def city_conclusion(case, agent, ids):
    if len(ids) != 2:
        return None
    preferred = agent.get("recommended_city_id")
    hours = set(case.get("requested_hours", []))
    scores = {}
    for name, city_id in ids.items():
        sources = {entry["tool"]: entry["raw_response"] for entry in case["trace"]
                   if entry.get("city") == name and "raw_response" in entry}
        if "fetch_weather" not in sources or "fetch_air" not in sources:
            break
        ranks = []
        for row in merge_forecasts(sources["fetch_weather"], sources["fetch_air"]):
            if row["complete"] and row["time"] in hours:
                row["advice"] = evaluate(row, "跑步")
                ranks.append(hour_rank(row))
        if not ranks or len(ranks) != len(hours):
            break
        scores[city_id] = max(rank[0] for rank in ranks), sum(rank[1] for rank in ranks)
    if len(scores) != 2:
        return dict(status="参考数据不足", recommended_city_id=preferred)
    winners = [city for city, score in scores.items() if score == min(scores.values())]
    if preferred is None:
        status = "未给出优选城市"
    else:
        status = "与规则一致" if winners == [preferred] else "参考规则同分" if len(winners) == 2 else "与规则不一致"
    return dict(status=status, recommended_city_id=preferred, reference_best_city_ids=winners)


def compare(case, agent):
    expected, actual = set(), set()
    ids = {t["city"]: t["selected_id"] for t in case["trace"] if t["tool"] == "find_cities"}
    for t in case["trace"]:
        if "rows" in t:
            expected.update(cells(t["rows"], ids[t["city"]], t["tool"]))
    for t in agent["trace"]:
        if "rows" in t:
            actual.update(cells(t["rows"], t["args"]["city_id"], t["tool"]))
    def signature(t):
        if t["tool"] == "find_cities":
            return t["tool"], t.get("selected_id", t.get("location", {}).get("id"))
        return t["tool"], ids.get(t.get("city"), t.get("args", {}).get("city_id"))
    ref_calls = Counter(map(signature, case["trace"]))
    agent_calls = Counter(map(signature, agent["trace"]))
    full = case.get("full_trace", [])
    cited = {(item["city_id"], item["time"], item["field"]) for item in agent.get("cited_evidence", [])}
    raw_values = {}
    for step in agent["trace"]:
        hourly = step.get("raw_response", {}).get("hourly", {})
        for index, stamp in enumerate(hourly.get("time", [])):
            for field in step["args"].get("fields", []):
                values = hourly.get(field, [])
                if index < len(values):
                    raw_values[step["args"]["city_id"], stamp, field] = values[index]
    citations = agent.get("cited_evidence", [])
    verified = sum(item.get("value") is not None and
                   item["value"] == raw_values.get((item["city_id"], item["time"], item["field"]))
                   for item in citations)
    return dict(city_conclusion_check=city_conclusion(case, agent, ids),
                answer_numeric_total=len(citations), answer_numeric_correct=verified,
                answer_numeric_accuracy=verified / len(citations) if citations else None,
                field_cell_coverage=len(actual & expected) / len(expected) if expected else None,
                reference_cells=len(expected), matched_cells=len(actual & expected),
                extra_cells=len(actual - expected), missing_cells=len(expected - actual),
                reference_calls=len(case["trace"]), agent_calls=len(agent["trace"]),
                extra_calls=sum((agent_calls-ref_calls).values()),
                reference_tool_ms=sum(t["elapsed_ms"] for t in case["trace"]),
                reference_total_ms=case.get("elapsed_ms"),
                reference_forecast_calls=sum(t["tool"] in ("fetch_weather", "fetch_air") for t in case["trace"]),
                full_forecast_calls=len(full), full_forecast_ms=case.get("full_forecast_ms"),
                full_returned_cells=returned_cells(full),
                agent_forecast_calls=sum(t["tool"] in ("fetch_weather", "fetch_air") for t in agent["trace"]),
                agent_returned_cells=returned_cells(agent["trace"]), agent_cells_sent_to_model=len(actual),
                agent_cited_cells=len(cited),
                agent_tool_ms=sum(t.get("elapsed_ms", 0) for t in agent["trace"]),
                expected_status=case.get("expected_status"), agent_status=agent["status"],
                agent_total_ms=agent["elapsed_ms"])


if __name__ == "__main__":
    if not model_available():
        raise SystemExit("请先配置 README 中的三个模型环境变量")
    reference = run(warm_geocoding=True)
    folder = Path(__file__).parent / "data"
    results = []
    for case in reference["cases"]:
        approved = {t["selected_id"] for t in case["trace"] if t["tool"] == "find_cities"}
        def confirm(options):
            matches = [c["id"] for c in options if c["id"] in approved]
            return matches[0] if len(matches) == 1 else None
        agent = collect(case["question"], choose=confirm)
        results.append(dict(agent=agent, metrics=compare(case, agent)))
    output = folder / "agent-comparison.json"
    output.write_text(json.dumps(dict(reference=reference, results=results), ensure_ascii=False, indent=2), encoding="utf8")
    print(output)
