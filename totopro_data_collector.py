#!/usr/bin/env python3
import csv
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = "TotoPro-GitHubActions/1.1"

def log(message):
    print(message, flush=True)

def get(url, timeout=12):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept": "text/csv,application/json,*/*"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()

def fetch_clubelo():
    today = dt.datetime.now(dt.timezone.utc).date()
    errors = []
    # Try the current date and previous two dates, with HTTPS and HTTP.
    for offset in range(0, 3):
        day = today - dt.timedelta(days=offset)
        for scheme in ("https", "http"):
            url = f"{scheme}://api.clubelo.com/{day.isoformat()}"
            try:
                log(f"[ClubElo] Trying {url}")
                data = get(url, timeout=10)
                text = data.decode("utf-8-sig").strip()
                rows = list(csv.DictReader(text.splitlines()))
                valid = [
                    r for r in rows
                    if (r.get("Team") or r.get("Club")) and r.get("Elo")
                ]
                if len(valid) < 100:
                    raise RuntimeError(f"CSV invalid or too few teams ({len(valid)})")
                tmp = ROOT / "clubelo.csv.tmp"
                tmp.write_text(text + "\n", encoding="utf-8")
                tmp.replace(ROOT / "clubelo.csv")
                log(f"[ClubElo] Saved {len(valid)} teams for {day.isoformat()}")
                return {"ok": True, "date": day.isoformat(), "teams": len(valid)}
            except Exception as exc:
                message = f"{scheme} {day}: {type(exc).__name__}: {exc}"
                errors.append(message)
                log(f"[ClubElo] Failed: {message}")

    # A failed refresh must not destroy an existing valid snapshot.
    existing = ROOT / "clubelo.csv"
    if existing.exists() and existing.stat().st_size > 100:
        log("[ClubElo] Refresh failed; keeping existing clubelo.csv")
        return {"ok": False, "kept_previous": True, "errors": errors}

    log("[ClubElo] No usable snapshot exists yet; continuing without ClubElo")
    return {"ok": False, "kept_previous": False, "errors": errors}

def fetch_espn():
    today = dt.datetime.now(dt.timezone.utc).date()
    all_events = {}
    dates = []
    # Two days back, yesterday, today, and tomorrow.
    for offset in (-2, -1, 0, 1):
        day = today + dt.timedelta(days=offset)
        stamp = day.strftime("%Y%m%d")
        dates.append(stamp)
        url = (
            "https://site.api.espn.com/apis/site/v2/sports/soccer/all/"
            f"scoreboard?dates={stamp}&limit=500"
        )
        log(f"[ESPN] Downloading {stamp}")
        payload = json.loads(get(url, timeout=18).decode("utf-8"))
        events = payload.get("events", [])
        log(f"[ESPN] {stamp}: {len(events)} events")
        for event in events:
            if event.get("id"):
                all_events[event["id"]] = event

    if not all_events:
        raise RuntimeError("ESPN returned zero events; previous snapshot preserved")

    payload = {
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "dates_utc": dates,
        "events": list(all_events.values())
    }
    tmp = ROOT / "espn_matches.json.tmp"
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8"
    )
    tmp.replace(ROOT / "espn_matches.json")
    log(f"[ESPN] Saved {len(all_events)} unique events")
    return {"ok": True, "events": len(all_events), "dates": dates}

def main():
    log("=== TotoPro data collector started ===")
    elo = fetch_clubelo()
    espn = fetch_espn()
    log(f"ClubElo result: {json.dumps(elo, ensure_ascii=False)}")
    log(f"ESPN result: {json.dumps(espn, ensure_ascii=False)}")
    if not espn.get("ok"):
        raise RuntimeError("ESPN snapshot was not updated")
    log("=== TotoPro data collector finished ===")

if __name__ == "__main__":
    main()
