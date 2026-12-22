from __future__ import annotations

from datetime import datetime
import json
import time
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from bs4 import BeautifulSoup
import pytest

from weekly_projections.lineup import LineupPlayerRecommendation, LineupRecommendation
from weekly_projections.mfl.client import (
    AddDropPreview,
    MFLAvailability,
    MFLApiError,
    MFLConfig,
    MFLFranchise,
    MFLLeague,
    MFLLeagueDetails,
    MFLFantasyGame,
    MFLHistoricalLeague,
    MFLInjury,
    MFLTransaction,
    MFLLiveFranchise,
    MFLLiveMatchup,
    MFLLivePlayer,
    MFLLiveScoring,
    MFLLineupRule,
    MFLLineupSettings,
    MFLMessageThread,
    MFLChatMessage,
    MFLPendingTrade,
    MFLPendingWaiver,
    MFLPlayer,
    MFLRateLimitError,
    MFLWriteUncertainError,
)
from weekly_projections.recommendations import PlayerRecommendation
from weekly_projections.projection_sources import ProjectionBlend
from weekly_projections.web import app as web_app
from weekly_projections.league_intelligence import build_power_rankings, build_recap, waiver_trends
from weekly_projections.insights import AccuracyMetric, RankMetric, ProjectionAccuracyReport


class FakeMFLClient:
    def __init__(self, config) -> None:
        self.config = config

    def login(self) -> None:
        return None

    def account_leagues(self) -> list[MFLLeague]:
        return [
            MFLLeague("11111", "0001", "Home League"),
            MFLLeague("22222", "0002", "Road League"),
        ]

    def user_cookie(self) -> str:
        return "mfl-session-cookie"


def test_health_endpoint_is_available_without_an_mfl_session() -> None:
    response = TestClient(web_app.app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_pwa_manifest_worker_and_offline_shell_do_not_cache_private_pages() -> None:
    client = TestClient(web_app.app)
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.json()["display"] == "standalone"
    assert {item["sizes"] for item in manifest.json()["icons"]} == {"192x192", "512x512"}
    assert any(item["short_name"] == "Score" for item in manifest.json()["shortcuts"])
    worker = client.get("/service-worker.js")
    assert worker.status_code == 200
    assert worker.headers["service-worker-allowed"] == "/"
    assert "event.request.mode === 'navigate'" in worker.text
    assert "cache.put" not in worker.text
    offline = client.get("/offline")
    assert offline.status_code == 200
    assert "private league pages are never saved" in offline.text


def test_public_automation_policies_block_crawlers_and_reject_credentials() -> None:
    client = TestClient(web_app.app)

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert robots.headers["content-type"].startswith("text/plain")
    assert "User-agent: *" in robots.text
    assert "Disallow: /" in robots.text

    policy = client.get("/AGENT.md")
    assert policy.status_code == 200
    assert "Do not request, collect, store, reveal, or transmit" in policy.text
    assert "Do not attempt to sign in" in policy.text
    assert "one concise access request" in policy.text
    assert "leave the site, stop all activity" in policy.text
    assert "Do not repeat an access request" in policy.text
    assert "never grants access" in policy.text
    assert client.get("/agent.md").status_code == 200


def test_pwa_score_shortcut_uses_remembered_league(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    web_app.sessions["pwa-score-session"] = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "pwa-score-session")
    response = client.get("/dashboard?source=pwa-score", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/scores?league=11111"


def test_roster_planner_page_renders_schedule_gaps_and_stashes(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    web_app.sessions["planner-session"] = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    quarterback = MFLPlayer("qb", "Starting QB", "QB", "DET")
    runner = MFLPlayer("rb", "Starting RB", "RB", "BUF")
    candidate = MFLPlayer("qb2", "Bye Cover", "QB", "KC")
    board = [PlayerRecommendation(
        candidate, MFLAvailability("qb2", status="waiver", locked=True), 18, 2,
        quarterback, "Waiver target", "good", "Upgrade",
    )]
    blend = ProjectionBlend(scores={"qb":20, "rb":12, "qb2":18}, mfl_scores={}, ml_scores={}, ml_matched=0)

    class PlannerClient:
        config = MFLConfig(2026, "11111", "0001")
        def lineup_settings(self):
            return MFLLineupSettings(2, (MFLLineupRule("QB", 1, 1), MFLLineupRule("RB", 1, 1)))

    schedule = {}
    for week in (2, 3, 4, 5, 6, 7, 15, 16, 17):
        games = {f"T{index}": "vs X" for index in range(24)}
        games.update({"BUF":"vs MIA", "KC":"@ LV"})
        if week != 2:
            games["DET"] = "@ GB"
        schedule[week] = games
    monkeypatch.setattr(web_app, "_client", lambda *args: PlannerClient())
    monkeypatch.setattr(web_app, "_load_player_board", lambda *args: (2, [quarterback, runner], board, blend, set()))
    monkeypatch.setattr(web_app, "load_nfl_schedule", lambda year: schedule)
    monkeypatch.setattr(web_app, "depth_chart_roles", lambda *args, **kwargs: ({}, "", {}))
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "planner-session")
    response = client.get("/planner?league=11111")
    assert response.status_code == 200
    assert "Multi-week roster planner" in response.text
    assert "Possible open slots: QB" in response.text
    assert "Bye Cover" in response.text
    assert "Week 15" in response.text


def test_move_page_renders_budget_safe_waiver_queue(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    web_app.sessions["queue-session"] = current
    drop = MFLPlayer("drop", "Bench Receiver", "WR", "BUF")
    add = MFLPlayer("add", "Waiver Receiver", "WR", "DET")
    board = [PlayerRecommendation(
        add, MFLAvailability("add", status="waiver", locked=True), 15, 4,
        drop, "Waiver target", "good", "Projected upgrade",
    )]
    current.player_catalog = {"drop": drop, "add": add}

    class QueueClient:
        config = MFLConfig(2026, "11111", "0001")
        week_games = {}
        opponent_strength = {}
        def league_details(self):
            return MFLLeagueDetails((), {"0001": MFLFranchise("0001", "My Team", faab_balance=25)})
        def transactions(self, **kwargs): return ()

    monkeypatch.setattr(web_app, "_client", lambda *args: QueueClient())
    monkeypatch.setattr(web_app, "_remember_catalog", lambda *args: None)
    monkeypatch.setattr(web_app, "_load_player_board", lambda *args, **kwargs: (
        2, [drop], board, ProjectionBlend(scores={"add":15}, mfl_scores={}, ml_scores={}, ml_matched=0), set(),
    ))
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "queue-session")
    response = client.get("/moves?league=11111")
    assert response.status_code == 200
    assert "Player pool ready. Loading the saved weekly waiver queue" in response.text
    enriched = client.get("/api/player-market/enrichment?league=11111")
    assert enriched.status_code == 200
    assert "Waiver queue optimizer" in enriched.json()["waiver_html"]
    assert 'data-queue-add="add"' in enriched.json()["waiver_html"]
    assert "suggested across queue" in enriched.json()["waiver_html"]
    markup = BeautifulSoup(response.text, "html.parser")
    assert markup.select_one(".section-nav a.active")["href"] == "/moves?league=11111"
    assert markup.select_one("#player-card")
    fragment = BeautifulSoup(enriched.json()["waiver_html"], "html.parser")
    card = fragment.select_one('.optimizer-move button[data-player-card="add"]')
    assert card["type"] == "button" and card["data-league"] == "11111" and card["data-week"] == "2"
    assert "Waiver Receiver" in card.get_text() and not card.has_attr("data-queue-add")
    assert fragment.select_one('button[data-queue-add="add"][data-queue-drop="drop"]')


def test_market_default_tracks_wednesday_run_and_never_opens_empty_view() -> None:
    drop = MFLPlayer("drop", "Drop", "WR", "DET")
    open_player = PlayerRecommendation(
        MFLPlayer("open", "Open Player", "WR", "DET"), MFLAvailability("open"),
        10, 1, drop, "Target", "good", "Available now",
    )
    waiver_player = PlayerRecommendation(
        MFLPlayer("waiver", "Waiver Player", "RB", "BUF"),
        MFLAvailability("waiver", status="waiver"), 9, 1, drop, "Target", "good", "Claim",
    )
    locked_player = PlayerRecommendation(
        MFLPlayer("locked", "Locked Player", "TE", "GB"),
        MFLAvailability("locked", status="locked", locked=True), 8, 1, drop, "Target", "good", "Claim",
    )
    zone = web_app._APP_TIME_ZONE

    assert web_app._market_default_filter(
        [open_player, waiver_player, locked_player], datetime(2026, 9, 23, 20, 59, tzinfo=zone),
    ) == ("waiver", 2, "Waivers")
    assert web_app._market_default_filter(
        [open_player, waiver_player, locked_player], datetime(2026, 9, 23, 21, 0, tzinfo=zone),
    ) == ("open", 1, "Free agents")
    assert web_app._market_default_filter(
        [open_player], datetime(2026, 9, 22, 12, 0, tzinfo=zone),
    ) == ("open", 1, "Free agents")


def test_home_matchup_defaults_to_last_week_on_tuesday_and_wednesday() -> None:
    zone = web_app._APP_TIME_ZONE
    assert web_app._home_matchup_week(3, now=datetime(2026, 9, 22, 12, 0, tzinfo=zone)) == 2
    assert web_app._home_matchup_week(3, now=datetime(2026, 9, 23, 12, 0, tzinfo=zone)) == 2
    assert web_app._home_matchup_week(3, now=datetime(2026, 9, 24, 12, 0, tzinfo=zone)) == 3
    assert web_app._home_matchup_week(3, "current", datetime(2026, 9, 22, 12, 0, tzinfo=zone)) == 3


def test_home_matchup_previous_view_links_back_to_current_week(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    web_app.sessions["home-score-session"] = web_app.BrowserSession(
        "cookie", 2026, [league], "csrf",
    )
    matchup = web_app.HeadToHeadView((
        web_app.LiveTeamView("0001", "My Team", 101.25, False, 0, 0, ()),
        web_app.LiveTeamView("0002", "Opponent", 99.50, True, 0, 0, ()),
    ), selected_week=2, current_week=3)
    requested = []
    monkeypatch.setattr(web_app, "_cached_current_week", lambda *args: 3)
    monkeypatch.setattr(
        web_app, "_load_live_scoring_week",
        lambda client, requested_week=None, **kwargs: (
            requested.append(requested_week) or requested_week, 3,
            MFLLiveScoring(requested_week, ()), {}, matchup,
        ),
    )
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "home-score-session")

    response = client.get("/hub/matchup?league=11111&view=previous")

    assert response.status_code == 200
    assert requested == [2]
    assert "Last result · W2" in response.text
    assert '/home?league=11111&amp;matchup=current' in response.text
    assert "Current matchup · W3" in response.text


def test_home_remembers_current_matchup_view_and_explains_the_change() -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    web_app.sessions["home-preference-session"] = web_app.BrowserSession(
        "cookie", 2026, [league], "csrf",
    )
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "home-preference-session")

    selected = client.get("/home?league=11111&matchup=current")

    assert selected.status_code == 200
    assert client.cookies.get("wp_home_matchup_11111") == "current"
    assert 'data-show-notice="true"' in selected.text
    assert "Current week is now your default" in selected.text
    assert "Don’t show this message again" in selected.text
    remembered = client.get("/home?league=11111")
    assert "/hub/matchup?league=11111&amp;view=current" in remembered.text


def test_insights_page_and_home_briefing_render_from_personalized_context(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    web_app.sessions["insights-session"] = current
    action = {"tone":"warning", "title":"Questionable starter", "detail":"Check Sunday status.",
              "href":"/lineup?league=11111", "label":"Review"}
    report = web_app.ProjectionAccuracyReport((), (), (), ())
    monkeypatch.setattr(web_app, "_load_insights", lambda *args, **kwargs: {
        "week":2, "rows":(), "actions":[action], "alert_count":1,
        "depth_updated":"", "accuracy":report, "reference_rows":(), "errors":{},
        "ranking_label":"Combined MFL + ESPN + ML position ranks",
        "projection_tracker":{"leader":{"source":"MFL", "mae":2.5}, "positions":(),
                              "espn_hit_rate":60.0, "espn_samples":10, "sources":()},
    })
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "insights-session")
    page = client.get("/insights?league=11111")
    assert page.status_code == 200
    assert "Roster intelligence" in page.text
    assert "Questionable starter" in page.text
    assert "Projection tracker" in page.text and "Misses by 2.50 points" in page.text
    briefing = client.get("/hub/briefing?league=11111")
    assert briefing.status_code == 200
    assert "personalized from your saved MFL lineup" in briefing.text


def test_login_page_is_local_and_not_cached() -> None:
    web_app.sessions.clear()
    client = TestClient(web_app.app)
    response = client.get("/")
    assert response.status_code == 200
    assert "Connect your account" in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"


def test_login_discovers_and_displays_two_leagues(monkeypatch) -> None:
    web_app.sessions.clear()
    monkeypatch.setattr(web_app, "MFLClient", FakeMFLClient)
    client = TestClient(web_app.app)
    client.get("/")
    response = client.post(
        "/login",
        data={"username": "owner", "password": "secret", "year": "2026", "login_csrf": client.cookies.get("wp_login_csrf")},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Home League" in response.text
    assert "Road League" in response.text
    cookie = client.cookies.get("wp_session")
    assert cookie
    assert web_app.sessions[cookie].mfl_cookie == "mfl-session-cookie"


def test_move_page_shows_full_board_projections_and_locks(monkeypatch) -> None:
    web_app.sessions.clear()
    session_id = "browser-session"
    league = MFLLeague("11111", "0001", "Home League")
    web_app.sessions[session_id] = web_app.BrowserSession(
        mfl_cookie="mfl-session-cookie",
        year=2026,
        leagues=[league],
        csrf_token="csrf",
    )
    roster = [MFLPlayer("r1", "Roster Bench", "WR", "BUF")]
    board = [
        PlayerRecommendation(
            player=MFLPlayer("a1", "Recommended Add", "WR", "MIA"),
            availability=MFLAvailability("a1"),
            projection=14.5,
            roster_delta=4.0,
            suggested_drop=roster[0],
            recommendation="Strong target",
            recommendation_tone="strong",
            reason="Projects 4.0 points above your lowest projected player at this position.",
        ),
        PlayerRecommendation(
            player=MFLPlayer("a2", "Locked Prospect", "RB", "DAL"),
            availability=MFLAvailability("a2", status="locked", locked=True),
            projection=10.0,
            roster_delta=None,
            suggested_drop=None,
            recommendation="Watch list",
            recommendation_tone="muted",
            reason="There is no projected roster player at the same position to compare.",
        ),
        PlayerRecommendation(
            player=MFLPlayer("o1", "Other Team Star", "QB", "DET"),
            availability=MFLAvailability("o1", status="rostered"),
            projection=22.0,
            roster_delta=None,
            suggested_drop=None,
            recommendation="Rostered",
            recommendation_tone="muted",
            reason="Rostered by Division Rival. Use Trade Center to build an offer.",
            fantasy_team_id="0002",
            fantasy_team_name="Division Rival",
        ),
    ]
    blend = ProjectionBlend(
        scores={"a1": 14.5, "a2": 10.0},
        mfl_scores={"a1": 14.0},
        ml_scores={"a1": 15.0},
        ml_matched=1,
        espn_ranks={"a1": 8.5},
        espn_matched=1,
        espn_source="ESPN weekly consensus (PPR)",
        fantasypros_ranks={"a1": 7.0},
        fantasypros_matched=1,
        cbs_ranks={"a1": 9.0},
        cbs_matched=1,
        combined_ranks={"a1": 2.0},
        combined_matched=1,
        combined_source="Equal-weight MFL + ESPN + StatHead position ranks",
    )
    monkeypatch.setattr(
        web_app,
        "_load_player_board",
        lambda client, *args, **kwargs: (1, roster, board, blend, {"r1"}),
    )

    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)
    response = client.get("/moves?league=11111")

    assert response.status_code == 200
    assert "Recommended Add" in response.text
    assert "Loading in background" in response.text
    enriched = client.get("/api/player-market/enrichment?league=11111")
    assert enriched.status_code == 200
    payload = enriched.json()
    assert payload["players"]["a1"]["projection"] == 14.5
    assert payload["players"]["a1"]["espn_rank"] == 8.5
    assert payload["players"]["a1"]["mfl_rank"] == 1.0
    assert payload["players"]["a1"]["fantasypros_rank"] == 7.0
    assert payload["players"]["a1"]["cbs_rank"] == 9.0
    assert payload["players"]["a1"]["combined_rank"] == 2.0
    assert '<option value="combined-rank"' in response.text
    assert '<option value="espn-rank" selected>ESPN weekly rank</option>' in response.text
    assert payload["players"]["a1"]["recommendation"] == "Strong target"
    assert "Locked Prospect" in response.text
    assert "Waiver claim only" in response.text
    assert 'value="a2"' in response.text
    locked_control = response.text.split('value="a2"', 1)[1].split(">", 1)[0]
    assert "disabled" in locked_control
    assert 'data-waiver-only="true"' in locked_control
    verified = client.get("/api/player-market/verify?league=11111")
    assert verified.status_code == 200
    assert verified.json()["players"]["a2"]["is_claimable"] is True
    assert "YTD" in response.text
    assert "Avg" in response.text
    assert "Median" in response.text
    assert "Primary rank" in response.text
    assert "Show advanced stats" in response.text
    assert "MFL proj rank" in response.text
    assert "FantasyPros" in response.text
    assert "CBS rank" in response.text
    assert payload["projection"]["source"] == "MFL league scoring · FantasySharks"
    assert 'data-drop-player="r1"' in response.text
    drop_control = response.text.split('data-drop-player="r1"', 1)[1].split(">", 1)[0]
    assert "disabled" in drop_control
    assert payload["roster_locked"] == ["r1"]
    current = web_app.sessions[session_id]
    current.pending_moves["saved"] = AddDropPreview(
        "blind-bid", board[0].player, roster[0], league.id, league.franchise_id,
        bid=0, round=3, replace_existing=True, week=1,
    )
    review = BeautifulSoup(client.get("/preview/saved").text, "html.parser")
    edit = review.select_one('a[href*="draft=saved"]')
    restored = BeautifulSoup(client.get(edit["href"]).text, "html.parser")
    assert restored.select_one('[name="editing_review"]')["value"] == "saved"
    assert restored.select_one('[name="add_id"][checked]')["value"] == "a1"
    assert restored.select_one('[name="drop_id"] option[selected][disabled]')["value"] == "r1"
    assert restored.select_one('[name="mode"] option[selected]')["value"] == "blind-bid"
    assert restored.select_one('[name="bid"]')["value"] == "0"
    assert restored.select_one('[name="round_number"]')["value"] == "3"
    assert restored.select_one('[name="replace_existing"][checked]')
    assert "Other Team Star" in response.text
    assert "Division Rival" in response.text
    assert 'id="nfl-team-filter"' in response.text
    assert 'id="fantasy-team-filter"' in response.text
    assert 'id="projection-filter"' in response.text
    assert 'id="player-sort"' in response.text
    assert 'class="board-filter-panel"' in response.text
    assert 'id="player-result-count"' in response.text
    assert 'id="clear-player-filters"' in response.text
    assert "Blind-bid waiver · FAAB" in response.text
    assert 'name="replace_existing"' in response.text
    assert 'name="round_number" type="number" min="1" value="1"' in response.text
    assert response.text.index('id="move-builder"') < response.text.index('id="market-waiver-enrichment"')
    assert 'id="waiver-optimizer"' in payload["waiver_html"]


def test_player_market_loads_authoritative_pending_claims_at_the_top(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    current.player_catalog = {
        "101": MFLPlayer("101", "Claim Target", "RB", "DET"),
        "102": MFLPlayer("102", "Drop Candidate", "RB", "GB"),
    }
    web_app.sessions["market-pending-session"] = current
    calls = {"pending": 0}

    class PendingMarketClient:
        def pending_waivers(self):
            calls["pending"] += 1
            return (MFLPendingWaiver("claim-1", ("101",), ("102",), round=1, order=2),)

    monkeypatch.setattr(web_app, "_client", lambda *args: PendingMarketClient())
    monkeypatch.setattr(web_app, "_remember_catalog", lambda *args: None)
    monkeypatch.setattr(
        web_app,
        "_load_player_board",
        lambda *args, **kwargs: (
            3, [], [], ProjectionBlend(scores={}, mfl_scores={}, ml_scores={}, ml_matched=0), set(),
        ),
    )
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "market-pending-session")

    page = client.get("/moves?league=11111")
    assert page.status_code == 200
    assert page.text.index("Pending waiver claims") < page.text.index("market-enrichment-status")
    assert "Checking MFL for unprocessed claims" in page.text

    pending = client.get("/api/player-market/pending-claims?league=11111")
    assert pending.status_code == 200
    assert pending.json()["count"] == 1
    assert pending.json()["verification"]["state"] == "checked"
    assert pending.json()["verification"]["checked_at"] is not None
    fragment = pending.json()["html"]
    assert "Claim Target" in fragment and "Drop Candidate" in fragment
    assert "✓</span> Verified on MFL" in fragment
    assert "Review withdrawal" in fragment

    cached = client.get("/api/player-market/pending-claims?league=11111")
    assert cached.status_code == 200
    assert cached.json()["count"] == 1
    assert cached.json()["verification"]["state"] == "cached"
    assert "Cached MFL results" in cached.json()["html"]
    assert "Verified on MFL" not in cached.json()["html"]
    assert calls["pending"] == 1

    # An expired positive snapshot remains visible without stale withdrawal controls.
    key = "2026:11111:report:pending-waivers"
    now = time.monotonic()
    _, saved_claims = current.read_cache[key]
    current.read_cache[key] = (now - 10, saved_claims)
    current.cache_observed_at[key] = now - 70
    current.provider_cooldowns[league.id] = now + 60
    stale = client.get("/api/player-market/pending-claims?league=11111").json()
    assert stale["count"] is None and stale["verification"]["stale"]
    assert stale["verification"]["retry_after"] > 0
    assert "Claim Target" in stale["html"] and "Review withdrawal" not in stale["html"]

    # An empty stale copy, or no usable copy, cannot be represented as an empty queue.
    current.read_cache[key] = (now - 10, ())
    stale_empty = client.get("/api/player-market/pending-claims?league=11111").json()
    assert stale_empty["count"] is None and "no unprocessed" not in stale_empty["html"].lower()
    del current.read_cache[key]
    unavailable = client.get("/api/player-market/pending-claims?league=11111")
    assert unavailable.status_code == 503 and unavailable.json()["count"] is None
    assert "Couldn’t verify on MFL" in unavailable.json()["html"]
    assert calls["pending"] == 1


@pytest.mark.parametrize("mode", ["fcfs", "waiver"])
def test_submitted_move_uses_bounded_roster_sync_or_claim_readback(monkeypatch, mode) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    add = MFLPlayer("101", "Claim Target", "RB", "DET")
    drop = MFLPlayer("102", "Drop Candidate", "RB", "GB")
    preview = AddDropPreview(
        mode, add, drop, league.id, league.franchise_id,
        round=1 if mode == "waiver" else None,
    )
    current.pending_moves["move-1"] = preview
    web_app.sessions["verified-move-session"] = current

    calls = {"roster": 0, "claims": 0}

    class VerifiedMoveClient:
        def validate_add_drop(self, submitted):
            assert submitted == preview

        def current_week(self):
            return 3

        def nfl_team_kickoffs(self, *, week):
            assert week == 3
            return {"DET": 4_000_000_000, "GB": 4_000_000_000}

        def submit_add_drop(self, submitted, *, replace=False):
            assert submitted == preview and replace is False
            return {"status": "ok"}

        def roster_ids(self):
            calls["roster"] += 1
            return {"101"}

        def pending_waivers(self):
            calls["claims"] += 1
            return (MFLPendingWaiver("claim-1", ("101",), ("102",), round=1),)

    monkeypatch.setattr(web_app, "_client", lambda *args: VerifiedMoveClient())
    monkeypatch.setattr(web_app, "_invalidate_player_board", lambda *args: None)
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "verified-move-session")

    response = client.post("/submit/move-1", data={"csrf_token": "csrf"})

    assert response.status_code == 200
    if mode == "fcfs":
        assert "Roster synchronization is active" in response.text
        assert "once per minute" in response.text
        assert current.operations[-1].status == "submitted"
        assert len(current.roster_syncs) == 1
        assert calls == {"roster": 0, "claims": 0}
    else:
        assert "Verified on MFL" in response.text
        assert current.operations[-1].status == "verified"
        assert "Verified on MFL" in current.operations[-1].message
        assert calls == {"roster": 0, "claims": 1}


