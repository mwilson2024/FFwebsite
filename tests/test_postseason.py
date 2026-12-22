from dataclasses import replace
from itertools import product

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from weekly_projections.mfl.client import (
    MFLClient, MFLConfig, MFLFantasyGame, MFLFranchise, MFLLeague, MFLLeagueDetails,
    MFLLiveFranchise, MFLLiveMatchup, MFLLiveScoring,
)
from weekly_projections.postseason import build_postseason, playoff_mode, postseason_seeds
from weekly_projections.web import app as web


IDS = tuple(f"{n:04d}" for n in range(1, 13))
DETAILS = MFLLeagueDetails(
    tuple((str(i), f"Division {i}") for i in range(3)),
    {tid: MFLFranchise(tid, f"Team {tid}", str(i % 3)) for i, tid in enumerate(IDS)},
)
ROWS = [dict(id=tid, h2hw=12-i, h2hl=2+i, h2ht=0, pf=1600-i, pa=1420)
        for i, tid in enumerate(IDS)]


def game(week, left, right, scores=(110, 90)):
    return MFLFantasyGame(week, (IDS[left-1], IDS[right-1]), scores)


OPENING = (game(15, 8, 1), game(15, 2, 7), game(15, 3, 6), game(15, 4, 5),
           game(15, 12, 9), game(15, 10, 11))


def pairs(stage):
    return [tuple(map(int, match.game.team_ids)) for match in stage]


def test_mode_and_original_seeding():
    for lid in ("59885", "48465"):
        assert not playoff_mode(2026, lid, 14)
        assert playoff_mode(2026, lid, 15)
    assert not playoff_mode(2026, "other", 15)
    assert postseason_seeds(DETAILS, ROWS, ()) == IDS
    exception = ROWS[:-1] + [dict(ROWS[-1], pf=2000)]
    assert postseason_seeds(DETAILS, exception, ()) == (*IDS[:7], IDS[-1], *IDS[7:11])
    assert not postseason_seeds(DETAILS, ROWS[:-1], ())
    regular = [game(w, i, i+6, (150-i, 110-i)) for w in range(1, 15) for i in range(1, 7)]
    updated = [dict(row, h2hw=row["h2hw"]+1) for row in ROWS]
    assert postseason_seeds(DETAILS, updated, regular + list(OPENING)) == IDS


def test_reseeds_after_upset_and_splits_consolation():
    first = build_postseason(DETAILS, ROWS, [], 15)
    assert pairs(first.rounds[0]) == [(1, 8), (2, 7), (3, 6), (4, 5)]
    assert pairs(first.consolation[0]) == [(9, 12), (10, 11)]
    live = build_postseason(DETAILS, ROWS, OPENING, 15)
    assert not live.rounds[1] and not live.consolation[1]
    second = build_postseason(DETAILS, ROWS, OPENING, 16)
    assert pairs(second.rounds[1]) == [(2, 8), (3, 4)]
    assert [(g.title, g.game.week) for g in second.consolation[1]] == [
        ("No. 1 pick", 16), ("Toilet Bowl", 16)]
    assert pairs(second.consolation[1]) == [(10, 12), (9, 11)]
    assert not second.rounds[2]
    games = (*OPENING, game(16, 8, 2), game(16, 3, 4), game(17, 8, 3))
    assert pairs(build_postseason(DETAILS, ROWS, games[:-1], 17).rounds[2]) == [(3, 8)]
    assert build_postseason(DETAILS, ROWS, games, 18).rounds[2][0].winner == IDS[7]


def test_hq_reseeds_every_quarterfinal_outcome_without_weekly_feed():
    for winners in product((1, 8), (2, 7), (3, 6), (4, 5)):
        first, second, third, fourth = sorted(winners)
        results = tuple(game(15, seed, 9 - seed) for seed in winners)
        placeholders = (game(16, first, second, (None, None)), game(16, third, fourth, (0, 0)))
        original = (*results, *OPENING[4:], *placeholders)
        board = web._league_postseason(None, object(), DETAILS, ROWS, original, 16)
        assert pairs(board.rounds[1]) == [(first, fourth), (second, third)]
        assert all(not item.published for item in board.rounds[1])
        assert pairs(board.consolation[1]) == [(10, 12), (9, 11)]
        assert set(placeholders).isdisjoint(board.schedule(original))


def test_published_opponents_take_priority_and_tie_waits_for_mfl(monkeypatch):
    games = (*OPENING, game(16, 2, 4, (None, None)))
    semi = build_postseason(DETAILS, ROWS, games, 16).rounds[1]
    assert pairs(semi) == [(2, 4), (3, 8)] and semi[0].published
    for scores in ((None, 10), (0, 0), (99, 99)):
        board = build_postseason(DETAILS, ROWS, (game(15, 1, 8, scores), *OPENING[1:]), 16)
        assert not board.rounds[1] and board.consolation[1]
    mfl = MFLClient(MFLConfig(2026, "59885", "0001"))
    monkeypatch.setattr(mfl, "export", lambda kind: {"schedule": {"weeklySchedule": {
        "week": 15, "matchup": {"franchise": [
            {"id": "1", "score": 99, "result": "L"}, {"id": "8", "score": 99, "result": "W"}]}}}})
    board = build_postseason(DETAILS, ROWS, (*mfl.fantasy_schedule(), *OPENING[1:]), 16)
    assert pairs(board.rounds[1]) == [(2, 8), (3, 4)]
    tied = replace(OPENING[-1], scores=(98, 98))
    assert not build_postseason(DETAILS, ROWS, (*OPENING[:-1], tied), 16).consolation[1]


