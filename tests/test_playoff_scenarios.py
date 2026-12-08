from dataclasses import replace
from itertools import permutations, product

import pytest

from weekly_projections.mfl.client import MFLFantasyGame, MFLFranchise, MFLLeagueDetails
from weekly_projections.playoff_scenarios import _bounds, _paths, _qualification_flags, _estimate_chances, build_playoff_race, playoff_format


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
    return build_playoff_race(details or d, rows if rows is not None else r, games if games is not None else g, current_week=5 if complete else 4, field_size=4, high_points_override=False)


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


@pytest.mark.parametrize("change", ["missing-game","duplicate-game","missing-team","bad-record","nonfinite","stale-record"])
def test_partial_or_unreconciled_data_does_not_invent_clinches(change):
    d,r,g = season()
    if change == "missing-game": g = g[:-1]
    if change == "duplicate-game": g = (*g,g[-1])
    if change == "missing-team": r = r[:-1]
    if change == "bad-record": r[0]["h2hw"] = "—"
    if change == "nonfinite": r[0]["pf"] = "nan"
    if change == "stale-record": r[0]["h2hw"] = "1"
    assert not race(d,r,g)["available"]


@pytest.mark.parametrize("sort", [(), ("PCT","H2H","PTS")])
def test_owner_approved_rule_assumptions_remove_the_stale_settings_block(sort):
    d,r,g = season()
    data = race(replace(d,standings_sort=sort),r,g)
    assert data["available"] and data["rules_assumed"]


def test_pending_points_exception_keeps_record_out_teams_alive_and_last_spot_unclinched():
    keys = [(value,0) for value in (10,8,6,4,2,0)]
    flags = _qualification_flags(keys,[[0,1],[2,3],[4,5]],4,[100,90,80,70,60,50],final=False,high_points_override=True)
    assert all(flag&1 for flag in flags)
    assert flags[1]&32 and not flags[1]&2  # Ordinary last wildcard can be displaced.
    assert not flags[5]&16 and flags[5]&1  # Scoring rescue, not eliminated.
    assert all(flags[i]&2 for i in (0,2,4))  # Division winners are protected.


def test_top_three_cutoff_eliminates_record_out_teams_and_keeps_candidates_alive():
    keys = [(value,0) for value in (10,8,6,4,2,0)]
    groups = [[0,1],[2,3],[4,5]]
    flags = _qualification_flags(keys,groups,4,[100,90,80,70,60,50],final=False,high_points_override=True,points_candidates={0,1,2})
    assert not flags[5]&1
    assert flags[1]&2  # All potential points-rescue teams are already in.
    flags = _qualification_flags(keys,groups,4,[100,90,80,70,60,200],final=False,high_points_override=True,points_candidates={0,1,5})
    assert flags[5]&1 and not flags[5]&16
    assert not flags[3]&1
    assert not flags[1]&2  # Last ordinary wildcard can be displaced again.


def test_ties_at_third_season_points_rank_remain_eligible():
    d,r,g = season()
    for row,value in zip(r,[100,90,80,80,70,60]): row["pf"] = str(value)
    data = build_playoff_race(d,r,g,current_week=4,field_size=4)
    assert data["points_candidates"] == ["A","B","C","D"]
    assert data["teams"][2]["points_rank"] == data["teams"][3]["points_rank"] == 3
    assert not data["teams"][4]["points_eligible"]


def test_chance_estimates_use_verified_scores_and_are_deterministic():
    d,r,g = season()
    for row in r:
        row["pf"] = str(sum(game.scores[game.team_ids.index(row["id"])] for game in g if game.week<4 and row["id"] in game.team_ids))
    first = build_playoff_race(d,r,g,current_week=4,field_size=4)
    second = build_playoff_race(d,r,g,current_week=4,field_size=4)
    assert '2,000' in first["chance_method"] and 'uncalibrated' in first["chance_method"]
    assert [(t["chance_low"],t["chance_high"]) for t in first["teams"]] == [(t["chance_low"],t["chance_high"]) for t in second["teams"]]
    for team in first["teams"]:
        assert 0 <= team["chance_low"] <= team["chance_high"] <= 100
        assert team["chance_label"]
        if team["status"] == "Clinched playoff berth": assert team["chance_label"] == '100%'
    r[0]["pf"] = str(float(r[0]["pf"])+10)
    unavailable = build_playoff_race(d,r,g,current_week=4,field_size=4)
    assert 'consistent with those completed games' in unavailable["chance_method"]
    assert any(t["chance_label"] is None for t in unavailable["teams"] if t["status"] == 'In contention')


def test_chance_model_does_not_assign_an_arbitrary_winner_to_unresolved_ties():
    ids = [str(i) for i in range(6)]
    games = [MFLFantasyGame(4,(ids[i],ids[i+1]),(None,None)) for i in (0,2,4)]
    chances, _ = _estimate_chances([3]*6,[0.]*6,[[0.,0.,0.]]*6,[[0,1],[2,3],[4,5]],4,games,{team:i for i,team in enumerate(ids)},set(range(6)),high_points_override=True,win_rates={(i,i+1):.5 for i in (0,2,4)},samples=100)
    assert chances == [(0.,100.)]*6


