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
                        dict(tool="finish", message="降水概率 10%")])
        sample = {"hourly": {"time": [DAY+"T06:00", DAY+"T12:00"], "precipitation_probability": [10, 90]}}
        with patch("collection_agent.find_cities", return_value=[CITY]), patch("collection_agent.fetch_weather", return_value=sample):
            result = collect("上海明早会下雨吗", planner=lambda _: next(actions))
        self.assertEqual(result["status"], "finish")
        self.assertEqual(len(result["trace"][1]["rows"]), 1)

    def test_rejects_unconfirmed_city_before_request(self):
        with patch("collection_agent.fetch_air") as tool:
            result = collect("空气质量", planner=lambda _: dict(tool="fetch_air", city_id=99, start=6, end=12))
        self.assertEqual(result["status"], "error")
        tool.assert_not_called()

    def test_stops_repeated_call(self):
        with patch("collection_agent.find_cities", return_value=[CITY]) as lookup:
            result = collect("上海", planner=lambda _: dict(tool="find_cities", city="上海"))
        self.assertEqual(result["status"], "error")
        lookup.assert_called_once()