def test_roster_sync_waits_until_due_then_updates_cached_roster(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    sync = web_app.RosterSync(
        league_id=league.id,
        franchise_id=league.franchise_id,
        add_id="101",
        drop_id="102",
        next_check_at=time.monotonic() + 60,
    )
    current.roster_syncs["sync-1"] = sync
    web_app.sessions["roster-sync-session"] = current
    calls = {"roster": 0}

    class RosterSyncClient:
        def roster_ids(self):
            calls["roster"] += 1
            return {"101", "103"}

    monkeypatch.setattr(web_app, "_client", lambda *args: RosterSyncClient())
    monkeypatch.setattr(web_app, "_load_database_player_market_snapshot", lambda *args: None)
    monkeypatch.setattr(web_app, "_save_database_report_snapshot", lambda *args, **kwargs: None)
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "roster-sync-session")

    waiting = client.get("/api/roster-sync/sync-1")
    assert waiting.status_code == 200
    assert waiting.json()["status"] == "waiting"
    assert calls["roster"] == 0

    sync.next_check_at = 0
    reflected = client.get("/api/roster-sync/sync-1")
    assert reflected.status_code == 200
    assert reflected.json() == {
        "status": "reflected",
        "reflected": True,
        "attempts": 1,
        "message": "Your Fantasy HQ roster now matches MFL.",
    }
    assert calls["roster"] == 1
    assert current.read_cache["2026:11111:report:roster:0001"][1] == {"101", "103"}

    repeated = client.get("/api/roster-sync/sync-1")
    assert repeated.json()["status"] == "reflected"
    assert calls["roster"] == 1


def test_roster_sync_pauses_on_mfl_rate_limit_without_using_an_attempt(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    current.roster_syncs["sync-1"] = web_app.RosterSync(
        league_id=league.id,
        franchise_id=league.franchise_id,
        add_id="101",
        drop_id="102",
        next_check_at=0,
    )
    web_app.sessions["roster-rate-session"] = current

    class RateLimitedClient:
        def roster_ids(self):
            raise MFLRateLimitError("rate limited", retry_after=900)

    monkeypatch.setattr(web_app, "_client", lambda *args: RateLimitedClient())
    monkeypatch.setattr(web_app, "_log_provider_error_once", lambda *args, **kwargs: None)
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "roster-rate-session")

    response = client.get("/api/roster-sync/sync-1")

    assert response.status_code == 200
    assert response.json()["status"] == "paused"
    assert response.json()["retry_after"] == 900
    assert current.roster_syncs["sync-1"].attempts == 0


@pytest.mark.parametrize("pricing_unavailable", [False, True])
def test_defense_streaming_cards_use_loaded_data_and_existing_move_builder(monkeypatch, pricing_unavailable) -> None:
    from types import SimpleNamespace
    from tests.test_defense_streaming import defense, game

    session_id = "defense-stream-session"
    web_app.sessions[session_id] = web_app.BrowserSession(
        mfl_cookie="synthetic", year=2026,
        leagues=[MFLLeague("11111", "0001", "Home League")], csrf_token="csrf",
    )
    board = [defense("HST"), defense("DET", owned=True), defense("SEA", locked=True)]
    fake = SimpleNamespace(week_games={"HOU": game("MIA", kickoff=4_000_000_000),
                                     "DET": game("BUF", kickoff=4_000_000_000),
                                     "SEA": game("ARI", kickoff=4_000_000_000)},
                           opponent_strength={})
    reads = {"details": 0, "activity": 0}

    def details():
        reads["details"] += 1
        return MFLLeagueDetails((), {"0001": MFLFranchise("0001", "My Team", faab_balance=43)})

    def transactions(**kwargs):
        assert kwargs == {"days": 14, "count": 200}
        reads["activity"] += 1
        if pricing_unavailable:
            raise MFLApiError("Synthetic unavailable activity")
        return (MFLTransaction("def-award", "BBID_WAIVER", int(web_app.time.time()) - 100,
                               ("0002",), ("HST",), (), bid=3),)

    fake.league_details = details
    fake.transactions = transactions
    web_app.sessions[session_id].player_catalog = {item.player.id: item.player for item in board}
    monkeypatch.setattr(web_app, "_client", lambda *args: fake)
    monkeypatch.setattr(web_app, "_remember_catalog", lambda *args: None)
    monkeypatch.setattr(web_app, "_load_player_board", lambda *args, **kwargs: (
        2, [board[1].player], board, ProjectionBlend(scores={}, mfl_scores={}, ml_scores={}, ml_matched=0), set()))
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)
    response = client.get("/moves?league=11111")
    assert response.status_code == 200
    assert "Defense streaming intelligence is loading in the background" in response.text
    enriched = client.get("/api/player-market/enrichment?league=11111")
    assert enriched.status_code == 200
    panel = enriched.json()["defense_html"]
    assert "Your defense" in panel and "Available streaming targets" in panel
    assert 'data-stream-pick="HST"' in panel
    assert 'data-stream-pick="DET"' not in panel
    assert 'data-stream-pick="SEA"' in panel and "Select waiver target" in panel
    assert "98.4" in panel and "8.0 pts" in panel
    assert "2026-09-09" in panel and "Not live offensive performance" in panel
    assert "43 FAAB remaining" in panel and "Suggested bid:" in panel
    assert 'data-stream-bid=' in panel
    if pricing_unavailable:
        assert "budget-only heuristic" in panel
        assert "No verified recent defense prices" in panel
    else:
        assert "3 FAAB" in panel
        assert client.get("/api/player-market/enrichment?league=11111").status_code == 200
        assert reads == {"details": 1, "activity": 1}
        assert f"2026:11111:report:activity" in web_app.sessions[session_id].read_cache
    assert "20260924-progressive-market" in response.text
    assert "themes.css" in response.text and "viewport-fit=cover" in response.text


def test_player_market_keeps_team_defense_and_removes_idp() -> None:
    assert web_app._include_on_player_board(MFLPlayer("def", "Lions Defense", "Def", "DET"))
    assert web_app._board_position(MFLPlayer("def", "Lions Defense", "Def", "DET")) == "DEF"
    for position in ("DE", "DT", "LB", "CB", "S", "DB", "DL", "EDGE"):
        assert not web_app._include_on_player_board(MFLPlayer(position, "IDP", position, "DET"))
    assert web_app._include_on_player_board(MFLPlayer("wr", "Receiver", "WR", "DET"))
    ordered = sorted(
        (
            MFLPlayer("def", "Lions Defense", "Def", "DET"),
            MFLPlayer("wr", "Receiver", "WR", "DET"),
            MFLPlayer("qb", "Quarterback", "QB", "DET"),
        ),
        key=web_app._player_position_sort_key,
    )
    assert [web_app._board_position(player) for player in ordered] == ["QB", "WR", "DEF"]


def test_rosters_tab_shows_every_member_and_groups_roster_tools(monkeypatch) -> None:
    web_app.sessions.clear()
    session_id = "league-rosters-session"
    league = MFLLeague("77777", "0001", "Roster League")
    current = web_app.BrowserSession("unique-roster-cookie", 2026, [league], "csrf")
    web_app.sessions[session_id] = current
    reads = {"details": 0, "rosters": 0, "players": 0}

    class RosterClient:
        def league_details(self):
            reads["details"] += 1
            return MFLLeagueDetails((), {
                "0001": MFLFranchise("0001", "My Franchise"),
                "0002": MFLFranchise("0002", "Division Rival"),
            }, name="Roster League")

        def trade_rosters(self):
            reads["rosters"] += 1
            return {"0001": {"mine"}, "0002": {"qb", "def"}}

        def players(self):
            reads["players"] += 1
            return {
                "mine": MFLPlayer("mine", "My Runner", "RB", "DET"),
                "qb": MFLPlayer("qb", "Rival Quarterback", "QB", "BUF"),
                "def": MFLPlayer("def", "Lions Defense", "Def", "DET"),
            }

    monkeypatch.setattr(web_app, "_client", lambda *args: RosterClient())
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)

    response = client.get("/rosters?league=77777")

    assert response.status_code == 200
    assert "League rosters" in response.text
    assert "Checked with MFL" in response.text and "Last checked" in response.text
    assert "My Franchise" in response.text and "Division Rival" in response.text
    assert "Rival Quarterback" in response.text and "Lions Defense" in response.text
    assert 'id="roster-player-search"' not in response.text
    assert 'aria-current="page"><strong>Teams</strong>' in response.text
    assert "Market" in response.text and "Watchlist" in response.text
    top_nav = response.text.split('<nav class="section-nav"', 1)[1].split("</nav>", 1)[0]
    assert ">Players<" in top_nav and ">Rosters<" not in top_nav and ">Trades<" not in top_nav

    assert client.get("/rosters?league=77777").status_code == 200
    assert reads == {"details": 1, "rosters": 1, "players": 1}
    players = client.get("/rosters?league=77777&view=players")
    assert "Cached data" in players.text
    assert 'id="roster-player-search"' in players.text
    assert 'data-roster-player' in players.text
    assert 'aria-current="page"><strong>Players</strong>' in players.text
    assert 'href="/rosters?league=77777&amp;team=0002#roster-0002"' in players.text
    assert 'href="/trades?league=77777&target=0002"' in response.text
    assert "Browse every manager’s full team" in response.text
    assert response.text.index("My Franchise") < response.text.index("Division Rival")
    selected = client.get("/rosters?league=77777&team=0002#roster-0002")
    rival_card = selected.text.split('id="roster-0002"', 1)[1].split(">", 1)[0]
    assert " open" in rival_card


def test_pending_transactions_resolve_players_and_show_available_actions(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("77779", "0001", "Waiver League")
    current = web_app.BrowserSession("pending-cookie", 2026, [league], "csrf")
    web_app.sessions["pending-waivers-session"] = current

    class PendingClient:
        def pending_waivers(self):
            return (MFLPendingWaiver("claim-1", ("101",), ("102",), round=1, order=2, bid=7),)

        def pending_trades(self):
            return (
                MFLPendingTrade("incoming", "0002", "0001", ("201",), ("101",)),
                MFLPendingTrade("outgoing", "0001", "0002", ("101",), ("201",)),
            )

        def franchise_names(self):
            return {"0001": "My Team", "0002": "Trade Partner"}

        def players(self):
            return {
                "101": MFLPlayer("101", "Target Runner", "RB", "DET"),
                "102": MFLPlayer("102", "Bench Runner", "RB", "GB"),
                "201": MFLPlayer("201", "Incoming Star", "WR", "DET"),
            }

    monkeypatch.setattr(web_app, "_client", lambda *args: PendingClient())
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "pending-waivers-session")

    response = client.get("/transactions/pending?league=77779")

    assert response.status_code == 200
    assert "Your unprocessed waiver claims" in response.text and "Pending trade offers" in response.text
    assert "Target Runner" in response.text and "Bench Runner" in response.text
    assert "Round 1" in response.text and "Priority 2" in response.text and "7 FAAB" in response.text
    assert "Withdraw claim" in response.text
    assert "Incoming offer from Trade Partner" in response.text
    assert "Review accept" in response.text and "Review reject" in response.text
    assert "Outgoing offer to Trade Partner" in response.text and "Withdraw offer" in response.text
    assert not current.pending_moves


def test_pending_queue_recheck_leaves_the_other_feed_cached(monkeypatch) -> None:
    league = MFLLeague("77779", "0001", "Waiver League")
    session = web_app.BrowserSession("pending-cookie", 2026, [league], "csrf")
    session.player_catalog = {"101": MFLPlayer("101", "Target Runner", "RB", "DET")}
    monkeypatch.setattr(web_app, "sessions", {"partial-queues-test": session})
    calls = {"waivers": 0, "trades": 0}

    class PendingClient:
        def pending_waivers(self):
            calls["waivers"] += 1
            if calls["waivers"] == 1:
                raise MFLApiError("synthetic timeout")
            return (MFLPendingWaiver("claim-1", ("101",), ()),)

        def pending_trades(self):
            calls["trades"] += 1
            return ()

    monkeypatch.setattr(web_app, "_client", lambda *args: PendingClient())
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "partial-queues-test")
    url = "/transactions?league=77779&view=pending"
    partial = BeautifulSoup(client.get(url).text, "html.parser")
    assert [node.get_text() for node in partial.select(".pending-summary strong")] == ["—", "0"]
    assert partial.select_one("#queue-waivers [data-verification]")["data-verification"] == "unavailable"
    assert not partial.select_one("#queue-waivers .empty-state")
    assert partial.select_one("#queue-trades time")["datetime"]
    assert "No pending trade offers" in partial.select_one("#queue-trades").get_text()

    # Make the sibling expired to prove the targeted retry does not pull it again.
    session.read_cache["2026:77779:report:pending-trades"] = (time.monotonic() - 1, ())
    retry = partial.select_one("#queue-waivers a[href*='check=waivers']")
    verified = BeautifulSoup(client.get(retry["href"]).text, "html.parser")
    assert verified.select_one("#queue-waivers [data-verification]")["data-verification"] == "checked"
    assert "Target Runner" in verified.select_one("#queue-waivers").get_text()
    assert verified.select_one("#queue-trades [data-verification]")["data-verification"] == "cached"
    assert not verified.select_one("#queue-trades .empty-state")
    assert [node.get_text() for node in verified.select(".pending-summary strong")] == ["1", "—"]
    assert calls == {"waivers": 2, "trades": 1}


