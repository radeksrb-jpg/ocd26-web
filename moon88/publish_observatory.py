"""Export existing Moon88 read-only APIs for static hosting."""
import argparse
import json
from pathlib import Path
import server

def publish(site):
    server.init()
    snapshots = {
        "observatory": server.observatory(),
        "charts": server.charts(),
        "details": server.details(),
    }
    with server.sqlite3.connect(server.DB) as db:
        rows = db.execute("SELECT source,metric,measured_at,value FROM measurements ORDER BY measured_at DESC LIMIT 1500").fetchall()
    snapshots["history"] = {"records": [dict(zip(("source","metric","measured_at","value"), row)) for row in reversed(rows)]}
    snapshots["source-status"] = {
        "fetched_at": server.now(),
        "sources": snapshots["observatory"]["sources"],
    }
    directory = site / "data"
    directory.mkdir(parents=True, exist_ok=True)
    for name, payload in snapshots.items():
        target = directory / (name + ".json")
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        temporary.replace(target)
    for key, value in snapshots["observatory"]["sources"].items():
        print(key, value.get("status"), value.get("measured_at"))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    publish(parser.parse_args().site)
