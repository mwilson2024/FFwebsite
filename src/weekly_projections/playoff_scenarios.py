"""Conservative clinches from official records, with bounded outcome enumeration.

Future total points are unknown. A tied final record can favor either team until
the regular season is complete; this prevents a projected points lead becoming
a false clinch. Separate power/score-based chance estimates reuse those same
reports; this module makes no provider calls.
"""
from __future__ import annotations

from itertools import product
import math
import random

from weekly_projections.mfl.client import MFLFantasyGame, MFLLeagueDetails
from weekly_projections.league_intelligence import build_power_rankings, playoff_probability


# Owner-confirmed qualification format, scoped to these leagues and this season.
CONFIRMED_FORMATS = {(2026, "59885"): 8, (2026, "48465"): 8}
MAX_ENUMERATED_GAMES = 8


def playoff_format(year: int, league_id: str) -> int | None:
    return CONFIRMED_FORMATS.get((year, league_id))


def _bounds(keys, groups, field_size):
    """Possible/guaranteed berth and division title under either tied ordering."""
    leaders = [max(keys[i] for i in group) for group in groups]
    wildcard_count = field_size - len(groups)
    result = []
    for i, key in enumerate(keys):
        division = next(group for group in groups if i in group)
        others = [keys[j] for j in division if j != i]
        division_possible = not others or key >= max(others)
        division_guaranteed = not others or key > max(others)
        # Each division removes exactly one winner from the wildcard pool.
        best_ahead = sum(other > key for j, other in enumerate(keys) if j != i) - sum(top > key for top in leaders)
        worst_ahead = sum(other >= key for j, other in enumerate(keys) if j != i) - sum(top >= key for top in leaders)
        possible = division_possible or best_ahead < wildcard_count
        guaranteed = division_guaranteed or worst_ahead < wildcard_count
        result.append(int(possible) | (int(guaranteed) << 1) | (int(division_possible) << 2) | (int(division_guaranteed) << 3))
    return result


def _qualification_flags(keys, groups, field_size, points, *, final, high_points_override, points_candidates=None):
    """Include the owner's league-high-points rescue without false clinches.

    Bits 16/32 retain ordinary record qualification. The caller supplies the
    current top-three Points For candidate set. A candidate outside the ordinary
    field can take the final wildcard; other teams have only their record route.
    """
    ordinary = _bounds(keys, groups, field_size)
    eligible = set(range(len(points))) if points_candidates is None else set(points_candidates)
    if not high_points_override or field_size <= len(groups):
        adjusted = ordinary
    elif not final:
        outsider_possible = any(not ordinary[i] & 2 for i in eligible)
        protected = _bounds(keys, groups, field_size - 1) if outsider_possible else ordinary
        adjusted = [(flag & 12) | int(bool(flag & 1) or i in eligible) | (safe & 2) for i, (flag, safe) in enumerate(zip(ordinary, protected))]
    else:
        # Exact points ties have no supplied tie rule: consider every tied leader.
        candidates = [i for i, value in enumerate(points) if value == max(points) and i in eligible]
        cases = []
        leaders = [max(keys[i] for i in group) for group in groups]
        wildcard_count = field_size - len(groups) - 1
        for forced in candidates:
            if ordinary[forced] & 4:
                cases.append(ordinary)  # Points leader could already win its division.
            if ordinary[forced] & 8:
                continue
            forced_case = []
            for i, key in enumerate(keys):
                if i == forced:
                    forced_case.append((ordinary[i] & 12) | 3)
                    continue
                best_ahead = sum(other > key for j, other in enumerate(keys) if j not in {i, forced}) - sum(top > key for top in leaders)
                worst_ahead = sum(other >= key for j, other in enumerate(keys) if j not in {i, forced}) - sum(top >= key for top in leaders)
                possible = bool(ordinary[i] & 4) or best_ahead < wildcard_count
                guaranteed = bool(ordinary[i] & 8) or worst_ahead < wildcard_count
                forced_case.append((ordinary[i] & 12) | int(possible) | (int(guaranteed) << 1))
            cases.append(forced_case)
        adjusted = [(flag & 12) | int(any(case[i] & 1 for case in cases)) | (int(all(case[i] & 2 for case in cases)) << 1)
                    for i, flag in enumerate(ordinary)] if cases else ordinary
    return [flag | ((normal & 1) << 4) | ((normal & 2) << 4) for flag, normal in zip(adjusted, ordinary)]