def test_pending_waiver_and_trade_actions_require_review_and_revalidation(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("77779", "0001", "Action League")
    current = web_app.BrowserSession("pending-cookie", 2026, [league], "csrf")
    web_app.sessions["pending-actions-session"] = current
    claim = MFLPendingWaiver("claim-1", ("101",), ("102",), round=1, order=1, bid=7)
    trade = MFLPendingTrade("trade-1", "0002", "0001", ("201",), ("101",))

    class PendingClient:
        def __init__(self): self.calls = []
        def pending_waivers(self): return (claim,)
        def pending_trades(self): return (trade,)
        def franchise_names(self): return {"0001": "My Team", "0002": "Trade Partner"}
        def players(self): return {
            "101": MFLPlayer("101", "My Runner", "RB", "DET"),
            "102": MFLPlayer("102", "My Bench", "RB", "GB"),
            "201": MFLPlayer("201", "Their Receiver", "WR", "BUF"),
        }
        def revoke_pending_waiver(self, expected):
            assert expected == claim
            self.calls.append(("waiver", "revoke"))
            return {"status": {"$t": "OK"}}
        def respond_to_trade(self, **kwargs):
            self.calls.append(("trade", kwargs["response"], kwargs["trade_id"]))
            return {"status": {"$t": "OK"}}

    pending_client = PendingClient()
    monkeypatch.setattr(web_app, "_client", lambda *args: pending_client)
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "pending-actions-session")

    bad = client.post("/transactions/pending/preview", data={
        "league": "77779", "kind": "waiver", "item_id": "claim-1",
        "action": "revoke", "csrf_token": "bad",
    })
    assert bad.status_code == 403 and not pending_client.calls

    waiver_preview = client.post("/transactions/pending/preview", data={
        "league": "77779", "kind": "waiver", "item_id": "claim-1",
        "action": "revoke", "csrf_token": "csrf",
    }, follow_redirects=False)
    assert waiver_preview.status_code == 303 and not pending_client.calls
    waiver_review = waiver_preview.headers["location"]
    assert "This removes one pending claim" in client.get(waiver_review).text
    completed = client.post(
        waiver_review.replace("/review/", "/confirm/"),
        data={"csrf_token": "csrf"},
    )
    assert "MFL confirmed the pending transaction was withdrawn" in completed.text
    assert pending_client.calls == [("waiver", "revoke")]

    trade_preview = client.post("/transactions/pending/preview", data={
        "league": "77779", "kind": "trade", "item_id": "trade-1",
        "action": "accept", "csrf_token": "csrf",
    }, follow_redirects=False)
    trade_review = trade_preview.headers["location"]
    assert "Accepting can immediately change both rosters" in client.get(trade_review).text
    accepted = client.post(
        trade_review.replace("/review/", "/confirm/"),
        data={"csrf_token": "csrf"},
    )
    assert "MFL confirmed the trade was accepted" in accepted.text
    assert pending_client.calls[-1] == ("trade", "accept", "trade-1")


def test_player_leaders_show_official_ranks_ownership_and_primary_rank(monkeypatch) -> None:
    web_app.sessions.clear()
    session_id = "league-leaders-session"
    league = MFLLeague("77778", "0001", "Leader League")
    current = web_app.BrowserSession("leader-cookie", 2026, [league], "csrf")
    current.ranking_preference = "combined"
    web_app.sessions[session_id] = current
    players = {
        "qb": MFLPlayer("qb", "Alpha Quarterback", "QB", "DET"),
        "rb": MFLPlayer("rb", "Beta Runner", "RB", "GB"),
        "fa": MFLPlayer("fa", "Gamma Receiver", "WR", "BUF"),
        "def": MFLPlayer("def", "Detroit Defense", "Def", "DET"),
        "idp": MFLPlayer("idp", "Hidden Linebacker", "LB", "MIN"),
    }

    class LeaderClient:
        config = MFLConfig(2026, league.id, league.franchise_id, user_cookie="cookie")
        session = None
        def players(self): return players
        def trade_rosters(self): return {"0001": {"qb"}, "0002": {"rb"}}
        def league_details(self):
            return MFLLeagueDetails((), {
                "0001": MFLFranchise("0001", "My Team"),
                "0002": MFLFranchise("0002", "Rival Team"),
            })
        def player_scores(self, period, **kwargs):
            return {"qb": 70.0, "rb": 55.0, "fa": 40.0, "def": 32.0, "idp": 100.0} if period == "YTD" else {
                "qb": 23.3, "rb": 18.3, "fa": 13.3, "def": 10.7, "idp": 33.3,
            }
        def current_week(self): return 4
        def projected_scores(self, **kwargs): return {"qb": 24.0, "rb": 17.0, "fa": 15.0, "def": 8.0}

    monkeypatch.setattr(web_app, "_client", lambda *args: LeaderClient())
    monkeypatch.setattr(
        web_app,
        "_load_reference_projection_blend",
        lambda *args, **kwargs: ProjectionBlend(
            kwargs["mfl_scores"], kwargs["mfl_scores"], {}, 0,
            combined_ranks={"qb": 1.0, "rb": 2.0, "fa": 3.0, "def": 1.0}, combined_matched=4,
        ),
    )
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)

    response = client.get("/leaders?league=77778")

    assert response.status_code == 200
    assert "League leaders" in response.text and "YTD player rankings" in response.text
    assert "Alpha Quarterback" in response.text and "#1" in response.text
    assert "My Team" in response.text and "Rival Team" in response.text and "Free agent" in response.text
    assert "Hidden Linebacker" not in response.text
    assert "Combined MFL + ESPN + FantasyPros + CBS + ML ranks" in response.text
    tabs = response.text.split('<nav class="roster-tools"', 1)[1].split("</nav>", 1)[0]
    assert [label.get_text() for label in BeautifulSoup(tabs, "html.parser").select("strong")] == [
        "Market", "Trades", "Watchlist", "Rosters", "Leaders",
    ]
    position_select = response.text.split('<select name="position">', 1)[1].split("</select>", 1)[0]
    assert position_select.index("WR + TE") < position_select.index("FLEX (RB + WR + TE)")
    assert position_select.rfind(">DEF<") > position_select.index("FLEX (RB + WR + TE)")

    wr_te = client.get("/leaders", params={"league": "77778", "position": "WR+TE"})
    assert "Gamma Receiver" in wr_te.text and "Beta Runner" not in wr_te.text
    flex = client.get("/leaders", params={"league": "77778", "position": "FLEX"})
    assert "Gamma Receiver" in flex.text and "Beta Runner" in flex.text
    assert "Alpha Quarterback" not in flex.text


def test_watchlist_toggle_and_player_compare_use_league_scored_board(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("88881", "0001", "Tools League")
    current = web_app.BrowserSession("tools-watch-cookie", 2026, [league], "csrf")
    web_app.sessions["tools-watch"] = current
    first = PlayerRecommendation(
        MFLPlayer("101", "Alpha Runner", "RB", "DET"), MFLAvailability("101"),
        15.5, 2.0, None, "Upgrade", "good", "Projects as a weekly starter.",
    )
    second = PlayerRecommendation(
        MFLPlayer("102", "Beta Runner", "RB", "GB"), MFLAvailability("102", status="mine"),
        12.0, 0.5, None, "Small edge", "fair", "Useful depth.",
        fantasy_team_id="0001", fantasy_team_name="My Team",
    )

    class ToolsClient:
        def players(self): return {"101": first.player, "102": second.player}
        def injuries(self, **kwargs): return {}

    fake = ToolsClient()

    def board(client, *args, **kwargs):
        client.player_ytd_scores = {"101": 31.0, "102": 22.0}
        client.player_avg_scores = {"101": 15.5, "102": 11.0}
        client.player_median_scores = {"101": 15.0, "102": 10.0}
        client.opponent_strength = {"101": {"opponent": "MIN", "position": "RB", "rank": 4, "label": "Favorable"}}
        return kwargs.get("requested_week", 2), [], [first, second], ProjectionBlend({}, {}, {}, 0), set()

    monkeypatch.setattr(web_app, "_client", lambda *args: fake)
    monkeypatch.setattr(web_app, "_load_player_board", board)
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "tools-watch")

    added = client.post("/api/watchlist/101?league=88881", headers={"X-CSRF-Token": "csrf"})
    assert added.status_code == 200 and added.json() == {"watched": True, "count": 1}
    watched = client.get("/watchlist?league=88881")
    assert watched.status_code == 200 and "Alpha Runner" in watched.text and "31.0" in watched.text
    assert 'id="watch-player-search"' in watched.text
    assert "Compare to one of my players" in watched.text
    direct_add = client.post("/watchlist/add", data={
        "league": "88881", "player_id": "102", "csrf_token": "csrf",
    }, follow_redirects=False)
    assert direct_add.status_code == 303
    compared = client.get("/compare?league=88881&p1=101&p2=102")
    assert compared.status_code == 200
    assert "Alpha Runner" in compared.text and "Beta Runner" in compared.text
    assert "No MFL designation" in compared.text and "MIN · #4 Favorable" in compared.text
    assert "PICKUP COMPARISON" in compared.text
    assert "projects 3.5 points above" in compared.text
    assert "Search your roster" in compared.text
    from bs4 import BeautifulSoup
    from urllib.parse import parse_qs, urlsplit

    mine = BeautifulSoup(client.get("/compare?league=88881&week=1&p2=102").text, "html.parser")
    assert mine.select_one('[name="p1"]')["value"] == ""
    assert mine.select_one('[name="p2"]')["value"] == "102"
    pair = client.get("/compare?league=88881&week=1&p1=101&p2=102")
    link = BeautifulSoup(pair.text, "html.parser").select_one("a.what-if")
    assert parse_qs(urlsplit(link["href"]).query) == {
        "league": ["88881"], "week": ["1"], "kind": ["waiver"],
        "current_player": ["102"], "proposed_player": ["101"],
    }


def test_what_if_uses_league_postseason_weeks() -> None:
    from weekly_projections.decision_simulator import simulate_decision

    result = simulate_decision(
        kind="start-sit", current=MFLPlayer("1", "First", "RB", "DET"),
        proposed=MFLPlayer("2", "Second", "RB", "GB"), projections={"1": 5, "2": 8},
        recent_scores={}, schedule={}, current_week=12, regular_end=13, season_end=16,
    )
    assert result.rest_of_season_delta == 6
    assert [line.split(":")[0] for line in result.playoff_consequences] == [
        "Week 14", "Week 15", "Week 16",
    ]


def test_scoring_descriptions_preserve_unrecognized_mfl_codes() -> None:
    groups = web_app._scoring_rule_groups({
        "positionRules": {"positions": "QB", "rule": [{"event": "PY"}, {"event": "XYZ"}]},
    })
    first, second = groups[0]["rules"]
    assert first["description"] == "Passing yards"
    assert second["event"] == "XYZ" and second["description"] == ""


def test_database_status_reports_local_storage_without_database_url(monkeypatch) -> None:
    monkeypatch.delenv("WP_DATABASE_URL", raising=False)

    assert web_app._database_status() == {
        "state": "local",
        "label": "Local storage",
        "backend": "SQLite",
        "schema_version": None,
        "reference": "",
        "detail": (
            "Supabase is not configured on this deployment. "
            "Local encrypted session storage remains active."
        ),
    }


def test_database_status_hides_connection_error_details(monkeypatch) -> None:
    class UnavailableStore:
        def connection_status(self):
            raise RuntimeError("postgresql://user:secret@example.test/postgres")

    events = []
    monkeypatch.setenv("WP_DATABASE_URL", "postgresql://configured")
    monkeypatch.setattr(web_app, "_persistent_store", lambda: UnavailableStore())
    monkeypatch.setattr(
        web_app, "log_error",
        lambda event, error: events.append((event, str(error), type(error.__cause__).__name__)),
    )
    token = web_app.request_context.set(("db-ref-123", object()))
    try:
        status = web_app._database_status()
    finally:
        web_app.request_context.reset(token)

    assert status["state"] == "unavailable"
    assert status["label"] == "Database unavailable"
    assert status["reference"] == "db-ref-123"
    assert "secret" not in repr(status)
    assert events == [(
        "database_status_unavailable",
        "Supabase PostgreSQL schema health check failed",
        "RuntimeError",
    )]


def test_operations_schedule_rules_status_and_guide_pages_render(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("88882", "0001", "Operations League")
    current = web_app.BrowserSession("tools-pages-cookie", 2026, [league], "csrf")
    current.operations.append(web_app.OperationRecord(
        "88882", "waiver", "Add Player A · drop Player B", "completed", "MFL accepted the request.",
    ))
    web_app.sessions["tools-pages"] = current

    class ToolsClient:
        def transactions(self, **kwargs):
            return (MFLTransaction("tx", "FREE_AGENT", 1_700_000_000, ("0001",), ("101",), ("102",)),)
        def players(self):
            return {"101": MFLPlayer("101", "Player A", "RB", "DET"), "102": MFLPlayer("102", "Player B", "RB", "GB")}
        def league_details(self):
            return MFLLeagueDetails((), {
                "0001": MFLFranchise("0001", "My Team"), "0002": MFLFranchise("0002", "Opponent"),
            }, name="Operations League", start_week=1, end_week=18, last_regular_season_week=14, faab_limit=100)
        def fantasy_schedule(self):
            return (MFLFantasyGame(2, ("0001", "0002"), (101.5, 99.0)),)
        def current_week(self): return 2
        def lineup_settings(self):
            return MFLLineupSettings(2, (MFLLineupRule("QB", 1, 1), MFLLineupRule("RB|WR", 1, 1)))
        def scoring_rules(self):
            return {"positionRules": {"positions": "RB|WR", "rule": {"event": "RY", "range": "0-999", "points": "*.1"}}}

    monkeypatch.setattr(web_app, "_client", lambda *args: ToolsClient())
    monkeypatch.setattr(web_app, "_database_status", lambda: {
        "state": "connected", "label": "Supabase connected",
        "backend": "Supabase PostgreSQL", "schema_version": 2,
        "detail": "This server reached the private fantasy_hq schema successfully.",
    })
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "tools-pages")

    transactions = client.get("/transactions?league=88882")
    assert transactions.status_code == 200
    assert "My activity" in transactions.text and "Player A" in transactions.text
    assert web_app._verification_time(1_700_000_000) in transactions.text
    schedule = client.get("/schedule?league=88882")
    assert schedule.status_code == 200 and "101.50" in schedule.text and "Opponent" in schedule.text
    rules = client.get("/rules?league=88882")
    assert rules.status_code == 200 and "RB|WR" in rules.text and "*.1" in rules.text
    key = "2026:88882:report:live-scoring:2"
    current.read_cache[key] = (time.monotonic() - 1, None)
    current.cache_observed_at[key] = time.monotonic() - 120
    data_status = client.get("/data-status?league=88882")
    assert data_status.status_code == 200
    status = BeautifulSoup(data_status.text, "html.parser").select_one('[aria-labelledby="feed-status-title"]')
    assert "Older cached data" in status.get_text() and "Week 2 scores" in status.get_text()
    assert "No check recorded" in status.get_text()
    assert status.select_one('a[href*="check=waivers"]') and status.select_one('a[href*="check=trades"]')
    assert "Supabase connected" in data_status.text
    assert "fantasy_hq · migration 2" in data_status.text
    assert "Connection details, passwords, tokens" in data_status.text
    assert "Cache performance" in data_status.text
    assert "cache_background_refresh" in data_status.text
    deleted_reports = []
    monkeypatch.setattr(
        web_app, "_delete_database_report_snapshot",
        lambda session, league_id, label: deleted_reports.append((league_id, label)),
    )
    refreshed = client.post(
        "/data-status/refresh",
        data={"league": "88882", "csrf_token": "csrf"},
        follow_redirects=False,
    )
    assert refreshed.status_code == 303
    assert any(league_id == "88882" for league_id, _ in deleted_reports)
    guide = client.get("/guide?league=88882")
    assert guide.status_code == 200 and "Four moves to get set" in guide.text


def test_historical_import_uses_discovered_mfl_season_and_private_store(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("88886", "0001", "History League")
    current = web_app.BrowserSession("history-cookie", 2026, [league], "csrf")
    current.owner_fingerprint = "account:history-owner"
    web_app.sessions["history-session"] = current
    source = MFLHistoricalLeague(
        2025, "55555", "https://www49.myfantasyleague.com/2025/home/55555",
    )
    older_source = MFLHistoricalLeague(
        2024, "44444", "https://www49.myfantasyleague.com/2024/home/44444",
    )

    class CurrentClient:
        def league_details(self):
            return MFLLeagueDetails(
                (), {}, history_years=(2026, 2025, 2024),
                history_leagues=(source, older_source),
            )

    class HistoricalClient:
        def league_details(self):
            return MFLLeagueDetails((), {
                "0001": MFLFranchise("0001", "Alpha"),
                "0002": MFLFranchise("0002", "Beta"),
            }, name="History League 2025", end_week=17, last_regular_season_week=14)

        def league_standings(self):
            return [
                {"id": "1", "h2hw": "10", "h2hl": "4", "h2ht": "0", "pf": "1500", "pa": "1400", "vp": "20"},
                {"id": "2", "h2hw": "8", "h2hl": "6", "h2ht": "0", "pf": "1450", "pa": "1480", "vp": "16"},
            ]

        def fantasy_schedule(self):
            return (MFLFantasyGame(1, ("0001", "0002"), (101.0, 99.0)),)

    class HistoryStore:
        def __init__(self): self.saved = []
        def connection_status(self): return {"schema_version": 3}
        def save_historical_season(self, owner, **kwargs): self.saved.append((owner, kwargs))
        def load_historical_seasons(self, owner, **kwargs):
            return ({"season": 2025},)

    store = HistoryStore()
    monkeypatch.setenv("WP_DATABASE_URL", "postgresql://configured")
    monkeypatch.setattr(web_app, "_client", lambda *args: CurrentClient())
    monkeypatch.setattr(web_app, "_historical_client", lambda *args: HistoricalClient())
    monkeypatch.setattr(web_app, "_persistent_store", lambda: store)
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "history-session")

    assert client.post("/data-status/history/import", data={
        "league": league.id, "season": "2025", "csrf_token": "wrong",
    }).status_code == 403
    response = client.post("/data-status/history/import", data={
        "league": league.id, "season": "2025", "csrf_token": "csrf",
    }, follow_redirects=False)

    assert response.status_code == 303
    assert "history_imported=1" in response.headers["location"]
    assert len(store.saved) == 1
    owner, saved = store.saved[0]
    assert owner == "account:history-owner"
    assert saved["current_league_id"] == "88886"
    assert saved["season"].season == 2025
    assert len(saved["season"].franchises) == 2
    assert len(saved["season"].matchup_teams) == 2

    # An all-season retry skips the already stored year and resumes with the
    # oldest missing season instead of restarting at the newest MFL link.
    store.saved.clear()
    response = client.post("/data-status/history/import", data={
        "league": league.id, "season": "all", "csrf_token": "csrf",
    }, follow_redirects=False)
    assert response.status_code == 303
    assert "history_imported=1" in response.headers["location"]
    assert [entry[1]["season"].season for entry in store.saved] == [2024]


def test_notification_center_and_first_run_guide(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("88883", "0001", "Alert League")
    current = web_app.BrowserSession("tools-alert-cookie", 2026, [league], "csrf")
    web_app.sessions["tools-alert"] = current
    action_id = "a" * 24
    current.active_notification_ids[league.id] = {action_id}
    monkeypatch.setattr(web_app, "_load_insights", lambda *args, **kwargs: {
        "actions": [{"id": action_id, "tone": "warning", "title": "Amon-Ra St. Brown: Questionable",
                     "detail": "Amon-Ra St. Brown was limited Friday with a knee injury.",
                     "href": "/lineup?league=88883", "label": "Review"}],
        "acknowledged_actions": [],
    })
    class AlertClient:
        def transactions(self, **kwargs): return ()
    monkeypatch.setattr(web_app, "_client", lambda *args: AlertClient())
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "tools-alert")
    alerts = client.get("/notifications?league=88883")
    assert alerts.status_code == 200 and "Amon-Ra St. Brown" in alerts.text
    assert "Mark read" in alerts.text and "Dismiss" in alerts.text
    rejected = client.post("/notifications/acknowledge", data={
        "league": league.id, "action_id": action_id, "csrf_token": "wrong",
    }, follow_redirects=False)
    assert rejected.status_code == 403
    acknowledged = client.post("/notifications/acknowledge", data={
        "league": league.id, "action_id": action_id, "csrf_token": "csrf",
    }, follow_redirects=False)
    assert acknowledged.status_code == 303
    assert current.notification_states[action_id] == "acknowledged"
    cleared = client.post("/notifications/clear", data={
        "league": league.id, "action_id": action_id, "csrf_token": "csrf",
    }, follow_redirects=False)
    assert cleared.status_code == 303
    assert current.notification_states[action_id] == "cleared"
    home = client.get("/home?league=88883")
    assert "Which rankings should lead your player lists?" in home.text and ">Inbox</a>" in home.text
    assert home.text.count('href="/insights?league=88883"') == 1
    assert home.text.index("/hub/matchup") < home.text.index("Which rankings should lead")
    saved = client.post("/preferences/rankings", data={
        "league": "88883", "ranking_preference": "espn-ppr", "csrf_token": "csrf",
    }, follow_redirects=False)
    assert saved.status_code == 303 and saved.cookies.get("wp_rankings") == "espn-ppr"
    assert current.ranking_preference == "espn-ppr"
    home = client.get("/home?league=88883")
    assert "Your league is connected" in home.text
    dismissed = client.post("/onboarding/dismiss", data={"league": "88883", "csrf_token": "csrf"}, follow_redirects=False)
    assert dismissed.status_code == 303 and dismissed.cookies.get("wp_tour_done") == "1"


