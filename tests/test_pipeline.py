import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import bulletins
import knowledge
import pipeline
from core import merge_forecasts, score_parts
from evaluate_fusion import report

URL = bulletins.ROOT + "/nw4411/20250126/news.html"


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def test_links_and_article(self):
        page = f'<a href="{URL}">寒潮</a><a href="https://other.example/">寒潮</a>'
        self.assertEqual(bulletins.links(page), {URL: "寒潮"})
        doc = bulletins.extract(URL, "寒潮", "<script>高温</script><p>上海中心气象台解除寒潮蓝色预警。</p>")
        self.assertEqual(doc["events"][0]["action"], "解除")
        self.assertNotIn("高温", doc["body"])
        pipeline.schema(self.db)
        self.assertEqual([pipeline.news_insert(self.db, doc, "now") for _ in range(2)], [1, 0])

    def test_robot_policy(self):
        for policy in ("User-agent: *\nDisallow: /nw4411/", "<html>error"):
            with patch("bulletins.read", return_value=policy) as read, self.assertRaises(ValueError):
                list(bulletins.crawl())
            read.assert_called_once()

    def test_robots_404_is_distinct_from_outage(self):
        from urllib.error import HTTPError
        for code in (403, 404, 410, 429, 503):
            error = HTTPError(bulletins.ROOT+"/robots.txt",code,"test",{},None)
            with patch("bulletins.read",side_effect=[error, f'上海要闻<a href="{URL}">寒潮</a>',
                       "<p>上海中心气象台发布寒潮蓝色预警。</p>"]) as read, patch("bulletins.time.sleep"):
                if code in (404,410):
                    self.assertEqual(len(list(bulletins.crawl())),1)
                else:
                    with self.assertRaises(HTTPError):
                        list(bulletins.crawl())
                    read.assert_called_once()

    def test_html_flow(self):
        with patch("bulletins.read", side_effect=["User-agent: *\nAllow: /",
                f'上海要闻<a href="{URL}">寒潮</a>', "<p>上海中心气象台发布寒潮蓝色预警。</p>"]), patch("bulletins.time.sleep"):
            self.assertEqual(list(bulletins.crawl())[0]["published"], "2025-01-26")

    def test_extract_only_copied_evidence(self):
        quote = "寒潮信号调整为蓝色预警"
        doc = dict(body=quote, events=[])
        result = {"events": [dict(kind="寒潮", level=color, quote=quote) for color in ("红色","蓝色")]}
        with patch("parser.model_available", return_value=True), patch("parser.request_model_json", return_value=(result, {})):
            bulletins.enrich_events(doc)
        self.assertEqual([e["level"] for e in doc["events"]], ["蓝色"])

    def test_import_demo_and_revisions(self):
        pipeline.demo(self.db)
        raw = self.db.execute("SELECT raw FROM batches ORDER BY id DESC LIMIT 1").fetchone()[0]
        w, a, _ = json.loads(raw)
        w["hourly"]["temperature_2m"][0] += 2
        with patch("pipeline.fetch_forecasts", return_value=(w, a)) as fetch:
            pipeline.run(self.db, ["上海"], False)
            pipeline.run(self.db, ["上海"], False)
            fetch.assert_called_once()
        result = pipeline.dashboard(self.db, "上海")
        self.assertEqual(result["revisions"][0]["delta"], 2)
        self.assertEqual(len(result["series"]), 120)

    def test_batch_selection_and_quality(self):
        pipeline.demo(self.db)
        data = pipeline.dashboard(self.db, "上海", 1)
        quality = {r["field"]:r for r in data["quality"]}
        self.assertEqual(data["stats"]["jobs"], 3)
        self.assertEqual(quality["pm"]["missing"], 15)
        self.assertEqual(quality["pm"]["first"], "2026-11-15T09:00")
        self.assertTrue(quality["feels"]["absent"])
        self.assertEqual(len(data["experiment"]["cases"]), 12)
        self.assertEqual(report()["three_batches"]["eligible"], 42)
        with self.assertRaises(ValueError):
            pipeline.dashboard(self.db, "杭州", 1)

    def test_retry_failed_only(self):
        with patch("pipeline.fetch_forecasts", side_effect=TimeoutError) as fetch:
            pipeline.run(self.db, ["上海"], False)
            pipeline.run(self.db, ["上海"], False)
            self.assertEqual(fetch.call_count, 1)
            pipeline.run(self.db, ["上海"], False, retry_failed=True)
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(self.db.execute("SELECT count(*) FROM batches").fetchone()[0], 2)

    def test_saved_document_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"article.html"
            path.write_text("<title>低温</title><p>上海中心气象台发布低温黄色预警。</p>", encoding="utf8")
            with self.assertRaises(ValueError):
                pipeline.import_html(self.db, "https://example.org/", path)
            self.assertEqual(pipeline.import_html(self.db, URL, path), 1)
            self.assertEqual(pipeline.import_html(self.db, URL, path), 0)
            notices = pipeline.dashboard(self.db, "上海")["news"]
            self.assertEqual(len(notices), 1)
            self.assertTrue(notices[0]["offline"])

    def test_failure_isolated(self):
        with patch("pipeline.fetch_forecasts", side_effect=TimeoutError):
            pipeline.run(self.db, ["上海","杭州"], False)
        self.assertEqual(self.db.execute("SELECT count(*) FROM batches WHERE status='失败'").fetchone()[0], 2)

    def test_conversion(self):
        t = ["2026-12-01T12:00"]
        w = dict(hourly=dict(time=t, temperature_2m=[50], wind_speed_10m=[5]),
                 hourly_units=dict(temperature_2m="°F", wind_speed_10m="m/s"))
        a = dict(hourly=dict(time=t, pm2_5=[.015]), hourly_units=dict(pm2_5="mg/m³"))
        row = merge_forecasts(w, a)[0]
        self.assertEqual((row["temperature_2m"], row["wind_speed_10m"], row["pm2_5"]), (10,18,15))
        self.assertEqual(w["hourly"]["temperature_2m"], [50])
        a["hourly_units"]["pm2_5"] = "ppm"
        with self.assertRaises(ValueError):
            merge_forecasts(w, a)

    def test_no_double_count(self):
        row = dict(advice={"activity":"跑步"}, precipitation_probability=0, wind_speed_10m=0,
                   pm2_5=25, european_aqi=40, temperature_2m=16)
        self.assertEqual(score_parts(row)["空气"], .2)
        self.assertEqual(report()["summary"]["legacy_comparison"]["blocked"], 4)


