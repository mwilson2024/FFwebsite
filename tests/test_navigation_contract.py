from pathlib import Path


ROOT = Path(__file__).resolve().parents[1] / "src/weekly_projections/web"


def test_navigation_groups_decision_tools_by_user_job():
    home = (ROOT / "templates/_home_tabs.html").read_text(encoding="utf-8")
    lineup = (ROOT / "templates/_lineup_tabs.html").read_text(encoding="utf-8")
    players = (ROOT / "templates/_roster_tabs.html").read_text(encoding="utf-8")
    header = (ROOT / "templates/_league_header.html").read_text(encoding="utf-8")

    assert "Overview" in home and ">Inbox</a>" in home
    assert "Multi-week" in lineup and "Decision" in lineup and "Safeguards" in lineup
    assert ">Market</strong>" in players and ">Watchlist</strong>" in players
    assert "Watch &amp; compare" not in players
    assert "header-player-search" not in header
    assert "global-player-search" not in header
    assert 'class="header-league-picker"' in header
    assert 'class="site-options"' in header


def test_player_filters_remain_in_their_own_views():
    for page, field in (("moves", "player-filter"), ("rosters", "roster-player-search"),
                        ("tools", "watch-player-search")):
        markup = (ROOT / f"templates/{page}.html").read_text(encoding="utf-8")
        assert f'id="{field}"' in markup


def test_player_card_renders_identity_before_heavy_performance_details():
    script = (ROOT / "static/app.js").read_text(encoding="utf-8")
    assert "/api/player-summary/" in script
    assert script.index("/api/player-summary/") < script.index("/api/players/")
    assert "Loading weekly performance and league ranks" in script
    assert "AbortSignal.timeout(25000)" in script


def test_assistant_exposes_optional_page_context_preview():
    widget = (ROOT / "templates/_assistant_widget.html").read_text(encoding="utf-8")
    script = (ROOT / "static/assistant-widget.js").read_text(encoding="utf-8")
    assert "Preview what page context will be sent" in widget
    assert "data-assistant-include-context" in widget
    assert "contextChoice?.checked === false" in script
    assert "No page context will be sent." in script


def test_home_fragments_fail_fast_and_show_display_freshness():
    script = (ROOT / "static/hub.js").read_text(encoding="utf-8")
    assert "AbortSignal.timeout(20000)" in script
    assert "hub-freshness" in script
    assert "Displayed" in script