def test_notification_versions_are_deduplicated_until_details_change() -> None:
    league = MFLLeague("88883", "0001", "Alert League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    questionable = [{
        "tone": "warning", "title": "Amon-Ra St. Brown: Questionable",
        "detail": "Limited Friday with a knee injury.", "subject_id": "1234",
        "href": "/lineup?league=88883&week=6", "label": "Review",
    }]

    active, acknowledged = web_app._prepare_notifications(
        current, league.id, 6, questionable,
    )
    assert len(active) == 1 and not acknowledged
    alert_id = active[0]["id"]
    current.notification_states[alert_id] = "acknowledged"
    active, acknowledged = web_app._prepare_notifications(
        current, league.id, 6, questionable,
    )
    assert not active and [item["id"] for item in acknowledged] == [alert_id]
    current.notification_states[alert_id] = "cleared"
    active, acknowledged = web_app._prepare_notifications(
        current, league.id, 6, questionable,
    )
    assert not active and not acknowledged

    changed = [dict(questionable[0], title="Amon-Ra St. Brown: Out")]
    active, acknowledged = web_app._prepare_notifications(current, league.id, 6, changed)
    assert len(active) == 1 and not acknowledged
    assert active[0]["id"] != alert_id


def test_ranking_preference_is_csrf_protected_and_changeable(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("88884", "0001", "Rank League")
    current = web_app.BrowserSession("rank-cookie", 2026, [league], "csrf")
    web_app.sessions["rank-session"] = current
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "rank-session")

    assert client.post("/preferences/rankings", data={
        "league": league.id, "ranking_preference": "mfl", "csrf_token": "wrong",
    }).status_code == 403
    invalid = client.post("/preferences/rankings", data={
        "league": league.id, "ranking_preference": "unknown", "csrf_token": "csrf",
    })
    assert invalid.status_code == 400
    saved = client.post("/preferences/rankings", data={
        "league": league.id, "ranking_preference": "mfl", "csrf_token": "csrf",
    }, follow_redirects=False)
    assert saved.status_code == 303 and saved.cookies.get("wp_rankings") == "mfl"
    assert current.ranking_preference == "mfl"
    combined = client.post("/preferences/rankings", data={
        "league": league.id, "ranking_preference": "combined", "csrf_token": "csrf",
    }, follow_redirects=False)
    assert combined.status_code == 303 and combined.cookies.get("wp_rankings") == "combined"
    assert current.ranking_preference == "combined"


def test_mfl_account_choices_restore_across_devices_and_save_server_side(monkeypatch) -> None:
    league_one = MFLLeague("11111", "0001", "One")
    league_two = MFLLeague("22222", "0002", "Two")
    stored = {
        "theme": "pistons",
        "ranking_preference": "fantasypros-half",
        "default_league_id": "22222",
        "selected_week": 6,
        "onboarding_complete": True,
        "ranking_setup_complete": True,
    }
    first = web_app.BrowserSession("one", 2026, [league_one, league_two], "csrf")
    second = web_app.BrowserSession("two", 2026, [league_one, league_two], "csrf")
    league_themes = {"11111": "tigers", "22222": "lions"}
    web_app._apply_account_preferences(first, stored, league_themes=league_themes)
    web_app._apply_account_preferences(second, stored, league_themes=league_themes)
    assert (first.theme, first.ranking_preference, first.default_league_id, first.selected_week) == (
        "pistons", "fantasypros-half", "22222", 6,
    )
    assert second.theme == first.theme and second.onboarding_complete is True
    assert first.theme_scope == "league"
    assert first.theme_for("11111") == "tigers" and first.theme_for("22222") == "lions"

    saved = []
    class PreferenceStore:
        league_saved = []
        cleared = []
        def save_preferences(self, owner, **values):
            saved.append((owner, values))
        def save_league_theme(self, owner, **values):
            self.league_saved.append((owner, values))
        def clear_league_themes(self, owner, **values):
            self.cleared.append((owner, values))
    first.owner_fingerprint = "account:stable-mfl-user"
    web_app.sessions.clear()
    web_app.sessions["account-choice"] = first
    monkeypatch.setenv("WP_DATABASE_URL", "postgresql://configured")
    monkeypatch.setattr(web_app, "_persistent_store", lambda: PreferenceStore())
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "account-choice")
    response = client.post(
        "/preferences/theme", data={"theme": "redwings", "csrf_token": "csrf"},
    )
    assert response.status_code == 204 and first.theme == "redwings"
    assert saved[-1] == ("account:stable-mfl-user", {"theme": "redwings"})
    assert first.theme_scope == "global" and first.league_themes == {}
    league_response = client.post(
        "/preferences/theme", data={
            "theme": "tigers", "scope": "league", "league": "11111", "csrf_token": "csrf",
        },
    )
    assert league_response.status_code == 204
    assert first.theme_scope == "league" and first.theme_for("11111") == "tigers"
    assert PreferenceStore.league_saved[-1][1] == {
        "year": 2026, "league_id": "11111", "theme": "tigers",
    }
    assert client.post(
        "/preferences/theme", data={"theme": "unknown", "csrf_token": "csrf"},
    ).status_code == 400
    assert client.post(
        "/preferences/theme", data={"theme": "lions", "scope": "device", "csrf_token": "csrf"},
    ).status_code == 400


def test_selected_week_is_saved_only_when_it_changes(monkeypatch) -> None:
    current = web_app.BrowserSession(
        "cookie", 2026, [MFLLeague("11111", "0001", "One")], "csrf",
        owner_fingerprint="account:stable-mfl-user",
    )
    saved = []
    monkeypatch.setattr(web_app, "_persist_account_preferences", lambda session, **values: saved.append(values))
    web_app._set_selected_week(current, 4)
    web_app._set_selected_week(current, 4)
    assert current.selected_week == 4
    assert saved == [{"selected_week": 4}]


def test_player_card_returns_bounded_weekly_totals_and_trend(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("88885", "0001", "Trend League")
    current = web_app.BrowserSession("trend-cookie", 2026, [league], "csrf")
    web_app.sessions["trend-session"] = current
    player = MFLPlayer("p1", "Trend Runner", "RB", "DET")
    weekly = {1: 5.0, 2: 10.0, 3: 15.0, 4: 20.0}

    class CardClient:
        config = MFLConfig(2026, league.id, league.franchise_id, user_cookie="cookie")
        def __init__(self): self._players = {player.id: player}
        def players(self): return self._players
        def projected_scores(self, **kwargs): return {player.id: 18.5}
        def live_scoring(self, **kwargs):
            live_player = MFLLivePlayer(player.id, 20.0, "starter", 0)
            team = MFLLiveFranchise("0001", 20.0, False, 0, 0, 0, (live_player,))
            return MFLLiveScoring(4, (MFLLiveMatchup((team,)),))
        def player_scores(self, period, **kwargs):
            if period == "YTD": return {player.id: 50.0}
            if period == "AVG": return {player.id: 12.5}
            return {player.id: weekly[int(period)]}
        def nfl_team_kickoffs(self, **kwargs):
            self.week_games = {"DET": {"kickoff": 1, "final": True}}
            return {"DET": 1}
        def scoring_rules(self): return {}

    monkeypatch.setattr(web_app, "_client", lambda *args: CardClient())
    monkeypatch.setattr(
        web_app,
        "_load_reference_projection_blend",
        lambda *args, **kwargs: ProjectionBlend(
            {player.id: 18.5}, {player.id: 18.5}, {}, 0,
            espn_ranks={player.id: 4.0}, espn_matched=1,
            combined_ranks={player.id: 2.5}, combined_matched=1,
        ),
    )
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "trend-session")
    response = client.get("/api/players/p1?league=88885&week=4")
    assert response.status_code == 200
    data = response.json()
    assert [row["points"] for row in data["weekly_points"]] == [5.0, 10.0, 15.0, 20.0]
    assert data["season_summary"] == {
        "ytd": 50.0, "average": 12.5, "recent_average": 15.0, "high": 20.0, "games": 4,
    }
    assert data["trend"]["direction"] == "up" and data["trend"]["delta"] == 10.0
    assert data["ranking_preference"] == "ESPN PPR weekly consensus"
    assert data["league_rank"] == {"overall": 1, "position_rank": 1, "position": "RB"}
    assert data["primary_rank"] == {
        "rank": 4.0, "position": "RB", "label": "ESPN PPR weekly consensus",
    }


def test_player_card_excludes_upcoming_zero_and_bye_from_trend(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("88884", "0001", "Schedule League")
    current = web_app.BrowserSession("schedule-cookie", 2026, [league], "csrf")
    web_app.sessions["schedule-session"] = current
    player = MFLPlayer("p1", "Allen, Josh", "QB", "BUF")
    weekly = {3: 17.0, 4: 20.5, 5: 37.5, 6: 22.3, 7: None, 8: 0.0}

    class ScheduleCardClient:
        config = MFLConfig(2026, league.id, league.franchise_id, user_cookie="cookie")
        def __init__(self): self._players = {player.id: player}
        def players(self): return self._players
        def projected_scores(self, **kwargs): return {player.id: 24.0}
        def live_scoring(self, **kwargs):
            live_player = MFLLivePlayer(player.id, 0.0, "starter", 0)
            team = MFLLiveFranchise("0001", 0.0, False, 1, 0, 0, (live_player,))
            return MFLLiveScoring(8, (MFLLiveMatchup((team,)),))
        def player_scores(self, period, **kwargs):
            if period == "YTD": return {player.id: 188.8}
            if period == "AVG": return {player.id: 31.5}
            value = weekly[int(period)]
            return {} if value is None else {player.id: value}
        def nfl_team_kickoffs(self, **kwargs):
            future = int(time.time()) + 3600
            self.week_games = {"BUF": {"kickoff": future, "final": False}}
            return {"BUF": future, **{f"T{index}": future for index in range(24)}}
        def scoring_rules(self): return {}

    monkeypatch.setattr(web_app, "_client", lambda *args: ScheduleCardClient())
    monkeypatch.setattr(
        web_app, "_load_reference_projection_blend",
        lambda *args, **kwargs: ProjectionBlend(
            {player.id: 24.0}, {player.id: 24.0}, {}, 0,
            espn_ranks={player.id: 1.0}, espn_matched=1,
        ),
    )
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "schedule-session")

    response = client.get("/api/players/p1?league=88884&week=8")

    assert response.status_code == 200
    data = response.json()
    assert data["actual_points"] is None
    assert data["weekly_points"][-2] == {"week": 7, "points": None, "state": "no-score"}
    assert data["weekly_points"][-1] == {"week": 8, "points": None, "state": "upcoming"}
    assert data["season_summary"]["recent_average"] == pytest.approx(26.77)
    assert data["trend"]["delta"] == pytest.approx(11.15)


def test_global_player_search_suggests_players_without_loading_market(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("88886", "0001", "Search League")
    current = web_app.BrowserSession("search-cookie", 2026, [league], "csrf")
    web_app.sessions["search-session"] = current
    players = {
        "1": MFLPlayer("1", "Jahmyr Gibbs", "RB", "DET"),
        "2": MFLPlayer("2", "Gibbs, Joe", "QB", "FA"),
        "3": MFLPlayer("3", "Detroit Defense", "Def", "DET"),
        "4": MFLPlayer("4", "Gibbs Linebacker", "LB", "MIN"),
    }

    class SearchClient:
        config = MFLConfig(2026, league.id, league.franchise_id, user_cookie="search-cookie")
        def __init__(self): self._players = players
        def players(self): return self._players

    monkeypatch.setattr(web_app, "_client", lambda *args: SearchClient())
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "search-session")

    response = client.get("/api/player-search?league=88886&q=gibbs")
    assert response.status_code == 200
    assert [row["name"] for row in response.json()["suggestions"]] == [
        "Gibbs, Joe", "Jahmyr Gibbs",
    ]
    assert client.get("/api/player-search?league=88886&q=g").json() == {"suggestions": []}


def test_player_summary_returns_identity_without_heavy_card_reports(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("88887", "0001", "Fast Card League")
    current = web_app.BrowserSession("summary-cookie", 2026, [league], "csrf")
    current.watchlists[league.id] = {"p1"}
    web_app.sessions["summary-session"] = current
    player = MFLPlayer("p1", "Fast Runner", "RB", "DET", college="Alabama")

    class SummaryClient:
        config = MFLConfig(2026, league.id, league.franchise_id, user_cookie="summary-cookie")
        def __init__(self): self._players = {player.id: player}
        def players(self): return self._players
        def projected_scores(self, **kwargs): raise AssertionError("summary loaded projections")
        def player_scores(self, *args, **kwargs): raise AssertionError("summary loaded history")

    monkeypatch.setattr(web_app, "_client", lambda *args: SummaryClient())
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "summary-session")

    response = client.get("/api/player-summary/p1?league=88887&week=6")
    assert response.status_code == 200
    assert response.json()["name"] == "Fast Runner"
    assert response.json()["week"] == 6
    assert response.json()["watched"] is True


def test_projection_tracker_summary_identifies_leaders_and_weighted_rank_signal() -> None:
    report = ProjectionAccuracyReport(
        (1, 2),
        (
            AccuracyMetric("MFL", "QB", 10, 3.0, 4.0, 1.0),
            AccuracyMetric("StatHead ML · scaled", "QB", 10, 4.0, 5.0, -1.0),
            AccuracyMetric("MFL", "WR", 20, 5.0, 6.0, 0.5),
            AccuracyMetric("StatHead ML · scaled", "WR", 20, 4.0, 5.0, -0.5),
        ),
        (RankMetric("QB", 10, 60.0), RankMetric("WR", 20, 75.0)),
        (),
    )
    tracker = web_app._projection_tracker_summary(report)
    assert tracker["leader"]["source"] == "StatHead ML · scaled"
    assert tracker["leader"]["mae"] == 4.0
    assert tracker["espn_hit_rate"] == 70.0
    assert {row["position"]: row["leader"] for row in tracker["positions"]} == {
        "QB": "MFL", "WR": "StatHead ML · scaled",
    }


def test_adaptive_ranking_choices_use_tracked_results_and_keep_sources_separate() -> None:
    players = {
        "a": MFLPlayer("a", "Alpha", "WR", "DET"),
        "b": MFLPlayer("b", "Beta", "WR", "GB"),
        "c": MFLPlayer("c", "Gamma", "WR", "MIN"),
    }
    blend = ProjectionBlend(
        scores={"a": 20.0, "b": 15.0, "c": 10.0},
        mfl_scores={"a": 20.0, "b": 15.0, "c": 10.0},
        ml_scores={"a": 9.0, "b": 12.0, "c": 18.0},
        ml_matched=3,
        espn_ranks={"a": 2.0, "b": 1.0, "c": 3.0},
        espn_source="ESPN weekly consensus (PPR)",
        fantasypros_ranks={"a": 1.0, "b": 3.0, "c": 2.0},
        cbs_ranks={"a": 3.0, "b": 1.0, "c": 2.0},
        combined_ranks={"a": 2.0, "b": 2.0, "c": 2.0},
    )
    report = ProjectionAccuracyReport(
        (1,),
        (
            AccuracyMetric("MFL", "WR", 8, 5.0, 6.0, 0.0),
            AccuracyMetric("StatHead ML · scaled", "WR", 8, 2.0, 3.0, 0.0),
        ),
        (
            RankMetric("WR", 8, 90.0, "FantasyPros"),
            RankMetric("WR", 8, 80.0, "ESPN PPR"),
            RankMetric("WR", 8, 70.0, "CBS"),
            RankMetric("WR", 8, 60.0, "Combined"),
        ),
        (),
    )
    current = web_app.BrowserSession("rank-cookie", 2026, [], "csrf")

    current.ranking_preference = "best-projection"
    ranks, label = web_app._primary_projection_ranks(current, players, blend, report)
    assert ranks == {"c": 1.0, "b": 2.0, "a": 3.0}
    assert label.endswith("StatHead ML")

    current.ranking_preference = "best-ranker"
    ranks, label = web_app._primary_projection_ranks(current, players, blend, report)
    assert ranks == blend.fantasypros_ranks
    assert label.endswith("FantasyPros")

    current.ranking_preference = "top-consensus"
    ranks, label = web_app._primary_projection_ranks(current, players, blend, report)
    assert ranks == {"a": 2.0, "b": 1.7, "c": 2.3}
    assert "FantasyPros + ESPN PPR + CBS" in label


def test_player_market_loader_merges_all_rosters_and_free_agents(monkeypatch) -> None:
    players = {
        "mine": MFLPlayer("mine", "My Player", "WR", "DET"),
        "free": MFLPlayer("free", "Free Player", "RB", "GB"),
        "def": MFLPlayer("def", "Detroit Defense", "Def", "DET"),
        "other": MFLPlayer("other", "Other Player", "QB", "MIN"),
        "idp": MFLPlayer("idp", "Defensive Back", "DB", "NYG"),
    }

    class BoardClient:
        config = MFLConfig(2026, "11111", "0001", user_cookie="test")
        session = None
        def __init__(self): self._players = dict(players)

        def roster_ids(self): return {"mine"}
        def free_agents(self): return {"free": MFLAvailability("free"), "def": MFLAvailability("def"), "idp": MFLAvailability("idp")}
        def trade_rosters(self): return {"0001": {"mine"}, "0002": {"other"}}
        def league_details(self): return MFLLeagueDetails((), {
            "0001": MFLFranchise("0001", "My Team"),
            "0002": MFLFranchise("0002", "Other Team"),
        })
        def players(self): return dict(self._players)
        def current_week(self): return 1
        def nfl_team_kickoffs(self, *, week): return {}
        def projected_scores(self, **kwargs): return {key: 10.0 for key in self._players}

    monkeypatch.setattr(
        web_app,
        "projection_blend",
        lambda player_list, **kwargs: ProjectionBlend(kwargs["mfl_scores"], kwargs["mfl_scores"], {}, 0),
    )
    week, roster, board, _, _ = web_app._load_player_board(BoardClient())
    rows = {item.player.id: item for item in board}
    assert week == 1
    assert [player.id for player in roster] == ["mine"]
    assert set(rows) == {"mine", "free", "def", "other"}
    assert rows["other"].fantasy_team_name == "Other Team"
    assert rows["def"].is_claimable is True


