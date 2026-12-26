"""Diagnose the active Python network path and verify independent live stages."""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import socket
import sqlite3
import time
import urllib.request
from urllib.parse import urlsplit
from datetime import datetime, timezone


def verified_cells(report):
    raw = {}
    for step in report['trace']:
        hourly = step.get('raw_response',{}).get('hourly',{})
        for field in step['args'].get('fields',[]):
            for stamp, value in zip(hourly.get('time',[]),hourly.get(field,[])):
                raw[step['args']['city_id'],stamp,field] = value
    return sum(c.get('value') is not None and c['value']==raw.get((c['city_id'],c['time'],c['field']))
               for c in report['cited_evidence'])

ROOT = Path(__file__).resolve().parent
HOSTS = ["api.open-meteo.com", "air-quality-api.open-meteo.com",
         "geocoding-api.open-meteo.com", "www.shanghai.gov.cn", "api.deepseek.com"]


def route(host):
    proxy = urllib.request.getproxies().get("https") if not urllib.request.proxy_bypass(host) else None
    started = time.monotonic()
    path = "系统代理" if proxy else "直连"
    try:
        target = urlsplit(proxy if "://" in proxy else "http://"+proxy) if proxy else None
        address = (target.hostname, target.port or 80) if target else (host,443)
        with socket.create_connection(address, timeout=4):
            state = "可连接"
    except socket.gaierror:
        state = "域名解析失败"
    except TimeoutError:
        state = "连接超时"
    except (OSError, ValueError, TypeError) as exc:
        state = type(exc).__name__
    return dict(path=path, state=state, ms=round(1000*(time.monotonic()-started)))


def use_lab5():
    from dotenv import dotenv_values
    settings = dotenv_values(ROOT.parent/"lab5"/".env", encoding="utf-8-sig", interpolate=False)
    key = settings.get("LLM_API_KEY")
    if not key:
        raise SystemExit("Lab5 未配置 LLM_API_KEY")
    os.environ.update(MODEL_BASE_URL="https://api.deepseek.com", MODEL_NAME="deepseek-flash", MODEL_API_KEY=key)


def check(args):
    if args.lab5:
        use_lab5()
        os.environ.setdefault("WEATHER_SEMANTIC","1")
    import pipeline
    from parser import model_available, request_model_json
    from knowledge import answer
    from collection_agent import collect
    from weather_alerts import current_alerts
    from config import DATABASE
    from api_client import find_cities
    folder = ROOT/"data"/("check-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    folder.mkdir(parents=True)
    output = folder/"checks.json"
    print("本次记录", output, flush=True)
    results = {"utc":datetime.now(timezone.utc).isoformat()}
    def record(label, status, details):
        results[label] = dict(status=status, details=details)
        output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")
        print(label, status, flush=True)

    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        network = dict(zip(HOSTS,pool.map(route,HOSTS)))
    record("网络路径","已检测",network)
    for host, item in network.items():
        print(host, item["path"], item["state"], flush=True)
    def ready(*hosts):
        return all(network[h]["state"]=="可连接" for h in hosts)

    if ready(*HOSTS[:2]) or ready(HOSTS[3]):
        Path(DATABASE).parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(DATABASE,timeout=15)
        try:
            pipeline.run(db, ["上海"] if ready(*HOSTS[:2]) else [], ready(HOSTS[3]),retry_failed=True)
            logs = pipeline.dashboard(db,"上海")["logs"]
            for name in ("上海","上海要闻"):
                item = next((x for x in logs if x["city"]==name),None)
                if item:
                    record(name,item["status"],item)
        finally:
            db.close()
    else:
        record("采集","未通过","连接失败，未请求上游")
    if ready(HOSTS[2]):
        try:
            matches = find_cities("上海")
            record("选点","通过" if matches else "无匹配",len(matches))
        except Exception as exc:
            record("选点","未通过", type(exc).__name__)
    alerts = current_alerts(dict(latitude=31.22222, longitude=121.45806))
    record("和风预警",alerts["status"],len(alerts["alerts"]))
    if not model_available() or not ready(HOSTS[4]):
        record("生成模型","跳过","未配置模型" if not model_available() else "模型网络不可达")
        return
    sample = json.loads(pipeline.DEMO.read_text(encoding="utf8"))
    try:
        rag = answer("下雨骑车穿什么，返程带什么？",sample["queries"]["3"])
        record("知识问答",rag["mode"],rag)
    except Exception as exc:
        record("知识问答","未通过",type(exc).__name__)
    try:
        sentence = "上海中心气象台发布今年第二个寒潮蓝色预警信号。"
        extracted, meta = request_model_json("仅从报道抽取预警，返回 JSON，kind 为灾害名，level 为颜色（含色字），quote 为逐字原文。", sentence)
        quote = extracted.get("quote")
        ok = (extracted.get("kind")=="寒潮" and extracted.get("level")=="蓝色"
              and isinstance(quote,str) and "寒潮蓝色预警" in quote and quote in sentence)
        record("报道抽取","通过" if ok else "待检查",dict(model=meta["model"], fields=extracted))
    except Exception as exc:
        record("报道抽取","未通过",type(exc).__name__)
    for q in ["明天适合跑步吗？","上海明天上午骑车会下雨吗？"]:
        if "上海" in q and not ready(*HOSTS[:3]):
            continue
        report = collect(q, choose=lambda options: next((c["id"] for c in options if c["id"]==1796236),None))
        report["verified_cells"] = verified_cells(report)
        record(q,report["status"], report)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--lab5", action="store_true", help="仅本进程复用 Lab5 的 DeepSeek 密钥")
    check(cli.parse_args())