def _estimate_chances(base, points, histories, groups, field_size, remaining, index, eligible, *, high_points_override, win_rates=None, samples=2000):
    """Empirical score bootstrap; unresolved qualification ties produce a range.

    Require at least three verified completed scores per team, and points totals
    agreeing with those games. This avoids counting partial live points twice.
    Power-based game odds weight the observed win/loss score pairs. Draws are
    deterministic and reuse existing reports; no future scores, lineup changes,
    injury adjustments or calibrated accuracy are claimed.
    """
    if not remaining:
        return None, "Final points ties need a league ruling; no probability is assigned to an unknown tie rule."
    if any(len(history) < 3 or abs(sum(history) - points[i]) > .02 * len(history) for i, history in enumerate(histories)):
        return None, "Model estimate unavailable: need at least three completed scores per team and official Points For consistent with those completed games."
    samples = max(100, min(4000, samples))
    generator = random.Random(20261208)
    low, high = [0] * len(points), [0] * len(points)
    pairs = [(index[game.team_ids[0]], index[game.team_ids[1]]) for game in remaining]
    distributions = []
    for a, b in pairs:
        if win_rates is None or (a, b) not in win_rates:
            return None, "Model estimate unavailable: completed league power ratings are missing."
        buckets = [[], [], []]
        for left in histories[a]:
            for right in histories[b]:
                buckets[0 if left > right else 1 if right > left else 2].append((left, right))
        tie_rate = len(buckets[2]) / (len(histories[a]) * len(histories[b]))
        probability = win_rates[a, b]
        weights = [probability * (1 - tie_rate), (1 - probability) * (1 - tie_rate), tie_rate]
        supported = [(bucket, weight) for bucket, weight in zip(buckets, weights) if bucket and weight > 0]
        distributions.append(([item[0] for item in supported], [item[1] for item in supported]))
    for _ in range(samples):
        units, totals = base.copy(), points.copy()
        for (a, b), (buckets, weights) in zip(pairs, distributions):
            left, right = generator.choice(generator.choices(buckets, weights=weights, k=1)[0])
            totals[a] += left
            totals[b] += right
            units[a] += 2 if left > right else 1 if left == right else 0
            units[b] += 2 if right > left else 1 if left == right else 0
        flags = _qualification_flags(list(zip(units, totals)), groups, field_size, totals,
                                     final=True, high_points_override=high_points_override,
                                     points_candidates=eligible)
        for i, flag in enumerate(flags):
            low[i] += bool(flag & 2)
            high[i] += bool(flag & 1)
    return [(100 * a / samples, 100 * b / samples) for a, b in zip(low, high)], (
        f"Model estimate from {samples:,} deterministic simulations using league power-rating game odds and resampled completed league score pairs. "
        "Includes record/points qualification and the current top-three Points For cutoff. Ranges reflect unresolved exact ties. "
        "Game scores are sampled independently within the observed historical range; unsupported outcomes are excluded and weights renormalized. "
        "This is an uncalibrated model; future lineup changes, injuries and changing team strength are not modeled."
    )


def _paths(states, successes, cohorts, games, names, preferred, *, limit=2):
    """Collapse winning cases into small sufficient conditions using bit sets."""
    all_cases = (1 << len(states)) - 1

    def matching(masks):
        matched = all_cases
        for index, mask in enumerate(masks):
            allowed = 0
            for outcome in range(3):
                if mask & (1 << outcome):
                    allowed |= cohorts[index][outcome]
            matched &= allowed
        return matched

    uncovered, paths = successes, []
    while uncovered and len(paths) < limit:
        candidates = uncovered
        if preferred and (preferred_cases := candidates & cohorts[preferred[0]][preferred[1]]):
            candidates = preferred_cases
        state_index = (candidates & -candidates).bit_length() - 1
        masks = [1 << outcome for outcome in states[state_index]]
        order = [i for i in range(len(games)) if not preferred or i != preferred[0]]
        if preferred:
            order.append(preferred[0])
        for index in order:
            for outcome in range(3):
                expanded = masks.copy()
                expanded[index] |= 1 << outcome
                if not matching(expanded) & ~successes:
                    masks = expanded
        clauses = []
        for mask, game in zip(masks, games):
            left, right = (names[team_id] for team_id in game.team_ids)
            text = {
                1: f"{left} beats {right}", 2: f"{right} beats {left}",
                4: f"{left} vs. {right} ends in a tie",
                5: f"{left} wins or ties against {right}",
                6: f"{right} wins or ties against {left}",
                3: f"{left} vs. {right} does not end in a tie",
            }.get(mask)
            if text:
                clauses.append(f"Week {game.week}: {text}")
        paths.append(clauses)
        uncovered &= ~matching(masks)
    return paths