class KnowledgeTests(unittest.TestCase):
    def test_retrieval(self):
        self.assertIn("深圳交警", knowledge.retrieve("雨天骑行带什么雨具")[0]["source"])
        self.assertEqual(knowledge.retrieve("量子力学"), [])

    def test_grounding_and_out_of_scope(self):
        record = json.loads(pipeline.DEMO.read_text(encoding="utf8"))["queries"]["4"]
        with patch("knowledge.model_available",return_value=False):
            evidence = knowledge.answer("为什么这段时间不适合跑步",record)
            self.assertIn("PM2.5", evidence["answer"])
            self.assertIn("12:00", evidence["answer"])
            self.assertIn(str(record["rows"][0]["pm2_5"]), evidence["answer"])
            self.assertFalse(knowledge.retrieve("明天我想吃什么"))
            self.assertEqual(knowledge.answer("上海历史寒潮报道",None,
                [("高温","上海历史报道 高温","高温","")])["mode"],"未命中")

    def test_generation_and_fallback(self):
        for text, ids, ok in [("建议分层穿衣",[1],True),("气温99度",[1],False),("穿衣",[9],False)]:
            with patch("knowledge.model_available", return_value=True), patch("knowledge.request_model_json",
                    return_value=({"answer":text, "citations":ids},{})):
                result = knowledge.answer("早晚温差大怎么穿", None)
                self.assertEqual(result["mode"] == "检索增强生成", ok)

    def test_replay_qa(self):
        import demo
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "DATABASE", str(Path(tmp)/"demo.sqlite3")), patch(
                "knowledge.model_available", return_value=False):
            demo.seed()
            c = app.app.test_client()
            data = c.post("/api/ask", json={"question":"雨天骑车穿什么", "query_id":3}).json
            self.assertIn("雨衣", data["context"])
            self.assertEqual(c.get("/api/history/4/export.csv").status_code,200)

    def test_ask_without_monitor(self):
        client = app.app.test_client()
        page = client.get("/ask?query=3")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'id="qa"', page.data)
        self.assertNotIn(b'id="dataset"', page.data)
        self.assertIn(b'href="/ask"', client.get("/").data)

    def test_archive_terms(self):
        docs = [("申城飞雪","上海高空看到雪花，近地面为雨。","飞雪",URL)]
        with patch("knowledge.model_available",return_value=False):
            self.assertEqual(knowledge.answer("上海最近有降雪报道吗？",None,docs)["sources"][0]["url"],URL)
            self.assertEqual(knowledge.answer("上海最近有寒潮报道吗？",None,docs)["sources"],[])

    def test_routes(self):
        client = app.app.test_client()
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "DATABASE", str(Path(tmp)/"db.sqlite3")), \
                patch("knowledge.model_available", return_value=False):
            self.assertEqual(client.get("/lab").status_code, 200)
            self.assertEqual(len(client.get("/api/monitor?demo=1").json["series"]),120)
            self.assertFalse(client.get("/api/monitor").json["logs"])
            self.assertEqual(client.post("/api/ask", json={"question":"雨天骑行"}).json["mode"], "本地检索")
            self.assertEqual(client.post("/api/ask", json={"question":"雨天骑行","query_id":42}).status_code,404)
            with patch("app.model_available", return_value=True), patch("collection_agent.collect",
                    return_value=dict(trace=[dict(tool="fetch_air")],answer="已查询",status="finish")):
                response = client.post("/api/ask", json={"question":"上海空气质量","agent":True})
                self.assertEqual(response.json["sources"][0]["source"], "fetch_air")
