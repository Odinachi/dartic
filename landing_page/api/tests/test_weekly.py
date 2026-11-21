"""Tests for the Friday notification cron (Firestore emulator; see test_webhook.py).

FCM is replaced with a fake that records what would have been sent.
"""

import os
import random
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # landing_page/
os.environ.setdefault("FIREBASE_PROJECT_ID", "demo-dartic")

if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
    pytest.skip("Firestore emulator not running", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

from api import index as server  # noqa: E402
from api import weekly_notifications as wn  # noqa: E402

client = TestClient(server.app)
db = server.firestore_client()
SENT: list[tuple[str, str]] = []
FRIDAY = date(2026, 11, 27)


def fake_send(title, body):
    SENT.append((title, body))
    return f"msg-{len(SENT)}"


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    SENT.clear()
    db.document(wn.STATE_DOC).delete()
    monkeypatch.setattr(server, "send_push", fake_send)
    monkeypatch.setenv("CRON_SECRET", "test-secret")
    yield


def state():
    return db.document(wn.STATE_DOC).get().to_dict()


def test_has_100_unique_messages_that_fit_a_lock_screen():
    assert len(wn.MESSAGES) == 100
    assert len({t for t, _ in wn.MESSAGES}) == 100
    assert all(len(t) <= 40 and len(b) <= 110 for t, b in wn.MESSAGES)


def test_cron_requires_the_secret():
    assert client.get("/api/cron/weekly-notification").status_code == 401
    r = client.get("/api/cron/weekly-notification", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401
    assert SENT == []


def test_cron_refuses_when_no_secret_is_configured(monkeypatch):
    monkeypatch.delenv("CRON_SECRET")
    r = client.get("/api/cron/weekly-notification", headers={"Authorization": "Bearer "})
    assert r.status_code == 401 and SENT == []


def test_cron_sends_one_message():
    r = client.get("/api/cron/weekly-notification",
                   headers={"Authorization": "Bearer test-secret"})
    assert r.status_code == 200 and r.json()["result"] == "sent"
    assert len(SENT) == 1 and SENT[0] in wn.MESSAGES
    assert state()["recent"] == [r.json()["index"]]


def test_same_day_rerun_does_not_send_twice():
    wn.send_weekly(db, fake_send, FRIDAY)
    assert wn.send_weekly(db, fake_send, FRIDAY).action == "already_sent"
    assert len(SENT) == 1


def test_no_repeats_within_the_recent_window():
    rng = random.Random(7)
    day = FRIDAY
    for week in range(wn.RECENT_WINDOW + 10):
        wn.send_weekly(db, fake_send, date.fromordinal(day.toordinal() + 7 * week), rng=rng)
    for i in range(len(SENT)):
        window = SENT[max(0, i - wn.RECENT_WINDOW + 1):i]
        assert SENT[i] not in window
    assert len(state()["recent"]) == wn.RECENT_WINDOW


def test_stops_after_the_end_date():
    result = wn.send_weekly(db, fake_send, date(2027, 11, 27), end_date=date(2027, 11, 26))
    assert result.action == "ended" and SENT == []


def test_pick_index_falls_back_when_everything_is_recent(monkeypatch):
    monkeypatch.setattr(wn, "RECENT_WINDOW", 200)
    assert 0 <= wn.pick_index(list(range(100)), random.Random(1)) < 100
