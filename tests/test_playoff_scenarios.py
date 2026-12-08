from dataclasses import replace
from itertools import permutations, product

import pytest

from weekly_projections.mfl.client import MFLFantasyGame, MFLFranchise, MFLLeagueDetails
from weekly_projections.playoff_scenarios import _bounds, _paths, build_playoff_race, playoff_format


def season(*, complete=False):
    names = "ABCDEF"
    ids = [str(i + 1).zfill(4) for i in range(6)]
    details = MFLLeagueDetails(tuple((str(i), f"Division {i}") for i in range(3)),
        {team: MFLFranchise(team, names[i], str(i // 2)) for i, team in enumerate(ids)},
        last_regular_season_week=4, standings_sort=("PCT", "PTS"))
    rounds = [((0,1),(2,3),(4,5)), ((0,2),(1,4),(3,5)), ((0,3),(1,5),(2,4)), ((0,4),(1,3),(2,5))]
    winners = [(0,2,4), (0,4,5), (0,1,2), (0,1,5)]
    games, records = [], [[0,0,0] for _ in ids]
    for week, pairs in enumerate(rounds, 1):
        for a, b in pairs:
            finished = complete or week < 4
            score = (100.,90.) if a in winners[week-1] else (90.,100.)
            games.append(MFLFantasyGame(week, (ids[a],ids[b]), score if finished else (0.,0.)))
            if finished:
                win, lose = (a,b) if score[0] > score[1] else (b,a)
                records[win][0] += 1
                records[lose][1] += 1
    rows = [{"id":team,"h2hw":str(records[i][0]),"h2hl":str(records[i][1]),"h2ht":"0","pf":str(1000-i*20)} for i, team in enumerate(ids)]
    return details, rows, tuple(games)


def race(details=None, rows=None, games=None, *, complete=False):
    d, r, g = season(complete=complete)
    return build_playoff_race(details or d, rows if rows is not None else r, games if games is not None else g, current_week=5 if complete else 4, field_size=4)


def test_confirmed_rules_are_league_and_season_scoped():
    assert playoff_format(2026,"59885") == playoff_format(2026,"48465") == 8
    assert playoff_format(2027,"59885") is None
    assert playoff_format(2026,"12345") is None
    d,r,g = season()
    assert not build_playoff_race(d,r,g,current_week=4,field_size=None)["available"]


def test_clinches_exhaust_every_win_loss_and_tie_without_using_future_zeroes():
    data = race()
    assert data["available"] and data["exhaustive"]
    assert data["as_of_week"] == 3 and data["checked_outcomes"] == 27
    teams = {t["name"]: t for t in data["teams"]}
    assert teams["A"]["division_clinched"] and teams["C"]["division_clinched"]
    assert teams["A"]["status"] == "Clinched playoff berth"
    assert not teams["E"]["division_clinched"]
    assert teams["E"]["outcomes"][0] == {"label":"Win","result":"Berth guaranteed"}
    assert teams["E"]["paths"]
    assert teams["E"]["division_paths"]
    assert teams["E"]["next_game_label"] == "Week 4 vs. A"
    assert data["divisions"][0]["winner"] == "A"


def test_future_points_lead_cannot_clinch_but_final_official_points_can():
    d,r,g = season()
    r[4]["pf"], r[5]["pf"] = "100000", "1"
    assert not race(d,r,g)["teams"][4]["division_clinched"]
    d,r,g = season(complete=True)
    r[4]["pf"], r[5]["pf"] = "100000", "1"
    final = race(d,r,g,complete=True)
    assert final["remaining_games"] == 0 and final["checked_outcomes"] == 1
    assert final["teams"][4]["division_clinched"]
    assert final["teams"][5]["status"] == "Eliminated"
    r[5]["pf"] = r[4]["pf"]
    tied = race(d,r,g,complete=True)
    assert not tied["teams"][4]["division_clinched"]
    assert not tied["teams"][5]["division_clinched"]


@pytest.mark.parametrize("change", ["missing-game","duplicate-game","missing-team","bad-record","nonfinite","different-rules","stale-record"])
def test_partial_or_unreconciled_data_does_not_invent_clinches(change):
    d,r,g = season()
    if change == "missing-game": g = g[:-1]
    if change == "duplicate-game": g = (*g,g[-1])
    if change == "missing-team": r = r[:-1]
    if change == "bad-record": r[0]["h2hw"] = "—"
    if change == "nonfinite": r[0]["pf"] = "nan"
    if change == "different-rules": d = replace(d,standings_sort=("PCT","H2H","PTS"))
    if change == "stale-record": r[0]["h2hw"] = "1"
    assert not race(d,r,g)["available"]


def test_bounded_early_season_claims_are_conservative(monkeypatch):
    exact = race()
    monkeypatch.setattr("weekly_projections.playoff_scenarios.MAX_ENUMERATED_GAMES",2)
    bounded = race()
    assert not bounded["exhaustive"] and bounded["checked_outcomes"] == 0
    for limited, full in zip(bounded["teams"],exact["teams"]):
        if limited["status"] == "Clinched playoff berth": assert full["status"] == limited["status"]
        if limited["status"] == "Eliminated": assert full["status"] == limited["status"]
        if limited["division_clinched"]: assert full["division_clinched"]


def test_division_paths_remain_visible_after_playoff_berth_is_secure():
    d,r,g = season()
    data = build_playoff_race(d,r,g,current_week=4,field_size=6)
    team = data["teams"][4]
    assert team["status"] == "Clinched playoff berth"
    assert not team["paths"] and team["division_paths"]


def test_enumeration_reaches_its_bounded_eight_game_limit():
    ids = [f"{i:04d}" for i in range(1,17)]
    details = MFLLeagueDetails(tuple((str(i),f"D{i}") for i in range(3)),
        {team:MFLFranchise(team,team,str(i%3)) for i,team in enumerate(ids)},
        last_regular_season_week=1,standings_sort=("PCT","PTS"))
    rows = [{"id":team,"h2hw":"0","h2hl":"0","h2ht":"0","pf":"0"} for team in ids]
    games = tuple(MFLFantasyGame(1,(ids[i],ids[i+1]),(0.,0.)) for i in range(0,16,2))
    data = build_playoff_race(details,rows,games,current_week=1,field_size=8)
    assert data["available"] and data["checked_outcomes"] == 6561


@pytest.mark.parametrize("keys", [[3,2,2,1,2,1],[2,2,2,2,2,2],[5,1,3,2,3,3]])
def test_qualification_bounds_match_every_legal_tiebreak_order(keys):
    groups = [[0,1],[2,3],[4,5]]
    selected, divisions = [], []
    for order in permutations(range(6)):
        if [keys[i] for i in order] != sorted(keys, reverse=True): continue
        winners = {next(i for i in order if i in group) for group in groups}
        wildcard = next(i for i in order if i not in winners)
        selected.append(winners | {wildcard})
        divisions.append(winners)
    flags = _bounds(keys,groups,4)
    for i, flag in enumerate(flags):
        assert bool(flag&1) == any(i in field for field in selected)
        assert bool(flag&2) == all(i in field for field in selected)
        assert bool(flag&4) == any(i in field for field in divisions)
        assert bool(flag&8) == all(i in field for field in divisions)


def test_paths_collapse_to_sufficient_win_and_nonloss_conditions():
    states = list(product(range(3),repeat=2))
    cohorts = [[sum(1<<j for j,state in enumerate(states) if state[i]==outcome) for outcome in range(3)] for i in range(2)]
    success = sum(1<<j for j,state in enumerate(states) if state[0]==0 and state[1] in (0,2))
    games = [MFLFantasyGame(14,("a","b"),(None,None)),MFLFantasyGame(14,("c","d"),(None,None))]
    paths = _paths(states,success,cohorts,games,{s:s.upper() for s in "abcd"},(0,0))
    assert paths == [["Week 14: A beats B","Week 14: C wins or ties against D"]]


def test_league_hq_and_rules_expose_race_with_no_additional_provider_reads(monkeypatch):
    import time
    from collections import Counter
    from fastapi.testclient import TestClient
    from weekly_projections.web import app as web
    from weekly_projections.mfl.client import MFLConfig, MFLLeague, MFLLineupRule, MFLLineupSettings

    ids = [f"{i:04d}" for i in range(1,13)]
    details = MFLLeagueDetails(tuple((str(i),f"Division {i}") for i in range(3)),
        {team:MFLFranchise(team,f"Team {team}",str(i//4)) for i,team in enumerate(ids)},
        last_regular_season_week=2, standings_sort=("PCT","PTS"))
    schedule = tuple(MFLFantasyGame(week,(ids[i],ids[i+1]),(100.,90.) if week==1 else (0.,0.)) for week in (1,2) for i in range(0,12,2))
    rows = [{"id":team,"h2hw":"1" if i%2==0 else "0","h2hl":"0" if i%2==0 else "1","h2ht":"0","pf":"100" if i%2==0 else "90","pa":"90"} for i,team in enumerate(ids)]
    league = MFLLeague("59885","0001","Test League")
    current = web.BrowserSession("synthetic",2026,[league],"csrf")
    monkeypatch.setattr(web,"sessions",{"race":current})
    monkeypatch.setattr(web,"_lineup_what_if_history",lambda *a,**kw:())
    calls = Counter()
    class Client:
        config = MFLConfig(2026,league.id,league.franchise_id)
        _players = {}
        def league_details(self): calls.update(["details"]); return details
        def current_week(self): return 2
        def league_standings(self): calls.update(["standings"]); return rows
        def fantasy_schedule(self): calls.update(["schedule"]); return schedule
        def lineup_settings(self): return MFLLineupSettings(1,(MFLLineupRule("QB",1,1),))
        def scoring_rules(self): return {}
    monkeypatch.setattr(web,"_client",lambda *args:Client())
    client = TestClient(web.app)
    client.cookies.set("wp_session","race")
    response = client.get('/league?league=59885')
    assert response.status_code == 200
    assert 'Clinches &amp; playoff scenarios' in response.text
    assert '8 berths: 3 division winners + 5 wild cards' in response.text
    assert 'Checked 729 combinations' in response.text
    assert 'Your team' in response.text
    assert client.get('/league?league=59885').status_code == 200
    assert calls == {"details":1,"standings":1,"schedule":1}
    for key in list(current.read_cache):
        if ':league-hq:' in key or ':derived:playoff-race:' in key: del current.read_cache[key]
    cooldown = time.monotonic()+120
    current.provider_cooldowns[league.id] = cooldown
    assert client.get('/league?league=59885').status_code == 200
    assert current.provider_cooldowns[league.id] == cooldown
    assert calls == {"details":1,"standings":1,"schedule":1}
    current.provider_cooldowns.clear()
    rules = client.get('/rules?league=59885')
    assert rules.status_code == 200 and '8 teams qualify' in rules.text
    assert 'winning percentage, then total points' in rules.text
