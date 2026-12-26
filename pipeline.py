"""Run once or poll on hourly UTC boundaries. No scheduler inside Flask."""
import argparse
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from api_client import fetch_forecasts
from bulletins import crawl
from config import DATABASE

CITIES = {"上海": (31.22222, 121.45806), "北京": (39.9075, 116.39723),
          "杭州": (30.29365, 120.16142), "广州": (23.11667, 113.25), "成都": (30.66667, 104.06667)}
FIELDS = ("temperature_2m", "apparent_temperature", "precipitation_probability",
          "wind_speed_10m", "pm2_5", "european_aqi")
DEMO = Path(__file__).parent / "docs/examples/shanghai-demo.json"


def schema(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS batches(
      id INTEGER PRIMARY KEY, city TEXT, slot TEXT, fetched TEXT, status TEXT, note TEXT,
      ms INTEGER, raw TEXT, UNIQUE(city,slot));
    CREATE TABLE IF NOT EXISTS hourly_records(
      batch INTEGER, target TEXT, temp REAL, feels REAL, rain REAL, wind REAL, pm REAL, aqi REAL,
      complete INTEGER, PRIMARY KEY(batch,target));
    CREATE TABLE IF NOT EXISTS offline_sources(
      digest TEXT PRIMARY KEY, filename TEXT, imported TEXT);
    CREATE TABLE IF NOT EXISTS news(
      digest TEXT PRIMARY KEY, url TEXT, title TEXT, published TEXT, body TEXT, events TEXT, fetched TEXT);
    """)


def store(db, key, weather, air, city):
    from app import usable_forecast_pair
    rows = usable_forecast_pair(weather, air, city)
    db.executemany("INSERT INTO hourly_records VALUES(?,?,?,?,?,?,?,?,?)",
                   [(key, r["time"], *(r.get(f) for f in FIELDS), r["complete"]) for r in rows])
    db.execute("UPDATE batches SET raw=? WHERE id=?", (json.dumps([weather, air, city], ensure_ascii=False), key))
    count = sum(r["complete"] for r in rows)
    return f"{count}/{len(rows)} 小时完整", count == len(rows) == 120


def news_insert(db, doc, stamp):
    return db.execute("INSERT OR IGNORE INTO news VALUES(?,?,?,?,?,?,?)",
                      (doc["digest"], doc["url"], doc["title"], doc["published"], doc["body"],
                       json.dumps(doc["events"], ensure_ascii=False), stamp)).rowcount


def import_html(db, url, path):
    from bulletins import saved_article
    schema(db)
    with path.open("rb") as stream:
        doc = saved_article(url, stream.read(2_000_001))
    stamp = now()
    with db:
        added = news_insert(db, doc, stamp)
        if added:
            db.execute("INSERT INTO offline_sources VALUES(?,?,?)", (doc["digest"], path.name, stamp))
        db.execute("INSERT INTO batches(city,fetched,status,note) VALUES(?,?,?,?)",
                   ("HTML 导入", stamp, "成功", ("已导入" if added else "已去重")+" · "+doc["title"]))
    return added


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run(db, cities, web=True, enrich=False, retry_failed=False):
    schema(db)
    stamp = now()
    with db:
        db.execute("""UPDATE batches SET status='中断',note='采集超过 15 分钟未完成'
                      WHERE status='采集中' AND datetime(fetched)<datetime('now','-15 minutes')""")
    for city in [*cities, *(["上海要闻"] if web else [])]:
        slot = stamp[:13] if city in CITIES else stamp[:10]
        with db:
            cursor = db.execute("INSERT OR IGNORE INTO batches(city,slot,fetched,status) VALUES(?,?,?,?)",
                                (city, slot, now(), "采集中"))
            if cursor.rowcount:
                key = cursor.lastrowid
            else:
                # Preserve the failed row and claim its original slot in one transaction.
                failed = db.execute("""SELECT id FROM batches WHERE city=? AND slot=?
                    AND status IN ('失败','中断') AND raw IS NULL""", (city, slot)).fetchone()
                if not retry_failed or not failed:
                    continue
                db.execute("UPDATE batches SET slot=? WHERE id=?", (f"{slot}:failure:{failed[0]}", failed[0]))
                key = db.execute("INSERT INTO batches(city,slot,fetched,status) VALUES(?,?,?,?)",
                                 (city, slot, now(), "采集中")).lastrowid
        started = time.monotonic()
        try:
            if city in CITIES:
                lat, lon = CITIES[city]
                place = dict(name=city, latitude=lat, longitude=lon, timezone="Asia/Shanghai")
                pair = fetch_forecasts(place)
                with db:
                    note, full = store(db, key, *pair, place)
                status = "成功" if full else "部分缺测"
            else:
                added = total = 0
                for doc in crawl():
                    if enrich and not db.execute("SELECT 1 FROM news WHERE digest=?", (doc["digest"],)).fetchone():
                        from bulletins import enrich_events
                        enrich_events(doc)
                    with db:
                        added += news_insert(db, doc, now())
                    total += 1
                note, status = f"命中 {total} 篇，新增 {added} 篇", "成功"
        except Exception as exc:
            status, note = "失败", f"{type(exc).__name__} · {str(exc)[:160]}"
        ms = round(1000*(time.monotonic()-started))
        with db:
            db.execute("UPDATE batches SET status=?,note=?,ms=?,fetched=? WHERE id=?",
                       (status, note, ms, now(), key))
        print(city, status, note, flush=True)


def demo(db):
    schema(db)
    sample = json.loads(DEMO.read_text(encoding="utf8"))
    payload = sample["queries"]["4"]
    previous = json.loads(DEMO.with_name("shanghai-november.json").read_text(encoding="utf8"))
    for key, item in enumerate([*previous, dict(sample, fetched=payload["fetched_at"])], 1):
        stamp = item["fetched"]
        db.execute("INSERT INTO batches(id,city,fetched,status) VALUES(?,'上海',?,'历史样本')", (key, stamp))
        note, _ = store(db, key, item["weather"], item["air"], payload["city"])
        db.execute("UPDATE batches SET note=? WHERE id=?", (note, key))
    from bulletins import extract
    url = "https://www.shanghai.gov.cn/nw4411/20250126/b65ff1b3a7a047cebdbf041008b33ac2.html"
    news_insert(db, extract(url, "寒潮报道节选（离线重建 HTML）",
                            "<p>17时，上海中心气象台发布今年第二个寒潮蓝色预警信号。</p>"), stamp)


def dashboard(db, city, batch=None):
    db.row_factory = sqlite3.Row
    def records(sql, args=()):
        return [dict(row) for row in db.execute(sql, args)]
    logs = records("SELECT city,fetched,status,note,ms FROM batches ORDER BY id DESC LIMIT 20")
    notices = records("SELECT title,url,published,events,filename IS NOT NULL AS offline FROM news LEFT JOIN offline_sources USING(digest) ORDER BY published DESC LIMIT 12")
    for n in notices:
        n["events"] = json.loads(n["events"])
    stats = records("""SELECT count(*) jobs, sum(status='成功') ok, sum(status='失败') errors,
                       sum(status='部分缺测') partial FROM batches WHERE city=?""", (city,))[0]
    history = records("""SELECT b.id,b.fetched,count(*) total,sum(h.complete) good,
        sum(h.feels IS NULL) missing_feels, b.ms FROM batches b JOIN hourly_records h ON h.batch=b.id
        WHERE b.city=? GROUP BY b.id ORDER BY b.id DESC LIMIT 168""", (city,))
    if batch is None and history:
        batch = history[0]["id"]
    if batch is not None and batch not in {h["id"] for h in history}:
        raise ValueError("该城市没有此批次，请刷新批次列表")
    series = records("""SELECT b.fetched,h.target,h.temp,h.feels,h.rain,h.wind,h.pm,h.aqi,h.complete
      FROM hourly_records h JOIN batches b ON b.id=h.batch WHERE b.id=? ORDER BY h.target""", (batch,))
    revisions = records("""SELECT a.target,a.temp AS latest,b.temp AS previous,round(a.temp-b.temp,2) AS delta,
                 round(a.pm-b.pm,2) AS pm_change
          FROM hourly_records a JOIN hourly_records b ON a.target=b.target
          WHERE a.batch=? AND b.batch=(SELECT max(id) FROM batches WHERE city=? AND id<? AND raw IS NOT NULL)
          ORDER BY a.target""", (batch, city, batch))
    quality = []
    if series:
        raw = db.execute("SELECT raw FROM batches WHERE id=?", (batch,)).fetchone()[0]
        weather, air, _ = json.loads(raw)
        for i, (field, column) in enumerate(zip(FIELDS, ("temp","feels","rain","wind","pm","aqi"))):
            hourly = (weather if i < 4 else air)["hourly"]
            supplied = hourly.get(field)
            original = dict(zip(hourly["time"], supplied if isinstance(supplied, list) else []))
            missing = [r["target"] for r in series if r[column] is None]
            invalid = sum(original.get(t) is not None for t in missing)
            quality.append(dict(field=column, absent=field not in hourly, valid=len(series)-len(missing),
                                missing=len(missing)-invalid, invalid=invalid, first=missing[0] if missing else None))
    from evaluate_fusion import batch_experiment
    return dict(experiment=batch_experiment(series), logs=logs, news=notices, stats=stats, series=series, history=history, revisions=revisions,
                quality=quality, batch=batch)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--import-html", nargs=2, metavar=("URL", "FILE"), help="导入保存的上海要闻网页后退出")
    cli.add_argument("--retry-failed", action="store_true", help="重试本时段失败或中断的批次，保留原日志")
    cli.add_argument("--watch", action="store_true")
    cli.add_argument("--cities", choices=CITIES, nargs="+", default=list(CITIES))
    cli.add_argument("--web-only", action="store_true", help="仅处理网页报道，不请求预报接口")
    cli.add_argument("--skip-web", action="store_true")
    cli.add_argument("--extract", action="store_true", help="用已配置模型补充报道中的气象事件证据")
    args = cli.parse_args()
    Path(DATABASE).parent.mkdir(parents=True, exist_ok=True)
    if args.import_html:
        url, path = args.import_html
        connection = sqlite3.connect(DATABASE, timeout=15)
        try:
            print("已导入" if import_html(connection, url, Path(path)) else "相同正文已存在")
        except (OSError, ValueError) as exc:
            cli.error(str(exc))
        finally:
            connection.close()
        raise SystemExit(0)
    while True:
        connection = sqlite3.connect(DATABASE, timeout=15)
        try:
            run(connection, [] if args.web_only else args.cities, not args.skip_web, args.extract, args.retry_failed)
        finally:
            connection.close()
        if not args.watch:
            break
        time.sleep(3601-time.time()%3600)