@pytest.mark.parametrize("lid", ["59885", "48465"])
def test_postseason_pages_remove_odds_and_share_schedule(monkeypatch, lid):
    league = MFLLeague(lid, "0002", "Postseason")
    current = web.BrowserSession("test-" + lid, 2026, [league], "csrf")
    monkeypatch.setattr(web, "sessions", {"test": current})
    monkeypatch.setattr(web, "_lineup_what_if_history", lambda *a, **kw: ())
    monkeypatch.setattr(web, "build_playoff_race", lambda *a, **kw: pytest.fail("qualification odds"))
    monkeypatch.setattr(web, "build_projected_playoff_rounds", lambda *a, **kw: pytest.fail("power bracket"))
    calls = []

    class Client:
        config = MFLConfig(2026, lid, league.franchise_id)
        _players = {}
        def league_details(self): return DETAILS
        def current_week(self): return 16
        def league_standings(self): return ROWS
        def fantasy_schedule(self):
            calls.append("schedule")
            if lid == "59885":
                return OPENING[:-1]
            return (*OPENING[:-1], game(15, 11, 10, (0, 0)))
        def live_scoring(self, *, week):
            calls.append(week)
            if week == 16:
                return MFLLiveScoring(week, ())
            return MFLLiveScoring(week, (MFLLiveMatchup(tuple(
                MFLLiveFranchise(tid, score, False, 0, 0, 0, ())
                for tid, score in zip(OPENING[-1].team_ids, OPENING[-1].scores)
            )),))

    monkeypatch.setattr(web, "_client", lambda *a: Client())
    client = TestClient(web.app)
    client.cookies.set("wp_session", "test")
    html = client.get("/league?league=" + lid)
    assert html.status_code == 200
    doc = BeautifulSoup(html.text, "html.parser")
    assert doc.select_one("#playoffs") and not doc.select_one("#playoff-race")
    assert not doc.select(".standings-chance-cell, .qualification-key, .bracket-game")
    assert "Playoff race" not in doc.get_text() and "No. 1 pick" in doc.get_text()
    assert "Team 0008" in doc.select_one(".post-current .post-mine").get_text()
    assert len(doc.select(".post-current .post-game")) == 4
    assert not doc.select(".post-current .post-game a")
    schedule = BeautifulSoup(client.get("/schedule?league=" + lid).text, "html.parser")
    games = schedule.select(".schedule-weeks details[open] [data-schedule-game]")
    assert len(games) == 4 and "Toilet Bowl" in games[-1].get_text()
    assert "Team 0010" in games[-2].get_text() and "Team 0011" in games[-1].get_text()
    assert calls == ["schedule", 15, 16]


@pytest.mark.parametrize("weekly_pairs,expected", [
    ([(5, 2), (6, 1)], {(1, 6), (2, 5)}),
    ([(5, 2)], {(1, 6), (2, 5)}),
    ([], {(1, 6), (2, 5)}),
    ([(5, 1), (6, 2)], {(1, 5), (2, 6)}),  # confirmed commissioner override
])
def test_week_16_replaces_stale_opponents_on_both_pages(monkeypatch, weekly_pairs, expected):
    names = {1: "Hutch's Heroes", 2: "Trouble With The Snap!",
             5: "Bone Crushers", 6: "Midgets of Mayhem"}
    details = replace(DETAILS, franchises={
        tid: replace(team, name=names.get(int(tid), team.name))
        for tid, team in DETAILS.franchises.items()
    })
    league = MFLLeague("59885", IDS[4], "ADFL")
    current = web.BrowserSession(f"adfl-{weekly_pairs}", 2026, [league], "csrf")
    monkeypatch.setattr(web, "sessions", {"test": current})
    monkeypatch.setattr(web, "_lineup_what_if_history", lambda *a, **kw: ())
    original = (
        game(15, 8, 1, (87.46, 133.34)), game(15, 7, 2, (123.90, 143.28)),
        game(15, 6, 3, (122.64, 105.14)), game(15, 5, 4, (124.98, 109.18)),
        *OPENING[4:], game(16, 2, 1, (None, None)), game(16, 6, 5, (None, None)),
        game(16, 7, 8, (None, None)),
    )
    calls = []

    class Client:
        config = MFLConfig(2026, league.id, league.franchise_id)
        _players = {}
        def league_details(self): return details
        def current_week(self): return 16
        def league_standings(self): return ROWS
        def fantasy_schedule(self): return original
        def live_scoring(self, *, week):
            calls.append(week)
            return MFLLiveScoring(week, tuple(
                MFLLiveMatchup(tuple(MFLLiveFranchise(str(i), 0, False, 8, 0, 28800, ())
                                     for i in pair)) for pair in weekly_pairs
            ))

    monkeypatch.setattr(web, "_client", lambda *a: Client())
    client = TestClient(web.app)
    client.cookies.set("wp_session", "test")
    doc = BeautifulSoup(client.get("/league?league=59885").text, "html.parser")
    semis = doc.select(".post-rounds:not(.post-consolation) .post-current .post-game")
    assert len(semis) == 2
    for first, second in expected:
        card = next(item for item in semis if names[first] in item.get_text())
        assert names[second] in card.get_text()
        link = card.select_one("a")
        if any(set(p) == {first, second} for p in weekly_pairs):
            assert set(link["href"].split("teams=")[1].split(",")) == {IDS[first-1], IDS[second-1]}
        else:
            assert link is None and "Fantasy HQ" in card.get_text()
    schedule = BeautifulSoup(client.get("/schedule?league=59885").text, "html.parser")
    games = schedule.select(".schedule-weeks details[open] [data-schedule-game]")
    assert len(games) == 5  # two semis, both consolation games and the unrelated matchup
    for first, second in expected:
        rows = [item for item in games if names[first] in item.get_text()]
        assert len(rows) == 1 and names[second] in rows[0].get_text()
    assert calls == [16]
