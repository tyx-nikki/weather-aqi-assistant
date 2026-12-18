import gzip
import io
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import weather_alerts as service


CITY = dict(latitude=31.22222, longitude=121.45806)
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
HOST = "project.example.qweatherapi.com"


def notice(id, code="alert", supersedes=(), **fields):
    return dict(id=id, senderName="测试气象台", headline="测试大风预警",
                messageType=dict(code=code, supersedes=list(supersedes)), **fields)


class WeatherAlertsTests(unittest.TestCase):
    def test_updates_remove_replaced_alerts_and_cancellations(self):
        data = dict(metadata={"attributions": ["数据来源说明"]}, alerts=[
            notice("1"), notice("2", "update", ["1"]), notice("3"),
            notice("4", "cancel", ["3"]), notice("2", "update", ["1"]),
            notice("5", expireTime="2026-12-04T22:00Z"),
        ])
        alerts, credits = service.parse_alerts(data, NOW)
        self.assertEqual([item["id"] for item in alerts], ["2"])
        self.assertEqual(alerts[0]["message_type"], "update")
        self.assertEqual(alerts[0]["expires_at"], "")
        self.assertEqual(credits, ["数据来源说明"])

    def test_zero_result_is_not_the_same_as_invalid_payload(self):
        self.assertEqual(service.parse_alerts({"metadata": {"zeroResult": True}}, NOW), ([], []))
        for payload in ({}, {"metadata": {}}, {"metadata": {}, "alerts": [None]},
                        {"metadata": {}, "alerts": [notice("1", "unknown")]}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                service.parse_alerts(payload, NOW)

    def test_credentials_not_sent_if_missing_or_host_is_invalid(self):
        for host, key, status in (("", "", "unconfigured"),
                                  (HOST, "", "configuration_error"),
                                  (HOST + ".example.org", "mock-key", "configuration_error")):
            with (self.subTest(host=host), patch.object(service, "QWEATHER_API_HOST", host),
                  patch.object(service, "QWEATHER_API_KEY", key),
                  patch.object(service, "build_opener") as opener):
                self.assertEqual(service.current_alerts(CITY)["status"], status)
                opener.assert_not_called()

    @patch.object(service, "QWEATHER_API_HOST", HOST)
    @patch.object(service, "QWEATHER_API_KEY", "mock-key")
    def test_request_uses_point_supports_gzip_and_keeps_key_out_of_result(self):
        payload = dict(metadata={"zeroResult": False}, alerts=[notice("1", instruction="暂停室外活动")])
        body = gzip.compress(json.dumps(payload).encode())
        with patch.object(service, "build_opener") as builder:
            builder.return_value.open.return_value = io.BytesIO(body)
            result = service.current_alerts(CITY)
            request = builder.return_value.open.call_args.args[0]
            self.assertIn("/weatheralert/v1/current/31.22/121.46", request.full_url)
            self.assertNotIn("mock-key", request.full_url)
            self.assertEqual(request.headers["X-qw-api-key"], "mock-key")
            self.assertIsInstance(builder.call_args.args[0], service.NoRedirect)
        self.assertEqual(result["status"], "active")
        self.assertEqual(result["alerts"][0]["instruction"], "暂停室外活动")
        self.assertNotIn("mock-key", json.dumps(result))

    @patch.object(service, "QWEATHER_API_HOST", HOST)
    @patch.object(service, "QWEATHER_API_KEY", "mock-key")
    def test_timeout_and_bad_response_report_unavailable(self):
        with patch.object(service, "build_opener") as builder:
            opener = builder.return_value.open
            opener.side_effect = TimeoutError
            self.assertEqual(service.current_alerts(CITY)["status"], "unavailable")
            opener.side_effect = None
            for body in (b"\x1f\x8b broken", b"not-json"):
                opener.return_value = io.BytesIO(body)
                self.assertEqual(service.current_alerts(CITY)["status"], "unavailable")
