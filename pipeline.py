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


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run(db, cities, web=True, enrich=False):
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
            if not cursor.rowcount:
                continue
            key = cursor.lastrowid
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
    stamp = payload["fetched_at"]
    db.execute("INSERT INTO batches(id,city,fetched,status) VALUES(1,'上海',?,'历史样本')", (stamp,))
    note, _ = store(db, 1, sample["weather"], sample["air"], payload["city"])
    db.execute("UPDATE batches SET note=?", (note,))
    from bulletins import extract
    url = "https://www.shanghai.gov.cn/nw4411/20250126/b65ff1b3a7a047cebdbf041008b33ac2.html"
    news_insert(db, extract(url, "寒潮报道节选（离线重建 HTML）",
                            "<p>17时，上海中心气象台发布今年第二个寒潮蓝色预警信号。</p>"), stamp)


def dashboard(db, city):
    db.row_factory = sqlite3.Row
    def records(sql, args=()):
        return [dict(row) for row in db.execute(sql, args)]
    logs = records("SELECT city,fetched,status,note,ms FROM batches ORDER BY id DESC LIMIT 20")
    notices = records("SELECT title,url,published,events FROM news ORDER BY published DESC LIMIT 12")
    for n in notices:
        n["events"] = json.loads(n["events"])
    stats = records("""SELECT count(*) jobs, sum(status='成功') ok, sum(status='失败') errors,
                       sum(status='部分缺测') partial FROM batches WHERE city=?""", (city,))[0]
    series = records("""SELECT b.fetched,h.target,h.temp,h.feels,h.rain,h.wind,h.pm,h.aqi,h.complete
      FROM hourly_records h JOIN batches b ON b.id=h.batch
      WHERE b.id=(SELECT max(id) FROM batches WHERE city=? AND raw IS NOT NULL)
      ORDER BY h.target""", (city,))
    history = records("""SELECT b.fetched,count(*) total,sum(h.complete) good,
        sum(h.feels IS NULL) missing_feels, b.ms FROM batches b JOIN hourly_records h ON h.batch=b.id
        WHERE b.city=? GROUP BY b.id ORDER BY b.id DESC LIMIT 168""", (city,))
    revisions = records("""WITH recent AS (
          SELECT h.target,h.temp,h.pm,b.fetched,
          row_number() OVER (PARTITION BY h.target ORDER BY b.id DESC) AS n
          FROM batches b JOIN hourly_records h ON h.batch=b.id
          WHERE b.city=? AND b.id IN (SELECT id FROM batches WHERE city=? AND raw IS NOT NULL
                                      ORDER BY id DESC LIMIT 2))
          SELECT a.target,a.temp AS latest,b.temp AS previous,round(a.temp-b.temp,2) AS delta,
                 round(a.pm-b.pm,2) AS pm_change
          FROM recent a JOIN recent b ON a.target=b.target AND a.n=1 AND b.n=2
          ORDER BY a.target""", (city, city))
    return dict(logs=logs, news=notices, stats=stats, series=series, history=history, revisions=revisions)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--watch", action="store_true")
    cli.add_argument("--cities", choices=CITIES, nargs="+", default=list(CITIES))
    cli.add_argument("--skip-web", action="store_true")
    cli.add_argument("--extract", action="store_true", help="用已配置模型补充报道中的气象事件证据")
    args = cli.parse_args()
    Path(DATABASE).parent.mkdir(parents=True, exist_ok=True)
    while True:
        connection = sqlite3.connect(DATABASE, timeout=15)
        try:
            run(connection, args.cities, not args.skip_web, args.extract)
        finally:
            connection.close()
        if not args.watch:
            break
        time.sleep(3601-time.time()%3600)
