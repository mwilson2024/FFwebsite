from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from weekly_projections.mfl.client import MFLClient, MFLConfig, MFLLeague, MFLPlayer, MFLApiError
from weekly_projections.mfl.client import MFLLiveFranchise, MFLLivePlayer, MFLLiveMatchup, MFLLiveScoring
from weekly_projections.projection_sources import ProjectionBlend
from weekly_projections.web import app as web


@pytest.mark.parametrize('clock,kickoff,active,next_time', [
    ('3600',2000,False,2000), ('3600',900,True,None),
    ('3500',900,True,None), ('1800',900,True,None), ('0',900,False,None),
    ('bad',900,False,None),
])
def test_refresh_requires_live_nfl_clock(monkeypatch, clock, kickoff, active, next_time):
    client = MFLClient(MFLConfig(2026,'1','0001'))
    monkeypatch.setattr(client,'export',lambda *a,**k:{'nflSchedule':{'matchup':{'kickoff':kickoff,'gameSecondsRemaining':clock}}})
    assert client.nfl_refresh_state(week=1,now=1000) == {
        'active': active, 'next_kickoff': next_time,
        'complete': clock == '0',
    }


def test_refresh_stale_opening_clock_remains_live_during_game_window(monkeypatch):
    client = MFLClient(MFLConfig(2026, '1', '0001'))
    monkeypatch.setattr(client, 'export', lambda *a, **k: {
        'nflSchedule': {'matchup': {'kickoff': 1000, 'gameSecondsRemaining': '3600'}},
    })
    assert client.nfl_refresh_state(week=1, now=1000 + (4 * 60 * 60)) == {
        'active': True, 'next_kickoff': None, 'complete': False,
    }


def test_refresh_stale_opening_clock_fallback_is_bounded(monkeypatch):
    client = MFLClient(MFLConfig(2026, '1', '0001'))
    monkeypatch.setattr(client, 'export', lambda *a, **k: {
        'nflSchedule': {'matchup': {'kickoff': 1000, 'gameSecondsRemaining': '3600'}},
    })
    assert client.nfl_refresh_state(week=1, now=1000 + (5 * 60 * 60) + 1) == {
        'active': False, 'next_kickoff': None, 'complete': False,
    }


def test_completed_nfl_schedule_advances_stale_remembered_week(monkeypatch):
    league = MFLLeague('rollover', '0001', 'Rollover')
    current = web.BrowserSession('rollover-cookie', 2026, [league], 'csrf', selected_week=4)

    class WeekClient:
        def current_week(self): return 4
        def nfl_refresh_state(self, **kwargs):
            return {'active': False, 'next_kickoff': None, 'complete': True}

    assert web._cached_current_week(current, WeekClient()) == 5
    assert web._score_week(None, current.selected_week, 5) == 5
    assert web._score_week(4, current.selected_week, 5) == 4
    assert web._score_week(3, current.selected_week, 5) == 3


