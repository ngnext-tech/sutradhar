# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Who is talking to the console.

Two kinds of caller:
  * the owner, in a browser: a password, then a long-lived session cookie;
  * a runner or agent, over the API: every request signed with its own writer key.

The owner's password is set once with a one-time setup code that the console writes to a
file on the server. Only someone who can read that file can claim the console.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

from sutradhar_db import signing

SESSION_DAYS = 90
MAX_CLOCK_SKEW = 300


def conf_dir() -> Path:
    return Path(os.environ.get("NG_NEXT_SUTRADHAR_CONF", Path.home() / ".config" / "sutradhar"))


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


class OwnerAuth:
    def __init__(self):
        self.path = conf_dir() / "console.json"
        self.code_path = conf_dir() / "console-setup-code"
        self.lock = threading.Lock()
        self.failures: list[float] = []
        self.d = {"password": None, "sessions": {}}
        if self.path.is_file():
            self.d = json.loads(self.path.read_text(encoding="utf-8"))
        if not self.d["password"] and not self.code_path.is_file():
            self._write(self.code_path, secrets.token_urlsafe(18) + "\n")

    @staticmethod
    def _write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)

    def _save(self) -> None:
        self._write(self.path, json.dumps(self.d))

    def setup_pending(self) -> bool:
        return not self.d["password"]

    def _throttled(self) -> bool:
        now = time.time()
        self.failures = [t for t in self.failures if now - t < 300]
        return len(self.failures) >= 8

    def set_password(self, code: str, password: str) -> str:
        """Returns '' on success, otherwise the reason."""
        with self.lock:
            if not self.setup_pending():
                return "A password is already set."
            if self._throttled():
                return "Too many attempts. Wait five minutes."
            want = self.code_path.read_text(encoding="utf-8").strip() if self.code_path.is_file() else ""
            if not want or not hmac.compare_digest(want, code.strip()):
                self.failures.append(time.time())
                return "The setup code does not match."
            if len(password) < 12:
                return "Use at least 12 characters."
            salt = os.urandom(16)
            self.d["password"] = {"salt": salt.hex(), "hash": _scrypt(password, salt).hex()}
            self._save()
            self.code_path.unlink(missing_ok=True)
            return ""

    def check_password(self, password: str) -> bool:
        with self.lock:
            p = self.d["password"]
            if not p or self._throttled():
                return False
            ok = hmac.compare_digest(_scrypt(password, bytes.fromhex(p["salt"])).hex(), p["hash"])
            if not ok:
                self.failures.append(time.time())
            return ok

    def new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = time.time()
            self.d["sessions"] = {k: v for k, v in self.d["sessions"].items() if v > now}
            self.d["sessions"][_sha(token)] = now + SESSION_DAYS * 86400
            self._save()
        return token

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        return self.d["sessions"].get(_sha(token), 0) > time.time()

    def drop(self, token: str | None) -> None:
        if token:
            with self.lock:
                self.d["sessions"].pop(_sha(token), None)
                self._save()


def verify_signed_request(keys: dict, headers, method: str, path: str, body: bytes) -> str:
    """Name of the writer that signed this request, or raise ValueError."""
    name = headers.get("x-sutradhar-writer", "")
    key_id = headers.get("x-sutradhar-key", "")
    when = headers.get("x-sutradhar-time", "")
    sig = headers.get("x-sutradhar-sig", "")
    k = keys.get(key_id)
    if not k or k["writer"] != name:
        raise ValueError("unknown writer or key")
    try:
        t = dt.datetime.fromisoformat(when)
        raw = base64.b64decode(sig)
    except ValueError:
        raise ValueError("bad time or signature header")
    if abs((dt.datetime.now(dt.timezone.utc) - t).total_seconds()) > MAX_CLOCK_SKEW:
        raise ValueError("request time is too far from the server's clock")
    if not signing.verify(bytes(k["pubkey"]), signing.request_string(method, path, when, body), raw):
        raise ValueError("request signature does not verify")
    return name
