"""Ablation on the saved five-day forecast; exclude no historical hours."""
import json
from datetime import datetime
from itertools import groupby
from statistics import mean, median

from core import evaluate, ranked_activity_windows, merge_forecasts, hour_rank
from pathlib import Path

DEMO = Path(__file__).parent / "docs/examples/shanghai-demo.json"


def compare(rows):
    results = []
    for date, day in groupby(rows, key=lambda r: r["time"][:10]):
        day = list(day)
        for start in (6, 12, 18):
            group = [r for r in day if start <= int(r["time"][11:13]) < start+6]
            if len(group) != 6 or not all(r["complete"] for r in group):
                continue
            result = {"date": date, "period": start}
            for use_air in (False, True):
                sample = [dict(r) if use_air else dict(r, pm2_5=0, european_aqi=0) for r in group]
                for row in sample:
                    row["advice"] = evaluate(row, "跑步")
                window, _ = ranked_activity_windows(sample, 2, datetime.min)
                result["fusion" if use_air else "weather"] = window.get("start")
                # Reconstruct the former four-term ranking on the same eligible pairs.
                def old(pair):
                    return (max(hour_rank(r)[0] for r in pair),
                            sum(r["precipitation_probability"]/70+r["wind_speed_10m"]/40+
                                r["pm2_5"]/50+r["european_aqi"]/80 for r in pair),
                            pair[0]["time"])
                pairs = [sample[i:i+2] for i in range(5)]
                result["legacy_fusion" if use_air else "legacy_weather"] = min(
                    (old(pair) for pair in pairs if old(pair)[0] < 2), default=(None, None, None))[2]
            results.append(result)
    return results


def summarize(cases):
    summary = {}
    for prefix in ("legacy_", ""):
        pairs = [(r[prefix+"weather"], r[prefix+"fusion"]) for r in cases]
        summary[prefix+"comparison"] = dict(unchanged=sum(a == b for a, b in pairs),
            shifted=sum(bool(a and b and a != b) for a, b in pairs),
            blocked=sum(bool(a and not b) for a, b in pairs))
    return summary


def batch_experiment(series):
    fields = {"target":"time","temp":"temperature_2m","feels":"apparent_temperature",
              "wind":"wind_speed_10m","rain":"precipitation_probability","pm":"pm2_5",
              "aqi":"european_aqi","complete":"complete"}
    cases = compare([{dst:r[src] for src,dst in fields.items()} for r in series])
    return dict(cases=cases, summary=summarize(cases))


def report():
    sample = json.loads(DEMO.read_text(encoding="utf8"))
    cases = compare(merge_forecasts(sample["weather"], sample["air"]))
    previous = json.loads(DEMO.with_name("shanghai-november.json").read_text(encoding="utf8"))
    all_cases = [case for s in previous for case in compare(merge_forecasts(s["weather"], s["air"]))] + cases
    summary = summarize(cases)
    runs = json.loads(DEMO.with_name("verification.json").read_text(encoding="utf8"))["uncached_collection"]
    for name in ("serial", "parallel"):
        values = [r["elapsed_ms"][name] for r in runs]
        summary[name+"_ms"] = dict(n=len(values), mean=round(mean(values), 1), median=median(values))
    return dict(source=DEMO.name, query_id=4, summary=summary, cases=cases,
                three_batches=dict(eligible=len(all_cases), skipped=45-len(all_cases),
                                   summary=summarize(all_cases), cases=all_cases))


if __name__ == "__main__":
    print(json.dumps(report(), ensure_ascii=False, indent=2))