def test_other_matchup_selection_loads_its_players_and_keeps_week(monkeypatch):
    # This test reuses the synthetic cookie value used by other modules; keep
    # their process-wide provider-week cache from changing this fixture's week.
    web.shared_read_cache.clear()
    def team(fid, pid):
        return MFLLiveFranchise(fid,10,False,1,0,3600,(MFLLivePlayer(pid,10,'starter',3600),))
    live = MFLLiveScoring(1,(MFLLiveMatchup((team('0001','1'),team('0002','2'))),
                              MFLLiveMatchup((team('0003','3'),team('0004','4')))))
    mfl = MFLClient(MFLConfig(2026,'1','0001'))
    mfl._players = {str(i):MFLPlayer(str(i),f'Player {i}','QB') for i in range(1,5)}
    monkeypatch.setattr(mfl,'current_week',lambda:1)
    monkeypatch.setattr(mfl,'live_scoring',lambda **k:live)
    monkeypatch.setattr(mfl,'franchise_names',lambda:{f'{i:04d}':f'Team {i}' for i in range(1,5)})
    monkeypatch.setattr(mfl,'projected_scores',lambda **k:{pid:20 for pid in mfl._players})
    monkeypatch.setattr(mfl,'lineup_settings',lambda:None)
    monkeypatch.setattr(mfl,'nfl_refresh_state',lambda **k:{'active':False,'next_kickoff':2000000000})
    monkeypatch.setattr(web,'projection_blend',lambda *a,**k:ProjectionBlend(k['mfl_scores'],k['mfl_scores'],{},0))
    monkeypatch.setattr(web,'_client',lambda *a:mfl)
    monkeypatch.setattr(web,'sessions',{'test':web.BrowserSession('fake',2026,[MFLLeague('1','0001','League')],'csrf')})
    client = TestClient(web.app); client.cookies.set('wp_session','test')
    page = client.get('/scores?league=1&week=1&view=matchup&matchup=1')
    assert page.status_code == 200 and 'Player 3' in page.text and 'Player 1' not in page.text
    assert 'data-live-refresh="0"' in page.text
    assert 'matchup=1' in page.text
    all_scores = client.get('/scores?league=1&week=1&view=all')
    assert 'ALL LEAGUE SCORES' in all_scores.text
    assert 'Team 1' in all_scores.text and 'Team 4' in all_scores.text
    assert 'View matchup' in all_scores.text and 'name="view" value="all"' in all_scores.text
    assert 'class="matchup-arena"' not in all_scores.text
    multi_page = client.get('/scores?league=1&view=multi')
    assert multi_page.status_code == 200
    assert 'Multi-league live scores' in multi_page.text
    assert '/static/multi-scores.js?v=matchup-projections-2' in multi_page.text
    prior = client.get('/scores?league=1&view=multi&week=1&matchup=1')
    assert 'data-score-week="1"' in prior.text
    assert 'week=1&amp;view=matchup&amp;matchup=1' in prior.text
    changed = client.get('/scores?league=1&week=1&view=matchup&matchup=1&matchup_week=2')
    assert 'Player 1' in changed.text and 'Player 3' not in changed.text
    assert 'Cached data' in changed.text and 'Last checked' in changed.text
    assert '/static/multi-scores-follow.css?v=1' in multi_page.text
    multi = client.get('/api/multi-scores/1').json()
    assert multi['name'] == 'League' and multi['week'] == 1
    assert multi['next_kickoff'] == 2000000000 and not multi['refresh_active']
    assert multi['verification']['state'] == 'cached'
    other_week = client.get('/api/multi-scores/1?week=2').json()
    assert other_week['week'] == 2 and other_week['next_kickoff'] is None
    assert not other_week['refresh_active']
    assert len(multi['matchups']) == 2
    assert [team['name'] for team in multi['matchups'][1]['teams']] == ['Team 3', 'Team 4']
    assert multi['matchups'][1]['teams'][0]['players'][0]['name'] == 'Player 3'
    assert multi['matchups'][0]['teams'][0]['win_probability'] == 50.0
    assert multi['matchups'][0]['teams'][1]['win_probability'] == 50.0
    assert multi['matchups'][0]['is_own_matchup'] is True
    assert multi['matchups'][1]['is_own_matchup'] is False
    assert client.get('/scores?league=1&week=1&view=unknown').status_code == 400
    assert 'Player 1' in client.get('/scores?league=1&week=1&view=matchup&matchup=').text
    assert 'unavailable for this week' in client.get('/scores?league=1&week=1&view=matchup&matchup=9').text
    # Gate reads only NFL status; it never fetches fantasy scoring.
    monkeypatch.setattr(mfl,'live_scoring',lambda **k:pytest.fail('Gate fetched scores'))
    assert client.get('/api/live-window?league=1&week=1').json()['active'] is False
    assert client.get('/api/live-window?league=1&week=2').json() == {'active':False,'next_kickoff':None}
    assert client.get('/api/live-window?league=999&week=1').status_code == 404


def test_selected_team_uses_public_read_without_credentials_then_authenticated_fallback(monkeypatch):
    client = MFLClient(MFLConfig(2026,'1','0001',user_cookie='synthetic-secret'))
    calls = []
    def public(url, **kwargs):
        calls.append((url,kwargs))
        return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'rosters':{'franchise':{'id':'0002','player':{'id':'201'}}}})
    monkeypatch.setattr('weekly_projections.mfl.client.requests.get',public)
    monkeypatch.setattr(client,'export',lambda *a,**k:pytest.fail('Public roster should not need auth'))
    assert client.franchise_roster('2') == {'201'}
    assert calls[0][1]['params'] == {'TYPE':'rosters','L':'1','JSON':'1','FRANCHISE':'0002'}
    assert 'synthetic-secret' not in str(calls) and 'cookies' not in calls[0][1]
    def private(url,**kwargs):
        return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'error':{'$t':'Private'}})
    monkeypatch.setattr('weekly_projections.mfl.client.requests.get',private)
    monkeypatch.setattr(client,'export',lambda *a,**k:{'rosters':{'franchise':{'id':'0002','player':{'id':'202'}}}})
    assert client.franchise_roster('0002') == {'202'}


