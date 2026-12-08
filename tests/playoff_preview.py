"""Synthetic League HQ preview: no MFL credentials, network reads or writes.

Run: python -m uvicorn tests.playoff_preview:app --port 8775 --no-access-log
"""
from collections import defaultdict

from tests.ui_preview import DemoClient, app, web
from weekly_projections.mfl.client import MFLFantasyGame, MFLFranchise, MFLLeagueDetails

IDS = [f"{i:04d}" for i in range(1, 13)]
NAMES = ["Bone Crushers", "Motor City", "The Replacements", "Sunday Club",
         "Flat Belly", "Fourth and Long", "Lake Effect", "The Underdogs",
         "Ann Arbor Aces", "Goal Line", "Red Zone", "The Comeback"]
TEAMS = {team: MFLFranchise(team, NAMES[i], str(i // 4)) for i, team in enumerate(IDS)}
DETAILS = MFLLeagueDetails((("0", "HFC"), ("1", "CFC"), ("2", "BFC")), TEAMS,
                           name="Playoff race · Synthetic preview", standings_sort=())
games, circle = [], IDS.copy()
records = defaultdict(lambda: [0, 0, 0, 0., 0.])
for week in range(1, 15):
    for left, right in zip(circle[:6], reversed(circle[6:])):
        winner, loser = sorted((left, right))
        variation = (-15., 8., 2., 12., -7.)[(week - 1) % 5]
        scores = (130. - int(left) + variation, 130. - int(right) + variation) if week < 14 else (0., 0.)
        games.append(MFLFantasyGame(week, (left, right), scores))
        if week < 14:
            records[winner][0] += 1
            records[loser][1] += 1
            records[left][3] += scores[0]
            records[left][4] += scores[1]
            records[right][3] += scores[1]
            records[right][4] += scores[0]
    circle = [circle[0], circle[-1], *circle[1:-1]]
ROWS = [{"id": team, **{key: str(value) for key, value in zip(("h2hw", "h2hl", "h2ht", "pf", "pa"), records[team])}} for team in IDS]


class PlayoffClient(DemoClient):
    def current_week(self): return 14
    def league_details(self): return DETAILS
    def franchise_names(self): return {team: franchise.name for team, franchise in TEAMS.items()}
    def league_standings(self): return ROWS
    def fantasy_schedule(self): return tuple(games)


web._client = lambda *args: PlayoffClient()
web.playoff_format = lambda *args: 8
web._lineup_what_if_history = lambda *args, **kwargs: ()
