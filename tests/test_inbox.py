from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from weekly_projections.mfl.client import MFLLeague
from weekly_projections.web import app as web


@pytest.fixture
def inbox(monkeypatch):
    leagues = [MFLLeague("11111", "0001", "Inbox"), MFLLeague("22222", "0001", "Second")]
    current = web.BrowserSession("synthetic", 2026, leagues, "csrf")
    monkeypatch.setitem(web.sessions, "inbox-test", current)
    client = TestClient(web.app, headers={"Accept": "application/json"})
    client.cookies.set("wp_session", "inbox-test")
    return client, current


def test_dismissal_restores_read_state_and_is_one_use_per_league(inbox):
    client, current = inbox
    first, second = "a" * 24, "b" * 24
    current.active_notification_ids["11111"] = {first, second}
    data = {"league": "11111", "csrf_token": "csrf", "action_id": first}
    assert client.post("/notifications/acknowledge", data=data).json()["ok"]
    result = client.post("/notifications/clear", data=data).json()
    assert current.notification_states[first] == "cleared"
    undo = {"league": "11111", "csrf_token": "csrf", "token": result["undo"]}
    assert client.post("/notifications/undo", data={**undo, "csrf_token": "bad"}).status_code == 403
    assert client.post("/notifications/undo", data={**undo, "league": "22222"}).status_code == 409
    assert client.post("/notifications/undo", data=undo).json()["ok"]
    assert current.notification_states[first] == "acknowledged"
    assert client.post("/notifications/undo", data=undo).status_code == 409
    # A bulk operation submitted by a different tab cannot swallow unseen alerts.
    result = client.post("/notifications/clear-all", data={**data, "action_id": second}).json()
    assert result["undo"] and current.notification_states == {first: "acknowledged", second: "cleared"}
    invalid = {**data, "action_id": [first, "c" * 24]}
    assert client.post("/notifications/clear-all", data=invalid).status_code == 404
    assert current.notification_states[first] == "acknowledged"


def test_home_does_not_invalidate_inbox_only_alerts(inbox):
    _, current = inbox
    action = {"title": "Weather watch", "detail": "High wind", "tone": "warning", "subject_id": "weather:DET"}
    full, _ = web._prepare_notifications(current, "11111", 3, [action])
    web._prepare_notifications(current, "11111", 3, [], partial=True)
    assert current.active_notification_ids["11111"] == {full[0]["id"]}
    web._prepare_notifications(current, "11111", 4, [])
    assert not current.active_notification_ids["11111"]


def test_inbox_reviews_are_local_and_receipts_are_separate(inbox, monkeypatch):
    client, current = inbox
    monkeypatch.setattr(web, "_client", lambda *_: SimpleNamespace())
    current.pending_lineups["demo"] = SimpleNamespace(league_id="11111", starters=["p"], week=12)
    current.pending_actions["reply"] = SimpleNamespace(
        league_id="11111", status="draft", title="Review withdrawal", detail="Demo",
    )
    response = client.get("/transactions?league=11111&view=reviews")
    assert response.status_code == 200
    assert "/lineup/preview/demo" in response.text and "/transactions/pending/review/reply" in response.text
    assert "THIS SESSION" not in response.text and "Pending on MFL" in response.text
    monkeypatch.setattr(web, "_cached_session_read", lambda *a, **kw: ())
    monkeypatch.setattr(web, "_client", lambda *_: SimpleNamespace(players=lambda: {}))
    receipts = client.get("/transactions?league=11111&view=receipts")
    assert receipts.status_code == 200 and "THIS SESSION" in receipts.text
    assert "/lineup/preview/demo" not in receipts.text


def test_push_test_only_sends_to_matching_saved_device(inbox, monkeypatch):
    client, current = inbox
    devices = [{"subscription": {"endpoint": f"https://example.test/{i}"}, "league_id": str(i)}
               for i in [11111, 22222]]
    store = SimpleNamespace(load_push_subscriptions=lambda owner: devices if owner == current.owner_fingerprint else [])
    monkeypatch.setattr(web, "_persistent_store", lambda: store)
    sent = []
    monkeypatch.setattr(web, "send_web_push", lambda sub, **kw: sent.append((sub, kw["url"])))
    payload = {"endpoint": "https://example.test/unknown", "keys": {"auth": "a"*10, "p256dh": "b"*40}}
    headers = {"x-csrf-token": "csrf"}
    assert client.post("/api/push/test", json=payload, headers=headers).status_code == 400
    payload.update(devices[1]["subscription"])
    assert client.post("/api/push/test", json=payload, headers=headers).status_code == 200
    assert sent == [(devices[1]["subscription"], "/notifications?league=22222")]
