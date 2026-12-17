#!/usr/bin/env python3
import concurrent.futures
import csv
import datetime as dt
import json
import re
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = "Mozilla/5.0 (compatible; TotoProRadar/1.3; +https://github.com/alexd-toto/alexd-totopro)"

def log(message):
    print(message, flush=True)

def get(url, timeout=18):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,text/csv,application/json,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()

class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows=[]
        self.row=None
        self.cell=None
        self.small_depth=0
    def handle_starttag(self, tag, attrs):
        if tag=="tr":
            self.row=[]
        elif tag in ("td","th") and self.row is not None:
            self.cell=[]
        elif tag=="small":
            self.small_depth+=1
    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
    def handle_endtag(self, tag):
        if tag=="small" and self.small_depth:
            self.small_depth-=1
        elif tag in ("td","th") and self.cell is not None and self.row is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell=None
        elif tag=="tr" and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row=None
            self.cell=None

def parse_clubelo_homepage(page):
    parser=TableParser()
    parser.feed(page)
    found={}
    for row in parser.rows:
        if len(row)<2:
            continue
        name=" ".join(row[0].split()).strip()
        elo_text=row[-1].strip().replace(",","")
        m=re.fullmatch(r"(\d{3,4})(p?)",elo_text,re.I)
        if not m:
            continue
        # ClubElo rows commonly prepend a three-letter club code and sometimes rank.
        name=re.sub(r"^\d+\s*\.?\s*","",name).strip()
        name=re.sub(r"^[A-Z0-9]{3}(?=[A-ZÀ-Ý])","",name).strip()
        if not name or len(name)<3:
            continue
        elo=int(m.group(1))
        if not 500 <= elo <= 2600:
            continue
        found[name]={"Team":name,"Elo":elo,"Country":"","Source":"clubelo.com homepage","Provisional":bool(m.group(2))}
    return list(found.values())

def fetch_clubelo():
    urls=[
        "https://clubelo.com/",
        "https://www.clubelo.com/"
    ]
    errors=[]
    for url in urls:
        try:
            log(f"[ClubElo] Trying public ranking page {url}")
            page=get(url,timeout=25).decode("utf-8","replace")
            rows=parse_clubelo_homepage(page)
            if len(rows)<100:
                raise RuntimeError(f"Parsed only {len(rows)} plausible club ratings")
            target=ROOT/"clubelo.csv"
            tmp=ROOT/"clubelo.csv.tmp"
            with tmp.open("w",encoding="utf-8",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["Team","Elo","Country","Source","Provisional"])
                w.writeheader()
                w.writerows(rows)
            tmp.replace(target)
            log(f"[ClubElo] Saved {len(rows)} clubs from public ranking page")
            return {"ok":True,"teams":len(rows),"source":url}
        except Exception as exc:
            msg=f"{url}: {type(exc).__name__}: {exc}"
            errors.append(msg)
            log(f"[ClubElo] Failed: {msg}")
    if (ROOT/"clubelo.csv").exists() and (ROOT/"clubelo.csv").stat().st_size>100:
        log("[ClubElo] Ranking page unavailable; preserving previous CSV")
        return {"ok":False,"kept_previous":True,"errors":errors}
    log("[ClubElo] No usable public ranking snapshot; continuing without Elo")
    return {"ok":False,"kept_previous":False,"errors":errors}

def fetch_espn_day(day):
    stamp=day.strftime("%Y%m%d")
    url=("https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard"
         f"?dates={stamp}&limit=500")
    req=urllib.request.Request(url,headers={"User-Agent":UA,"Accept":"application/json"})
    with urllib.request.urlopen(req,timeout=20) as response:
        payload=json.loads(response.read().decode("utf-8"))
    events=payload.get("events",[])
    log(f"[ESPN] {stamp}: {len(events)} events")
    return stamp,events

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
        for event in results.get(day.strftime("%Y%m%d"),[]):
            if event.get("id"): calendar_ids[event["id"]]=event
    history_ids={}
    for day in history_days:
        for event in results.get(day.strftime("%Y%m%d"),[]):
            if event.get("id"): history_ids[event["id"]]=event
    if not calendar_ids:
        raise RuntimeError("ESPN calendar returned zero events; previous snapshot preserved")
    payload={
        "updated_at":dt.datetime.now(dt.timezone.utc).isoformat(),
        "calendar_dates":[d.strftime("%Y%m%d") for d in calendar_days],
        "history_dates":[d.strftime("%Y%m%d") for d in history_days],
        "calendar_events":list(calendar_ids.values()),
        "history_events":list(history_ids.values()),
        "events":list(calendar_ids.values())
    }
    tmp=ROOT/"espn_matches.json.tmp"
    tmp.write_text(json.dumps(payload,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    tmp.replace(ROOT/"espn_matches.json")
    log(f"[ESPN] Saved calendar={len(calendar_ids)}, history={len(history_ids)} unique events")
    return {"ok":True,"calendar_events":len(calendar_ids),"history_events":len(history_ids)}

def main():
    log("=== TotoPro data collector 1.3 started ===")
    elo=fetch_clubelo()
    espn=fetch_espn()
    log(f"ClubElo result: {json.dumps(elo,ensure_ascii=False)}")
    log(f"ESPN result: {json.dumps(espn,ensure_ascii=False)}")
    log("=== TotoPro data collector finished ===")

if __name__=="__main__":
    main()
