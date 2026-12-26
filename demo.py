"""Start an isolated, temporary copy of the two archived Shanghai queries."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from core import merge_forecasts
from pipeline import DEMO


def seed():
    sample = json.loads(DEMO.read_text(encoding="utf8"))
    w, a = sample["weather"], sample["air"]
    merged = merge_forecasts(w, a)
    with app.db() as db:
        for key, payload in sample["queries"].items():
            city = payload["city"]
            db.execute("""INSERT INTO queries(id,fetched_at,city,latitude,longitude,timezone,weather_json,
                          air_json,merged_json,response_json) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (int(key), payload["fetched_at"], city["name"], city["latitude"], city["longitude"],
                        city["timezone"], *(json.dumps(x, ensure_ascii=False) for x in (w,a,merged,payload))))


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        app.DATABASE = str(Path(tmp)/"demo.sqlite3")
        seed()
        app.app.run(debug=False)
