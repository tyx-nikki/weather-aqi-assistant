"""Compare the two live agent runs with the scripted reference on the same day."""
import json
from collections import Counter
from pathlib import Path

from collection_agent import collect
from collection_reference import run
from parser import model_available


def cells(rows, city_id, tool):
    return {(city_id, tool, row["time"], field) for row in rows for field, value in row.items()
            if field != "time" and value is not None}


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
    return dict(reference_cells=len(expected), matched_cells=len(actual & expected),
                extra_cells=len(actual - expected), missing_cells=len(expected - actual),
                reference_calls=len(case["trace"]), agent_calls=len(agent["trace"]),
                extra_calls=sum((agent_calls-ref_calls).values()),
                reference_tool_ms=sum(t["elapsed_ms"] for t in case["trace"]),
                agent_total_ms=agent["elapsed_ms"])


if __name__ == "__main__":
    if not model_available():
        raise SystemExit("请先配置 README 中的三个模型环境变量")
    run()
    folder = Path(__file__).parent / "data"
    reference = json.loads((folder / "collection_reference.json").read_text("utf8"))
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