def test_player_market_pool_only_skips_slow_enrichment_reads(monkeypatch) -> None:
    player = MFLPlayer("free", "Free Player", "RB", "DET")
    calls = {"week": 0, "schedule": 0, "projections": 0, "reference": 0, "scores": 0}

    class PoolClient:
        config = MFLConfig(2026, "11111", "0001", user_cookie="test")
        session = None

        def roster_ids(self): return set()
        def free_agents(self): return {player.id: MFLAvailability(player.id)}
        def trade_rosters(self): return {"0001": set()}
        def league_details(self):
            return MFLLeagueDetails((), {"0001": MFLFranchise("0001", "My Team")})
        def players(self): return {player.id: player}
        def current_week(self):
            calls["week"] += 1
            return 2
        def nfl_team_kickoffs(self, *, week):
            calls["schedule"] += 1
            return {}
        def projected_scores(self, **kwargs):
            calls["projections"] += 1
            return {player.id: 10.0}

    monkeypatch.setattr(
        web_app,
        "_load_reference_projection_blend",
        lambda *args, **kwargs: calls.__setitem__("reference", calls["reference"] + 1),
    )
    monkeypatch.setattr(
        web_app,
        "_load_player_score_summaries",
        lambda *args, **kwargs: calls.__setitem__("scores", calls["scores"] + 1),
    )

    week, _, board, blend, locked = web_app._load_player_board(PoolClient(), pool_only=True)

    assert week is None
    assert [item.player.id for item in board] == ["free"]
    assert blend.scores == {}
    assert locked == set()
    assert calls == {"week": 0, "schedule": 0, "projections": 0, "reference": 0, "scores": 0}


def test_player_market_verification_loads_locks_before_projection_data(monkeypatch) -> None:
    player = MFLPlayer("free", "Free Player", "RB", "DET")
    calls = {"week": 0, "schedule": 0, "projections": 0, "reference": 0, "scores": 0}

    class VerificationClient:
        config = MFLConfig(2026, "11111", "0001", user_cookie="test")
        session = None
        week_games = {}

        def roster_ids(self): return set()
        def free_agents(self): return {player.id: MFLAvailability(player.id)}
        def trade_rosters(self): return {"0001": set()}
        def league_details(self):
            return MFLLeagueDetails((), {"0001": MFLFranchise("0001", "My Team")})
        def players(self): return {player.id: player}
        def current_week(self):
            calls["week"] += 1
            return 2
        def nfl_team_kickoffs(self, *, week):
            calls["schedule"] += 1
            return {"DET": 4_000_000_000}
        def projected_scores(self, **kwargs):
            calls["projections"] += 1
            return {player.id: 10.0}

    monkeypatch.setattr(
        web_app,
        "_load_reference_projection_blend",
        lambda *args, **kwargs: calls.__setitem__("reference", calls["reference"] + 1),
    )
    monkeypatch.setattr(
        web_app,
        "_load_player_score_summaries",
        lambda *args, **kwargs: calls.__setitem__("scores", calls["scores"] + 1),
    )

    week, _, board, blend, locked = web_app._load_player_board(
        VerificationClient(),
        include_reference=False,
        include_score_context=False,
        include_projections=False,
    )

    assert week == 2
    assert [item.player.id for item in board] == ["free"]
    assert blend.scores == {}
    assert locked == set()
    assert calls == {"week": 1, "schedule": 1, "projections": 0, "reference": 0, "scores": 0}


def test_player_market_uses_private_snapshot_without_waiting_for_mfl(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Fast League")
    current = web_app.BrowserSession(
        "cookie", 2026, [league], "csrf", owner_fingerprint="account:fast-owner",
    )
    web_app.sessions["snapshot-session"] = current
    roster_player = MFLPlayer("101", "My Receiver", "WR", "DET")
    free_player = MFLPlayer("202", "Cached Runner", "RB", "BUF")
    board = [PlayerRecommendation(
        free_player,
        MFLAvailability("202", status="available"),
        None,
        None,
        None,
        "Refreshing",
        "muted",
        "MFL is verifying current ownership and availability.",
    )]
    payload = web_app._player_market_snapshot_payload(3, [roster_player], board)

    class SnapshotStore:
        def load_player_market_snapshot(self, owner, **kwargs):
            assert owner == "account:fast-owner"
            assert kwargs == {"year": 2026, "league_id": "11111"}
            return {"payload": payload, "captured_at": 1_797_000_000}

    monkeypatch.setenv("WP_DATABASE_URL", "postgresql://configured")
    monkeypatch.setattr(web_app, "_persistent_store", lambda: SnapshotStore())
    monkeypatch.setattr(web_app, "_client", lambda *args: object())
    monkeypatch.setattr(
        web_app,
        "_load_player_board",
        lambda *args, **kwargs: pytest.fail("MFL should not block a cached market render"),
    )

    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "snapshot-session")
    response = client.get("/moves?league=11111")

    assert response.status_code == 200
    assert "Cached Runner" in response.text
    assert "1 cached" in response.text
    assert "browse-only while MFL verifies" in response.text
    add_control = response.text.split('value="202"', 1)[1].split(">", 1)[0]
    assert "disabled" in add_control
    assert "revision=" + web_app._player_market_snapshot_revision(payload) in response.text


def test_player_market_snapshot_round_trip_keeps_only_display_state() -> None:
    roster_player = MFLPlayer("101", "My Receiver", "WR", "DET", espn_id="999")
    target = PlayerRecommendation(
        MFLPlayer("202", "Waiver Runner", "RB", "BUF"),
        MFLAvailability("202", status="waiver", locked=True),
        12.5,
        3.0,
        roster_player,
        "Waiver target",
        "good",
        "Projection detail",
    )
    payload = web_app._player_market_snapshot_payload(4, [roster_player], [target])

    parsed = web_app._deserialize_player_market_snapshot(payload)

    assert parsed is not None
    week, roster, board = parsed
    assert week == 4
    assert [player.id for player in roster] == ["101"]
    assert board[0].player.id == "202"
    assert board[0].market_status == "locked"
    assert board[0].projection is None
    assert "projection" not in payload["players"][0]
    assert "reason" not in payload["players"][0]


def test_persistent_report_codecs_restore_domain_shapes() -> None:
    details = MFLLeagueDetails(
        (("01", "North"),),
        {"0001": MFLFranchise("0001", "One", "01", faab_balance=87.0, waiver_order=2)},
        name="League", history_years=(2025,),
        standings_sort=("PCT", "PTS"),
        history_leagues=(MFLHistoricalLeague(2025, "54321", "https://www1.myfantasyleague.com"),),
    )
    schedule = (MFLFantasyGame(3, ("0001", "0002"), (101.5, 99.0)),)
    settings = MFLLineupSettings(2, (MFLLineupRule("QB", 1, 1), MFLLineupRule("RB", 1, 2)))
    standings = [
        {"id": "0001", "h2hw": "1", "h2hl": "0", "h2ht": "0", "pf": "101.5"},
        {"id": "0002", "h2hw": "0", "h2hl": "1", "h2ht": "0", "pf": "99.0"},
    ]
    intelligence = web_app._build_league_intelligence_snapshot(
        details, standings, schedule, 4,
    )
    values = {
        "details": details,
        "schedule": schedule,
        "lineup-settings": settings,
        "league-rosters": {"0001": {"101", "102"}},
        "standings": [{"id": "0001", "h2hw": "2"}],
        "franchise-names": {"0001": "One"},
        "projections:3": {"101": 14.25},
        "player-scores:ytd": {"101": 42.5},
        "players": {"101": MFLPlayer("101", "Player One", "RB", "DET", "999")},
        "nfl-schedule:3": (
            {"DET": 1_800_000_000},
            {"DET": {"opponent": "vs GB", "opponent_team": "GB", "kickoff": 1_800_000_000, "final": False}},
        ),
        "reference-projections:3:combined": ProjectionBlend(
            scores={"101": 12.5}, mfl_scores={"101": 11.0}, ml_scores={"101": 13.0},
            ml_matched=1, combined_ranks={"101": 2.0}, combined_matched=1,
            combined_source="Combined positional consensus",
        ),
        "league-intelligence:test-fingerprint": intelligence,
        "matchup-history:3:0001-0002": {
            "events": [{
                "observed_at": 1_800_000_000.0,
                "time": "Thu 1:00 PM",
                "title": "Two initial lineup observed",
                "detail": "1 starters · Player Two",
                "tone": "lineup-baseline",
                "kind": "lineup",
                "team_id": "0002",
            }],
            "probability": [{
                "observed_at": 1_800_000_000.0,
                "time": "Thu 1:00 PM",
                "left": 55.25,
                "right": 44.75,
                "progress": 0.0,
            }],
            "lineup_snapshot": {
                "team_id": "0002",
                "team_name": "Two",
                "starters": {"202": "Player Two"},
                "observed_at": 1_800_000_000.0,
            },
            "lineup_history": {
                "0002": {
                    "team_id": "0002",
                    "team_name": "Two",
                    "initial_starters": {"202": "Player Two"},
                    "current_starters": {"202": "Player Two"},
                    "initial_observed_at": 1_800_000_000.0,
                    "observed_at": 1_800_000_000.0,
                    "changes": 0,
                },
            },
            "snapshot": {
                "observed_at": 1_800_000_000.0,
                "teams": [{
                    "id": "0002",
                    "name": "Two",
                    "score": 9.5,
                    "players": {
                        "202": {"name": "Player Two", "score": 9.5, "starter": True},
                    },
                }],
            },
        },
    }

    restored = {
        label: web_app._deserialize_report_snapshot(
            label, json.loads(json.dumps(web_app._serialize_report_snapshot(label, value))),
        )
        for label, value in values.items()
    }

    assert restored["details"] == details
    assert restored["schedule"] == schedule
    assert restored["lineup-settings"] == settings
    assert restored["league-rosters"] == {"0001": {"101", "102"}}
    assert restored["standings"] == values["standings"]
    assert restored["projections:3"] == {"101": 14.25}
    assert restored["players"] == values["players"]
    assert restored["nfl-schedule:3"] == values["nfl-schedule:3"]
    assert restored["reference-projections:3:combined"] == values["reference-projections:3:combined"]
    assert restored["league-intelligence:test-fingerprint"] == intelligence
    assert restored["matchup-history:3:0001-0002"] == values["matchup-history:3:0001-0002"]


def test_matchup_history_tracks_opponent_lineup_and_saves_only_real_changes(monkeypatch) -> None:
    league = MFLLeague("11111", "0001", "One")
    current = web_app.BrowserSession(
        "cookie", 2026, [league], "csrf", owner_fingerprint="account:history-owner",
    )
    own = web_app.LiveTeamView(
        "0001", "My Team", 0.0, False, 1, 0,
        (web_app.LivePlayerView(MFLPlayer("101", "Own QB", "QB"), 0.0, "starter", 3600, 20.0),),
    )
    opponent_initial = web_app.LiveTeamView(
        "0002", "Opponent", 0.0, True, 1, 0,
        (
            web_app.LivePlayerView(MFLPlayer("201", "First QB", "QB"), 0.0, "starter", 3600, 18.0),
            web_app.LivePlayerView(MFLPlayer("202", "Second QB", "QB"), 0.0, "bench", 3600, 22.0),
        ),
    )
    saves = []
    monkeypatch.setattr(web_app, "_load_database_report_snapshot", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        web_app, "_save_database_report_snapshot",
        lambda *args, **kwargs: saves.append((args, kwargs)),
    )
    observed_times = iter((1_800_000_000.0, 1_800_000_060.0, 1_800_000_120.0))
    monkeypatch.setattr(web_app.time, "time", lambda: next(observed_times))

    first = web_app._observe_gameday_timeline(
        current, league, 3, web_app.HeadToHeadView((own, opponent_initial), 3, 3),
    )
    unchanged = web_app._observe_gameday_timeline(
        current, league, 3, web_app.HeadToHeadView((own, opponent_initial), 3, 3),
    )
    opponent_changed = web_app.LiveTeamView(
        "0002", "Opponent", 0.0, True, 1, 0,
        (
            web_app.LivePlayerView(MFLPlayer("201", "First QB", "QB"), 0.0, "bench", 3600, 18.0),
            web_app.LivePlayerView(MFLPlayer("202", "Second QB", "QB"), 0.0, "starter", 3600, 22.0),
        ),
    )
    changed = web_app._observe_gameday_timeline(
        current, league, 3, web_app.HeadToHeadView((own, opponent_changed), 3, 3),
    )

    assert first["opponent_name"] == "Opponent"
    assert first["lineup_observations"] == 1
    assert first["probability"][0]["progress"] == 0.0
    assert unchanged["lineup_observations"] == 1
    assert changed["lineup_observations"] == 2
    assert changed["end_label"] == "LATEST"
    assert "Started Second QB" in changed["events"][0]["detail"]
    assert "Benched First QB" in changed["events"][0]["detail"]
    assert changed["what_ifs"][0]["verdict"] == "No scoring difference yet"
    assert len(saves) == 2


def test_league_intelligence_fingerprint_changes_with_authoritative_inputs() -> None:
    details = MFLLeagueDetails(
        (("01", "North"),),
        {
            "0001": MFLFranchise("0001", "One", "01"),
            "0002": MFLFranchise("0002", "Two", "01"),
        },
    )
    standings = [
        {"id": "0001", "h2hw": "1", "h2hl": "0", "pf": "101.5"},
        {"id": "0002", "h2hw": "0", "h2hl": "1", "pf": "99.0"},
    ]
    first_schedule = (MFLFantasyGame(1, ("0001", "0002"), (101.5, 99.0)),)
    corrected_schedule = (MFLFantasyGame(1, ("0001", "0002"), (100.5, 100.0)),)

    first = web_app._league_intelligence_cache_key(details, standings, first_schedule, 2)

    assert first == web_app._league_intelligence_cache_key(
        details, standings, first_schedule, 2,
    )
    assert first != web_app._league_intelligence_cache_key(
        details, standings, corrected_schedule, 2,
    )
    assert first != web_app._league_intelligence_cache_key(
        details, standings, first_schedule, 3,
    )


def test_league_intelligence_snapshot_restores_before_recomputation(monkeypatch) -> None:
    current = web_app.BrowserSession(
        "cookie", 2026, [MFLLeague("11111", "0001", "One")], "csrf",
        owner_fingerprint="account:intelligence-owner",
    )
    details = MFLLeagueDetails(
        (("01", "North"),),
        {
            "0001": MFLFranchise("0001", "One", "01"),
            "0002": MFLFranchise("0002", "Two", "01"),
        },
    )
    standings = [
        {"id": "0001", "h2hw": "1", "h2hl": "0", "pf": "101.5"},
        {"id": "0002", "h2hw": "0", "h2hl": "1", "pf": "99.0"},
    ]
    schedule = (MFLFantasyGame(1, ("0001", "0002"), (101.5, 99.0)),)
    snapshot = web_app._build_league_intelligence_snapshot(details, standings, schedule, 2)
    label = "league-intelligence:" + web_app._league_intelligence_cache_key(
        details, standings, schedule, 2,
    )
    payload = json.loads(json.dumps(web_app._serialize_report_snapshot(label, snapshot)))

    class SnapshotStore:
        def load_league_report_snapshot(self, owner, **kwargs):
            assert owner == "account:intelligence-owner"
            assert kwargs["report_type"] == "league-intelligence"
            return {
                "payload": payload,
                "captured_at": int(time.time()) - 10,
                "expires_at": int(time.time()) + 600,
            }

    monkeypatch.setenv("WP_DATABASE_URL", "postgresql://configured")
    monkeypatch.setattr(web_app, "_persistent_store", lambda: SnapshotStore())

    restored = web_app._cached_session_read(
        current, "11111", label,
        lambda: pytest.fail("Fresh derived intelligence should not be recomputed"),
        ttl=3600, stale_ttl=86400,
    )

    assert restored == snapshot


def test_persistent_report_cache_reads_database_before_mfl(monkeypatch) -> None:
    current = web_app.BrowserSession(
        "cookie", 2026, [MFLLeague("11111", "0001", "One")], "csrf",
        owner_fingerprint="account:cache-owner",
    )
    payload = web_app._serialize_report_snapshot(
        "standings", [{"id": "0001", "h2hw": "3"}],
    )

    class SnapshotStore:
        def load_league_report_snapshot(self, owner, **kwargs):
            assert owner == "account:cache-owner"
            assert kwargs["report_type"] == "standings"
            return {
                "payload": payload,
                "captured_at": int(time.time()) - 10,
                "expires_at": int(time.time()) + 600,
            }

    monkeypatch.setenv("WP_DATABASE_URL", "postgresql://configured")
    monkeypatch.setattr(web_app, "_persistent_store", lambda: SnapshotStore())

    report = {}
    result = web_app._cached_session_read(
        current, "11111", "standings",
        lambda: pytest.fail("A fresh database snapshot should avoid an MFL read"),
        ttl=3600, stale_ttl=86400, verification=report,
    )
    assert report["state"] == "cached" and report["checked_at"] <= int(time.time()) - 10
    assert result == [{"id": "0001", "h2hw": "3"}]


def test_persistent_report_cache_saves_successful_mfl_read(monkeypatch) -> None:
    current = web_app.BrowserSession(
        "cookie", 2026, [MFLLeague("11111", "0001", "One")], "csrf",
        owner_fingerprint="account:cache-owner",
    )
    saved = []

    class SnapshotStore:
        def load_league_report_snapshot(self, owner, **kwargs):
            return None

        def save_league_report_snapshot(self, owner, **kwargs):
            saved.append((owner, kwargs))

    monkeypatch.setenv("WP_DATABASE_URL", "postgresql://configured")
    monkeypatch.setattr(web_app, "_persistent_store", lambda: SnapshotStore())

    result = web_app._cached_session_read(
        current, "11111", "standings", lambda: [{"id": "0001"}],
        ttl=3600, stale_ttl=86400,
    )

    assert result == [{"id": "0001"}]
    assert saved[0][0] == "account:cache-owner"
    assert saved[0][1]["report_type"] == "standings"
    assert saved[0][1]["ttl_seconds"] == 3600
    assert saved[0][1]["stale_seconds"] == 86400


def test_stale_persistent_report_returns_immediately_and_queues_refresh(monkeypatch) -> None:
    current = web_app.BrowserSession(
        "cookie", 2026, [MFLLeague("11111", "0001", "One")], "csrf",
        owner_fingerprint="account:cache-owner",
    )
    key = "2026:11111:report:standings"
    current.read_cache[key] = (time.monotonic() - 1, [{"id": "0001", "h2hw": "3"}])
    scheduled = []

    monkeypatch.setattr(
        web_app, "_schedule_report_refresh",
        lambda *args, **kwargs: scheduled.append((args[2], kwargs["ttl"])) or True,
    )

    restored = web_app._cached_session_read(
        current, "11111", "standings",
        lambda: pytest.fail("The page must not wait for a stale report refresh"),
        ttl=3600, stale_ttl=86400,
    )

    assert restored == [{"id": "0001", "h2hw": "3"}]
    assert scheduled == [("standings", 3600)]


def test_background_refresh_pacing_defers_bursts_without_calling_provider(monkeypatch) -> None:
    current = web_app.BrowserSession(
        "cookie", 2026, [MFLLeague("11111", "0001", "One")], "csrf",
        owner_fingerprint="account:cache-owner",
    )
    monkeypatch.setenv("WP_DATABASE_URL", "postgresql://configured")
    monkeypatch.setattr(
        web_app, "_cache_refresh_next_provider_at", time.monotonic() + 60,
    )

    deferred = web_app._schedule_report_refresh(
        current, "11111", "standings",
        lambda: pytest.fail("A paced refresh must not call MFL"),
        ttl=3600, stale_ttl=86400, shared=False,
        shared_key="", cache_key="2026:11111:report:standings",
    )

    assert deferred is True


def test_cache_telemetry_reports_hit_rate_and_latency() -> None:
    telemetry = web_app.CacheTelemetry()
    telemetry.record("memory_hit", amount=3)
    telemetry.record("database_hit")
    telemetry.record("database_lookup", elapsed_ms=12.0)
    telemetry.record("provider_read", amount=2, elapsed_ms=40.0)

    snapshot = telemetry.snapshot()

    assert snapshot["cache_hits"] == 4
    assert snapshot["requests"] == 6
    assert snapshot["hit_rate"] == 66.7
    assert snapshot["database_avg_ms"] == 12.0
    assert snapshot["provider_avg_ms"] == 20.0


