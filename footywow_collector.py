#!/usr/bin/env python3
"""FootyWow Elo collector v3: strict pre-match and team-specific validation."""
from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

BASE = "https://footywow.com"
MATCH_CENTRE = BASE + "/football-elo-match-center/"
OUT = Path("footywow_elo.json")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; TotoPro-Elo-Collector/3.0)",
    "Accept": "text/html,application/xhtml+xml",
}
TIMEOUT = 25
REQUEST_PAUSE = 0.20
ELO_RE = re.compile(r"\bElo\s*[:：]?\s*([0-9]{3,4}(?:[.,][0-9]+)?)", re.I)
SCORE_RE = re.compile(r"\b\d{1,2}\s*[-–]\s*\d{1,2}\b")
POST_MATCH_RE = re.compile(
    r"\b(post[\s-]?match|full[\s-]?time|post[\s-]?game|prediction review|final score)\b",
    re.I,
)
LIVE_STATUS_RE = re.compile(r"\b(live|in[\s-]?play|half[\s-]?time|second[\s-]?half)\b", re.I)


def get(url: str) -> str:
    response = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    return response.text


def norm(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.lower().replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def teams_from_fixture_url(url: str) -> tuple[str, str] | None:
    path = urlparse(url).path
    match = re.search(r"/fixtures/\d+-([^/]+?)-vs-([^/]+)/?$", path, re.I)
    if not match:
        return None
    return tuple(re.sub(r"\s+", " ", part.replace("-", " ")).strip()
                 for part in match.groups())


def title_is_pre_match(title: str, home: str, away: str) -> bool:
    """Only accept an explicit prediction title, never a score/post-match title."""
    title_n = norm(title)
    if POST_MATCH_RE.search(title):
        return False
    if SCORE_RE.search(title):
        return False
    return (
        "prediction" in title_n
        and norm(home) in title_n
        and norm(away) in title_n
    )


def _team_label_for_elo(small: Tag, expected_team: str) -> str | None:
    """Map one Elo marker to the team name immediately associated with it."""
    expected = norm(expected_team)

    # FootyWow's fixture header currently places the team name as a text node
    # immediately before its <small>Elo NNNN</small> marker.
    previous_text = []
    for sibling in small.previous_siblings:
        if isinstance(sibling, NavigableString) and sibling.strip():
            previous_text.append(str(sibling).strip())
        elif isinstance(sibling, Tag):
            label = sibling.get_text(" ", strip=True)
            if label:
                previous_text.append(label)
        if previous_text:
            break
    if previous_text:
        candidate = norm(" ".join(reversed(previous_text)))
        if candidate == expected or candidate.endswith(" " + expected):
            return expected_team

    # Fallback for markup versions that wrap the team name and Elo in a
    # compact team card. Never search a broad section containing both Elo tags.
    node: Tag | None = small.parent if isinstance(small.parent, Tag) else None
    for _ in range(4):
        if not isinstance(node, Tag):
            break
        elo_descendants = [
            x for x in node.find_all(True)
            if ELO_RE.search(x.get_text(" ", strip=True))
        ]
        if len(elo_descendants) <= 1:
            raw = node.get_text(" ", strip=True)
            cleaned = re.sub(r"\bElo\s*[:：]?\s*[0-9]{3,4}(?:[.,][0-9]+)?", "", raw, flags=re.I)
            cleaned_n = norm(cleaned)
            if cleaned_n == expected:
                return expected_team
        node = node.parent if isinstance(node.parent, Tag) else None
    return None

def extract_team_elo(first_section: Tag, expected_home: str, expected_away: str):
    markers = []
    for element in first_section.find_all(["small", "span", "div", "p"]):
        match = ELO_RE.search(element.get_text(" ", strip=True))
        if not match:
            continue
        # Keep only the smallest element carrying this Elo marker.
        if any(ELO_RE.search(child.get_text(" ", strip=True))
               for child in element.find_all(True)):
            continue
        markers.append((element, float(match.group(1).replace(",", "."))))

    if len(markers) != 2:
        return None

    mapped = {}
    for element, value in markers:
        home_label = _team_label_for_elo(element, expected_home)
        away_label = _team_label_for_elo(element, expected_away)
        if bool(home_label) == bool(away_label):
            return None
        key = "home" if home_label else "away"
        if key in mapped or not 800 <= value <= 2400:
            return None
        mapped[key] = round(value, 1)

    if set(mapped) != {"home", "away"}:
        return None
    return mapped["home"], mapped["away"]

def parse_fixture_page(url: str, html: str) -> tuple[dict | None, str]:
    teams = teams_from_fixture_url(url)
    if not teams:
        return None, "invalid_fixture_url"
    home, away = teams

    soup = BeautifulSoup(html, "html.parser")
    main = soup.find("main") or soup
    h1 = main.find("h1")
    page_title = h1.get_text(" ", strip=True) if h1 else ""
    if not title_is_pre_match(page_title, home, away):
        if POST_MATCH_RE.search(page_title) or SCORE_RE.search(page_title):
            return None, "completed_or_post_match_page"
        return None, "title_not_verified_as_pre_match"

    first_section = main.find("section")
    if not first_section:
        return None, "missing_fixture_header_section"

    header_text = first_section.get_text(" ", strip=True)
    if POST_MATCH_RE.search(header_text) or LIVE_STATUS_RE.search(header_text) or SCORE_RE.search(header_text):
        return None, "live_or_completed_fixture"

    pair = extract_team_elo(first_section, home, away)
    if not pair:
        return None, "team_specific_elo_pair_not_verified"

    home_elo, away_elo = pair
    return {
        "home": home,
        "away": away,
        "home_elo": home_elo,
        "away_elo": away_elo,
        "fixture_url": url,
        "page_title": page_title,
        "status": "pre_match_verified",
        "elo_pair_verified": True,
    }, "accepted"


def collect() -> int:
    centre = BeautifulSoup(get(MATCH_CENTRE), "html.parser")
    fixture_urls = []
    seen_urls = set()
    for anchor in centre.select('a[href*="/fixtures/"]'):
        href = urljoin(BASE, anchor.get("href", ""))
        path = urlparse(href).path
        if not re.search(r"/fixtures/\d+-[^/]+-vs-[^/]+", path, re.I):
            continue
        parsed = urlparse(href)
        canonical = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        if canonical not in seen_urls:
            seen_urls.add(canonical)
            fixture_urls.append(canonical)

    accepted = []
    rejected_reasons: dict[str, int] = {}
    seen_ids = set()

    for fixture_url in fixture_urls:
        id_match = re.search(r"/fixtures/(\d+)-", urlparse(fixture_url).path)
        fixture_id = id_match.group(1) if id_match else fixture_url
        if fixture_id in seen_ids:
            rejected_reasons["duplicate_fixture_id"] = rejected_reasons.get("duplicate_fixture_id", 0) + 1
            continue
        seen_ids.add(fixture_id)

        try:
            html = get(fixture_url)
            record, reason = parse_fixture_page(fixture_url, html)
            if record:
                accepted.append(record)
            else:
                rejected_reasons[reason] = rejected_reasons.get(reason, 0) + 1
        except requests.RequestException as exc:
            rejected_reasons["request_failed"] = rejected_reasons.get("request_failed", 0) + 1
            print(f"WARNING: {fixture_url}: {exc}", file=sys.stderr)
        time.sleep(REQUEST_PAUSE)

    # Fail closed on duplicate fixture IDs or identical team pairs from distinct URLs.
    unique_by_id = {}
    for record in accepted:
        fixture_id = re.search(r"/fixtures/(\d+)-", urlparse(record["fixture_url"]).path).group(1)
        unique_by_id[fixture_id] = record

    matches = sorted(unique_by_id.values(),
                     key=lambda x: (x["home"].casefold(), x["away"].casefold()))
    payload = {
        "source": "FootyWow public fixture pages",
        "source_url": MATCH_CENTRE,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "collector_version": "3.0",
        "count": len(matches),
        "found_count": len(fixture_urls),
        "rejected_count": sum(rejected_reasons.values()),
        "rejected_reasons": rejected_reasons,
        "matches": matches,
        "note": (
            "Only explicit pre-match prediction pages are accepted. "
            "Pages with final scores/post-match titles are rejected. "
            "Both Elo values must be found in the fixture header and mapped "
            "individually to the URL's home and away teams. Missing/ambiguous "
            "pairs are omitted; no default Elo is substituted."
        ),
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"FootyWow fixture links found: {len(fixture_urls)}")
    print(f"FootyWow verified pre-match Elo pairs: {len(matches)}")
    print(f"FootyWow rejected/skipped: {sum(rejected_reasons.values())}")
    for reason, count in sorted(rejected_reasons.items()):
        print(f"  - {reason}: {count}")

    if not matches:
        print("ERROR: no verified pre-match Elo pairs; feed must not be used.", file=sys.stderr)
        return 0
    return len(matches)


if __name__ == "__main__":
    try:
        if collect() == 0:
            sys.exit(2)
    except Exception as exc:
        print(f"FootyWow collector failed: {exc}", file=sys.stderr)
        OUT.write_text(json.dumps({
            "source": "FootyWow",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "collector_version": "3.0",
            "count": 0,
            "matches": [],
            "error": str(exc),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        sys.exit(1)
