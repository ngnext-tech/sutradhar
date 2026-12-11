# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Sign-in through Cloudflare Access, checked by the console itself.

When the console is published under a public name behind Cloudflare Access, Cloudflare
signs the owner in (with the identity provider set up there) and adds a signed statement of
who it is to every request. This module verifies that statement: signature, audience,
issuer, time and the one allowed address. The console therefore does not depend on the
Access rule being right: a request that arrives under the public name without a valid
statement for the owner is refused here.

Settings, in the private data folder's settings.json (nothing of this is in the repo):

    "access": {"hostname": "console.example.org",
               "team": "example.cloudflareaccess.com",
               "aud": "<the Access application's audience tag>",
               "email": "owner@example.org"}

With these in place the console's own password sign-in is off: a browser on the private
networks is sent to the public name. `"password_login": true` in the same block turns it
back on. Runners and agents are not affected; they sign each request with their own key.

Standard library plus `cryptography`.
"""
from __future__ import annotations

import base64
import json
import threading
import time
import urllib.request

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from sutradhar_agent import profiles

_lock = threading.Lock()
_keys: dict = {"at": 0.0, "team": "", "by_kid": {}}
_last_read: dict = {}        # block -> its last readable content, kept while a hand edit leaves the file broken


def settings(block: str = "access") -> dict | None:
    """The four values, or None when sign-in through Access is not set up. The standby
    console on the laptop has its own name and its own block, `access_standby`."""
    f = profiles.data_dir() / "settings.json"
    if not f.is_file():
        return None
    try:
        whole = json.loads(f.read_text(encoding="utf-8"))
        a = (whole.get(block) if isinstance(whole, dict) else None) or {}
        _last_read[block] = a
    except (OSError, ValueError):
        # A file broken by a hand edit must not stop the console, nor open a door the owner closed: the last
        # content read stands until the file reads again; with none, Access counts as not set up, which still
        # refuses every request that came through Cloudflare.
        a = _last_read.get(block) or {}
    if not isinstance(a, dict):
        return None
    if not all(a.get(k) for k in ("hostname", "team", "aud", "email")):
        return None
    out = {k: str(a[k]).strip().lower() if k != "aud" else str(a[k]).strip() for k in ("hostname", "team", "aud", "email")}
    # Once the public name exists it is the only way in for a browser, unless the owner
    # turns the console's own password back on with "password_login": true.
    out["password_login"] = a.get("password_login") is True
    return out


def _b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def fetch_certs(team: str) -> dict:
    with urllib.request.urlopen(f"https://{team}/cdn-cgi/access/certs", timeout=8) as r:
        return json.loads(r.read())


def _key(team: str, kid: str):
    """Cloudflare's signing key with this id. Keys rotate, so an unknown id means look
    again, but not more than once a minute."""
    with _lock:
        fresh = _keys["team"] == team and time.time() - _keys["at"] < 3600
        if not (fresh and kid in _keys["by_kid"]) and not (fresh and time.time() - _keys["at"] < 60):
            by = {}
            for k in fetch_certs(team).get("keys", []):
                if k.get("kty") == "RSA":
                    by[k["kid"]] = rsa.RSAPublicNumbers(int.from_bytes(_b64(k["e"]), "big"),
                                                        int.from_bytes(_b64(k["n"]), "big")).public_key()
            _keys.update(at=time.time(), team=team, by_kid=by)
        return _keys["by_kid"].get(kid)


def verify(token: str, conf: dict) -> str:
    """The signed-in address, if `token` is a valid Access statement for the owner.
    Raises ValueError with the reason otherwise."""
    try:
        h64, p64, s64 = token.split(".")
        head, claims, sig = json.loads(_b64(h64)), json.loads(_b64(p64)), _b64(s64)
    except (ValueError, TypeError):
        raise ValueError("the sign-in statement is malformed")
    if head.get("alg") != "RS256":
        raise ValueError("the sign-in statement uses an unexpected algorithm")
    try:
        key = _key(conf["team"], head.get("kid", ""))
    except OSError as e:
        raise ValueError(f"Cloudflare's signing keys could not be fetched ({e})")
    if key is None:
        raise ValueError("the sign-in statement is signed with an unknown key")
    try:
        key.verify(sig, f"{h64}.{p64}".encode(), padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise ValueError("the sign-in statement's signature does not verify")
    now = time.time()
    aud = claims.get("aud")
    if conf["aud"] not in (aud if isinstance(aud, list) else [aud]):
        raise ValueError("the sign-in statement is for another application")
    if claims.get("iss") != f"https://{conf['team']}":
        raise ValueError("the sign-in statement comes from another issuer")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < now or claims.get("nbf", 0) > now + 60:
        raise ValueError("the sign-in statement has expired or is not yet valid")
    email = str(claims.get("email", "")).strip().lower()
    if email != conf["email"]:
        raise ValueError("this account is not the owner's")
    return email


_seen: set = set()


def admit(token: str, conf: dict, log=print) -> str:
    """`verify`, and one log line per new sign-in or refusal: who, never the statement."""
    mark = hash(token)
    try:
        email = verify(token, conf)
    except ValueError as err:
        if mark not in _seen:
            log(f"access: refused under {conf['hostname']}: {err}", flush=True)
        _seen.add(mark)
        raise
    if mark not in _seen:
        log(f"access: the owner signed in under {conf['hostname']}", flush=True)
    if len(_seen) > 500:
        _seen.clear()
    _seen.add(mark)
    return email
