"""Tests for the AdMob rewarded-ad callback (Firestore emulator; see test_webhook.py).

Google's signing key is replaced with a local one so callbacks can be signed.
"""

import base64
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # landing_page/
os.environ.setdefault("FIREBASE_PROJECT_ID", "demo-dartic")

if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
    pytest.skip("Firestore emulator not running", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

from api import ad_reward, gem_webhook  # noqa: E402
from api import index as server  # noqa: E402

client = TestClient(server.app)
db = server.firestore_client()

PRIVATE_KEY = ec.generate_private_key(ec.SECP256R1())
PEM = PRIVATE_KEY.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
KEY_ID = "1234"


def callback_query(key=PRIVATE_KEY, **overrides):
    """A query string signed the way AdMob signs it."""
    params = {
        "ad_network": "5450213213286189855",
        "ad_unit": "1234567890",
        "custom_data": "two-sum",
        "reward_amount": "1",
        "reward_item": "solution",
        "timestamp": "1765400000000",
        "transaction_id": "tx-1",
        "user_id": "alice",
    }
    params.update(overrides)
    content = urlencode({k: v for k, v in params.items() if v is not None})
    sig = key.sign(content.encode(), ec.ECDSA(hashes.SHA256()))
    sig64 = base64.urlsafe_b64encode(sig).decode().rstrip("=")
    return f"{content}&signature={sig64}&key_id={KEY_ID}"


def ssv(query):
    return client.get(f"/api/admob/ssv?{query}")


def wallet(uid):
    snap = db.document(f"Users/{uid}/wallet/main").get()
    return snap.to_dict() if snap.exists else None


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setattr(server, "admob_keys", ad_reward.KeyCache(lambda: {KEY_ID: PEM}))
    monkeypatch.delenv("ADMOB_REWARDED_AD_UNITS", raising=False)
    for collection in ("AdRewards", "Users", "DSA"):
        for doc in db.collection(collection).list_documents():
            for sub in doc.collections():
                for d in sub.list_documents():
                    d.delete()
            doc.delete()
    db.document("DSA/two-sum").set({"title": "Two Sum"})
    yield


def test_valid_callback_unlocks_the_problem():
    db.document("Users/alice/wallet/main").set({"gems": 2, "unlocked": ["p0"], "rewarded": []})
    r = ssv(callback_query())
    assert r.status_code == 200 and r.json() == {"result": "unlocked"}
    w = wallet("alice")
    assert w["unlocked"] == ["p0", "two-sum"] and w["gems"] == 2
    assert db.document("AdRewards/tx-1").get().to_dict()["uid"] == "alice"


def test_creates_the_wallet_if_missing():
    ssv(callback_query())
    w = wallet("alice")
    assert w["unlocked"] == ["two-sum"] and w["gems"] == gem_webhook.WELCOME_BONUS


def test_replayed_callback_counts_once():
    q = callback_query()
    ssv(q)
    assert ssv(q).json() == {"result": "duplicate"}
    assert wallet("alice")["unlocked"] == ["two-sum"]


def test_forged_signature_is_rejected():
    other = ec.generate_private_key(ec.SECP256R1())
    assert ssv(callback_query(key=other)).status_code == 403
    assert wallet("alice") is None


def test_tampered_parameters_are_rejected():
    q = callback_query().replace("user_id=alice", "user_id=mallory")
    assert ssv(q).status_code == 403
    assert wallet("mallory") is None


def test_missing_signature_is_rejected():
    assert ssv("user_id=alice&custom_data=two-sum").status_code == 403


def test_unknown_key_is_rejected(monkeypatch):
    monkeypatch.setattr(server, "admob_keys", ad_reward.KeyCache(lambda: {}))
    assert ssv(callback_query()).status_code == 403


def test_unknown_problem_is_ignored():
    r = ssv(callback_query(custom_data="nope"))
    assert r.status_code == 200 and r.json() == {"result": "ignored"}
    assert wallet("alice") is None


def test_console_test_callback_without_user_is_ignored():
    r = ssv(callback_query(user_id=None, custom_data=None))
    assert r.status_code == 200 and r.json() == {"result": "ignored"}


def test_only_allowed_ad_units_unlock(monkeypatch):
    monkeypatch.setenv("ADMOB_REWARDED_AD_UNITS", "999")
    assert ssv(callback_query()).json() == {"result": "ignored"}
    monkeypatch.setenv("ADMOB_REWARDED_AD_UNITS", "999, 1234567890")
    assert ssv(callback_query(transaction_id="tx-2")).json() == {"result": "unlocked"}


def test_key_cache_refetches_for_a_new_key():
    calls = []

    def fetch():
        calls.append(1)
        return {"a": "pem-a"} if len(calls) == 1 else {"a": "pem-a", "b": "pem-b"}

    cache = ad_reward.KeyCache(fetch)
    assert cache.get("a") == "pem-a" and cache.get("a") == "pem-a" and len(calls) == 1
    assert cache.get("b") == "pem-b" and len(calls) == 2