def test_public_player_catalog_uses_global_database_scope(monkeypatch) -> None:
    current = web_app.BrowserSession(
        "private-cookie", 2026, [MFLLeague("11111", "0001", "One")], "csrf",
        owner_fingerprint="account:private-owner",
    )
    catalog = {"101": MFLPlayer("101", "Player One", "RB", "DET")}
    payload = web_app._serialize_report_snapshot("players", catalog)
    observed = []

    class SnapshotStore:
        def load_league_report_snapshot(self, scope, **kwargs):
            observed.append((scope, kwargs["league_id"], kwargs["report_type"]))
            return {
                "payload": payload,
                "captured_at": int(time.time()) - 10,
                "expires_at": int(time.time()) + 600,
            }

    monkeypatch.setenv("WP_DATABASE_URL", "postgresql://configured")
    monkeypatch.setattr(web_app, "_persistent_store", lambda: SnapshotStore())
    web_app.shared_read_cache.clear()

    restored = web_app._cached_session_read(
        current, "11111", "players",
        lambda: pytest.fail("The shared player catalog should come from PostgreSQL"),
        ttl=3600, stale_ttl=86400,
    )

    assert restored == catalog
    assert current.player_catalog == catalog
    assert observed == [(web_app._GLOBAL_REPORT_SCOPE, "0", "players")]


def test_public_player_catalog_process_cache_remains_account_scoped(monkeypatch) -> None:
    monkeypatch.delenv("WP_DATABASE_URL", raising=False)
    web_app.shared_read_cache.clear()
    first = web_app.BrowserSession(
        "cookie-one", 2026, [MFLLeague("11111", "0001", "One")], "csrf-one",
        owner_fingerprint="account:one",
    )
    second = web_app.BrowserSession(
        "cookie-two", 2026, [MFLLeague("22222", "0002", "Two")], "csrf-two",
        owner_fingerprint="account:two",
    )
    catalog = {"101": MFLPlayer("101", "Player One", "RB", "DET")}
    calls = []

    assert web_app._cached_session_read(
        first, "11111", "players", lambda: calls.append("provider") or catalog,
    ) == catalog
    assert web_app._cached_session_read(
        second, "22222", "players", lambda: calls.append("second-provider") or {},
    ) == {}
    assert calls == ["provider", "second-provider"]
    assert second.player_catalog == {}


def test_player_market_loader_reuses_brief_session_cache(monkeypatch) -> None:
    player = MFLPlayer("free", "Free Player", "RB", "DET")

    class CachedBoardClient:
        config = MFLConfig(2026, "11111", "0001", user_cookie="test")
        session = None

        def __init__(self):
            self._players = {player.id: player}
            self._browser_read_cache = {}
            self.roster_reads = 0

        def roster_ids(self):
            self.roster_reads += 1
            return set()

        def free_agents(self): return {player.id: MFLAvailability(player.id)}
        def trade_rosters(self): return {"0001": set()}
        def league_details(self): return MFLLeagueDetails((), {"0001": MFLFranchise("0001", "My Team")})
        def players(self): return dict(self._players)
        def current_week(self): return 1
        def nfl_team_kickoffs(self, *, week): return {}
        def projected_scores(self, **kwargs): return {player.id: 10.0}

    monkeypatch.setattr(
        web_app,
        "projection_blend",
        lambda player_list, **kwargs: ProjectionBlend(kwargs["mfl_scores"], kwargs["mfl_scores"], {}, 0),
    )
    client = CachedBoardClient()
    first = web_app._load_player_board(client)
    second = web_app._load_player_board(client)
    assert second is first
    assert client.roster_reads == 1


def test_lineup_page_shows_start_sit_recommendations(monkeypatch) -> None:
    web_app.sessions.clear()
    session_id = "lineup-session"
    league = MFLLeague("11111", "0001", "Home League")
    web_app.sessions[session_id] = web_app.BrowserSession(
        mfl_cookie="mfl-session-cookie",
        year=2026,
        leagues=[league],
        csrf_token="csrf",
    )
    player = MFLPlayer("p1", "Recommended Starter", "WR", "MIA")
    recommendation = LineupRecommendation(
        players=(
            LineupPlayerRecommendation(
                player=player,
                projection=14.2,
                injury=None,
                roster_status="NS",
                currently_starting=False,
                recommended_start=True,
                locked=False,
                action="START",
                tone="strong",
            ),
        ),
        current_starters=frozenset(),
        recommended_starters=frozenset({"p1"}),
        current_projection=0,
        recommended_projection=14.2,
        projected_gain=14.2,
        used_league_rules=True,
    )
    settings = MFLLineupSettings(1, (MFLLineupRule("WR", 1, 1),))
    monkeypatch.setattr(
        web_app,
        "_load_lineup",
        lambda client, *args, **kwargs: (
            1,
            recommendation,
            settings,
            ProjectionBlend(
                scores={"p1": 14.2},
                mfl_scores={"p1": 14.0},
                ml_scores={"p1": 14.7},
                ml_matched=1,
            ),
        ),
    )

    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)
    response = client.get("/lineup?league=11111&view=classic")

    assert response.status_code == 200
    assert "Recommended Starter" in response.text
    assert "14.2" in response.text
    assert "START" in response.text
    assert 'name="starter_ids"' in response.text
    assert 'data-roster-section="starters"' in response.text
    assert 'data-roster-section="bench"' in response.text
    assert 'data-player-card="p1"' in response.text
    assert 'id="use-recommended"' in response.text
    assert "20260915-matchup-context" in response.text
    assert "ONE-TIME QUESTION" in response.text
    assert "Yes, protect my lineup" in response.text
    assert 'action="/lineup/sync"' in response.text
    assert "Sync Week 1 with MFL" in response.text
    assert "Only this league and week" in response.text

    studio = client.get("/lineup?league=11111&week=1&view=studio")
    assert studio.status_code == 200
    default = client.get("/lineup?league=11111&week=1")
    assert 'id="studio-form"' in default.text
    assert "Classic editor" in default.text
    assert 'data-mobile-view="starters"' in default.text
    assert 'id="studio-picker"' in default.text
    assert 'data-empty-slot' in default.text
    assert 'id="studio-form"' in studio.text
    assert 'action="/lineup/preview"' in studio.text
    assert 'name="csrf_token" value="csrf"' in studio.text
    assert "Recommended Starter" in studio.text
    assert "Median" in studio.text
    assert 'data-studio-player' in studio.text
    assert '>Start</button>' in studio.text
    assert 'Choose slot' not in studio.text
    assert 'id="lineup-form"' not in studio.text
    assert 'id="studio-search"' not in studio.text
    assert client.get("/lineup?league=11111&view=unknown").status_code == 400

    from dataclasses import replace
    from bs4 import BeautifulSoup
    session = web_app.sessions[session_id]
    for view in ("studio", "classic"):
        session.pending_lineups["edit"] = web_app.LineupPreview(
            league.id, league.franchise_id, 1, (), (player,), 0, 14.2, view,
        )
        review = BeautifulSoup(client.get("/lineup/preview/edit").text, "html.parser")
        edit = review.select_one('a[href*="draft=edit"]')
        restored = BeautifulSoup(client.get(edit["href"]).text, "html.parser")
        assert restored.select_one('[name="editing_review"]')["value"] == "edit"
        if view == "studio":
            assert json.loads(restored.select_one("#studio-form")["data-draft-starters"]) == ["p1"]
        else:
            assert restored.select_one('[name="starter_ids"][checked]')["value"] == "p1"
    assert not BeautifulSoup(client.get("/lineup?league=11111&draft=gone").text, "html.parser").select_one('[name="editing_review"]')
    saved_starter = replace(recommendation.players[0], player=MFLPlayer("locked", "Saved Starter", "WR", "DET"), currently_starting=True, locked=True)
    recommendation = replace(recommendation, players=(saved_starter, *recommendation.players), current_starters=frozenset({"locked"}), current_projection=14.2)
    markup = BeautifulSoup(client.get("/lineup?league=11111&week=1").text, "html.parser")
    assert markup.select_one('[data-player-id="locked"]').has_attr("hidden")
    assert not markup.select_one('[data-player-id="p1"]').has_attr("hidden")
    form = markup.select_one('#studio-form')
    assert form["action"] == "/lineup/preview"
    assert form.select_one('input[type="hidden"][name="starter_ids"][value="locked"]')
    assert form.select_one('.studio-summary [data-studio-review]')["type"] == "submit"
    assert len(form.select('[data-studio-review]')) == 2
    assert "Your bench" in markup.get_text()
    assert not markup.select('[data-studio-filter="bench"]')

    current = web_app.sessions[session_id]
    current.emergency_lineup_prompted.add(league.id)
    current.emergency_lineup_modes[league.id] = "priority"
    current.emergency_lineup_priorities[league.id] = ("p1",)
    answered = client.get("/lineup?league=11111&view=classic")
    assert "ONE-TIME QUESTION" not in answered.text
    assert "PREGAME SAFEGUARD" in answered.text
    assert "Preferred replacement order" in answered.text
    assert 'value="p1"' in answered.text


def test_lineup_usage_reuses_catalog_without_mfl_reads(monkeypatch) -> None:
    league = MFLLeague('11111', '0001', 'League')
    current = web_app.BrowserSession('cookie', 2026, [league], 'csrf')
    player = MFLPlayer('p1', 'Receiver, Test', 'WR', 'NEP')
    current.player_catalog = {'p1': player}
    web_app.sessions['usage-test'] = current
    observed = []
    def load(players, **kwargs):
        observed.append((players, kwargs))
        return {'players': {'p1': {'metrics': [], 'appearance_weeks': [6, 8, 9]}}, 'partial': False, 'source': 'nflverse'}, []
    monkeypatch.setattr(web_app, 'player_usage_trends', load)
    monkeypatch.setattr(web_app, '_client', lambda *args: pytest.fail('Usage must not reread MFL'))
    client = TestClient(web_app.app)
    client.cookies.set('wp_session', 'usage-test')
    for score_week, points in [(6, -1), (8, 0), (9, 10)]:
        current.read_cache[f'2026:11111:report:player-scores:week-{score_week}'] = (time.monotonic() + 60, {'p1': points})
    response = client.get('/api/lineup-usage?league=11111&week=10&players=p1,unknown')
    assert response.status_code == 200
    assert response.json()['players']['p1']['recent_scoring']['average'] == 3
    assert observed == [([player], {'year': 2026, 'before_week': 10})]
    assert client.get('/api/lineup-usage?league=11111&week=1&players=p1').status_code == 200
    assert len(observed) == 1
    assert client.get('/api/lineup-usage?league=11111&week=19&players=p1').status_code == 400
    assert client.get('/api/lineup-usage?league=99999&week=10&players=p1').status_code == 404
    web_app.sessions.pop('usage-test', None)


