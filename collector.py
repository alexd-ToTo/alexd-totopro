
import json
import os
import sys
import math
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

API_URL = "https://api.foresportia.com/v1/matches/today"
API_KEY = os.environ.get("FORESPORTIA_API_KEY", "").strip()
OUTPUT = Path("today_data.json")
TIMEZONE = ZoneInfo("Europe/Istanbul")


def normalize_probabilities(probabilities):
    if not isinstance(probabilities, dict):
        return None

    values = [
        probabilities.get("home"),
        probabilities.get("draw"),
        probabilities.get("away")
    ]

    try:
        values = [float(v) for v in values]
    except (TypeError, ValueError):
        return None

    if any(not math.isfinite(v) or v < 0 for v in values):
        return None

    total = sum(values)
    if total <= 0:
        return None

    # API может передавать доли 0..1 или проценты 0..100.
    if total <= 1.5:
        values = [v * 100 for v in values]

    total = sum(values)
    if total <= 0:
        return None

    return [round(v * 100 / total, 4) for v in values]


def shannon_entropy(probabilities):
    if not probabilities:
        return None

    entropy = 0.0
    for value in probabilities:
        p = value / 100.0
        if p > 0:
            entropy -= p * math.log2(p)

    return round(entropy, 5)


def fetch_today():
    if not API_KEY:
        raise RuntimeError("FORESPORTIA_API_KEY is not configured")

    request = Request(
        API_URL,
        headers={
            "X-API-Key": API_KEY,
            "Accept": "application/json",
            "User-Agent": "TotoPro-Collector/1.0"
        },
        method="GET"
    )

    with urlopen(request, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError(
                f"ForeSportia HTTP status: {response.status}"
            )

        payload = json.loads(response.read().decode("utf-8"))

    if not isinstance(payload, dict):
        raise RuntimeError("Unexpected API response")

    matches = payload.get("matches")
    if not isinstance(matches, list):
        raise RuntimeError("API response has no matches array")

    return payload, matches


def normalize_match(match):
    if not isinstance(match, dict):
        return None

    home = match.get("home_team")
    away = match.get("away_team")

    if not home or not away:
        return None

    probabilities = normalize_probabilities(
        match.get("probabilities")
    )

    result = {
        "home": str(home),
        "away": str(away),
        "source": "ForeSportia",
        "source_match_id": match.get("id"),
        "kickoff": match.get("kickoff"),
        "competition": match.get("league"),
        "ext_probs": probabilities,
        "entropy": shannon_entropy(probabilities),
        "reliability": match.get("reliability"),
        "confidence": match.get("confidence")
    }

    # Не подменяем отсутствующие данные выдуманными значениями.
    if probabilities is None:
        result["ext_probs"] = None

    return result


def save_json(data):
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    fd, temporary_path = tempfile.mkstemp(
        prefix="today_data_",
        suffix=".tmp",
        dir=str(OUTPUT.parent)
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(
                data,
                file,
                ensure_ascii=False,
                indent=2,
                allow_nan=False
            )

        os.replace(temporary_path, OUTPUT)

    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)


def main():
    print("TotoPro ForeSportia Collector starting...")

    payload, source_matches = fetch_today()

    normalized = []
    for match in source_matches:
        item = normalize_match(match)
        if item:
            normalized.append(item)

    result = {
        "date": payload.get("date"),
        "timezone": payload.get("timezone"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generated_at_turkey": datetime.now(TIMEZONE).isoformat(),
        "source": "ForeSportia",
        "data_version": payload.get("data_version"),
        "matches": normalized,
        "count": len(normalized)
    }

    save_json(result)

    print(f"API matches received: {len(source_matches)}")
    print(f"Matches normalized: {len(normalized)}")
    print(f"JSON saved: {OUTPUT}")

    for match in normalized:
        print(
            match["home"],
            "-",
            match["away"],
            "|",
            match["ext_probs"]
        )


if __name__ == "__main__":
    try:
        main()
    except HTTPError as error:
        print(f"ForeSportia HTTP error: {error.code}", file=sys.stderr)
        sys.exit(1)
    except URLError:
        print("ForeSportia connection error", file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        print(f"Collector error: {error}", file=sys.stderr)
        sys.exit(1)
