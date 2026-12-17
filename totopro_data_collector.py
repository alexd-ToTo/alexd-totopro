#!/usr/bin/env python3
import csv
import datetime as dt
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = "TotoPro-GitHubActions/1.0"

def get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()

def fetch_clubelo():
    today = dt.datetime.now(dt.timezone.utc).date()
    errors = []
    for offset in range(0, 8):
        day = today - dt.timedelta(days=offset)
        url = f"https://api.clubelo.com/{day.isoformat()}"
        try:
            data = get(url)
            text = data.decode("utf-8-sig").strip()
            rows = list(csv.DictReader(text.splitlines()))
            valid = [r for r in rows if (r.get("Team") or r.get("Club")) and r.get("Elo")]
            if len(valid) >= 100:
                tmp = ROOT / "clubelo.csv.tmp"
                tmp.write_text(text + "\n", encoding="utf-8")
                tmp.replace(ROOT / "clubelo.csv")
                return {"date": day.isoformat(), "teams": len(valid)}
            errors.append(f"{day}: CSV empty/invalid")
        except Exception as exc:
            errors.append(f"{day}: {exc}")
    raise RuntimeError("ClubElo download failed: " + " | ".join(errors))

def fetch_espn():
    today = dt.datetime.now(dt.timezone.utc).date()
    all_events = {}
    dates = []
    # two days back, today, and one day forward
    for offset in (-2, -1, 0, 1):
        day = today + dt.timedelta(days=offset)
        stamp = day.strftime("%Y%m%d")
        dates.append(stamp)
        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard?dates={stamp}&limit=500"
        payload = json.loads(get(url).decode("utf-8"))
        for event in payload.get("events", []):
            if event.get("id"):
                all_events[event["id"]] = event
    if not all_events:
        raise RuntimeError("ESPN returned zero events; preserving previous espn_matches.json")
    payload = {
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "dates_utc": dates,
        "events": list(all_events.values())
    }
    tmp = ROOT / "espn_matches.json.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(ROOT / "espn_matches.json")
    return {"events": len(all_events), "dates": dates}

def main():
    elo = fetch_clubelo()
    espn = fetch_espn()
    print("ClubElo:", elo)
    print("ESPN:", espn)

if __name__ == "__main__":
    main()
