from fastapi.testclient import TestClient

from weekly_projections.lineup import LineupPlayerRecommendation, LineupRecommendation
from weekly_projections.mfl.client import (
    MFLLeague,
    MFLLineupRule,
    MFLLineupSettings,
    MFLPendingTrade,
    MFLPendingWaiver,
    MFLPlayer,
)
from weekly_projections.web import app as web


class CommandClient:
    def league_standings(self):
        return [
            {"id": "0001", "h2hw": "2", "h2hl": "1", "h2ht": "0", "pf": "321.4", "pa": "290.1", "vp": "0"},
            {"id": "0002", "h2hw": "1", "h2hl": "2", "h2ht": "0", "pf": "290.1", "pa": "321.4", "vp": "0"},
        ]

    def pending_waivers(self):
        return (MFLPendingWaiver("w1", ("3",), ("4",), 1, 1, 7),)

    def pending_trades(self):
        return (
            MFLPendingTrade("t1", "0002", "0001", ("1",), ("2",)),
            MFLPendingTrade("t2", "0001", "0002", ("2",), ("1",)),
        )


def _lineup():
    starter = MFLPlayer("1", "Starter", "QB", "DET")
    bench = MFLPlayer("2", "Bench", "QB", "BUF")
    rows = (
        LineupPlayerRecommendation(starter, 20.0, None, "starter", True, True, False, "KEEP", "good"),
        LineupPlayerRecommendation(bench, 25.0, None, "nonstarter", False, True, False, "START", "strong"),
    )
    return LineupRecommendation(rows, frozenset({"1"}), frozenset({"1", "2"}), 20.0, 45.0, 25.0, True)


def _session(monkeypatch):
    league = MFLLeague("league", "0001", "Test League")
    current = web.BrowserSession("cookie", 2026, [league], "csrf")
    current.watchlists[league.id] = {"1", "2"}
    monkeypatch.setattr(web, "sessions", {"command": current})
    monkeypatch.setattr(web, "_client", lambda *args: CommandClient())
    lineup = _lineup()
    monkeypatch.setattr(web, "_load_insights", lambda *args, **kwargs: {
        "week": 3,
        "lineup_verification": {"state": "checked", "checked_at": 120, "stale": False},
        "injury_verification": {"state": "checked", "checked_at": 100, "stale": False},
        "lineup": lineup,
        "settings": MFLLineupSettings(2, (MFLLineupRule("QB", 1, 2),)),
        "actions": ({
            "tone": "danger", "title": "Fill one starter slot", "detail": "Saved lineup is incomplete.",
            "href": "/lineup?league=league&week=3", "label": "Fix lineup",
        },),
    })
    own_player = web.LivePlayerView(MFLPlayer("1", "Starter", "QB", "DET"), 12.0, "starter", 1800, 20.0)
    other_player = web.LivePlayerView(MFLPlayer("9", "Opponent", "QB", "GB"), 9.0, "starter", 1800, 18.0)
    matchup = web.HeadToHeadView((
        web.LiveTeamView("0001", "Mine", 12.0, True, 0, 1, (own_player,)),
        web.LiveTeamView("0002", "Theirs", 9.0, False, 0, 1, (other_player,)),
    ), 3, 3, MFLLineupSettings(1, (MFLLineupRule("QB", 1, 1),)))
    monkeypatch.setattr(web, "_load_live_scoring_week", lambda *args, **kwargs: (3, 3, None, {}, matchup))
    client = TestClient(web.app)
    client.cookies.set("wp_session", "command")
    return client


def test_command_center_core_is_an_actionable_cross_league_brief(monkeypatch):
    data = _session(monkeypatch).get("/api/command-center/league").json()
    assert data["priority"] == "Needs action"
    assert data["game_state"] == "Live"
    assert data["lineup"]["open_slots"] == 1
    assert data["lineup"]["projected_gain"] == 25.0
    assert data["standing"] == {
        "rank": 1, "teams": 2, "record": "2-1", "points_for": "321.4", "unavailable": False,
    }
    assert data["projected_score"] == 22.0
    assert data["opponent_projected_score"] == 18.0
    assert data["win_probability_opening"] == data["win_probability"]
    assert data["win_probability_change"] == 0.0
    assert [team["name"] for team in data["live_teams"]] == ["Mine", "Theirs"]
    assert data["live_teams"][0]["is_own"] is True
    assert data["live_teams"][0]["players"] == [{
        "id": "1", "name": "Starter", "position": "QB", "nfl_team": "DET",
        "score": 12.0, "projection": 20.0, "game_state": "Live",
    }]
    assert data["live_teams"][1]["players"][0]["name"] == "Opponent"
    assert data["watchlist_count"] == 2
    assert data["links"]["transactions"].startswith("/transactions?")
    assert "view=pending" in data["links"]["transactions"]


