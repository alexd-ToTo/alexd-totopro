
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

    if total <= 1.5:
        values = [v * 100 for v in values]

    total = sum(values)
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


def safe_dict(value):
    return value if isinstance(value, dict) else {}


def normalize_league(league):
    if isinstance(league, str):
        return {"name": league}

    if isinstance(league, dict):
        return {
            "id": league.get("id"),
            "code": league.get("code"),
            "name": league.get("name"),
            "country": league.get("country")
        }

    return None


def fetch_today():
    if not API_KEY:
        raise RuntimeError("FORESPORTIA_API_KEY is not configured")

    request = Request(
        API_URL + "?include_unreliable=true",
        headers={
            "X-API-Key": API_KEY,
            "Accept": "application/json",
            "User-Agent": "TotoPro-Collector/2.0"
        },
        method="GET"
    )

    with urlopen(request, timeout=40) as response:
        status = response.status
        body = response.read().decode("utf-8")

    if status != 200:
        raise RuntimeError(f"ForeSportia HTTP status: {status}")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Invalid JSON from API: {error}")

    if not isinstance(payload, dict):
        raise RuntimeError("Unexpected API response: expected JSON object")

    matches = payload.get("matches")

    if not isinstance(matches, list):
        keys = ", ".join(payload.keys())
        raise RuntimeError(
            f"API response has no matches array. Returned fields: {keys}"
        )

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

    league = normalize_league(match.get("league"))
    confidence = safe_dict(match.get("confidence"))
    context = safe_dict(match.get("context"))
    ranking = safe_dict(match.get("ranking"))

    return {
        "home": str(home),
        "away": str(away),
        "source": "ForeSportia",
        "source_match_id": match.get("id"),
        "kickoff": (
            match.get("kickoff_iso")
            or match.get("kickoff")
            or match.get("kickoff_local")
        ),
        "competition": league.get("name") if league else None,
        "league": league,
        "ext_probs": probabilities,
        "entropy": shannon_entropy(probabilities),
        "probability_uncertainty": match.get("probability_uncertainty"),
        "confidence": confidence or match.get("confidence"),
        "context": context or None,
        "ranking": ranking or None,
        "status": match.get("status"),
        "availability": match.get("availability")
    }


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
    print("TotoPro ForeSportia Collector v2.0")
    print("Timezone:", TIMEZONE)

    payload, source_matches = fetch_today()

    normalized = []
    skipped = 0

    for match in source_matches:
        item = normalize_match(match)

        if item:
            normalized.append(item)
        else:
            skipped += 1

    result = {
        "date": payload.get("date"),
        "timezone": payload.get("timezone"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generated_at_turkey": datetime.now(TIMEZONE).isoformat(),
        "source": "ForeSportia",
        "data_version": payload.get("data_version"),
        "api_matches_received": len(source_matches),
        "count": len(normalized),
        "skipped": skipped,
        "diagnostic": (
            "OK: matches received"
            if normalized
            else "API returned an empty matches array"
            if not source_matches
            else "Matches received but could not be normalized"
        ),
        "matches": normalized
    }

    save_json(result)

    print("API matches received:", len(source_matches))
    print("Matches normalized:", len(normalized))
    print("Skipped:", skipped)
    print("Diagnostic:", result["diagnostic"])
    print("JSON saved:", OUTPUT)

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
        print(
            f"ForeSportia HTTP error: {error.code}",
            file=sys.stderr
        )
        try:
            print(error.read().decode("utf-8"), file=sys.stderr)
        except Exception:
            pass
        sys.exit(1)
    except URLError as error:
        print(f"ForeSportia connection error: {error}", file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        print(f"Collector error: {error}", file=sys.stderr)
        sys.exit(1)
