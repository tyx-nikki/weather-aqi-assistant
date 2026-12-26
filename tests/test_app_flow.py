import io,json,tempfile,unittest
from datetime import date,datetime,timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from zoneinfo import ZoneInfo
import api_client
import app as server
import parser
from api_client import DataError
from core import best_hour
CITY=dict(id=1796236,name='上海',admin1='上海市',country='中国',latitude=31.22222,longitude=121.45806,timezone='Asia/Shanghai')

class AppFlowTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.dbpatch=patch.object(server,'DATABASE',str(Path(self.tmp.name)/'app.sqlite3'));self.dbpatch.start();self.c=server.app.test_client()
  self.day=(datetime.now(ZoneInfo('Asia/Shanghai')).date()+timedelta(days=1)).isoformat();self.query=dict(city='上海',date=self.day,period='下午',activity='跑步',selected_city=CITY['id'])
  self.w=dict(timezone='Asia/Shanghai',hourly=dict(time=[self.day+'T12:00',self.day+'T13:00'],temperature_2m=[20,21],precipitation_probability=[10,75],wind_speed_10m=[5,20]))
  self.a=dict(timezone='Asia/Shanghai',hourly=dict(time=[self.day+'T12:00',self.day+'T13:00'],pm2_5=[10,55],european_aqi=[20,70]))
 def tearDown(self):self.dbpatch.stop();self.tmp.cleanup()
 def test_collection_cache_export_and_replay(self):
  with patch.object(server,'find_cities',return_value=[CITY]),patch.object(server,'fetch_forecasts',return_value=(self.w,self.a)) as fetch:
   first=self.c.post('/api/forecast',json=self.query);second=self.c.post('/api/forecast',json=self.query)
   self.assertEqual(first.status_code,200);self.assertEqual(second.status_code,200);self.assertEqual(fetch.call_count,1)
  a,b=first.get_json(),second.get_json();self.assertEqual(a['source_mode'],'live');self.assertEqual(b['source_mode'],'cache');self.assertEqual(a['fetched_at'],b['fetched_at']);self.assertEqual(a['best_hour']['time'],self.day+'T12:00')
  export=self.c.get(f"/api/history/{a['query_id']}/export.csv");self.assertEqual(export.status_code,200);self.assertTrue(export.data.startswith(b'\xef\xbb\xbf'));self.assertIn('上海',export.data.decode('utf-8-sig'))
  exported=self.c.get(f"/api/history/{a['query_id']}/export.json").get_json();self.assertEqual(exported['rows'],a['rows'])
  replay=self.c.get(f"/api/history/{a['query_id']}").get_json();self.assertEqual(replay['source_mode'],'snapshot');self.assertEqual(replay['fetched_at'],a['fetched_at'])
 def test_weather_alerts_are_for_display_only_and_saved_with_history(self):
  active = dict(status='active', alerts=[dict(headline='测试大风预警')], checked_at='2026-12-05T00:00:00Z')
  unavailable = dict(status='unavailable', alerts=[], checked_at='2026-12-05T00:01:00Z')
  with (patch.object(server,'find_cities',return_value=[CITY]),
        patch.object(server,'fetch_forecasts',return_value=(self.w,self.a)) as fetch,
        patch.object(server,'current_alerts',side_effect=[active,unavailable]) as alerts):
   selection = self.c.post('/api/forecast',json={**self.query,'selected_city':None})
   self.assertEqual(selection.status_code,409)
   alerts.assert_not_called()
   first, second = self.query_post(self.query), self.query_post(self.query)
   self.assertEqual(alerts.call_count,2)
   alerts.assert_called_with(CITY)
   fetch.assert_called_once()
   self.assertEqual(first['weather_alerts'],active)
   self.assertEqual(second['weather_alerts'],unavailable)
   for key in ('rows','best_hour','activity_window','recommendation','activity_candidates'):
    self.assertEqual(first.get(key),second.get(key))
   route = f'/api/history/{first["query_id"]}'
   self.assertEqual(self.c.get(route).json['weather_alerts'],active)
   self.assertEqual(self.c.get(route+'/export.json').json['weather_alerts'],active)
   self.assertNotIn('测试大风预警',self.c.get(route+'/export.csv').data.decode('utf-8-sig'))
   self.assertEqual(alerts.call_count,2)
  self.assertIn('官方天气预警', self.c.get('/').data.decode('utf-8'))

 def test_alert_protocol_interruption_preserves_forecast_and_replay(self):
  from http.client import IncompleteRead
  import weather_alerts
  with (patch.object(server, "find_cities", return_value=[CITY]),
        patch.object(server, "fetch_forecasts", return_value=(self.w, self.a)),
        patch.object(weather_alerts, "QWEATHER_API_HOST", "test.qweatherapi.com"),
        patch.object(weather_alerts, "QWEATHER_API_KEY", "fixture"),
        patch.object(weather_alerts, "build_opener") as opener):
   with patch.object(server, "current_alerts", return_value=dict(status="empty", alerts=[])):
    baseline = self.query_post(self.query)
   stream = opener.return_value.open.return_value.__enter__.return_value
   stream.read.side_effect = IncompleteRead(b"partial payload")
   result = self.query_post(self.query)
   stream.read.assert_called_once()
   self.assertEqual(result["weather_alerts"]["status"], "unavailable")
   for key in ("rows", "best_hour", "activity_window"):
    self.assertEqual(result[key], baseline[key])
   route = f'/api/history/{result["query_id"]}'
   for url in (route, route+"/export.json"):
    self.assertEqual(self.c.get(url).json["weather_alerts"], result["weather_alerts"])

 def test_history_keeps_changed_alerts_and_merges_rechecks(self):
  active = dict(status="active", alerts=[dict(id="A", description="大风")])
  updated = dict(status="active", alerts=[dict(id="A", description="大风增强")])
  empty = dict(status="empty", alerts=[])
  versions = [dict(item, checked_at=f"2026-12-06T08:0{i}:00Z")
              for i, item in enumerate([active, updated, empty, empty])]
  with (patch.object(server, "find_cities", return_value=[CITY]),
        patch.object(server, "fetch_forecasts", return_value=(self.w, self.a)) as fetch,
        patch.object(server, "current_alerts", side_effect=versions)):
   ids = [self.query_post(self.query)["query_id"] for _ in versions]
   fetch.assert_called_once()
  items = self.c.get("/api/history").json["items"]
  self.assertEqual([i["id"] for i in items], [ids[3], ids[1], ids[0]])
  for index in (0, 1, 3):
   self.assertEqual(self.c.get(f"/api/history/{ids[index]}").json["weather_alerts"], versions[index])

 def test_complete_cache_survives_partial_trip_and_activity_refresh(self):
  with patch.object(server, "find_cities", return_value=[CITY]):
   for params, reason in [(dict(departure_hour=12, return_hour=13), "返程 13:00"),
                          (dict(duration_hours=2), "连续 2 小时")]:
    query = dict(self.query, **params)
    with patch.object(server, "fetch_forecasts", return_value=(self.w,self.a)):
     baseline = self.query_post(dict(query, refresh=True))
    # 13:00 lacks air values. A separate complete 14:00 cannot bridge that gap.
    air = dict(hourly=dict(time=[self.day+"T12:00", self.day+"T14:00"],
                           pm2_5=[10,10], european_aqi=[20,20]))
    weather = dict(hourly={k: v+[self.day+"T14:00" if k=="time" else v[-1]]
                           for k,v in self.w["hourly"].items()})
    with patch.object(server, "fetch_forecasts", return_value=(weather,air)):
     result = self.query_post(dict(query, refresh=True))
     self.assertEqual(result["source_mode"], "stale")
     self.assertIn(reason, result["fallback_reason"])
     self.assertEqual(result["fetched_at"], baseline["fetched_at"])
     self.assertEqual(self.query_post(query)["rows"], baseline["rows"])

 def test_bad_weather_with_complete_values_replaces_cached_forecast(self):
  query = dict(self.query, duration_hours=2)
  with patch.object(server, "find_cities", return_value=[CITY]):
   with patch.object(server, "fetch_forecasts", return_value=(self.w,self.a)):
    self.query_post(query)
   weather = dict(hourly=dict(self.w["hourly"], precipitation_probability=[99,99]))
   with patch.object(server, "fetch_forecasts", return_value=(weather,self.a)):
    result = self.query_post(dict(query, refresh=True))
    self.assertEqual(result["source_mode"], "live")
    self.assertTrue(all(row["advice"]["level"]=="暂不推荐" for row in result["rows"]))
    self.assertEqual(self.query_post(query)["rows"], result["rows"])

 def test_force_refresh_fetches_again(self):
  with patch.object(server,'find_cities',return_value=[CITY]),patch.object(server,'fetch_forecasts',return_value=(self.w,self.a)) as fetch:
   self.c.post('/api/forecast',json=self.query);r=self.c.post('/api/forecast',json={**self.query,'refresh':True});self.assertEqual(fetch.call_count,2);self.assertEqual(r.get_json()['source_mode'],'live')
 def test_upstream_failure_can_show_dated_cache(self):
  with patch.object(server,'find_cities',return_value=[CITY]),patch.object(server,'fetch_forecasts',return_value=(self.w,self.a)):
   first=self.c.post('/api/forecast',json=self.query).get_json()
  with patch.object(server,'find_cities',return_value=[CITY]),patch.object(server,'fetch_forecasts',side_effect=DataError('offline')):
   r=self.c.post('/api/forecast',json={**self.query,'refresh':True}).get_json()
  self.assertEqual(r['source_mode'],'stale');self.assertEqual(r['fetched_at'],first['fetched_at'])
 def test_no_cache_reports_upstream_error(self):
  with patch.object(server,'find_cities',return_value=[CITY]),patch.object(server,'fetch_forecasts',side_effect=DataError('offline')):
   self.assertEqual(self.c.post('/api/forecast',json=self.query).status_code,502)
 def test_city_selection_before_fetch(self):
  with patch.object(server,'find_cities',return_value=[CITY]),patch.object(server,'fetch_forecasts') as fetch:
   r=self.c.post('/api/forecast',json={**self.query,'selected_city':None});self.assertEqual(r.status_code,409);self.assertTrue(r.get_json()['needs_selection']);fetch.assert_not_called()
 def test_health_and_unknown_export(self):
  self.assertEqual(self.c.get('/api/health').get_json()['status'],'ok');self.assertEqual(self.c.get('/api/history/999/export.csv').status_code,404);self.assertEqual(self.c.get('/api/history/1/export.exe').status_code,400)
 def test_non_text_and_empty_arrays(self):
  for value in [[],None,0]:self.assertEqual(self.c.post('/api/parse',json=value).status_code,400)
  self.assertEqual(self.c.post('/api/parse',json={'text':123}).status_code,400)

 def test_trip_preview_retry_and_persisted_recommendation(self):
  self.w["hourly"]["apparent_temperature"] = [17,11]
  self.w["hourly"]["precipitation_probability"] = [0,45]
  self.a["hourly"]["pm2_5"] = [55,10]
  query = dict(self.query, activity="骑行", departure_hour=12, return_hour=13)
  with patch.object(server,'find_cities',return_value=[CITY]),patch.object(server,'fetch_forecasts',return_value=(self.w,self.a)) as fetch,patch.object(server,'model_available',return_value=True):
   preview = self.query_post(query)
   self.assertIsNone(preview["recommendation"])
   self.assertIn("雨衣", str(preview["rule_outfit"]))
   self.assertIn("降温 6°C", str(preview["rule_outfit"]))
   self.assertEqual(preview["trip_evidence"]["apparent_temperature_change"], -6)
   self.assertIn("PM2.5 55", preview["trip_evidence"]["legs"][0]["advice"]["reasons"][0])
   route = f'/api/history/{preview["query_id"]}'
   reply = dict(departure="穿薄长袖", carry="带外套和骑行雨衣", return_adjustment="返程穿上外套")
   with patch("recommendations.request_model_json", side_effect=[parser.ModelTimeout("生成超时，请重试"), (reply, {"model":"fixture"})]) as model:
    self.assertEqual(self.c.post(route + "/recommendation").status_code, 504)
    self.assertIsNone(self.c.get(route).json["recommendation"])
    self.assertEqual(self.c.get(route).json["rule_outfit"], preview["rule_outfit"])
    generated = self.c.post(route + "/recommendation").json
    self.assertEqual(self.c.post(route + "/recommendation").json, generated)
    self.assertEqual(model.call_count, 2)
   fetch.assert_called_once()
  self.assertEqual(self.c.get(route).json["recommendation"], generated)
  self.assertEqual(self.c.get(route + "/export.json").json["recommendation"], generated)
  csv_rows = self.c.get(route + "/export.csv").data.decode("utf-8-sig")
  self.assertIn("体感 °C", csv_rows)
  self.assertIn(f"去程,{self.day}T12:00,20,17", csv_rows)
  self.assertIn(f"返程,{self.day}T13:00,21,11", csv_rows)

 def test_single_leg_missing_weather_and_model(self):
  with patch.object(server,'find_cities',return_value=[CITY]),patch.object(server,'fetch_forecasts',return_value=(self.w,self.a)),patch.object(server,'model_available',return_value=False):
   preview = self.query_post(dict(self.query, departure_hour=8))
   self.assertEqual(len(preview["trip_evidence"]["legs"]), 1)
   self.assertIsNone(preview["trip_evidence"]["legs"][0]["apparent_temperature"])
   self.assertEqual(self.c.post(f'/api/history/{preview["query_id"]}/recommendation').status_code, 503)

 def test_model_cannot_select_blocked_window(self):
  w, a = self.w["hourly"], self.a["hourly"]
  for field in (w, a):
   field["time"] = [f"{self.day}T{hour}:00" for hour in (12,13,14,15)]
  w.update(temperature_2m=[20]*4, precipitation_probability=[5,5,5,90], wind_speed_10m=[10,11,20,10])
  a.update(pm2_5=[5]*4, european_aqi=[10]*4)
  with patch.object(server,'find_cities',return_value=[CITY]),patch.object(server,'fetch_forecasts',return_value=(self.w,self.a)),patch.object(server,'model_available',return_value=True):
   for pref, hour in (("怕风",12),("尽量晚出发",13)):
    with patch.object(server, "model_available", return_value=False):
     preview = self.query_post(dict(self.query, duration_hours=2, preference=pref))
    self.assertEqual(len(preview["activity_candidates"]), 2)
    self.assertEqual(preview["activity_window"]["id"], f"{self.day}T12:00")
    self.assertEqual(preview["recommendation"]["method"], "rule")
    self.assertEqual(preview["recommendation"]["window"]["start"], f"{self.day}T{hour}:00")
   pref = "尽量晚，但风明显更大就早点走"
   preview = self.query_post(dict(self.query, duration_hours=2, preference=pref))
   route = f'/api/history/{preview["query_id"]}'
   with patch("recommendations.request_model_json", return_value=({"window_id": f"{self.day}T14:00", "reason":"测试"}, {"model":"fixture"})):
    self.assertEqual(self.c.post(route + "/recommendation").status_code, 502)
   with patch("recommendations.request_model_json", return_value=({"window_id": f"{self.day}T12:00", "reason":pref}, {"model":"fixture"})):
    self.assertEqual(self.c.post(route + "/recommendation").json["window"]["id"], f"{self.day}T12:00")
   one = self.query_post(dict(self.query, duration_hours=3, preference="怕风"))
   self.assertEqual(len(one["activity_candidates"]), 1)
   self.assertNotIn("recommendation", one)
   none = self.query_post(dict(self.query, duration_hours=4, preference="怕风"))
   self.assertEqual(none["activity_candidates"], [])
   self.assertNotIn("recommendation", none)

 def test_invalid_upstream_pair_preserves_cache(self):
  with patch.object(server,'find_cities',return_value=[CITY]):
   with patch.object(server,'fetch_forecasts',return_value=(self.w,self.a)):
    initial = self.query_post(self.query)
   with patch.object(server,'fetch_forecasts',return_value=(self.w, {"hourly":{"time": self.a["hourly"]["time"]}})):
    stale = self.query_post(dict(self.query, refresh=True))
   self.assertEqual(stale["source_mode"], "stale")
   self.assertEqual(stale["rows"], initial["rows"])
   self.assertIn("空气质量", stale["fallback_reason"])
   again = self.query_post(self.query)
   self.assertEqual(again["source_mode"], "cache")
   for key in ("rows", "activity_window", "fetched_at"):
    self.assertEqual(again[key], initial[key])

 def test_cache_overlap_is_checked_within_requested_period_or_trip(self):
  for query in (self.query, dict(self.query, departure_hour=12, return_hour=13)):
   with self.subTest(query=query), patch.object(server, "find_cities", return_value=[CITY]):
    with patch.object(server, "fetch_forecasts", return_value=(self.w, self.a)):
     first = self.query_post(dict(query, refresh=True))
    # Both sources cover 08:00, outside the two requested hours.
    weather = {"hourly": dict(self.w["hourly"], time=[self.day+"T08:00", self.day+"T12:00"])}
    air = {"hourly": dict(self.a["hourly"], time=[self.day+"T08:00", self.day+"T13:00"])}
    with patch.object(server, "fetch_forecasts", return_value=(weather, air)):
     fallback = self.query_post(dict(query, refresh=True))
     self.assertEqual(fallback["source_mode"], "stale")
     self.assertIn("共同可用", fallback["fallback_reason"])
     self.assertEqual(fallback["fetched_at"], first["fetched_at"])
     self.assertEqual(self.query_post(query)["rows"], first["rows"])

 def test_disjoint_sources_without_usable_cache_show_partial_rows(self):
  air = {"hourly": dict(self.a["hourly"], time=[self.day+"T14:00", self.day+"T15:00"])}
  with patch.object(server, "find_cities", return_value=[CITY]), patch.object(
       server, "fetch_forecasts", return_value=(self.w, air)) as fetch:
   for _ in range(2):
    preview = self.query_post(self.query)
    self.assertTrue(all(not row["complete"] for row in preview["rows"]))
    self.assertIsNone(preview["best_hour"])
   self.assertEqual(fetch.call_count, 2)

 def test_invalid_air_without_cache_or_with_one_missing_hour(self):
  with patch.object(server, "find_cities", return_value=[CITY]):
   with patch.object(server, "fetch_forecasts", return_value=(self.w, {"hourly": {"time": self.a["hourly"]["time"]}})):
    response = self.c.post("/api/forecast", json=self.query)
    self.assertEqual(response.status_code, 502)
    self.assertIn("空气质量", response.json["error"])
   self.a["hourly"]["pm2_5"][0] = None
   with patch.object(server, "fetch_forecasts", return_value=(self.w, self.a)):
    preview = self.query_post(self.query)
    self.assertEqual(preview["source_mode"], "live")
    self.assertIsNone(preview["rows"][0]["pm2_5"])
    self.assertEqual(preview["rows"][1]["pm2_5"], 55)

 def test_trip_sentences_through_api(self):
  for text, arrival in (("明天在上海早上八点骑车出门，晚上六点回家", 18),
                        ("明天早上八点在上海骑车上课，中午一点回家", 13)):
   response = self.c.post("/api/parse", json={"text": text, "method": "auto"})
   self.assertEqual(response.status_code, 200)
   actual = response.json
   self.assertEqual([actual[k] for k in ("city", "activity", "departure_hour", "return_hour")],
                    ["上海", "骑行", 8, arrival])

 def test_benchmark_uses_same_city_and_compares_target_day(self):
  import verify_live
  with patch.object(verify_live, "fetch_weather", return_value=self.w) as weather, patch.object(
       verify_live, "fetch_air", return_value=self.a) as air, patch.object(
       verify_live, "fetch_forecasts", return_value=(self.w, self.a)) as parallel:
   runs = verify_live.benchmark(CITY, self.day)
   for tool in (weather, air, parallel):
    self.assertEqual(tool.call_count, 3)
    self.assertTrue(all(call.args == (CITY,) for call in tool.call_args_list))
  self.assertEqual(len(runs), 3)
  for run in runs:
   self.assertEqual(set(run["elapsed_ms"]), {"serial", "parallel"})
   self.assertEqual(run["rows"], {"serial": 2, "parallel": 2})
   self.assertTrue(run["matching_merged_rows"])

 def query_post(self, query):
  response = self.c.post('/api/forecast', json=query)
  self.assertEqual(response.status_code, 200, response.json)
  return response.json


