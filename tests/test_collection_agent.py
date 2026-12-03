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

    def test_stops_repeated_call(self):
        with patch("collection_agent.find_cities", return_value=[CITY]) as lookup:
            result = collect("上海", planner=lambda _: dict(tool="find_cities", city="上海"))
        self.assertEqual(result["status"], "error")
        lookup.assert_called_once()
