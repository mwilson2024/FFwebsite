"""Derive Fantasy HQ postseason matchups from the regular season and MFL results."""
from __future__ import annotations

from dataclasses import dataclass
import math

from weekly_projections.league_intelligence import build_playoff_seeds
from weekly_projections.mfl.client import MFLFantasyGame, MFLLeagueDetails, MFLLiveScoring
from weekly_projections.playoff_scenarios import playoff_format


def playoff_mode(year: int, league_id: str, week: int | None) -> bool:
    return playoff_format(year, league_id) == 8 and (week or 0) >= 15


def _scored(game: MFLFantasyGame) -> bool:
    return len(game.scores) == 2 and all(s is not None and math.isfinite(s) for s in game.scores)


def _regular_rows(teams, schedule):
    """Recover Week 14 records if standings already include postseason play."""
    rows = {tid: dict(id=tid, h2hw=0, h2hl=0, h2ht=0, pf=0) for tid in teams}
    played = set()
    for game in schedule:
        if not 1 <= game.week <= 14 or len(game.team_ids) != 2 or not _scored(game):
            continue
        for index, tid in enumerate(game.team_ids):
            if tid not in rows or (game.week, tid) in played:
                return []
            played.add((game.week, tid))
            score, other = game.scores[index], game.scores[1 - index]
            rows[tid]["pf"] += score
            rows[tid]["h2hw" if score > other else "h2hl" if score < other else "h2ht"] += 1
    for row in rows.values():
        row["pf"] = round(row["pf"], 2)
    return list(rows.values()) if len(played) == 14 * len(teams) else []


def postseason_seeds(details: MFLLeagueDetails, standings, schedule) -> tuple[str, ...]:
    """Keep the original division, wild-card and high-points seeding rules."""
    divisions = {tid: team.division_id for tid, team in details.franchises.items()}
    groups = [key for key, _ in details.divisions]
    if len(divisions) != 12 or len(groups) != 3 or set(divisions.values()) != set(groups):
        return ()
    try:
        complete = len(standings) == 12 and {r["id"] for r in standings} == set(divisions) and all(
            sum(int(r[k]) for k in ("h2hw", "h2hl", "h2ht")) == 14 and math.isfinite(float(r["pf"]))
            for r in standings
        )
    except (KeyError, TypeError, ValueError):
        complete = False
    rows = standings if complete else _regular_rows(divisions, schedule)
    if not rows:
        return ()
    field = build_playoff_seeds(rows, divisions, groups, high_points_override=True)
    ordered = build_playoff_seeds(rows, divisions, groups, field_size=12)
    return field + tuple(tid for tid in ordered if tid not in field)


@dataclass(frozen=True)
class PlayoffGame:
    title: str
    game: MFLFantasyGame
    published: bool
    final: bool
    winner: str | None

    @property
    def loser(self):
        if self.winner:
            return next(tid for tid in self.game.team_ids if tid != self.winner)
        return None


@dataclass(frozen=True)
class Postseason:
    seeds: dict[str, int]
    rounds: tuple[tuple[PlayoffGame, ...], ...]
    consolation: tuple[tuple[PlayoffGame, ...], ...]

    @property
    def games(self):
        return tuple(item for stage in self.rounds + self.consolation for item in stage)

    def schedule(self, original: tuple[MFLFantasyGame, ...]) -> tuple[MFLFantasyGame, ...]:
        """Replace superseded opponents in the full schedule, keeping unrelated games."""
        resolved = tuple(item.game for item in self.games)
        occupied = {(game.week, tid) for game in resolved for tid in game.team_ids}
        other = tuple(game for game in original
                      if not any((game.week, tid) in occupied for tid in game.team_ids))
        return other + resolved


def needs_scores(game: MFLFantasyGame) -> bool:
    return not game.winner_id and (not _scored(game) or game.scores == (0, 0))