class ParserFlowTests(unittest.TestCase):
 def test_explicit_date_is_calculated_after_model_extracts(self):
  data={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(dict(city='杭州',date='',period='晚上',activity='骑行'),ensure_ascii=False)}}],'model':'test','usage':{}}
  with patch.object(parser,'model_available',return_value=True),patch.object(parser,'MODEL_BASE_URL','https://example.com'),patch.object(parser.urllib.request,'urlopen',return_value=io.BytesIO(json.dumps(data).encode())):
   detail=parser.model_parse_detailed('今天晚上在杭州骑行',date(2026,11,15))
  self.assertEqual(detail['parsed']['date'],'');self.assertEqual(detail['result']['date'],'2026-11-15')
 def test_ambiguous_dates_are_not_normalized(self):
  with self.assertRaises(ValueError):parser.explicit_date('明天或者后天',date(2026,11,15))
 def test_auto_uses_rule_before_model(self):
  with patch.object(parser,'model_parse') as model:
   result,method=parser.auto_parse('明天下午在上海跑步');self.assertEqual(method,'rule');model.assert_not_called()
 def test_auto_uses_model_for_colloquial_input(self):
  expected=dict(city='上海',date='2026-11-16',period='下午',activity='跑步')
  with patch.object(parser,'model_available',return_value=True),patch.object(parser,'model_parse',return_value=expected) as model:
   result,method=parser.auto_parse('明天下午想去上海跑个步');self.assertEqual(method,'model');self.assertEqual(result,expected);model.assert_called_once()
 def test_city_with_he_character(self):
  self.assertEqual(parser.rule_parse('明天下午在呼和浩特跑步')['city'],'呼和浩特')
 def test_best_hour_excludes_incomplete_rows(self):
  self.assertIsNone(best_hour([{'complete':False}]))