@pytest.mark.parametrize("view", ["", "classic", "studio"])
def test_lineup_force_sync_refreshes_only_the_displayed_week(monkeypatch, view) -> None:
    web_app.sessions.clear()
    session_id = "lineup-sync-session"
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    current.selected_week = 3
    week_three_key = "2026:11111:report:live-scoring:3"
    week_four_key = "2026:11111:report:live-scoring:4"
    current.read_cache[week_three_key] = (time.monotonic() + 300, "old-week-three")
    current.read_cache[week_four_key] = (time.monotonic() + 300, "keep-week-four")
    web_app.sessions[session_id] = current
    calls = []
    refreshed = MFLLiveScoring(3, ())

    class SyncClient:
        def live_scoring(self, *, week):
            calls.append(week)
            return refreshed

    monkeypatch.setattr(web_app, "_client", lambda current, selected: SyncClient())
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)

    rejected = client.post(
        "/lineup/sync",
        data={"csrf_token": "wrong", "league": league.id, "week": "3"},
        follow_redirects=False,
    )
    assert rejected.status_code == 403
    assert calls == []

    response = client.post(
        "/lineup/sync",
        data={"csrf_token": "csrf", "league": league.id, "week": "3", "view": view},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/lineup?league=11111&week=3&synced=1" + (f"&view={view}" if view else "")
    assert calls == [3]
    assert current.read_cache[week_three_key][1] is refreshed
    assert current.read_cache[week_four_key][1] == "keep-week-four"
    assert current.selected_week == 3


def test_lineup_force_sync_respects_mfl_rate_limit_cooldown(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    current.provider_cooldowns[league.id] = time.monotonic() + 120
    web_app.sessions["lineup-sync-cooldown"] = current
    monkeypatch.setattr(
        web_app,
        "_client",
        lambda current, selected: pytest.fail("MFL must not be called during cooldown"),
    )
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "lineup-sync-cooldown")

    response = client.post(
        "/lineup/sync",
        data={"csrf_token": "csrf", "league": league.id, "week": "3"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"].startswith("/lineup?league=11111&week=3&error=")
    assert "after+a+rate+limit" in response.headers["location"]


def test_incomplete_lineup_preview_url_redirects_safely() -> None:
    web_app.sessions.clear()
    client = TestClient(web_app.app)
    assert client.get("/lineup/preview", follow_redirects=False).headers["location"] == "/"
    web_app.sessions["preview-session"] = web_app.BrowserSession(
        "cookie", 2026, [MFLLeague("11111", "0001", "League")], "csrf",
    )
    client.cookies.set("wp_session", "preview-session")
    response = client.get("/lineup/preview", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard"


def test_emergency_lineup_question_saves_once_and_moves_to_persistent_settings(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession(
        "cookie", 2026, [league], "csrf", owner_fingerprint="account:owner",
    )
    web_app.sessions["emergency-choice-session"] = current
    saved = {}

    class ChoiceStore:
        def connection_status(self): return {"schema_version": 11}
        def save_emergency_lineup_preference(self, owner, **values): saved.update(values)

    monkeypatch.setattr(web_app, "_persistent_store", lambda: ChoiceStore())
    monkeypatch.setattr(web_app, "_ensure_push_worker", lambda: None)
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "emergency-choice-session")

    response = client.post(
        "/preferences/emergency-lineup",
        data={
            "csrf_token": "csrf", "league": league.id, "week": "3",
            "decision": "yes", "replacement_mode": "projection",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert league.id in current.emergency_lineup_leagues
    assert league.id in current.emergency_lineup_prompted
    assert saved["enabled"] is True
    assert saved["prompt_answered"] is True
    assert saved["replacement_mode"] == "projection"


@pytest.mark.parametrize("view", ["studio", "classic"])
def test_lineup_loads_editor_before_optional_reports(monkeypatch, view):
    league = MFLLeague("54321", "0001", "My League")
    current = web_app.BrowserSession(f"lineup-{view}", 2026, [league], "csrf")
    monkeypatch.setattr(web_app, "sessions", {"fast": current})
    reads = []
    current.read_cache["2026:mfl-global:report:players"] = (
        time.monotonic() + 60, {"p": MFLPlayer("p", "Test Player", "WR", "DET")},
    )

    class Client:
        config = MFLConfig(2026, league.id, league.franchise_id)
        _players = None
        session = None
        def players(self): pytest.fail("The public catalog is already cached")
        def current_week(self): return 10
        def named_players(self, ids): return [self._players[i] for i in ids]
        def lineup_settings(self): return MFLLineupSettings(1, (MFLLineupRule("WR", 1, 1),))
        def live_scoring(self, *, week):
            reads.append("live")
            return MFLLiveScoring(week, (MFLLiveMatchup((MFLLiveFranchise(
                "0001", 0, True, 1, 0, 3600, (MFLLivePlayer("p", 0, "starter", 3600),),
            ),)),))
        def nfl_team_kickoffs(self, *, week):
            self.week_games = {"DET": {"opponent": "vs BUF", "kickoff": 9999999999}}
            return {"DET": 9999999999}
        def projected_scores(self, *, week): return {"p": 18.5}
        def injuries(self, *, week): return {}
        def points_allowed(self):
            reads.append("strength")
            return {"BUF": {"WR+TE": 50}, "CHI": {"WR+TE": 10}}
        def player_scores(self, *, period):
            reads.append(period)
            return {"p": {"YTD": 100, "AVG": 11}.get(period, period), "other": 42}

    def references(players, **kwargs):
        reads.append("references")
        assert [p.id for p in players] == ["p"]
        assert not kwargs.get("include_cbs") and not kwargs.get("include_fantasypros")
        return ProjectionBlend({}, {}, {"p": 13.0}, 1, espn_ranks={"p": 5})

    monkeypatch.setattr(web_app, "_client", lambda *args: Client())
    monkeypatch.setattr(web_app, "projection_blend", references)
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "fast")
    url = f"/api/lineup-context?league=54321&week=10&view={view}"
    assert client.get(url).status_code == 404
    page = client.get(f"/lineup?league=54321&view={view}")
    assert page.status_code == 200 and 'data-projection="18.5"' in page.text
    assert 'data-current="true"' in page.text and '/static/lineup-context.js?' in page.text
    assert reads == ["live"]
    assert client.get(url.replace("week=10", "week=9")).status_code == 404
    assert client.get(url.replace("54321", "99999")).status_code == 404
    data = client.get(url).json()
    assert set(data["players"]) == {"p"} and data["median_window"] == 5
    stats = data["players"]["p"]
    assert stats["median"] == 7 and stats["strength"]["opponent"] == "BUF"
    expected = ["live", "strength"]
    if view == "classic":
        assert (stats["ytd"], stats["avg"], stats["espn"], stats["ml"]) == (100, 11, 5, 13)
        expected.extend(["YTD", "AVG"])
    expected.extend([5, 6, 7, 8, 9])
    if view == "classic":
        expected.append("references")
    assert client.get(url).json() == data
    assert reads == expected


def test_lineup_global_reads_are_shared_across_leagues(monkeypatch) -> None:
    current = web_app.BrowserSession(
        "cookie", 2026,
        [MFLLeague("11111", "0001", "One"), MFLLeague("22222", "0002", "Two")],
        "csrf",
    )
    reads = {"week": 0, "schedule": 0, "injuries": 0, "live": 0, "roster": 0, "status": 0}

    class LineupClient:
        def __init__(self, league_id, franchise_id):
            self.config = MFLConfig(2026, league_id, franchise_id, user_cookie="cookie")
            self.session = None
            self.lineup_visible = True
            self.lineup_scores = {}

        def current_week(self): reads["week"] += 1; return 2
        def roster_ids(self): reads["roster"] += 1; return {f"p-{self.config.league_id}"}
        def named_players(self, ids): return [MFLPlayer(next(iter(ids)), "Player", "WR", "DET")]
        def lineup_settings(self): return MFLLineupSettings(1, (MFLLineupRule("WR", 1, 1),))
        def player_roster_statuses(self, ids, *, week): reads["status"] += 1; return {next(iter(ids)): "S"}
        def nfl_team_kickoffs(self, *, week):
            reads["schedule"] += 1
            self.week_games = {"DET": {"opponent": "vs BUF", "kickoff": 9999999999}}
            return {"DET": 9999999999}
        def live_scoring(self, *, week):
            reads["live"] += 1
            player_id = f"p-{self.config.league_id}"
            return MFLLiveScoring(week, (MFLLiveMatchup((MFLLiveFranchise(
                self.config.franchise_id, 0, True, 1, 0, 3600,
                (MFLLivePlayer(player_id, 0, "starter", 3600),),
            ),)),))
        def projected_scores(self, **kwargs): return {}
        def injuries(self, **kwargs): reads["injuries"] += 1; return {}

    monkeypatch.setattr(
        web_app, "projection_blend",
        lambda players, **kwargs: ProjectionBlend({}, {}, {}, 0),
    )
    first = LineupClient("11111", "0001")
    second = LineupClient("22222", "0002")
    web_app._load_lineup(first, current=current)
    web_app._load_lineup(second, current=current)
    assert reads == {
        "week": 1, "schedule": 1, "injuries": 1,
        "live": 2, "roster": 0, "status": 0,
    }
    assert second.week_games == first.week_games


def test_client_uses_the_league_specific_mfl_host() -> None:
    league = MFLLeague(
        "11111", "0001", "Home League",
        "https://www42.myfantasyleague.com/2026/home/11111",
    )
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    assert web_app._client(current, league).config.base_url == "https://www42.myfantasyleague.com"


def test_uncertain_lineup_write_is_verified_by_readback(monkeypatch) -> None:
    web_app.sessions.clear()
    session_id = "lineup-submit-session"
    league = MFLLeague("11111", "0001", "Home League")
    starter = MFLPlayer("p1", "Starter", "WR", "DET")
    bench = MFLPlayer("p2", "Bench", "WR", "GB")
    preview = web_app.LineupPreview(
        league_id=league.id,
        franchise_id=league.franchise_id,
        week=1,
        current_starters=(bench,),
        starters=(starter,),
        current_projection=8.0,
        projected_total=12.0,
    )
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    current.pending_lineups["pending"] = preview
    live_cache_key = "2026:11111:report:live-scoring:1"
    current.read_cache[live_cache_key] = (9999999999, "old lineup")
    web_app.sessions[session_id] = current

    class UncertainLineupClient:
        def __init__(self):
            self.status_reads = 0
            self.submit_calls = 0
            self._players = {"p1": starter, "p2": bench}

        def roster_ids(self): return {"p1", "p2"}
        def named_players(self, ids): return [player for player in (starter, bench) if player.id in ids]
        def player_roster_statuses(self, ids, *, week, fallback_player_ids=None):
            self.status_reads += 1
            return {"p1": "NS", "p2": "S"} if self.status_reads == 1 else {"p1": "S", "p2": "NS"}
        def lineup_settings(self): return MFLLineupSettings(1, (MFLLineupRule("WR", 1, 1),))
        def nfl_team_kickoffs(self, *, week): return {}
        def submit_lineup(self, **kwargs):
            self.submit_calls += 1
            raise MFLWriteUncertainError("unreadable receipt")

    fake = UncertainLineupClient()
    monkeypatch.setattr(web_app, "_client", lambda current, selected: fake)
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)
    response = client.post(
        "/lineup/submit/pending",
        data={"csrf_token": "csrf"},
    )
    assert response.status_code == 200
    assert "starters were verified after submission" in response.text
    assert fake.status_reads == 2
    assert fake.submit_calls == 1
    assert live_cache_key not in current.read_cache


def test_lineup_submit_get_redirects_without_mutating_state() -> None:
    web_app.sessions.clear()
    session_id = "lineup-submit-get-session"
    league = MFLLeague("11111", "0001", "Home League")
    player = MFLPlayer("p1", "Starter", "WR", "DET")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    current.pending_lineups["pending"] = web_app.LineupPreview(
        league.id, league.franchise_id, 1, (), (player,), 0, 10,
    )
    web_app.sessions[session_id] = current
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)
    response = client.get("/lineup/submit/pending", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/lineup/preview/pending"
    assert "pending" in current.pending_lineups
    expired = client.get("/lineup/submit/expired", follow_redirects=False)
    assert expired.status_code == 303
    assert expired.headers["location"] == "/dashboard"


def test_league_hq_renders_intelligence_and_tracks_session_side_bets(monkeypatch) -> None:
    web_app.sessions.clear()
    session_id = "league-session"
    league = MFLLeague("11111", "0001", "Home League")
    web_app.sessions[session_id] = web_app.BrowserSession(
        mfl_cookie="mfl-session-cookie", year=2026, leagues=[league], csrf_token="csrf",
    )
    teams = {
        "0001": MFLFranchise("0001", "Alpha", faab_balance=70, waiver_order=2),
        "0002": MFLFranchise("0002", "Bravo", faab_balance=50, waiver_order=1),
    }
    games = (MFLFantasyGame(1, ("0001", "0002"), (120.0, 100.0)),)
    names = {key: team.name for key, team in teams.items()}
    rankings = build_power_rankings(games, names, current_week=2)
    activity = (MFLTransaction("t1", "WAIVER", 100, ("0001",), ("p1",), ("p2",), bid=3),)
    bracket_item = {
        "game": MFLFantasyGame(15, ("0001", "0002"), (None, None)),
        "probability": (60, 40), "seeds": (1, 8),
    }
    hq = {
        "details": MFLLeagueDetails((), teams, name="Test HQ", end_week=17),
        "teams": teams, "names": names, "current_week": 2,
        "standings": [{"id":"0001","h2hw":"1","h2hl":"0","h2ht":"0","pf":"120","pa":"100"}],
        "groups": [{"id":"","name":"League standings","rows":[{"id":"0001","h2hw":"1","h2hl":"0","h2ht":"0","pf":"120","pa":"100"}]}],
        "schedule": games, "activity": activity,
        "message_threads": (MFLMessageThread("thread-1", "Trash talk", "0002", timestamp=100, replies=2),),
        "chat_messages": (MFLChatMessage("chat-1", "Good luck", "0002", 100),),
        "last_results_week": 1,
        "last_week_results": [{"week": 1, "teams": (
            {"id": "0001", "name": "Alpha", "logo_url": "", "score": 120.0, "winner": True},
            {"id": "0002", "name": "Bravo", "logo_url": "", "score": 100.0, "winner": False},
        )}],
        "catalog": {"p1": MFLPlayer("p1", "Pickup", "WR", "DET"), "p2": MFLPlayer("p2", "Drop", "RB", "GB")},
        "rankings": rankings, "rank_by_team": {row.franchise_id: row for row in rankings},
        "recap": build_recap(games, names, current_week=2), "trends": waiver_trends(activity),
        "playoff_games": [bracket_item],
        "playoff_rounds": [
            {"name": "Quarterfinals", "games": [bracket_item]},
            {"name": "Semifinals", "games": [{**bracket_item, "projected_advancement": True}]},
            {"name": "Championship", "games": [{**bracket_item, "projected_advancement": True}]},
        ],
        "errors": {},
    }
    monkeypatch.setattr(web_app, "_league_hq", lambda current, selected, **kwargs: dict(hq))
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)
    response = client.get("/league?league=11111")
    assert response.status_code == 200
    assert "Power rankings &amp; luck index" in response.text
    assert "Waiver wire intelligence" not in response.text
    assert "/static/league.css?v=20261208-compact-standings2" in response.text
    assert "What if the initial lineup stayed unchanged?" in response.text
    assert "/static/interface.js?v=20261214-compact-header" in response.text
    assert 'class="bracket-round bracket-round-3"' in response.text
    assert 'view=overview#standings' in response.text
    assert response.text.index('id="standings"') < response.text.index('id="playoffs"')
    assert 'aria-label="Playoff rounds"' in response.text
    for number in range(1, 4):
        assert f'data-round="{number}"' in response.text
    assert "Championship" in response.text
    assert "Projected advancement" in response.text
    assert "Week 1 results" in response.text
    assert "120.00" in response.text
    activity_page = client.get("/league?league=11111&view=activity")
    assert "Waiver wire intelligence" in activity_page.text and "Pickup" in activity_page.text
    assert '<details class="activity-entry">' in activity_page.text
    assert "WR · DET" in activity_page.text and "Winning FAAB bid" in activity_page.text
    assert "$3" in activity_page.text and "MFL reference" in activity_page.text
    assert 'data-equal-scroll-cards' in activity_page.text
    community = client.get("/league?league=11111&view=community")
    assert "Side-bet tracker" in community.text and "Message board" in community.text
    assert "Trash talk" in community.text and "Good luck" not in community.text
    assert "/league/message-thread/thread-1?league=11111" in community.text
    assert 'action="/league/social/preview"' in community.text
    chat = client.get("/league?league=11111&view=community&channel=chat")
    assert "League chat" in chat.text and "Good luck" in chat.text
    response = client.post("/league/side-bets", data={
        "league":"11111", "csrf_token":"csrf", "title":"QB duel",
        "participants":"A vs B", "stake":"pizza",
    }, follow_redirects=False)
    assert response.status_code == 303
    assert web_app.sessions[session_id].side_bets["11111"][0].title == "QB duel"
    profile = client.get("/manager/0001?league=11111")
    assert profile.status_code == 200
    assert "FRANCHISE PROFILE" in profile.text
    assert "Alpha" in profile.text
    assert "without inventing results" in profile.text
    assert '/rosters?league=11111&amp;team=0001#roster-0001' in profile.text


def test_social_posts_require_review_csrf_and_only_send_once(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    current.read_cache["2026:11111:report:message-board"] = (9999999999, "old")
    web_app.sessions["social"] = current
    writes = []

    class SocialClient:
        def post_message_board(self, **kwargs): writes.append(("board", kwargs))
        def post_chat(self, **kwargs): writes.append(("chat", kwargs))
        def league_details(self):
            return MFLLeagueDetails((), {"0001": MFLFranchise("0001", "Alpha"), "0002": MFLFranchise("0002", "Bravo")})

    monkeypatch.setattr(web_app, "_client", lambda *args: SocialClient())
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", "social")
    preview = client.post("/league/social/preview", data={
        "league":"11111", "kind":"board-thread", "subject":"Week 3",
        "body":"<script>alert(1)</script>", "csrf_token":"csrf",
    }, follow_redirects=False)
    assert preview.status_code == 303 and not writes
    review_url = preview.headers["location"]
    review = client.get(review_url)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in review.text
    assert client.get(review_url.replace("review", "send"), follow_redirects=False).status_code == 303
    assert not writes
    pending_id = review_url.rsplit("/", 1)[1]
    assert client.post(f"/league/social/send/{pending_id}", data={"csrf_token":"bad"}).status_code == 403
    sent = client.post(f"/league/social/send/{pending_id}", data={"csrf_token":"csrf"})
    assert "MFL accepted the message" in sent.text
    assert writes == [("board", {"subject":"Week 3", "body":"<script>alert(1)</script>", "thread_id":""})]
    assert client.post(f"/league/social/send/{pending_id}", data={"csrf_token":"csrf"}).status_code == 404
    assert len(writes) == 1
    assert not any("message-board" in key for key in current.read_cache)

    private = client.post("/league/social/preview", data={
        "league":"11111", "kind":"chat", "body":"private note",
        "to_franchise_id":"2", "csrf_token":"csrf",
    }, follow_redirects=False)
    chat_id = private.headers["location"].rsplit("/", 1)[1]
    client.post(f"/league/social/send/{chat_id}", data={"csrf_token":"csrf"})
    assert writes[-1] == ("chat", {"body":"private note", "to_franchise_id":"0002"})
    assert client.post("/league/social/preview", data={
        "league":"11111", "kind":"chat", "body":"x", "to_franchise_id":"9999", "csrf_token":"csrf",
    }).status_code == 400


def test_uncertain_chat_post_cannot_be_retried(monkeypatch) -> None:
    web_app.sessions.clear()
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    web_app.sessions["social-uncertain"] = current
    attempts = []
    class Client:
        def post_chat(self, **kwargs):
            attempts.append(kwargs)
            raise MFLWriteUncertainError("Synthetic uncertain chat")
    monkeypatch.setattr(web_app, "_client", lambda *args: Client())
    client = TestClient(web_app.app); client.cookies.set("wp_session", "social-uncertain")
    preview = client.post("/league/social/preview", data={
        "league":"11111", "kind":"chat", "body":"one message", "csrf_token":"csrf",
    }, follow_redirects=False)
    pending_id = preview.headers["location"].rsplit("/", 1)[1]
    first = client.post(f"/league/social/send/{pending_id}", data={"csrf_token":"csrf"})
    assert "Do not submit again" in first.text
    assert client.post(f"/league/social/send/{pending_id}", data={"csrf_token":"csrf"}).status_code == 404
    assert attempts == [{"body":"one message", "to_franchise_id":""}]


def test_local_playoff_projection_builds_full_three_round_bracket(monkeypatch) -> None:
    league = MFLLeague("11111", "0001", "League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    teams = {
        f"{index:04d}": MFLFranchise(
            f"{index:04d}", f"Team {index}", f"0{((index - 1) % 3) + 1}",
        )
        for index in range(1, 9)
    }
    standings = [
        {"id": team_id, "h2hw": str(9 - index), "h2hl": str(index - 1),
         "h2ht": "0", "pf": str(1000 - index * 10), "pa": "800"}
        for index, team_id in enumerate(teams, 1)
    ]

    class BracketClient:
        config = MFLConfig(2026, league.id, league.franchise_id, user_cookie="cookie")
        _players = {}
        def league_details(self):
            return MFLLeagueDetails(
                (("01", "One"), ("02", "Two"), ("03", "Three")), teams,
                last_regular_season_week=14,
            )
        def current_week(self): return 2
        def league_standings(self): return standings
        def fantasy_schedule(self):
            return (MFLFantasyGame(1, tuple(teams), tuple(120 - index for index in range(8))),)
        def transactions(self, **kwargs): return ()
        def message_board(self, **kwargs): return ()
        def league_chat(self, **kwargs):
            return (
                MFLChatMessage("public", "League-wide", "0002", 3),
                MFLChatMessage("private-other", "Not for this owner", "0002", 2, "0003"),
                MFLChatMessage("private-own", "Sent by this owner", "0001", 1, "0003"),
            )
        def players(self): return {}

    monkeypatch.setattr(web_app, "_client", lambda *args: BracketClient())
    hq = web_app._league_hq(current, league, view="community", channel="chat")
    assert [len(round_.games) for round_ in hq["playoff_rounds"]] == [4, 2, 1]
    assert [round_.name for round_ in hq["playoff_rounds"]] == [
        "Quarterfinals", "Semifinals", "Championship",
    ]
    assert [item.id for item in hq["chat_messages"]] == ["public", "private-own"]
    original_threads = hq["message_threads"]
    hq["message_threads"] = ({"author": "display-only row"},)
    cached_hq = web_app._league_hq(current, league, view="community", channel="chat")
    assert cached_hq["message_threads"] == original_threads
    assert cached_hq is not hq


def test_league_hq_refreshes_results_when_mfl_week_advances(monkeypatch) -> None:
    league = MFLLeague("rollover", "0001", "Rollover League")
    current = web_app.BrowserSession("rollover-cookie", 2026, [league], "csrf")
    teams = {
        "0001": MFLFranchise("0001", "Alpha"),
        "0002": MFLFranchise("0002", "Beta"),
    }
    state = {"week": 8, "standings_reads": 0, "schedule_reads": 0}

    class RolloverClient:
        config = MFLConfig(2026, league.id, league.franchise_id, user_cookie="cookie")
        _players = {}
        def league_details(self):
            return MFLLeagueDetails((), teams, last_regular_season_week=14)
        def league_standings(self):
            state["standings_reads"] += 1
            wins = "5" if state["week"] == 9 else "4"
            losses = "3"
            return [
                {"id": "0001", "h2hw": wins, "h2hl": losses, "h2ht": "0", "pf": "900", "pa": "800"},
                {"id": "0002", "h2hw": losses, "h2hl": wins, "h2ht": "0", "pf": "800", "pa": "900"},
            ]
        def fantasy_schedule(self):
            state["schedule_reads"] += 1
            games = [MFLFantasyGame(7, ("0001", "0002"), (101.0, 90.0))]
            if state["week"] == 9:
                games.append(MFLFantasyGame(8, ("0001", "0002"), (115.0, 99.0)))
            return tuple(games)

    client = RolloverClient()
    monkeypatch.setattr(web_app, "_client", lambda *args: client)
    monkeypatch.setattr(web_app, "_cached_current_week", lambda *args: state["week"])

    week_eight_hq = web_app._league_hq(current, league)
    state["week"] = 9
    week_nine_hq = web_app._league_hq(current, league)

    assert week_eight_hq["recap"].week == 7
    assert week_nine_hq["recap"].week == 8
    assert week_nine_hq["standings"][0]["h2hw"] == "5"
    assert state["standings_reads"] == 2
    assert state["schedule_reads"] == 2


def test_league_activity_view_skips_unrelated_slow_reports(monkeypatch) -> None:
    league = MFLLeague("activity-fast", "0001", "Activity")
    current = web_app.BrowserSession("activity-fast-cookie", 2026, [league], "csrf")
    calls = []

    class ActivityClient:
        config = MFLConfig(2026, league.id, league.franchise_id, user_cookie="cookie")
        _players = {}
        def league_details(self):
            calls.append("details")
            return MFLLeagueDetails((), {"0001": MFLFranchise("0001", "Alpha")})
        def current_week(self): return 5
        def transactions(self, **kwargs):
            calls.append("activity")
            return ()
        def players(self):
            calls.append("players")
            return {}
        def league_standings(self): raise AssertionError("activity loaded standings")
        def fantasy_schedule(self): raise AssertionError("activity loaded schedule")
        def message_board(self, **kwargs): raise AssertionError("activity loaded message board")
        def league_chat(self, **kwargs): raise AssertionError("activity loaded chat")

    monkeypatch.setattr(web_app, "_client", lambda *args: ActivityClient())
    hq = web_app._league_hq(current, league, view="activity")
    assert calls == ["details", "activity", "players"]
    assert hq["standings"] == [] and hq["schedule"] == ()


def test_kickoff_locks_are_enforced_server_side() -> None:
    players = [
        MFLPlayer("started", "Started Game", "WR", "NEP"),
        MFLPlayer("future", "Future Game", "RB", "SEA"),
    ]
    locked = web_app._locked_player_ids(
        players,
        {"NEP": 100, "SEA": 300},
        now=200,
    )
    assert locked == {"started"}
    with pytest.raises(ValueError, match="has kicked off"):
        web_app._check_locked_players_unchanged(
            selected_ids=set(),
            statuses={"started": "S", "future": "NS"},
            locked_ids=locked,
        )


def test_opponent_strength_uses_position_specific_league_points_allowed() -> None:
    players = [
        MFLPlayer("qb", "Quarterback", "QB", "BUF"),
        MFLPlayer("wr", "Receiver", "WR", "BUF"),
    ]
    games = {"BUF": {"opponent_team": "DET", "opponent": "vs DET"}}
    allowed = {
        "DET": {"QB": 40.0, "WR+TE": 15.0},
        "KCC": {"QB": 20.0, "WR+TE": 30.0},
        "MIA": {"QB": 10.0, "WR+TE": 20.0},
    }
    strength = web_app._opponent_strength_by_player(players, games, allowed)
    assert strength["qb"]["rank"] == 1
    assert strength["qb"]["label"] == "Favorable"
    assert strength["wr"]["rank"] == 3
    assert strength["wr"]["label"] == "Tough"


def test_recent_player_median_is_bounded_to_five_completed_weeks() -> None:
    class ScoreClient:
        config = MFLConfig(2026, "11111", "0001")
        calls = []

        def player_scores(self, *, period):
            self.calls.append(period)
            if period == "YTD":
                return {"p1": 70.0}
            if period == "AVG":
                return {"p1": 14.0}
            return {"p1": float(period)}

    client = ScoreClient()
    ytd, average, median = web_app._load_player_score_summaries(client, None, 8)
    assert ytd == {"p1": 70.0}
    assert average == {"p1": 14.0}
    assert median == {"p1": 5.0}
    assert client.calls == ["YTD", "AVG", 3, 4, 5, 6, 7]
    assert client.player_median_window == 5


def test_game_locked_free_agent_can_be_staged_as_waiver_but_not_fcfs(monkeypatch) -> None:
    league = MFLLeague("11111", "0001", "League")
    current = web_app.BrowserSession("cookie", 2026, [league], "csrf")
    add = MFLPlayer("add", "Waiver Target", "WR", "BUF")
    drop = MFLPlayer("drop", "Drop Player", "WR", "DET")

    class MoveClient:
        _players = None

    monkeypatch.setattr(web_app, "_client", lambda *args: MoveClient())
    monkeypatch.setattr(
        web_app,
        "_load_player_board",
        lambda *args, **kwargs: (
            2,
            [drop],
            [
                PlayerRecommendation(
                    add,
                    MFLAvailability(add.id, status="locked", locked=True),
                    None,
                    None,
                    None,
                    "Waiver watch",
                    "muted",
                    "Immediate FCFS is locked.",
                ),
                PlayerRecommendation(
                    drop,
                    MFLAvailability(drop.id, status="mine"),
                    None,
                    None,
                    None,
                    "Your roster",
                    "muted",
                    "Rostered.",
                    fantasy_team_id="0001",
                    fantasy_team_name="Mine",
                ),
            ],
            ProjectionBlend(scores={}, mfl_scores={}, ml_scores={}, ml_matched=0),
            set(),
        ),
    )
    pending_id, preview, _ = web_app._stage_move(
        current, league_id=league.id, add_id=add.id, drop_id=drop.id,
        mode="waiver", bid=None, round_number=1,
    )
    assert pending_id in current.pending_moves
    assert preview.mode == "waiver"

    with pytest.raises(ValueError, match="cannot be added immediately"):
        web_app._stage_move(
            current, league_id=league.id, add_id=add.id, drop_id=drop.id,
            mode="fcfs", bid=None, round_number=None,
        )


def test_live_scores_page_renders_mfl_matchup(monkeypatch) -> None:
    web_app.sessions.clear()
    session_id = "scores-session"
    league = MFLLeague("11111", "0001", "Home League")
    web_app.sessions[session_id] = web_app.BrowserSession(
        mfl_cookie="mfl-session-cookie",
        year=2026,
        leagues=[league],
        csrf_token="csrf",
    )
    player = MFLPlayer("p1", "Live Player", "WR", "NEP")
    live_player = MFLLivePlayer("p1", 12.5, "starter", 900)
    live = MFLLiveScoring(
        week=1,
        matchups=(
            MFLLiveMatchup(
                franchises=(
                    MFLLiveFranchise("0001", 42.5, False, 2, 1, 8100, (live_player,)),
                    MFLLiveFranchise("0002", 38.0, True, 3, 0, 10800, ()),
                )
            ),
        ),
    )
    own_player = web_app.LivePlayerView(player, 12.5, "starter", 900, 14.0)
    opponent_player = web_app.LivePlayerView(
        MFLPlayer("p2", "Opponent Player", "RB", "SEA"),
        10.0,
        "starter",
        0,
        11.5,
    )
    own_bench = web_app.LivePlayerView(MFLPlayer("bench-own", "Own Bench", "RB", "BAL"), 8.75, "nonstarter", 1800, 10.5)
    other_bench = web_app.LivePlayerView(MFLPlayer("bench-other", "Opponent Bench", "QB", "CIN"), 0, "nonstarter", 3600, None)
    head_to_head = web_app.HeadToHeadView(
        teams=(
            web_app.LiveTeamView("0001", "My Team", 42.5, False, 2, 1, (own_player, own_bench)),
            web_app.LiveTeamView(
                "0002", "Opponent", 38.0, True, 3, 0, (opponent_player, other_bench)
            ),
        )
    )
    monkeypatch.setattr(
        web_app,
        "_load_live_scoring_week",
        lambda client, requested_week=None, **kwargs: (
            requested_week or 2,
            2,
            live,
            {"0001": "My Team", "0002": "Opponent"},
            head_to_head,
        ),
    )
    client = TestClient(web_app.app)
    client.cookies.set("wp_session", session_id)
    response = client.get("/scores?league=11111&week=1&view=matchup")
    assert response.status_code == 200
    assert "Week 1" in response.text
    assert "Week 2 · Current" in response.text
    assert "View week" in response.text
    assert "My Team" in response.text
    assert "Opponent" in response.text
    assert "Live Player" in response.text
    assert "Opponent Player" in response.text
    assert "14.0" in response.text
    assert "12.50" in response.text
    assert "% estimated win" in response.text
    estimates = [part.rsplit(">", 1)[-1] for part in response.text.split("% estimated win")[:-1]]
    assert estimates and all("." in value and len(value.rsplit(".", 1)[-1]) == 2 for value in estimates)
    assert 'class="matchup-player-row"' in response.text
    # Explicit historical links stay on that week. A bare Scores link rolls forward.
    assert "Week 1 Scores" in client.get("/scores?league=11111&week=1&view=matchup").text
    monkeypatch.setattr(web_app, "_refresh_state_for_week", lambda *args, **kwargs: None)
    returned = client.get("/scores?league=11111&view=matchup")
    assert "Week 2 Scores" in returned.text

    web_app.shared_read_cache.clear()
    def fake_kickoffs(mfl_client, *, week):
        mfl_client.week_games = {
            "NEP": {"opponent": "vs BUF", "kickoff": 1_800_000_000},
            "SEA": {"opponent": "@ LAR", "kickoff": 1_800_010_800},
        }
        return {"NEP": 1_800_000_000, "SEA": 1_800_010_800}

    monkeypatch.setattr(web_app.MFLClient, "nfl_team_kickoffs", fake_kickoffs)
    logo_reads = []
    def fake_details(self):
        logo_reads.append(True)
        return MFLLeagueDetails((), {
            "0001": MFLFranchise("0001", "My Team", "", logo_url="https://www.myfantasyleague.com/fflnetdynamic2026/11111_franchise_logo0001.png"),
            "0002": MFLFranchise("0002", "Opponent", ""),
        })
    monkeypatch.setattr(web_app.MFLClient, "league_details", fake_details)
    timeline = client.get("/scores?league=11111&week=1")
    assert timeline.status_code == 200
    assert "Matchup timeline" in timeline.text
    assert 'view=matchup' in timeline.text and "Classic matchup" in timeline.text
    assert "Your week. In motion." in timeline.text
    assert "broadcast-timeline.css" in timeline.text
    assert "Live Player" in timeline.text
    assert "Opponent Player" in timeline.text
    assert "SCORING UPDATES" in timeline.text
    assert 'data-timeline-scoring-player' in timeline.text
    assert 'data-timeline-focus' in timeline.text
    assert 'data-pulse-score ' in timeline.text
    assert '11111_franchise_logo0001.png' in timeline.text
    assert 'pulse-gauge-needle' in timeline.text
    assert 'aria-label="Collapse matchup score"' in timeline.text
    from bs4 import BeautifulSoup
    timeline_markup = BeautifulSoup(timeline.text, 'html.parser')
    assert 'id="win-history"' in response.text
    for selector in ("#win-history", "#scoreboard", "[data-score-refresh]", "[data-timeline-focus]"):
        assert timeline_markup.select_one(selector), selector
    assert not timeline_markup.select('.score-jumps, .score-return, [data-jump-kickoff], a[href="#scoreboard"], a[href="#win-history"]')
    assert 'class="score-jumps"' not in response.text
    assert not timeline_markup.select_one(".broadcast-beta")
    bench = timeline_markup.select_one('#timeline-bench')
    assert bench is not None and not bench.has_attr('open')
    assert {row['data-bench-player'] for row in bench.select('[data-bench-player]')} == {'bench-own', 'bench-other'}
    assert 'Own Bench' in bench.get_text() and 'Opponent Bench' in bench.get_text()
    assert '8.75' in bench.get_text() and '10.5 proj' in bench.get_text()
    assert 'Playing' in bench.get_text() and 'Yet to play' in bench.get_text()
    assert 'Projection unavailable' in bench.get_text()
    assert not bench.select('[data-scoring-player]')  # No automatic stat requests for hidden bench rows.
    starter_timeline = timeline_markup.select_one('.experimental-score-timeline')
    assert 'Own Bench' not in starter_timeline.get_text() and 'Opponent Bench' not in starter_timeline.get_text()
    assert bench.sourceline < timeline_markup.select_one('#stat-tracker-title').sourceline
    assert not timeline_markup.select_one('#pulse-score-strip').has_attr('hidden')
    assert timeline_markup.select_one('[data-pulse-open]').has_attr('hidden')
    assert timeline_markup.select_one('[data-pulse-open]')['aria-expanded'] == 'true'
    assert 'data-pulse-score ' not in response.text
    assert 'mobile-timeline-score.js' not in response.text
    assert 'data-pulse-score ' not in client.get("/scores?league=11111&week=1&view=all").text
    assert '&view=timeline">Refresh now' in timeline.text
    assert client.get("/scores?league=11111&week=1&view=timeline").status_code == 200
    assert logo_reads == [True]


def test_timeline_bench_handles_no_reported_bench_players() -> None:
    teams = tuple(web_app.LiveTeamView(str(index), name, 0, True, 0, 0, ())
                  for index, name in enumerate(('One', 'Two'), 1))
    html = web_app.templates.env.get_template('_timeline_bench.html').render(
        head_to_head=web_app.HeadToHeadView(teams),
    )
    assert html.count('MFL has not reported bench players for this team and week.') == 2
    assert 'data-bench-player=' not in html
    assert 'Open starter slot' not in html


@pytest.mark.parametrize("state,left_score,right_score,left_projection,expected_label,angle", [
    ("live", 10, 10, 20, None, None),
    ("live", 10, 10, None, "Unavailable", 0),
    ("live", 10, 10, 0, "Even · 50.00%", 0),
    ("final", 10, 10, None, "Tied", 0),
    ("final", 11, 10, None, "BC · 100.00%", -90),
    ("final", 10, 11, None, "RP · 100.00%", 90),
])
def test_timeline_score_uses_existing_forecast_and_validates_logos(
    state, left_score, right_score, left_projection, expected_label, angle,
):
    remaining = 1800 if state == "live" else 0
    left = web_app.LivePlayerView(MFLPlayer("p1", "A", "QB", "BUF"), left_score, "starter", remaining, left_projection)
    right = web_app.LivePlayerView(MFLPlayer("p2", "B", "QB", "CIN"), right_score, "starter", remaining, 0)
    matchup = web_app.HeadToHeadView((
        web_app.LiveTeamView("1", "Bone Crushers", left_score, True, 0, 1, (left,)),
        web_app.LiveTeamView("2", "Replacement Players", right_score, False, 0, 1, (right,)),
    ))
    details = MFLLeagueDetails((), {
        "0001": MFLFranchise("0001", "Bone Crushers", "", logo_url="https://www.myfantasyleague.com/logo.png"),
        "0002": MFLFranchise("0002", "Replacement Players", "", logo_url="https://untrusted.example/logo.png"),
    })
    summary = web_app._timeline_score_summary(matchup, details)
    assert summary["teams"][0]["score"] == left_score
    assert summary["teams"][0]["logo_url"] == "https://www.myfantasyleague.com/logo.png"
    assert summary["teams"][1]["logo_url"] == ""
    assert summary["teams"][1]["initials"] == "RP"
    if expected_label is not None:
        assert summary["label"] == expected_label
        assert summary["angle"] == angle
    else:
        assert summary["chance"] == matchup.forecast["percentages"][0]
        assert summary["angle"] < 0
    if summary["label"] == "Unavailable":
        assert not summary["available"]
    assert web_app._timeline_score_summary(web_app.HeadToHeadView(()), None) is None


def test_experimental_scoring_timeline_places_starters_and_tracks_game_progress() -> None:
    first = int(datetime(2026, 9, 20, 13, 0, tzinfo=ZoneInfo("America/New_York")).timestamp())
    own_live = web_app.LivePlayerView(
        MFLPlayer("p1", "One O'Clock", "WR", "NEP"), 8.5, "starter", 1800, 14.0,
    )
    own_late = web_app.LivePlayerView(
        MFLPlayer("p2", "Late Player", "RB", "SEA"), 0.0, "starter", 3600, 11.0,
    )
    opponent_final = web_app.LivePlayerView(
        MFLPlayer("p3", "Final Player", "QB", "BUF"), 24.0, "starter", 0, 21.0,
    )
    matchup = web_app.HeadToHeadView(teams=(
        web_app.LiveTeamView("0001", "My Team", 8.5, False, 1, 1, (own_live, own_late)),
        web_app.LiveTeamView("0002", "Other Team", 24.0, True, 0, 0, (opponent_final,)),
    ))

    timeline = web_app._experimental_scoring_timeline(
        matchup,
        {"NEP": first, "BUF": first, "SEA": first + 4 * 3600},
        {
            "NEP": {"opponent": "vs BUF"},
            "BUF": {"opponent": "@ NEP"},
            "SEA": {"opponent": "vs LAR"},
        },
    )

    assert timeline is not None
    assert timeline["scheduled_players"] == 3
    assert timeline["starter_count"] == 3
    assert [window["label"] for window in timeline["windows"]] == [
        "SUNDAY EARLY", "SUNDAY LATE",
    ]
    assert timeline["windows"][0]["teams"][0][0]["progress"] == 50.0
    assert timeline["windows"][0]["teams"][1][0]["progress"] == 100.0
    assert timeline["windows"][1]["teams"][0][0]["opponent"] == "vs LAR"
    assert timeline["minimum_width"] >= 1000


@pytest.mark.parametrize("elapsed,early_remaining,late_remaining,expected", [
    (-3600, 3600, 3600, 0),  # Before kickoff: first upcoming window.
    (3600, 1800, 3600, 0),   # Sunday early is live.
    (10800, 0, 3600, 1),    # Between games: next kickoff.
    (18000, 600, 2400, 1),  # Overlapping games: most recent live window.
    (86400, 0, 0, 1),       # Completed matchup: last window.
])
def test_pulse_focuses_live_then_upcoming_then_final_window(
    elapsed, early_remaining, late_remaining, expected,
) -> None:
    first = int(datetime(2026, 9, 20, 13, tzinfo=ZoneInfo("America/New_York")).timestamp())
    matchup = web_app.HeadToHeadView(teams=(
        web_app.LiveTeamView("0001", "Mine", 0, False, 0, 0, (
            web_app.LivePlayerView(MFLPlayer("a", "Early", "QB", "BUF"), 0, "starter", early_remaining),
        )),
        web_app.LiveTeamView("0002", "Theirs", 0, True, 0, 0, (
            web_app.LivePlayerView(MFLPlayer("b", "Late", "WR", "SEA"), 0, "starter", late_remaining),
        )),
    ))
    timeline = web_app._experimental_scoring_timeline(
        matchup, {"BUF": first, "SEA": first + 4 * 3600}, now=first + elapsed,
    )
    assert timeline["focus_index"] == expected


@pytest.mark.parametrize("last_remaining,expected_percent,expected_remaining,expected_empty", [
    (3600, 87.5, 1, 0),
    (1800, 93.75, 1, 0),
    (0, 100.0, 0, 0),
    (None, 87.5, 0, 1),
])
def test_pulse_team_progress_weights_each_starter_and_preserves_empty_slots(
    last_remaining, expected_percent, expected_remaining, expected_empty,
) -> None:
    starters = tuple(web_app.LivePlayerView(
        MFLPlayer(str(index), f"Player {index}", "WR", "BUF"), 10, "starter", 0,
    ) for index in range(7))
    if last_remaining is not None:
        starters += (web_app.LivePlayerView(
            MFLPlayer("last", "Last starter", "WR", "BUF"), 0, "starter", last_remaining,
        ),)
    team = web_app.LiveTeamView("0001", "Mine", 70, False, 0, 0, starters)
    other = web_app.LiveTeamView("0002", "Theirs", 70, True, 0, 0, starters)
    matchup = web_app.HeadToHeadView((team, other), settings=MFLLineupSettings(8, ()))
    result = web_app._experimental_scoring_timeline(matchup, {"BUF": 1})
    progress = result["teams"][0]["progress"]
    assert progress["percent"] == expected_percent
    assert progress["remaining_players"] == expected_remaining
    assert progress["empty_slots"] == expected_empty
    assert progress["remaining_minutes"] == (last_remaining or 0) / 60


def test_pregame_injury_scan_windows_are_60_30_and_5_minutes_only():
    now = 1_000_000
    assert web_app._injury_scan_phase(now + 3600, now=now) == 60
    assert web_app._injury_scan_phase(now + 1800, now=now) == 30
    assert web_app._injury_scan_phase(now + 300, now=now) == 5
    assert web_app._injury_scan_phase(now + 3601, now=now) is None
    assert web_app._injury_scan_phase(now, now=now) is None


def test_injury_scan_claim_is_idempotent():
    web_app.injury_scan_receipts.clear()
    assert web_app._claim_injury_scan("owner:league:week:kickoff:5", now=100)
    assert not web_app._claim_injury_scan("owner:league:week:kickoff:5", now=101)
    assert web_app._claim_injury_scan("owner:league:week:kickoff:5", now=200_000)


def test_five_minute_emergency_submit_changes_only_out_starter(monkeypatch):
    now = 2_000_000
    kickoff = now + 240
    league = MFLLeague("11111", "0001", "Home League")
    current = web_app.BrowserSession(
        "cookie", 2026, [league], "csrf", owner_fingerprint="account:owner",
    )
    current.emergency_lineup_leagues.add(league.id)
    current.emergency_lineup_modes[league.id] = "priority"
    current.emergency_lineup_priorities[league.id] = ("backup", "higher")
    roster = {
        "qb": MFLPlayer("qb", "Healthy QB", "QB", "BUF"),
        "out": MFLPlayer("out", "Out Receiver", "WR", "DET"),
        "backup": MFLPlayer("backup", "Healthy Backup", "WR", "DET"),
        "higher": MFLPlayer("higher", "Higher Projection", "WR", "DET"),
        "otherqb": MFLPlayer("otherqb", "Tempting QB", "QB", "KC"),
    }

    class EmergencyClient:
        config = MFLConfig(2026, league.id, league.franchise_id)
        submitted = []
        def roster_ids(self): return set(roster)
        def named_players(self, ids): return [roster[player_id] for player_id in ids]
        def player_roster_statuses(self, ids, *, week):
            return {"qb": "S", "out": "S", "backup": "NS", "higher": "NS", "otherqb": "NS"}
        def lineup_settings(self):
            return MFLLineupSettings(2, (MFLLineupRule("QB", 1, 1), MFLLineupRule("WR", 1, 1)))
        def nfl_team_kickoffs(self, *, week):
            return {"DET": kickoff, "BUF": now + 3600, "KC": now + 3600}
        def injuries(self, *, week): return {"out": MFLInjury("out", "Out", "Inactive")}
        def projected_scores(self, *, week, player_ids):
            return {"qb": 12, "out": 18, "backup": 9, "higher": 15, "otherqb": 40}
        def submit_lineup(self, *, week, starter_ids, comments):
            self.submitted.append(set(starter_ids))
            return {"status": "OK"}

    class EmergencyStore:
        outcomes = []
        def claim_emergency_lineup_action(self, owner, **kwargs): return True
        def finish_emergency_lineup_action(self, owner, **kwargs): self.outcomes.append(kwargs["outcome"])

    client = EmergencyClient()
    store = EmergencyStore()
    monkeypatch.setattr(web_app, "_client", lambda *args: client)
    monkeypatch.setattr(web_app, "_persistent_store", lambda: store)
    monkeypatch.setattr(web_app.time, "time", lambda: now)
    monkeypatch.setattr(web_app, "_delete_database_report_snapshot", lambda *args: None)

    result = web_app._submit_emergency_lineup(
        current, league, week=3, kickoff=kickoff,
    )

    assert result["status"] == "submitted"
    assert "Started Healthy Backup for Out Receiver" in result["message"]
    assert client.submitted == [{"qb", "backup"}]
    assert store.outcomes == ["submitted"]
