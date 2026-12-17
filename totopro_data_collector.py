#!/usr/bin/env python3
import concurrent.futures
import csv
import datetime as dt
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = "TotoPro-GitHubActions/1.2"

def log(message):
    print(message, flush=True)

def get(url, timeout=18):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/csv,application/json,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()

def fetch_clubelo():
    today = dt.datetime.now(dt.timezone.utc).date()
    errors = []
    for offset in range(3):
        day = today - dt.timedelta(days=offset)
        for scheme in ("https", "http"):
            url = f"{scheme}://api.clubelo.com/{day.isoformat()}"
            try:
                log(f"[ClubElo] Trying {url}")
                text = get(url, timeout=10).decode("utf-8-sig").strip()
                rows = list(csv.DictReader(text.splitlines()))
                valid = [r for r in rows if (r.get("Team") or r.get("Club")) and r.get("Elo")]
                if len(valid) < 100:
                    raise RuntimeError(f"CSV invalid or too few teams ({len(valid)})")
                tmp = ROOT / "clubelo.csv.tmp"
                tmp.write_text(text + "\n", encoding="utf-8")
                tmp.replace(ROOT / "clubelo.csv")
                log(f"[ClubElo] Saved {len(valid)} teams for {day.isoformat()}")
                return {"ok": True, "date": day.isoformat(), "teams": len(valid)}
            except Exception as exc:
                msg=f"{scheme} {day}: {type(exc).__name__}: {exc}"
                errors.append(msg)
                log(f"[ClubElo] Failed: {msg}")
    if (ROOT / "clubelo.csv").exists() and (ROOT / "clubelo.csv").stat().st_size > 100:
        log("[ClubElo] Refresh failed; keeping existing clubelo.csv")
        return {"ok": False, "kept_previous": True, "errors": errors}
    log("[ClubElo] No usable snapshot; continuing without ClubElo")
    return {"ok": False, "kept_previous": False, "errors": errors}

def fetch_espn_day(day):
    stamp=day.strftime("%Y%m%d")
    url=("https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard"
         f"?dates={stamp}&limit=500")
    payload=json.loads(get(url, timeout=18).decode("utf-8"))
    events=payload.get("events",[])
    log(f"[ESPN] {stamp}: {len(events)} events")
    return stamp, events

def fetch_espn():
    today=dt.datetime.now(dt.timezone.utc).date()
    calendar_days=[today+dt.timedelta(days=o) for o in (-2,-1,0,1)]
    history_days=[today-dt.timedelta(days=o) for o in range(1,31)]
    all_days=list(dict.fromkeys(calendar_days+history_days))
    log(f"[ESPN] Downloading calendar ({len(calendar_days)} dates) and history ({len(history_days)} dates)")
    results={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        futures={pool.submit(fetch_espn_day,d):d for d in all_days}
        for future in concurrent.futures.as_completed(futures):
            day=futures[future]
            try:
                stamp,events=future.result()
                results[stamp]=events
            except Exception as exc:
                log(f"[ESPN] {day.isoformat()} failed: {type(exc).__name__}: {exc}")

    calendar_ids={}
    for day in calendar_days:
        stamp=day.strftime("%Y%m%d")
        for event in results.get(stamp,[]):
            if event.get("id"): calendar_ids[event["id"]]=event

    history_ids={}
    for day in history_days:
        stamp=day.strftime("%Y%m%d")
        for event in results.get(stamp,[]):
            if event.get("id"): history_ids[event["id"]]=event

    if not calendar_ids:
        raise RuntimeError("ESPN calendar returned zero events; previous snapshot preserved")

    payload={
        "updated_at":dt.datetime.now(dt.timezone.utc).isoformat(),
        "calendar_dates":[d.strftime("%Y%m%d") for d in calendar_days],
        "history_dates":[d.strftime("%Y%m%d") for d in history_days],
        "calendar_events":list(calendar_ids.values()),
        "history_events":list(history_ids.values()),
        # Keep events alias for compatibility with earlier HTML versions.
        "events":list(calendar_ids.values())
    }
    tmp=ROOT/"espn_matches.json.tmp"
    tmp.write_text(json.dumps(payload,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    tmp.replace(ROOT/"espn_matches.json")
    log(f"[ESPN] Saved calendar={len(calendar_ids)}, history={len(history_ids)} unique events")
    return {"ok":True,"calendar_events":len(calendar_ids),"history_events":len(history_ids)}

def main():
    log("=== TotoPro data collector 1.2 started ===")
    elo=fetch_clubelo()
    espn=fetch_espn()
    log(f"ClubElo result: {json.dumps(elo,ensure_ascii=False)}")
    log(f"ESPN result: {json.dumps(espn,ensure_ascii=False)}")
    log("=== TotoPro data collector finished ===")

if __name__=="__main__":
    main()