def test_live_refresh_supersedes_a_pregame_score_cache():
    current = web.BrowserSession("demo", 2026, [MFLLeague("1", "0001", "League")], "csrf")
    key = "2026:1:report:live-scoring:3"
    calls = []

    def read_score(ttl):
        return web._cached_session_read(
            current, "1", "live-scoring:3", lambda: calls.append(1) or len(calls), ttl=ttl,
        )

    assert read_score(86400) == 1
    current.cache_observed_at[key] -= 600
    assert read_score(30) == 2
    assert read_score(30) == 2
    assert len(calls) == 2


@pytest.mark.parametrize("recovered,average,expected", [
    (8.0, 99.0, 53.5),
    (0.0, 99.0, 45.5),
    (None, 7.0, 52.5),
    (None, None, None),
])
def test_playoff_matchup_recovers_only_missing_active_starters(monkeypatch, recovered, average, expected):
    league = MFLLeague("winter", "0001", "Winter")
    session = web.BrowserSession(f"winter-{recovered}-{average}", 2026, [league], "csrf")
    monkeypatch.setattr(web, "sessions", {"test": session})
    monkeypatch.setattr(web, "projection_blend", lambda *a, **kw: pytest.fail("No third-party points"))
    mfl = MFLClient(MFLConfig(2026, "winter", "0001"))
    mfl._players = {str(i): MFLPlayer(str(i), f"Runner {i}", "RB", "DET") for i in range(1, 18)}
    mine = tuple(MFLLivePlayer(str(i), 0, "starter", 0 if i <= 3 else 3600) for i in range(1, 9))
    other = tuple(MFLLivePlayer(str(i), 0, "starter", 3600) for i in range(9, 17))
    bench = MFLLivePlayer("17", 0, "nonstarter", 3600)
    live = MFLLiveScoring(15, (MFLLiveMatchup((
        MFLLiveFranchise("0001", 62.74, True, 5, 0, 18000, mine),
        MFLLiveFranchise("0002", 0, False, 8, 0, 28800, (*other, bench)),
    )),))
    weekly = {str(i): 10.0 for i in range(4, 14)}
    weekly.update({"14": 0.0, "15": -4.5})
    calls = []

    def projected_scores(*, week, player_ids=None):
        assert week == 15
        calls.append(tuple(player_ids or ()))
        if player_ids is None:
            return weekly
        return {"16": recovered, "15": 100} if recovered is not None else {}

    def player_scores(*, period):
        calls.append(period)
        return {"16": average} if average is not None else {}

    monkeypatch.setattr(web, "_client", lambda *a: mfl)
    monkeypatch.setattr(mfl, "projected_scores", projected_scores)
    monkeypatch.setattr(mfl, "player_scores", player_scores)
    monkeypatch.setattr(mfl, "current_week", lambda: 15)
    monkeypatch.setattr(mfl, "nfl_refresh_state", lambda **kw: {"active": True, "next_kickoff": None})
    monkeypatch.setattr(mfl, "live_scoring", lambda **kw: live)
    monkeypatch.setattr(mfl, "franchise_names", lambda: {"0001": "Flat belly", "0002": "Sowboys"})
    monkeypatch.setattr(mfl, "lineup_settings", lambda: None)
    monkeypatch.setattr(mfl, "nfl_team_kickoffs", lambda **kw: {"DET": 1800000000})
    monkeypatch.setattr(mfl, "league_details", lambda: web.MFLLeagueDetails((), {}))
    client = TestClient(web.app)
    client.cookies.set("wp_session", "test")
    page = client.get("/scores?league=winter&week=15")
    assert page.status_code == 200
    assert "112.7 projected finish" in page.text
    teams = client.get("/api/multi-scores/winter?week=15").json()["matchups"][0]["teams"]
    assert teams[0]["score"] == 62.74 and teams[1]["score"] == 0
    assert teams[0]["projected_score"] == 112.74
    assert teams[1]["projected_score"] == expected
    if expected is None:
        assert "Missing MFL data for Runner 16" in page.text
        assert teams[1]["win_probability"] is None
    else:
        assert f"{expected:.1f} projected finish" in page.text
        assert "% estimated win" in page.text
        assert sum(team["win_probability"] for team in teams) == pytest.approx(100)
    assert ("Using MFL season avg for Runner 16" in page.text) == (recovered is None and average is not None)
    assert calls == [(), ("16",)] + (["AVG"] if recovered is None else [])
    assert "16" not in weekly and weekly["15"] == -4.5
