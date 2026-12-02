"""Bounded public NFL usage context; never receives MFL authentication."""
from __future__ import annotations

import csv
import math
import re
import time
import unicodedata
from threading import Lock

import requests

from weekly_projections.insights import canonical_team
from weekly_projections.mfl.client import MFLPlayer

_ROOT = "https://github.com/nflverse/nflverse-data/releases/download"
_URLS = {
    "stats": _ROOT + "/stats_player/stats_player_week_{year}.csv",
    "snaps": _ROOT + "/snap_counts/snap_counts_{year}.csv",
}
_cache: dict[tuple[str, int], tuple[float, list[dict] | None]] = {}
_lock = Lock()


def _number(value) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (TypeError, ValueError):
        return None


def _name(value: str) -> str:
    if "," in value:
        last, first = value.split(",", 1)
        value = first.strip() + " " + last.strip()
    plain = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return "".join(re.findall(r"[a-z0-9]+", plain.casefold()))


def _download(kind: str, year: int) -> list[dict]:
    """Stream a season CSV once, retaining only identity and usage fields."""
    started = time.monotonic()
    with requests.get(_URLS[kind].format(year=year), timeout=(3.05, 10), stream=True) as response:
        response.raise_for_status()
        size = 0

        def lines():
            nonlocal size
            for raw in response.iter_lines():
                size += len(raw) + 1
                if size > 32 * 1024 * 1024 or time.monotonic() - started > 20:
                    raise RuntimeError("NFL usage download exceeded its bounded budget")
                yield raw.decode("utf-8-sig")

        reader = csv.DictReader(lines())
        required = {"season", "week", "targets" if kind == "stats" else "offense_pct"}
        if not required <= set(reader.fieldnames or []):
            raise RuntimeError("NFL usage feed has an unexpected format")
        rows = []
        for index, raw in enumerate(reader):
            if index >= 100_000:
                raise RuntimeError("NFL usage feed exceeded the safe row limit")
            if str(raw.get("season")) != str(year):
                continue
            game_type = raw.get("season_type") if kind == "stats" else raw.get("game_type")
            if game_type != "REG":
                continue
            try:
                week = int(raw.get("week", ""))
            except (TypeError, ValueError):
                continue
            if not 1 <= week <= 18:
                continue
            rows.append({
                "name": raw.get("player_display_name") or raw.get("player") or "",
                "team": raw.get("team") or raw.get("recent_team") or "",
                "position": raw.get("position") or "",
                "identity": raw.get("player_id") if kind == "stats" else raw.get("pfr_player_id"),
                "week": week,
                "targets": _number(raw.get("targets")),
                "carries": _number(raw.get("carries")),
                "snap_share": _number(raw.get("offense_pct")),
            })
        return rows


def _feed(kind: str, year: int) -> list[dict]:
    # Share one download across leagues and requests, including a failure cooldown.
    with _lock:
        key = (kind, year)
        now = time.monotonic()
        cached = _cache.get(key)
        if cached and cached[0] > now:
            if cached[1] is None:
                raise RuntimeError(f"NFL {kind} usage feed is cooling down after a failure")
            return cached[1]
        if len(_cache) >= 8 and key not in _cache:
            _cache.pop(next(iter(_cache)))
        try:
            rows = _download(kind, year)
        except (requests.RequestException, RuntimeError, ValueError, csv.Error, UnicodeError):
            _cache[key] = (time.monotonic() + 1800, None)
            raise
        _cache[key] = (time.monotonic() + 6 * 3600, rows)
        return rows


def _metric(rows: list[dict], field: str, label: str, before_week: int) -> dict | None:
    # Missing stats, bye weeks and the selected (possibly unfinished) week are
    # omitted, never interpreted as zero usage.
    weeks = {}
    for row in rows:
        value = row.get(field)
        week = row["week"]
        if not 1 <= week < before_week or value is None:
            continue
        if field == "snap_share":
            if value > 1:
                continue
            value *= 100
        if week in weeks:  # An ambiguous duplicate must not create a trend.
            return None
        weeks[week] = value
    history = sorted(weeks.items())[-4:]
    if len(history) < 2:
        return None
    week, value = history[-1]
    baseline = history[:-1]
    average = sum(value for _, value in baseline) / len(baseline)
    delta = round(value - average, 1)
    unit = "pp" if field == "snap_share" else "per game"
    return {
        "label": label, "week": week, "value": round(value, 1),
        "baseline": round(average, 1), "delta": delta,
        "baseline_weeks": [week for week, _ in baseline],
        "unit": "%" if field == "snap_share" else "",
        "direction": "up" if delta > 0 else "down" if delta < 0 else "flat",
        "detail": (f"{label}: W{week} {value:.1f}{'%' if field == 'snap_share' else ''}; "
                   f"prior {len(baseline)} appearance average {average:.1f}; "
                   f"change {delta:+.1f} {unit}. "
                   f"Comparison weeks: {', '.join('W' + str(w) for w, _ in baseline)}."),
    }


def player_usage_trends(players: list[MFLPlayer], *, year: int, before_week: int) -> tuple[dict, list]:
    output = {player.id: {"metrics": [], "appearance_weeks": []} for player in players}
    failures = []
    for kind in ("stats", "snaps"):
        try:
            rows = _feed(kind, year)
        except (requests.RequestException, RuntimeError, ValueError, csv.Error, UnicodeError) as error:
            failures.append((kind, error))
            continue
        index: dict[tuple, list] = {}
        for row in rows:
            key = (_name(row["name"]), canonical_team(row["team"]), row["position"].upper())
            index.setdefault(key, []).append(row)
        for player in players:
            matched = index.get((_name(player.name), canonical_team(player.team), player.position.upper()), [])
            if len({row["identity"] for row in matched if row.get("identity")}) > 1:
                continue
            weeks = [row["week"] for row in matched if 1 <= row["week"] < before_week
                     and (kind == "stats" or (_number(row.get("snap_share")) or 0) > 0)]
            verified = {week for week in weeks if weeks.count(week) == 1}
            output[player.id]["appearance_weeks"] = sorted(
                set(output[player.id]["appearance_weeks"]) | verified
            )
            fields = (("snap_share", "Snap share"),) if kind == "snaps" else (
                ("targets", "Targets"), ("carries", "Carries"),
            )
            for field, label in fields:
                # Passing usage is not inferred from receiving/rushing zeros.
                if field == "targets" and player.position.upper() not in {"RB", "WR", "TE"}:
                    continue
                if field == "carries" and player.position.upper() not in {"RB", "QB"}:
                    continue
                metric = _metric(matched, field, label, before_week)
                if metric:
                    output[player.id]["metrics"].append(metric)
    return {"players": output, "source": "nflverse · NFL player stats / PFR snap counts",
            "partial": bool(failures)}, failures


def add_verified_recent_scores(result: dict, reports: dict[int, dict[str, float]]) -> None:
    """Join appearance weeks to already-cached MFL points, with no HTTP reads."""
    for player_id, info in result.get("players", {}).items():
        weeks = sorted(set(info.get("appearance_weeks", [])))[-3:]
        if not weeks or any(week not in reports or player_id not in reports[week] for week in weeks):
            continue
        try:
            scores = [float(reports[week][player_id]) for week in weeks]
        except (TypeError, ValueError):
            continue
        if all(math.isfinite(value) for value in scores):
            info["recent_scoring"] = {"average": round(sum(scores) / len(scores), 2),
                                      "games": len(scores), "weeks": weeks}
