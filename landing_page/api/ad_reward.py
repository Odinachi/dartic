"""Unlocks a DSA solution after the user watches a rewarded ad.

The app shows an AdMob rewarded ad with server-side verification (SSV)
options: user_id = the Firebase uid, custom_data = the problem id. When the
user earns the reward, Google calls GET /api/admob/ssv with those values and
an ECDSA signature. We check the signature against Google's published keys
and add the problem to the user's wallet.unlocked as a one-time view pass
(the app uses it up after showing the solution). The app is watching the
wallet, so the solution opens as soon as the pass lands.

Only Google can produce a valid callback, so the app can't unlock solutions
by itself. Each AdMob transaction_id is recorded in AdRewards/ and counts
once, so a replayed callback does nothing.

AdMob setup: on the rewarded ad unit, turn on server-side verification and
set the callback URL to https://dartic.odinachi.space/api/admob/ssv.
"""

from __future__ import annotations

import base64
import json
import time
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import parse_qsl

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from google.cloud import firestore

from api.gem_webhook import WELCOME_BONUS

VERIFIER_KEYS_URL = "https://www.gstatic.com/admob/reward/verifier-keys.json"
_KEY_TTL_SECONDS = 24 * 3600


class SignatureError(Exception):
    pass


def fetch_verifier_keys(timeout: float = 10) -> dict[str, str]:
    """Google's current SSV public keys, as {key_id: PEM}."""
    with urllib.request.urlopen(VERIFIER_KEYS_URL, timeout=timeout) as resp:
        data = json.loads(resp.read())
    return {str(k["keyId"]): k["pem"] for k in data.get("keys", [])}


class KeyCache:
    """Caches the verifier keys; refetches when they're old or a callback
    names a key we don't have yet (Google rotates them)."""

    def __init__(self, fetch: Callable[[], dict[str, str]] = fetch_verifier_keys):
        self._fetch = fetch
        self._keys: dict[str, str] = {}
        self._fetched_at = 0.0

    def get(self, key_id: str) -> str | None:
        stale = time.time() - self._fetched_at > _KEY_TTL_SECONDS
        if stale or key_id not in self._keys:
            self._keys = self._fetch()
            self._fetched_at = time.time()
        return self._keys.get(key_id)


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def verify(raw_query: str, get_key: Callable[[str], str | None]) -> dict[str, str]:
    """Checks an SSV callback's signature and returns its parameters.

    Google signs the query string up to `&signature=`; signature and key_id
    are always the last two parameters."""
    signed, sep, _ = raw_query.partition("&signature=")
    if not sep:
        raise SignatureError("missing signature")
    params = dict(parse_qsl(raw_query, keep_blank_values=True))
    signature, key_id = params.get("signature"), params.get("key_id")
    if not signature or not key_id:
        raise SignatureError("missing signature or key_id")

    pem = get_key(key_id)
    if not pem:
        raise SignatureError(f"unknown key_id {key_id}")
    public_key = serialization.load_pem_public_key(pem.encode())
    try:
        public_key.verify(_b64url_decode(signature), signed.encode(),
                          ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError) as e:
        raise SignatureError("bad signature") from e
    return params


@dataclass
class Outcome:
    action: str  # "unlocked", "duplicate", "ignored"
    detail: str = ""
    uid: str | None = None
    problem_id: str | None = None


def handle_reward(db: firestore.Client, params: dict[str, str],
                  allowed_ad_units: set[str] | None = None) -> Outcome:
    """Unlocks custom_data (a problem id) for user_id. Call after verify()."""
    uid, problem_id = params.get("user_id"), params.get("custom_data")
    transaction_id = params.get("transaction_id")
    if allowed_ad_units and params.get("ad_unit") not in allowed_ad_units:
        return Outcome("ignored", f"ad unit {params.get('ad_unit')} not allowed")
    if not uid or not problem_id or not transaction_id or "/" in problem_id:
        # e.g. the AdMob console's "verify URL" test, which has no user.
        return Outcome("ignored", "missing user_id, custom_data or transaction_id")
    if not db.collection("DSA").document(problem_id).get().exists:
        return Outcome("ignored", "unknown problem", uid, problem_id)

    reward_ref = db.collection("AdRewards").document(transaction_id)
    wallet_ref = db.collection("Users").document(uid).collection("wallet").document("main")
    return _unlock(db.transaction(), reward_ref, wallet_ref, params, uid, problem_id)


@firestore.transactional
def _unlock(tx, reward_ref, wallet_ref, params: dict[str, Any], uid: str,
            problem_id: str) -> Outcome:
    if reward_ref.get(transaction=tx).exists:
        return Outcome("duplicate", "already rewarded", uid, problem_id)
    wallet = wallet_ref.get(transaction=tx)

    tx.set(reward_ref, {
        "uid": uid,
        "problemId": problem_id,
        "adUnit": params.get("ad_unit"),
        "timestampMs": params.get("timestamp"),
        "rewardedAt": firestore.SERVER_TIMESTAMP,
    })
    if wallet.exists:
        tx.update(wallet_ref, {"unlocked": firestore.ArrayUnion([problem_id])})
    else:
        # Same shape the app creates, so later client updates pass the rules.
        tx.set(wallet_ref, {
            "gems": WELCOME_BONUS,
            "unlocked": [problem_id],
            "rewarded": [],
            "createdAt": firestore.SERVER_TIMESTAMP,
        })
    return Outcome("unlocked", "", uid, problem_id)
