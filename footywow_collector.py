#!/usr/bin/env python3
"""Collect pre-match FootyWow Elo ratings for upcoming fixtures.

The site does not expose a documented public API. This collector reads its
public server-rendered match-centre HTML and only emits records where two team
names and two Elo ratings can be paired unambiguously. Missing data stays
missing; no synthetic ratings are created.
"""
from __future__ import annotations
import json, re, sys, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

BASE = "https://footywow.com"
MATCH_CENTRE = BASE + "/football-elo-match-center/"
OUT = Path("footywow_elo.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TotoPro-Elo-Collector/1.0)",
           "Accept": "text/html,application/xhtml+xml"}
ELO_RE = re.compile(r"\bElo\s*[:：]?\s*([0-9]{3,4}(?:[.,][0-9]+)?)", re.I)


def get(url: str) -> str:
    r = requests.get(url, headers=HEADERS, timeout=25)
    r.raise_for_status()
    return r.text


def clean_num(s: str) -> float:
    return float(s.replace(",", "."))


def card_for_fixture(link):
    """Find the smallest ancestor containing fixture link, 2 team links and 2 Elo values."""
    node = link
    for _ in range(9):
        node = node.parent
        if node is None:
            break
        team_links = []
        for a in node.select('a[href*="/teams/"]'):
            name = a.get_text(" ", strip=True)
            if name and name not in team_links:
                team_links.append(name)
        text = node.get_text(" ", strip=True)
        ratings = [clean_num(x) for x in ELO_RE.findall(text)]
        if len(team_links) >= 2 and len(ratings) >= 2:
            return team_links[:2], ratings[:2], node
    return [], [], None


def slug_teams(href: str):
    m = re.search(r"/fixtures/\d+-([^/?#]+?)-vs-([^/?#]+)/?", href)
    if not m:
        return None
    def title(slug):
        return re.sub(r"\s+", " ", slug.replace("-", " ")).strip()
    return title(m.group(1)), title(m.group(2))


def collect():
    page = get(MATCH_CENTRE)
    soup = BeautifulSoup(page, "html.parser")
    records = {}
    for link in soup.select('a[href*="/fixtures/"]'):
        href = urljoin(BASE, link.get("href", ""))
        if not re.search(r"/fixtures/\d+-", href):
            continue
        teams, ratings, card = card_for_fixture(link)
        if len(teams) < 2 or len(ratings) < 2:
            # Fallback to the fixture slug for names, but only if two Elo values
            # are still visible in the same fixture card.
            if not card or len(ratings) < 2:
                continue
            teams = slug_teams(href) or []
        if len(teams) < 2:
            continue
        home_elo, away_elo = ratings[0], ratings[1]
        if not (800 <= home_elo <= 2400 and 800 <= away_elo <= 2400):
            continue
        key = href.split("#", 1)[0]
        records[key] = {
            "home": teams[0], "away": teams[1],
            "home_elo": round(home_elo, 1), "away_elo": round(away_elo, 1),
            "fixture_url": key,
        }
    matches = sorted(records.values(), key=lambda x: (x["home"].lower(), x["away"].lower()))
    payload = {
        "source": "FootyWow public match centre",
        "source_url": MATCH_CENTRE,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(matches),
        "matches": matches,
        "note": "Only paired public pre-match Elo values are included. Missing or ambiguous fixtures are omitted.",
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"FootyWow fixtures with paired Elo: {len(matches)}")
    if not matches:
        print("WARNING: no fixtures parsed; JSON is empty. Check source HTML before relying on this feed.")
    return len(matches)


if __name__ == "__main__":
    try:
        collect()
    except Exception as exc:
        print(f"FootyWow collector failed: {exc}", file=sys.stderr)
        # Keep a valid explicit empty file rather than stale or fabricated ratings.
        OUT.write_text(json.dumps({"source": "FootyWow", "updated_at": datetime.now(timezone.utc).isoformat(),
                                   "count": 0, "matches": [], "error": str(exc)}, ensure_ascii=False, indent=2), encoding="utf-8")
        sys.exit(1)