def build_playoff_race(details: MFLLeagueDetails, standings, schedule, *, current_week: int, field_size: int | None, high_points_override: bool = True):
    unavailable = lambda reason: {"available": False, "reason": reason, "teams": [], "divisions": []}
    if field_size is None:
        return unavailable("The playoff qualification format has not been confirmed for this league and season.")
    rules_assumed = details.standings_sort != ("PCT", "PTS")
    ids = list(details.franchises)
    if not 2 <= len(ids) <= 32 or not 1 <= details.start_week <= details.last_regular_season_week <= 18:
        return unavailable("A complete regular-season league setup is required.")
    division_names = dict(details.divisions)
    if len(division_names) != 3 or not 3 <= field_size <= len(ids):
        return unavailable("The division setup does not match the confirmed three-division playoff format.")
    groups = [[i for i, team_id in enumerate(ids) if details.franchises[team_id].division_id == division_id] for division_id in division_names]
    if any(not group for group in groups) or sum(map(len, groups)) != len(ids):
        return unavailable("Every franchise must have a verified division before clinches can be calculated.")
    rows = {str(row.get("id")): row for row in standings}
    if len(rows) != len(standings) or set(rows) != set(ids):
        return unavailable("Complete official standings are required for every franchise.")
    try:
        records = [tuple(float(rows[team_id][key]) for key in ("h2hw", "h2hl", "h2ht")) for team_id in ids]
        points = [float(rows[team_id]["pf"]) for team_id in ids]
        if any(not math.isfinite(v) or v < 0 or not v.is_integer() for record in records for v in record) or not all(map(math.isfinite, points)):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return unavailable("Official records or total points are incomplete; no clinches will be guessed.")
    regular = sorted((game for game in schedule if details.start_week <= game.week <= details.last_regular_season_week), key=lambda game: (game.week, game.team_ids))
    index = {team_id: i for i, team_id in enumerate(ids)}
    for week in range(details.start_week, details.last_regular_season_week + 1):
        participants = [team_id for game in regular if game.week == week for team_id in game.team_ids]
        if sorted(participants) != sorted(ids) or any(len(game.team_ids) != 2 or len(game.scores) != 2 for game in regular if game.week == week):
            return unavailable("A complete schedule with one head-to-head game per team per week is required. Byes, doubleheaders or missing games need separate rules.")
    # Match a completed prefix to official W/L/T. Future 0–0 placeholders must
    # never become final ties, and already-counted wins must never be added twice.
    observed = [[0., 0., 0.] for _ in ids]
    cutoff = details.start_week - 1 if records == [tuple(r) for r in observed] else None
    for week in range(details.start_week, min(current_week, details.last_regular_season_week) + 1):
        games = [game for game in regular if game.week == week]
        if any(any(score is None or not math.isfinite(score) for score in game.scores) for game in games):
            break
        for game in games:
            a, b = (index[team_id] for team_id in game.team_ids)
            if game.scores[0] == game.scores[1]:
                observed[a][2] += 1
                observed[b][2] += 1
            else:
                winner, loser = (a, b) if game.scores[0] > game.scores[1] else (b, a)
                observed[winner][0] += 1
                observed[loser][1] += 1
        if records == [tuple(r) for r in observed]:
            cutoff = week
    if cutoff is None:
        return unavailable("MFL standings and completed schedule results do not reconcile yet. Clinches will appear once those reports agree.")
    remaining = [game for game in regular if game.week > cutoff]
    names = {team_id: details.franchises[team_id].name for team_id in ids}
    base = [int(2 * record[0] + record[2]) for record in records]
    points_ranks = [1 + sum(other > value for other in points) for value in points]
    eligible = {i for i, rank in enumerate(points_ranks) if rank <= 3}
    histories = [[float(game.scores[game.team_ids.index(team_id)]) for game in regular
                  if game.week <= cutoff and team_id in game.team_ids] for team_id in ids]
    power = {row.franchise_id: row for row in build_power_rankings(regular, names, current_week=cutoff + 1)}
    win_rates = {}
    for game in remaining:
        probability = playoff_probability(power.get(game.team_ids[0]), power.get(game.team_ids[1]))
        if probability:
            win_rates[index[game.team_ids[0]], index[game.team_ids[1]]] = probability[0] / 100
    chances, chance_method = _estimate_chances(base, points, histories, groups, field_size, remaining, index, eligible,
                                             high_points_override=high_points_override, win_rates=win_rates)
    exhaustive = len(remaining) <= MAX_ENUMERATED_GAMES
    states, cohorts, flags = [], [], [[] for _ in ids]
    if exhaustive:
        states = list(product(range(3), repeat=len(remaining)))
        cohorts = [[0, 0, 0] for _ in remaining]
        for state_index, state in enumerate(states):
            units = base.copy()
            for game_index, (outcome, game) in enumerate(zip(state, remaining)):
                a, b = (index[team_id] for team_id in game.team_ids)
                units[a] += 2 if outcome == 0 else 1 if outcome == 2 else 0
                units[b] += 2 if outcome == 1 else 1 if outcome == 2 else 0
                cohorts[game_index][outcome] |= 1 << state_index
            keys = [(units[i], points[i] if not remaining else 0) for i in range(len(ids))]
            for i, flag in enumerate(_qualification_flags(keys, groups, field_size, points, final=not remaining, high_points_override=high_points_override, points_candidates=eligible)):
                flags[i].append(flag)
    teams = []
    for i, team_id in enumerate(ids):
        own_games = [(j, game) for j, game in enumerate(remaining) if team_id in game.team_ids]
        group = next(group for group in groups if i in group)
        if exhaustive:
            possible = any(flag & 1 for flag in flags[i])
            guaranteed = all(flag & 2 for flag in flags[i])
            division_possible = any(flag & 4 for flag in flags[i])
            division_guaranteed = all(flag & 8 for flag in flags[i])
            record_possible = any(flag & 16 for flag in flags[i])
        else:
            maximum = [base[j] + 2 * sum(ids[j] in game.team_ids for game in remaining) for j in range(len(ids))]
            division_guaranteed = all(base[i] > maximum[j] for j in group if i != j)
            division_possible = not any(base[j] > maximum[i] for j in group if i != j)
            guaranteed = division_guaranteed or sum(maximum[j] >= base[i] for j in range(len(ids)) if j != i) < field_size - len(groups)
            possible = division_possible or sum(base[j] > maximum[i] for j in range(len(ids)) if j != i) - len(groups) < field_size - len(groups)
            record_possible = possible
            if high_points_override and field_size > len(groups):
                possible = possible or i in eligible
                guaranteed = division_guaranteed or sum(maximum[j] >= base[i] for j in range(len(ids)) if j != i) < field_size - len(groups) - 1
        status = "Clinched playoff berth" if guaranteed else "Eliminated" if not possible else "In contention"
        points_only = possible and not guaranteed and not record_possible
        if points_only:
            status = "Points route only"
        status_key = "division" if division_guaranteed else "clinched" if guaranteed else "eliminated" if not possible else "points-only" if points_only else "contending"
        marker = {"division":"z", "clinched":"x", "eliminated":"e", "points-only":"p", "contending":""}[status_key]
        chance_low, chance_high, chance_label = None, None, None
        chance_kind = "model estimate"
        if guaranteed or not possible:
            chance_low = chance_high = 100. if guaranteed else 0.
            chance_label = "100%" if guaranteed else "0%"
            chance_kind = "clinched" if guaranteed else "under current cutoff"
        elif chances:
            chance_low, chance_high = chances[i]
            a, b = round(chance_low), round(chance_high)
            chance_label = "<1%" if chance_high < 1 else ">99%" if chance_low > 99 else f"{a}%" if a == b else f"{a}–{b}%"
        paths, path_kind, outcomes = [], "", []
        division_paths, division_path_kind, next_game_label = [], "", ""
        if exhaustive and own_games:
            preferred = (own_games[0][0], 0 if own_games[0][1].team_ids[0] == team_id else 1)
            if not guaranteed and record_possible:
                guaranteed_bits = sum(1 << j for j, flag in enumerate(flags[i]) if flag & 2)
                possible_bits = sum(1 << j for j, flag in enumerate(flags[i]) if flag & 16)
                path_kind = "Sufficient clinching paths" if guaranteed_bits else "Record paths requiring points-rule resolution"
                paths = _paths(states, guaranteed_bits or possible_bits, cohorts, remaining, names, preferred)
            if division_possible and not division_guaranteed:
                title_bits = sum(1 << j for j, flag in enumerate(flags[i]) if flag & 8)
                possible_title_bits = sum(1 << j for j, flag in enumerate(flags[i]) if flag & 4)
                division_path_kind = "Division-title clinching paths" if title_bits else "Division-title paths requiring a favorable points tiebreaker"
                division_paths = _paths(states, title_bits or possible_title_bits, cohorts, remaining, names, preferred)
            next_index, next_game = own_games[0]
            next_game_label = f"Week {next_game.week} vs. " + names[next(team for team in next_game.team_ids if team != team_id)]
            for label, outcome in (("Win", preferred[1]), ("Tie", 2), ("Loss", 1 - preferred[1])):
                chosen = [flag for state, flag in zip(states, flags[i]) if state[next_index] == outcome]
                result = "Berth guaranteed" if all(flag & 2 for flag in chosen) else "No path remains" if not any(flag & 1 for flag in chosen) else "Points route only" if not any(flag & 16 for flag in chosen) else "Other results or points decide"
                outcomes.append({"label": label, "result": result})
        wins, losses, ties = (int(value) for value in records[i])
        teams.append({"id": team_id, "name": names[team_id], "record": f"{wins}-{losses}" + (f"-{ties}" if ties else ""),
                      "division": division_names[details.franchises[team_id].division_id], "division_id": details.franchises[team_id].division_id, "status": status,
                      "division_status": "Clinched division" if division_guaranteed else "Division title still possible" if division_possible else "Out of division race",
                      "division_clinched": bool(division_guaranteed), "remaining": len(own_games),
                      "status_key": status_key, "marker": marker, "points_only": points_only,
                      "points_qualified": not remaining and guaranteed and not record_possible,
                      "points_gap": round(max(points) - points[i], 2),
                      "points_rank": points_ranks[i], "points_eligible": i in eligible,
                      "chance_label": chance_label, "chance_low": chance_low, "chance_high": chance_high, "chance_kind": chance_kind,
                      "paths": paths, "path_kind": path_kind, "outcomes": outcomes, "next_game_label": next_game_label,
                      "division_paths": division_paths, "division_path_kind": division_path_kind})
    divisions = [{"name": division_names[division_id], "winner": next((team["name"] for team in teams if team["division_id"] == division_id and team["division_clinched"]), None)} for division_id in division_names]
    return {"available": True, "teams": teams, "divisions": divisions, "as_of_week": cutoff,
            "rules_assumed": rules_assumed, "high_points_override": high_points_override,
            "points_final": not remaining,
            "chance_method": chance_method,
            "points_candidates": [names[ids[i]] for i in sorted(eligible)],
            "points_leaders": [names[ids[i]] for i, value in enumerate(points) if value == max(points)],
            "remaining_games": len(remaining), "exhaustive": exhaustive, "checked_outcomes": len(states),
            "field_size": field_size, "wildcards": field_size - len(groups),
            "clinched": sum(team["status"] == "Clinched playoff berth" for team in teams),
            "eliminated": sum(team["status"] == "Eliminated" for team in teams)}
