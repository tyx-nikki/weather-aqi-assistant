import unittest
from unittest.mock import patch

from collection_agent import collect

CITY = dict(id=123, name="上海")
DAY = "2026-12-02"


class AgentTests(unittest.TestCase):
    def test_uses_returned_city_and_filters_hours(self):
        actions = iter([dict(tool="find_cities", city="上海"),
                        dict(tool="fetch_weather", city_id=123, fields=["precipitation_probability"],
                             start=6, end=12, day=DAY),
                        dict(tool="finish", message="降水概率 90%",
                             evidence=[dict(city_id=123, time=DAY+"T06:00", field="precipitation_probability")])])
        sample = {"hourly": {"time": [DAY+"T06:00", DAY+"T12:00"], "precipitation_probability": [10, 90]}}
        with patch("collection_agent.find_cities", return_value=[CITY]), patch("collection_agent.fetch_weather", return_value=sample):
            result = collect("上海明早会下雨吗", planner=lambda _: next(actions))
        self.assertEqual(result["status"], "finish")
        self.assertIn("10%", result["answer"])
        self.assertNotIn("90%", result["answer"])
        self.assertEqual(len(result["trace"][1]["rows"]), 1)
        self.assertEqual(result["cited_evidence"][0]["time"], DAY+"T06:00")

    def test_rejects_unconfirmed_city_before_request(self):
        with patch("collection_agent.fetch_air") as tool:
            result = collect("空气质量", planner=lambda _: dict(tool="fetch_air", city_id=99, start=6, end=12))
        self.assertEqual(result["status"], "error")
        tool.assert_not_called()

    def test_two_cities_keep_distinct_values_at_same_hour(self):
        from collection_agent import grounded_answer
        cities = {123: CITY, 456: {"name": "杭州"}}
        stamp = DAY + "T08:00"
        field = "precipitation_probability"
        trace = [dict(args=dict(city_id=city, fields=[field]), units={field:"%"},
                      rows=[{"time": stamp, field: value}]) for city, value in ((123, 10), (456, 90))]
        answer, evidence = grounded_answer({"explanation":"compare", "evidence": [
            dict(city_id=city, time=stamp, field=field) for city in (456, 123)]}, trace, cities)
        self.assertIn("杭州 " + DAY + " 08:00 · 降水概率 90%", answer)
        self.assertIn("上海 " + DAY + " 08:00 · 降水概率 10%", answer)
        self.assertEqual([item["value"] for item in evidence], [90, 10])

    def test_city_recommendation_requires_comparable_evidence_in_requested_hours(self):
        from datetime import date
        from collection_agent import comparison_hours, grounded_answer
        cities = {123: CITY, 456: {"name": "杭州"}}
        requested = comparison_hours("上海和杭州明天下午两点哪里适合跑步", date(2026, 12, 1))
        self.assertEqual(requested, {DAY + "T14:00"})
        for h1, h2, f1, f2, allowed in [
            (8, 18, "temperature_2m", "pm2_5", False),
            (14, 14, "temperature_2m", "pm2_5", False),
            (8, 8, "pm2_5", "pm2_5", False),
            (14, 14, "pm2_5", "pm2_5", False),
        ]:
            trace, evidence = [], []
            for city, hour, field in [(123, h1, f1), (456, h2, f2)]:
                stamp = f"{DAY}T{hour:02}:00"
                trace.append(dict(args=dict(city_id=city, fields=[field]), units={},
                                  rows=[{"time": stamp, field: 12}]))
                evidence.append(dict(city_id=city, time=stamp, field=field))
            action = dict(preferred_city_id=123, evidence=evidence)
            answer, cited = grounded_answer(action, trace, cities, requested)
            self.assertEqual("更推荐在上海" in answer, allowed)
            self.assertEqual("依据不足" in answer, not allowed)
            self.assertEqual(len(cited), 2)
            afternoon = comparison_hours("明天下午", date(2026, 12, 1))
            self.assertIn("依据不足", grounded_answer(action, trace, cities, afternoon)[0])

    def test_running_recommendation_needs_all_five_fields_at_each_requested_hour(self):
        from collection_agent import FIELD_LABELS, RUNNING_COMPARISON_FIELDS, grounded_answer

        cities = {123: CITY, 456: {"name": "杭州"}}
        hours = {DAY + "T14:00", DAY + "T15:00"}
        fields = RUNNING_COMPARISON_FIELDS
        evidence = [dict(city_id=city, time=stamp, field=field)
                    for city in cities for stamp in sorted(hours) for field in fields]
        for scenario in ("complete", "missing", "unit"):
            with self.subTest(scenario=scenario):
                trace = [dict(args=dict(city_id=city, fields=fields),
                              units={field: ("mph" if scenario == "unit" and city == 456
                                             and field == "wind_speed_10m" else FIELD_LABELS[field][1])
                                     for field in fields},
                              rows=[{"time": stamp, **dict.fromkeys(fields, 12)}
                                    for stamp in sorted(hours)]) for city in cities]
                refs = [item for item in evidence if not (
                    scenario == "missing" and item["city_id"] == 456
                    and item["time"] == DAY + "T15:00" and item["field"] == "pm2_5")]
                answer, cited = grounded_answer(dict(preferred_city_id=123, evidence=refs), trace, cities, hours)
                self.assertEqual(len(cited), len(refs))
                if scenario == "complete":
                    self.assertIn("更推荐在上海", answer)
                else:
                    self.assertNotIn("更推荐在上海", answer)
                    self.assertIn("PM2.5" if scenario == "missing" else "风速", answer)
                    if scenario == "missing":
                        self.assertIn(DAY + "T15:00", answer)

    def test_city_conclusion_checked_against_independent_reference(self):
        from compare_collection import city_conclusion
        stamp = DAY + "T14:00"
        trace = []
        for city, rain in [("上海", 5), ("杭州", 95)]:
            weather = dict(time=[stamp], temperature_2m=[20], wind_speed_10m=[5],
                           precipitation_probability=[rain])
            air = dict(time=[stamp], pm2_5=[10], european_aqi=[20])
            for tool, hourly in [("fetch_weather", weather), ("fetch_air", air)]:
                trace.append(dict(city=city, tool=tool, raw_response=dict(hourly=hourly)))
        case = dict(trace=trace, requested_hours=[stamp])
        for preferred, status in [(123, "与规则一致"), (456, "与规则不一致"), (None, "未给出优选城市")]:
            check = city_conclusion(case, dict(recommended_city_id=preferred), {"上海":123, "杭州":456})
            self.assertEqual(check["status"], status)

    def test_stops_repeated_call(self):
        with patch("collection_agent.find_cities", return_value=[CITY]) as lookup:
            result = collect("上海", planner=lambda _: dict(tool="find_cities", city="上海"))
        self.assertEqual(result["status"], "error")
        lookup.assert_called_once()
