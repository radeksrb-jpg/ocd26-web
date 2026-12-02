"""Build the public World Radar snapshots for the static site."""
import argparse
import json
from pathlib import Path

from server import radar_status, world_radar


def publish(site):
    snapshots = {language: world_radar(language) for language in ("cs", "en")}
    for language, data in snapshots.items():
        if data["status"] != "ok":
            raise RuntimeError(
                f"No usable World Radar reports for {language}. "
                f"Source diagnostics: {data['diagnostics']}. "
                f"Translation diagnostics: {data.get('translation_diagnostics')}."
            )
    for language, data in snapshots.items():
        directory = site / language / "data"
        directory.mkdir(parents=True, exist_ok=True)
        for name, payload in (("world-radar", data), ("world-radar-status", radar_status(data))):
            (directory / f"{name}.json").write_text(
                json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n",
                encoding="utf-8",
            )
        print(f"{language}: {sum(len(topic['items']) for topic in data['topics'])} reports")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    publish(parser.parse_args().site)
