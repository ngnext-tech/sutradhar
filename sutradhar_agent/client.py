# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Talking to the console from a runner, a hook or an agent's own command line.

Every request is signed with the caller's writer key. Standard library plus the signing
module; no database driver, so this is all a laptop needs.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from sutradhar_db import signing


class ApiError(Exception):
    def __init__(self, status: int, detail: str, body: dict | None = None):
        super().__init__(f"{status}: {detail}")
        self.status, self.detail, self.body = status, detail, body or {}


class Offline(Exception):
    """The console could not be reached at all."""


def console_url() -> str:
    url = os.environ.get("NG_NEXT_SUTRADHAR_URL", "")
    if not url and os.environ.get("NG_NEXT_SUTRADHAR_DATA"):
        from . import settings                 # the one guarded read: a broken file keeps the address it last had
        url = str(settings.load().get("console_url") or "")
    if not url:
        from . import settings
        url = settings.installed_console_url()         # on the server itself: where its own console listens
    if not url:
        raise RuntimeError("no console address: set NG_NEXT_SUTRADHAR_URL, or console_url in settings.json")
    return url.rstrip("/")


class Client:
    def __init__(self, writer: str | None = None, url: str | None = None):
        self.w = signing.load_writer(writer or os.environ["NG_NEXT_SUTRADHAR_WRITER"])
        self.url = (url or console_url()).rstrip("/")

    def call(self, method: str, path: str, data: dict | None = None, timeout: int = 30) -> dict:
        body = json.dumps(data).encode("utf-8") if data is not None else b""
        return self.call_raw(method, path, body, timeout, "application/json")

    def call_raw(self, method: str, path: str, body: bytes, timeout: int = 120,
                 content_type: str = "application/octet-stream") -> dict:
        req = urllib.request.Request(self.url + path, data=body or None, method=method,
                                     headers={**signing.sign_request(self.w, method, path, body),
                                              "Content-Type": content_type})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                d = json.loads(e.read())
            except ValueError:
                d = {}
            raise ApiError(e.code, str(d.get("detail", "")) or e.reason, d if isinstance(d, dict) else {})
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            raise Offline(str(e))

    def _open(self, method: str, path: str, timeout: int):
        req = urllib.request.Request(self.url + path, method=method,
                                     headers=signing.sign_request(self.w, method, path, b""))
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, e.reason)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            raise Offline(str(e))

    def call_bytes(self, method: str, path: str, timeout: int = 120) -> bytes:
        with self._open(method, path, timeout) as r:
            return r.read()

    def download(self, path: str, dest: Path, timeout: int = 600) -> None:
        with self._open("GET", path, timeout) as r, open(dest, "wb") as out:
            while True:
                chunk = r.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)

    # ---- writes. Each is signed by `signer` (default: this client's writer) and carries
    # ---- its own id, so sending it twice stores it once.

    @staticmethod
    def _envelope(signer: signing.Writer, body: str) -> dict:
        return {"body": body, "sig": base64.b64encode(signer.sign(body)).decode(), "key_id": signer.key_id}

    def send(self, path: str, envelope: dict) -> dict:
        """Store a signed write. If the server cannot be reached and this machine keeps
        an outbox (NG_NEXT_SUTRADHAR_OUTBOX=1), the write waits there and is replayed later, in order."""
        if os.environ.get("NG_NEXT_SUTRADHAR_OUTBOX") != "1":
            return self.call("POST", path, envelope)
        from .local import Outbox, lane_of
        box = Outbox()
        try:
            if box.pending():
                box.flush(self)                  # older writes first
            if not box.waits(lane_of(envelope)):     # nothing kept in its lane (its ticket, its thread): sent now
                return self.call("POST", path, envelope)
        except Offline:
            pass
        box.add(path, envelope)
        return {"queued": True}

    def event(self, ticket: str, kind: str, payload: dict, signer: signing.Writer | None = None,
              event_id: uuid.UUID | None = None) -> dict:
        s = signer or self.w
        # Written from inside a job (the runner names it to what it starts): the change carries the job's id, so a later
        # attempt of the same job can tell its own earlier work from a change made by anyone else (runner.answer_stands).
        job = os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")
        if job and kind in ("ticket.changed", "ticket.note") and isinstance(payload, dict) and "job" not in payload:
            payload = {**payload, "job": job}
        return self.send("/api/events", self._envelope(s, signing.make_body(s.name, ticket, kind, payload, event_id)))

    def message(self, recipient: str, thread: str, text: str, ticket: str = "",
                signer: signing.Writer | None = None, message_id: uuid.UUID | None = None) -> dict:
        s = signer or self.w
        return self.send("/api/messages", self._envelope(
            s, signing.make_message(s.name, recipient, thread, text, ticket, message_id)))