def test_mobile_settings_can_return_to_the_current_leagues_command_center(monkeypatch):
    from bs4 import BeautifulSoup

    response = _session(monkeypatch).get('/command-center?league=league')
    assert response.status_code == 200
    markup = BeautifulSoup(response.text, 'html.parser')
    shortcut = markup.select_one('.site-options-panel a.mobile-command-center-link')
    assert shortcut['href'] == '/command-center?league=league'
    assert 'All leagues' in shortcut.get_text()


def test_command_center_core_reuses_the_complete_card_for_brief_revisits(monkeypatch):
    client = _session(monkeypatch)
    original = web._load_insights
    calls = {"insights": 0}

    def counted(*args, **kwargs):
        calls["insights"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(web, "_load_insights", counted)
    first = client.get("/api/command-center/league").json()
    web.sessions["command"].pending_lineups["new"] = web.LineupPreview("league", "0001", 3, (), (), 0, 0)
    second = client.get("/api/command-center/league").json()
    assert first["local_reviews"] == 0 and second["local_reviews"] == 1
    assert first["reports"]["lineup"]["state"] == "checked"
    assert second["reports"]["lineup"] == {"state": "cached", "checked_at": 120, "stale": False}
    assert calls["insights"] == 1


def test_command_center_queue_loads_after_core_and_splits_trade_direction(monkeypatch):
    client = _session(monkeypatch)
    data = client.get("/api/command-center/league/queue").json()
    assert data["waiver_claims"] == 1
    assert data["incoming_trades"] == 1
    assert data["outgoing_trades"] == 1
    assert data["pending_total"] == 3
    assert data["errors"] == []


def test_partial_queue_keeps_verified_counts_and_never_reports_a_false_zero(monkeypatch):
    client = _session(monkeypatch)

    def offline(self):
        raise web.MFLApiError("unavailable")

    monkeypatch.setattr(CommandClient, "pending_waivers", offline)
    row = client.get("/api/command-center/league/queue").json()
    assert row["pending_total"] is None and row["waiver_claims"] is None
    assert row["incoming_trades"] == 1 and row["outgoing_trades"] == 1
    assert row["reports"]["waivers"]["state"] == "unavailable"
    assert row["reports"]["trades"]["state"] == "checked"
    session = web.sessions["command"]
    session.read_cache["2026:league:report:pending-waivers"] = (web.time.monotonic() - 1, ())
    session.provider_cooldowns["league"] = web.time.monotonic() + 60
    stale = client.get("/api/command-center/league/queue").json()
    assert stale["reports"]["waivers"]["stale"] and stale["waiver_claims"] is None
    assert stale["reports"]["trades"]["state"] == "cached"


def test_command_center_batch_returns_core_and_queue_snapshots(monkeypatch):
    client = _session(monkeypatch)
    core = client.get("/api/command-center").json()
    queues = client.get("/api/command-center/queues").json()

    assert [row["league_id"] for row in core["leagues"]] == ["league"]
    assert core["leagues"][0]["priority"] == "Needs action"
    assert queues["leagues"][0]["pending_total"] == 3


def test_command_center_injury_roundup_is_batched_and_read_only(monkeypatch):
    client = _session(monkeypatch)
    result = client.get("/api/command-center/injuries")
    assert result.status_code == 200
    data = result.json()
    assert data["leagues"] == [{
        "league_id": "league", "league_name": "Test League", "week": 3,
        "injuries": [], "updated_at": data["leagues"][0]["updated_at"],
        "verification": {"state": "checked", "checked_at": 100, "stale": False},
        "links": {
            "lineup": "/lineup?league=league&week=3",
            "moves": "/moves?league=league",
        },
    }]


def test_command_center_omits_player_boxscore_when_matchup_is_not_live(monkeypatch):
    client = _session(monkeypatch)
    future = web.LivePlayerView(MFLPlayer("1", "Starter", "QB", "DET"), 0.0, "starter", 3600, 20.0)
    other = web.LivePlayerView(MFLPlayer("9", "Opponent", "QB", "GB"), 0.0, "starter", 3600, 18.0)
    matchup = web.HeadToHeadView((
        web.LiveTeamView("0001", "Mine", 0.0, True, 1, 0, (future,)),
        web.LiveTeamView("0002", "Theirs", 0.0, False, 1, 0, (other,)),
    ), 3, 3, MFLLineupSettings(1, (MFLLineupRule("QB", 1, 1),)))
    monkeypatch.setattr(web, "_load_live_scoring_week", lambda *args, **kwargs: (3, 3, None, {}, matchup))
    data = client.get("/api/command-center/league").json()
    assert data["game_state"] == "Scheduled"
    assert data["live_teams"] == []


def test_command_center_client_renders_both_live_team_panels():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "src/weekly_projections/web"
    script = (root / "static/command-center.js").read_text(encoding="utf-8")
    styles = (root / "static/command-center-live.css").read_text(encoding="utf-8")
    template = (root / "templates/command_center.html").read_text(encoding="utf-8")
    assert "data.live_teams.forEach" in script
    assert "Live starters" in script and "Full box score" in script
    assert ".command-live-teams" in styles
    assert ".command-live-players li.is-live" in styles
    assert "pts from opening" in script
    assert ".chance-change.is-up" in styles and ".chance-change.is-down" in styles
    assert "/static/command-center-live.css?v=3" in template
    assert "/static/command-center-polish.css?v=20261208-responsive-review" in template
    assert "/static/command-center.js?v=live-board-1" in template
    assert "Tuesday starter injury roundup" in template
    assert "fetch('/api/command-center/injuries'" in script
    assert 'data-command-overview-filter="action"' in template
    assert 'data-command-overview-filter="pending"' in template
    assert 'data-command-overview-filter="upside"' in template
    assert "card.dataset.pending" in script and "card.dataset.upside" in script
    assert "scrollIntoView" in script
    polish = (root / "static/command-center-polish.css").read_text(encoding="utf-8")
    assert 'button[data-command-overview-filter="action"]' in polish
    assert "html[data-theme] .command-overview button" in polish
    assert "html[data-theme] .command-toolbar button.active" in polish


def test_command_center_score_refresh_only_loads_the_selected_matchup(monkeypatch):
    client = _session(monkeypatch)
    calls = []

    def scores(mfl, *, requested_week, current, include_reference):
        calls.append((requested_week, include_reference))
        points = 7.5 * len(calls)
        mfl.score_verification = {"state": "checked", "checked_at": 123, "stale": False}
        mfl.live_refresh_state = {"active": True, "next_kickoff": 2000000000}
        starter = web.LivePlayerView(MFLPlayer("1", "Starter", "QB", "DET"), points, "starter", 900, 20.0)
        rival = web.LivePlayerView(MFLPlayer("2", "Rival", "QB", "GB"), 10, "starter", 900, 18.0)
        view = web.HeadToHeadView((
            web.LiveTeamView("0001", "Mine", points, True, 0, 1, (starter,)),
            web.LiveTeamView("0002", "Theirs", 10, False, 0, 1, (rival,)),
        ), requested_week, 3, MFLLineupSettings(1, (MFLLineupRule("QB", 1, 1),)))
        return requested_week, 3, None, {}, view

    monkeypatch.setattr(web, "_load_live_scoring_week", scores)
    initial = client.get("/api/command-center").json()["leagues"][0]
    assert initial["refresh_active"] and initial["score"] == 7.5

    def unrelated(*args, **kwargs):
        raise AssertionError("Unexpected non-score read during score refresh")

    monkeypatch.setattr(web, "_load_insights", unrelated)
    monkeypatch.setattr(CommandClient, "league_standings", unrelated)
    monkeypatch.setattr(CommandClient, "pending_trades", unrelated)
    monkeypatch.setattr(CommandClient, "pending_waivers", unrelated)
    url = "/api/command-center/league/scores"
    live = client.get(url + "?week=3").json()
    assert live["refresh_active"] and live["next_kickoff"] == 2000000000
    assert live["score"] == live["live_teams"][0]["players"][0]["score"] == 15
    assert live["opponent_score"] == 10 and live["win_probability"] is not None
    assert live["reports"]["scores"]["state"] == "checked"
    assert "lineup" not in live and "alerts" not in live
    past = client.get(url + "?week=2").json()
    assert not past["refresh_active"] and past["next_kickoff"] is None
    assert past["game_state"] == "Final"
    assert client.get(url + "?week=19").status_code == 400
    assert client.get("/api/command-center/other/scores?week=3").status_code == 404
    assert TestClient(web.app).get(url + "?week=3").status_code == 401
    assert calls == [(3, False), (3, False), (2, False)]
