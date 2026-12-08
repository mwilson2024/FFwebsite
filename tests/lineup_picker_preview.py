"""Synthetic eight-starter UI preview; no real MFL account or writes.

Run: python -m uvicorn tests.lineup_picker_preview:app --port 8776 --no-access-log
"""
from tests.ui_preview import DemoClient, PLAYERS, PREVIEW_TIME, app, web
from weekly_projections.mfl.client import MFLLineupRule, MFLLineupSettings

STARTERS = {'1', '3', '5', '8', '13'}


class PickerClient(DemoClient):
    def roster_ids(self):
        return {p.id for p in PLAYERS if p.position != 'LB'}

    def player_roster_statuses(self, ids, **kwargs):
        return {pid: 'S' if pid in STARTERS else 'NS' for pid in ids}

    def lineup_settings(self):
        return MFLLineupSettings(8, (MFLLineupRule('QB', 1, 1), MFLLineupRule('RB', 1, 4),
            MFLLineupRule('WR', 0, 5), MFLLineupRule('TE', 0, 3), MFLLineupRule('Def', 1, 1)))

    def nfl_team_kickoffs(self, *, week):
        kickoffs = {p.team: PREVIEW_TIME + 86400 for p in PLAYERS}
        self.week_games = {team: {'kickoff': kickoff, 'opponent': 'vs NFL'} for team, kickoff in kickoffs.items()}
        return kickoffs


web._client = lambda *args: PickerClient()