class TripParserTests(unittest.TestCase):
 def test_round_trip_and_clarification(self):
  today = date(2026,12,2)
  base = "明天早上八点在上海骑车上课"
  parsed = parser.trip_parse(base+"，晚上六点回家，穿什么？", "auto", today)
  self.assertEqual((parsed["date"], parsed["city"], parsed["activity"], parsed["departure_hour"], parsed["return_hour"]),
                   ("2026-12-03","上海","骑行",8,18))
  self.assertIsNone(parser.trip_parse(base+"，穿什么？", "auto", today)["return_hour"])
  for text in ("，晚上回来", "，晚上六点半回来", "晚上回来", "，早上七点回来"):
   self.assertTrue(parser.trip_parse(base + text, "auto", today)["clarification"])
  self.assertIsNone(parser.trip_parse("明天下午在上海跑步", "auto", today))


class ParallelCollectionTests(unittest.TestCase):
 def test_both_sources_start_before_either_returns(self):
  barrier = Barrier(2, timeout=3)

  def fetch(source):
   def reply(city):
    barrier.wait()
    return (source, city["id"])
   return reply

  with patch.object(api_client, "fetch_weather", side_effect=fetch("weather")), patch.object(api_client, "fetch_air", side_effect=fetch("air")):
   self.assertEqual(api_client.fetch_forecasts(CITY), (("weather", CITY["id"]), ("air", CITY["id"])))


if __name__=='__main__':unittest.main()
