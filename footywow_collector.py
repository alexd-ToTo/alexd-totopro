#!/usr/bin/env python3
"""Collect fixture-specific pre-match Elo ratings from FootyWow public pages.

Important safety rule: never take team names/Elo from a broad match-centre
ancestor. Each fixture is fetched and parsed independently, and its title
must agree with the two team names in that fixture URL before Elo is accepted.
"""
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

BASE = "https://footywow.com"
MATCH_CENTRE = BASE + "/football-elo-match-center/"
OUT = Path("footywow_elo.json")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; TotoPro-Elo-Collector/2.0)",
    "Accept": "text/html,application/xhtml+xml",
}
TIMEOUT = 25
REQUEST_PAUSE = 0.15
ELO_RE = re.compile(r"Elo\s*[:：]?\s*([0-9]{3,4}(?:[.,][0-9]+)?)", re.I)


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

    def label(slug: str) -> str:
        return re.sub(r"\s+", " ", slug.replace("-", " ")).strip()

    return label(match.group(1)), label(match.group(2))


def title_matches_fixture(title: str, home: str, away: str) -> bool:
    """Require both URL-derived team labels to occur in this page's title."""
    title_n = norm(title)
    home_n, away_n = norm(home), norm(away)
    return bool(home_n and away_n and home_n in title_n and away_n in title_n)


def parse_fixture_page(url: str, html: str) -> dict | None:
    teams = teams_from_fixture_url(url)
    if not teams:
        return None
    home, away = teams

    soup = BeautifulSoup(html, "html.parser")
    title_tag = soup.find("h1") or soup.find("title")
    page_title = title_tag.get_text(" ", strip=True) if title_tag else ""
    if not title_matches_fixture(page_title, home, away):
        return None

    # Elo values are read only from this fixture's own page. The first two
    # Elo labels are the home and away header ratings on FootyWow fixture pages.
    page_text = soup.get_text(" ", strip=True)
    values = [float(v.replace(",", ".")) for v in ELO_RE.findall(page_text)[:2]]
    if len(values) != 2:
        return None

    home_elo, away_elo = values
    if not all(800 <= value <= 2400 for value in values):
        return None

    return {
        "home": home,
        "away": away,
        "home_elo": round(home_elo, 1),
        "away_elo": round(away_elo, 1),
        "fixture_url": url,
        "page_title": page_title,
    }


def collect() -> int:
    centre_html = get(MATCH_CENTRE)
    centre = BeautifulSoup(centre_html, "html.parser")

    fixture_urls: list[str] = []
    seen_urls: set[str] = set()
    for anchor in centre.select('a[href*="/fixtures/"]'):
        href = urljoin(BASE, anchor.get("href", ""))
        if not re.search(r"/fixtures/\d+-[^/]+-vs-[^/]+", urlparse(href).path, re.I):
            continue
        # Strip fragments/query strings; keep canonical trailing slash.
        parsed = urlparse(href)
        canonical = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        if canonical not in seen_urls:
            seen_urls.add(canonical)
            fixture_urls.append(canonical)

    records: list[dict] = []
    rejected = 0
    seen_ids: set[str] = set()

    for fixture_url in fixture_urls:
        fixture_id_match = re.search(r"/fixtures/(\d+)-", urlparse(fixture_url).path)
        fixture_id = fixture_id_match.group(1) if fixture_id_match else fixture_url
        if fixture_id in seen_ids:
            continue
        seen_ids.add(fixture_id)

        try:
            fixture_html = get(fixture_url)
            record = parse_fixture_page(fixture_url, fixture_html)
            if record is None:
                rejected += 1
            else:
                records.append(record)
        except requests.RequestException as exc:
            rejected += 1
            print(f"WARNING: fixture fetch failed: {fixture_url} ({exc})", file=sys.stderr)

        time.sleep(REQUEST_PAUSE)

    # Final duplicate guard: same fixture URL or same fixture id is emitted once.
    unique: dict[str, dict] = {}
    for record in records:
        match = re.search(r"/fixtures/(\d+)-", urlparse(record["fixture_url"]).path)
        key = match.group(1) if match else record["fixture_url"]
        unique[key] = record

    matches = sorted(
        unique.values(),
        key=lambda item: (item["home"].casefold(), item["away"].casefold()),
    )

    payload = {
        "source": "FootyWow public fixture pages",
        "source_url": MATCH_CENTRE,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(matches),
        "rejected_count": rejected,
        "matches": matches,
        "note": (
            "Each Elo pair was extracted from its own fixture page. "
            "The fixture page title was checked against the fixture URL teams. "
            "Ambiguous, mismatched, unavailable or missing ratings are omitted."
        ),
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"FootyWow fixture links found: {len(fixture_urls)}")
    print(f"FootyWow fixtures with verified paired Elo: {len(matches)}")
    print(f"FootyWow fixtures rejected/skipped: {rejected}")

    if not matches:
        print(
            "WARNING: no verified Elo pairs were collected. "
            "The JSON has count=0; do not use this feed in TotoPro.",
            file=sys.stderr,
        )
    return len(matches)


if __name__ == "__main__":
    try:
        count = collect()
        if count == 0:
            sys.exit(2)
    except Exception as exc:
        print(f"FootyWow collector failed: {exc}", file=sys.stderr)
        OUT.write_text(
            json.dumps(
                {
                    "source": "FootyWow",
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "count": 0,
                    "rejected_count": 0,
                    "matches": [],
                    "error": str(exc),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        sys.exit(1)
