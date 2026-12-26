import os
import socket
import unittest
from unittest.mock import patch

import api_client
import check_live
import knowledge
import semantic


class RetrievalTests(unittest.TestCase):
    def test_dense_only_and_reject(self):
        with patch("semantic.dense",return_value=[(1,.76),(0,.4)]):
            results=semantic.hybrid("两轮车阵雨",knowledge.CARDS,[])
            self.assertEqual(len(results),1)
            self.assertIn("深圳交警",results[0]["source"])
        with patch("semantic.dense",return_value=[(0,.34)]):
            self.assertFalse(semantic.hybrid("电影",knowledge.CARDS,[]))

    def test_failure_keeps_local_evidence(self):
        with patch.dict(os.environ,WEATHER_SEMANTIC="1"), patch("knowledge.model_available",return_value=False), \
                patch("semantic.hybrid",side_effect=ImportError):
            response=knowledge.answer("早晚温差怎么穿",None)
            self.assertIn("TF-IDF",response["backend"])
            self.assertTrue(response["sources"])

    def test_exact_agent_cells(self):
        step = dict(args=dict(city_id=1,fields=["rain"]),raw_response=dict(hourly=dict(time=["10:00"],rain=[42])))
        cells = [dict(city_id=1,field="rain",value=x,time="10:00") for x in (42, 24)]
        self.assertEqual(check_live.verified_cells(dict(trace=[step],cited_evidence=cells)),1)

    def test_network_diagnostics(self):
        with patch("urllib.request.getproxies",return_value={"https":"http://127.0.0.1:7890"}), \
                patch("urllib.request.proxy_bypass",return_value=False), \
                patch("socket.create_connection",side_effect=TimeoutError):
            self.assertIn("代理",api_client.network_hint(TimeoutError(),"example.org"))
            self.assertEqual(check_live.route("example.org")["state"],"连接超时")
        self.assertIn("DNS",api_client.network_hint(socket.gaierror(),"example.org"))

    @unittest.skipUnless(os.getenv("WEATHER_SEMANTIC")=="1","requires local BGE cache")
    def test_real_semantic(self):
        with patch("knowledge.model_available",return_value=False):
            result=knowledge.answer("早出晚归如何增减衣物",None)
        self.assertIn("BGE",result["backend"])
        self.assertIn("分层穿衣",result["sources"][0]["source"])
        self.assertGreater(result["sources"][0]["cosine"],.53)