def reconcile_playoff_week(board: Postseason, schedule, week: int, current_week: int,
                           live: MFLLiveScoring | None):
    """Resolve schedule placeholders before selecting opponents for a round."""
    pools = [{tid for item in stage for tid in item.game.team_ids}
             for stage in board.rounds + board.consolation
             if stage and stage[0].game.week == week]
    games = list(schedule)
    if week == 16 and board.rounds[1]:
        # The full-season report can still contain pre-reseed placeholders.
        # A blank pairing that contradicts the seeds needs confirmation from
        # this week's report. Never let it displace the reseeded fallback.
        semifinalists = sorted((tid for item in board.rounds[1] for tid in item.game.team_ids),
                               key=board.seeds.get)
        opponents = dict(zip(semifinalists, reversed(semifinalists)))
        games = [g for g in games if not (
            g.week == week and len(g.team_ids) == 2 and set(g.team_ids) <= opponents.keys()
            and opponents[g.team_ids[0]] != g.team_ids[1] and needs_scores(g)
        )]
    if live and live.week == week:
        for matchup in live.matchups:
            pair = tuple(team.franchise_id.zfill(4) for team in matchup.franchises)
            if len(pair) != 2 or pair[0] == pair[1] or not any(set(pair) <= pool for pool in pools):
                continue
            conflicts = [g for g in games if g.week == week and set(pair).intersection(g.team_ids)]
            if any(not needs_scores(g) for g in conflicts):
                continue
            scores = tuple(team.score if team.score_reported else None for team in matchup.franchises)
            if week < current_week and any(team.game_seconds_remaining > 0 for team in matchup.franchises):
                scores = (None, None)
            if None in scores and any(set(g.team_ids) == set(pair) for g in conflicts):
                continue
            # A changed opponent supersedes BOTH empty rows, even if only
            # one new pairing is available. Never move a score to a new team.
            games = [g for g in games if g not in conflicts]
            games.append(MFLFantasyGame(week, pair, scores))
    return games


def build_postseason(details, standings, schedule, current_week: int) -> Postseason:
    ordered = postseason_seeds(details, standings, schedule)
    seeds = {team: index for index, team in enumerate(ordered, 1)}
    if not ordered:
        return Postseason({}, (), ())

    def published(week, pool):
        return [game for game in schedule if game.week == week and len(set(game.team_ids)) == 2
                and len(game.team_ids) == 2 and set(game.team_ids).issubset(pool)]

    def pairing(title, week, pair, official=None):
        game = official or MFLFantasyGame(week, tuple(pair), (None, None))
        final = week < current_week and _scored(game)
        winner = None
        if final:
            left, right = game.scores
            if left != right:
                winner = game.team_ids[int(right > left)]
            elif game.winner_id in game.team_ids:
                winner = game.winner_id
        return PlayoffGame(title, game, official is not None, final, winner)

    def stage(title, week, pool):
        if not pool or not all(pool):
            return ()
        # Accept published opponents first, including a commissioner override.
        # Fill empty pairings by original seed, best versus worst remaining.
        remaining = sorted(pool, key=seeds.get)
        games = []
        for game in published(week, pool):
            if not set(game.team_ids).issubset(remaining):
                continue
            games.append(pairing(title, week, game.team_ids, game))
            for team in game.team_ids:
                remaining.remove(team)
        while remaining:
            games.append(pairing(title, week, (remaining.pop(0), remaining.pop())))
        return tuple(sorted(games, key=lambda g: min(seeds[tid] for tid in g.game.team_ids)))

    quarters = stage("Quarterfinals", 15, ordered[:8])
    semis = stage("Semifinals", 16, [g.winner for g in quarters])
    title = stage("Championship", 17, [g.winner for g in semis])
    opening = stage("Consolation", 15, ordered[8:])
    pick = stage("No. 1 pick", 16, [g.winner for g in opening])
    bowl = stage("Toilet Bowl", 16, [g.loser for g in opening])
    return Postseason(seeds, (quarters, semis, title), (opening, pick + bowl))