def test_playoff_estimates_are_derived_from_league_power_game_odds():
    ids = [str(i) for i in range(6)]
    games = [MFLFantasyGame(4,(ids[i],ids[i+1]),(None,None)) for i in (0,2,4)]
    kwargs = dict(high_points_override=False,samples=1000)
    args = ([3]*6,[300.]*6,[[90.,100.,110.]]*6,[[0,1],[2,3],[4,5]],3,games,{team:i for i,team in enumerate(ids)},set(range(6)))
    high, _ = _estimate_chances(*args,win_rates={(0,1):.9,(2,3):.5,(4,5):.5},**kwargs)
    low, _ = _estimate_chances(*args,win_rates={(0,1):.1,(2,3):.5,(4,5):.5},**kwargs)
    assert high[0][0] > low[0][0]+30


def test_final_overall_points_leader_replaces_last_wildcard_not_a_division_winner():
    d,r,g = season(complete=True)
    ordinary = race(d,r,g,complete=True)
    r[3]["pf"] = "100000"
    data = build_playoff_race(d,r,g,current_week=5,field_size=4)
    assert data["teams"][3]["status"] == "Clinched playoff berth"
    assert data["teams"][3]["points_qualified"]
    assert ordinary["teams"][1]["status"] == "Clinched playoff berth"
    assert data["teams"][1]["status"] == "Eliminated"
    assert data["teams"][1]["marker"] == "e"
    assert all(data["teams"][i]["division_clinched"] for i in (0,2,4))
    assert all(data["teams"][i]["marker"] == "z" for i in (0,2,4))


def test_final_standings_render_elimination_division_and_high_points_badges():
    from bs4 import BeautifulSoup
    from weekly_projections.web import app as web
    d,r,g = season(complete=True)
    r[3]["pf"] = "100000"
    data = build_playoff_race(d,r,g,current_week=5,field_size=4)
    markup = web.templates.env.get_template('_qualified_standings.html').render(
        qualification_by_team={team["id"]:team for team in data["teams"]},
        standings=r,groups=[{"name":"Standings","rows":r}],teams=d.franchises,
        league={"franchise_id":"0001"},
    )
    soup = BeautifulSoup(markup,'html.parser')
    assert soup.select_one('[data-qualification="0002"]').get_text(' ',strip=True) == 'e · Eliminated'
    assert soup.select_one('[data-qualification="0004"]').get_text(' ',strip=True) == 'x · High-points berth'
    assert soup.select_one('[data-qualification="0001"]').get_text(' ',strip=True) == 'z · Division clinched'
    headers = [th.get_text(' ',strip=True) for th in soup.select('thead th')]
    assert headers[:7] == ['Team','W','L','T','PF','PA','Playoffs']
    assert headers[7].startswith('Chance')
    table_rows = soup.select('tbody tr')
    assert len(table_rows) == len(r)
    for actual, official in zip(table_rows, r):
        assert not actual.select_one('th').select('.qualification-badge')
        assert len(actual.select('td')) == 7
        assert [td.get_text(strip=True) for td in actual.select('td')[:5]] == [str(official.get(k,'')) for k in ('h2hw','h2hl','h2ht','pf','pa')]
        assert actual.select_one('.standings-chance-cell .standings-chance').get_text(strip=True) in {'0%','100%'}


def test_tied_final_points_leaders_do_not_create_an_arbitrary_rescue_winner():
    d,r,g = season(complete=True)
    r[3]["pf"] = r[5]["pf"] = "100000"
    data = build_playoff_race(d,r,g,current_week=5,field_size=4)
    assert not data["teams"][3]["points_qualified"]
    assert data["teams"][3]["status"] == "Points route only"
    assert data["points_leaders"] == ["D","F"]


@pytest.mark.parametrize("points", [[100,90,80,1000,60,50], [100,90,80,1000,60,1000], [1000,90,80,70,60,50]])
def test_final_exception_bounds_never_false_clinch_or_eliminate_across_tie_orders(points):
    groups = [[0,1],[2,3],[4,5]]
    keys = list(zip([8,6,4,0,2,2],points))
    fields = []
    for order in permutations(range(6)):
        if [keys[i] for i in order] != sorted(keys,reverse=True): continue
        winners = {next(i for i in order if i in group) for group in groups}
        wildcard = next(i for i in order if i not in winners)
        ordinary = winners | {wildcard}
        for leader in [i for i,value in enumerate(points) if value==max(points)]:
            fields.append(ordinary if leader in ordinary else (ordinary-{wildcard})|{leader})
    flags = _qualification_flags(keys,groups,4,points,final=True,high_points_override=True)
    for i,flag in enumerate(flags):
        if flag&2: assert all(i in field for field in fields)
        if not flag&1: assert not any(i in field for field in fields)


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
    assert 'data-qualification="0001"' in response.text
    assert 'Qualification key' in response.text and 'High-points exception' in response.text
    from bs4 import BeautifulSoup
    markup = BeautifulSoup(response.text,'html.parser')
    assert markup.select_one('#standings').find_next_sibling('section')['id'] == 'playoff-race'
    assert markup.select_one('#playoff-race').find_next_sibling('section')['id'] == 'playoffs'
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
