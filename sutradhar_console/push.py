# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Notifications to the owner's own devices (Web Push).

A browser that turns notifications on gives the console an address at its push service
and a public key. To notify it, the console encrypts a short message to that key and
posts it to that address. The push service carries it but cannot read it; only that
browser can (RFC 8291). The console proves who it is to the push service with a signing
key of its own (VAPID, RFC 8292), made on first use and kept in the console's config
folder with owner-only permissions.

Sending is done on a background thread so that nothing waits on a push service.
Standard library plus `cryptography`.
"""
from __future__ import annotations

import base64
import contextlib
import http.client
import json
import logging
import os
import queue
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import logs

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import auth


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _raw_public(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def server_key() -> ec.EllipticCurvePrivateKey:
    """The console's own key for push services. Made once."""
    p = auth.conf_dir() / "push-key.json"
    if p.is_file():
        return ec.derive_private_key(int(json.loads(p.read_text(encoding="utf-8"))["d"], 16), ec.SECP256R1())
    key = ec.generate_private_key(ec.SECP256R1())
    auth.OwnerAuth._write(p, json.dumps({"d": format(key.private_numbers().private_value, "x")}))
    return key


def public_key() -> str:
    """What a browser needs in order to subscribe."""
    return b64(_raw_public(server_key()))


def _hkdf(salt: bytes, ikm: bytes, info: bytes, n: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(ikm)


def encrypt(message: bytes, p256dh: str, auth_secret: str, salt: bytes | None = None,
            sender: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """The body of a push request, readable only by the browser that holds the keys."""
    ua_public = unb64(p256dh)
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    as_public = _raw_public(sender)
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = _hkdf(unb64(auth_secret), shared, b"WebPush: info\0" + ua_public + as_public, 32)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\0", 12)
    box = AESGCM(cek).encrypt(nonce, message + b"\x02", None)          # 0x02 marks the only record
    return salt + (4096).to_bytes(4, "big") + bytes([len(as_public)]) + as_public + box


def decrypt(body: bytes, receiver: ec.EllipticCurvePrivateKey, auth_secret: str) -> bytes:
    """What the browser does on arrival. Here so the tests can prove a round trip."""
    salt, n = body[:16], body[20]
    as_public, box = body[21:21 + n], body[21 + n:]
    shared = receiver.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    ikm = _hkdf(unb64(auth_secret), shared, b"WebPush: info\0" + _raw_public(receiver) + as_public, 32)
    plain = AESGCM(_hkdf(salt, ikm, b"Content-Encoding: aes128gcm\0", 16)).decrypt(
        _hkdf(salt, ikm, b"Content-Encoding: nonce\0", 12), box, None)
    return plain.rstrip(b"\0")[:-1]


def authorization(endpoint: str, contact: str, key: ec.EllipticCurvePrivateKey | None = None) -> str:
    """The console's signed statement for this push service, good for twelve hours."""
    key = key or server_key()
    u = urllib.parse.urlsplit(endpoint)
    signed = b64(json.dumps({"typ": "JWT", "alg": "ES256"}).encode()) + "." + b64(json.dumps(
        {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": contact}).encode())
    r, s = decode_dss_signature(key.sign(signed.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={signed}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={b64(_raw_public(key))}"


def allowed_endpoint(endpoint: str) -> bool:
    """A push address is an https URL at a public host name. Refuses anything that could
    make the console call a machine on its own networks."""
    u = urllib.parse.urlsplit(endpoint)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or "." not in host or host.replace(".", "").isdigit() or ":" in host:
        return False
    return not host.endswith((".local", ".internal", ".lan", ".home", ".localhost"))


def dial(address, timeout=None, source_address=None):
    """Connect to a push service without waiting on an address family that does not work
    here. The standard library tries a name's addresses one after another with the full
    timeout each, IPv6 first; on a host with no IPv6 route that held every notification
    back by a minute. IPv4 first, and a few seconds at most per address."""
    host, port = address
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    found.sort(key=lambda a: a[0] != socket.AF_INET)
    last = OSError(f"no address for {host}")
    for family, kind, proto, _, addr in found:
        s = socket.socket(family, kind, proto)
        try:
            s.settimeout(4)
            s.connect(addr)
            s.settimeout(timeout)
            return s
        except OSError as e:
            last = e
            s.close()
    raise last


class _Connection(http.client.HTTPSConnection):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._create_connection = dial


class _Handler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Connection, req)


send = urllib.request.build_opener(_Handler()).open


def post(sub: dict, payload: dict, contact: str, urgent: bool = False) -> int:
    """Send one notification to one browser. Returns the push service's status.
    Always sent as high urgency: at "normal" a phone's push service holds the message
    until the phone next wakes, which the owner saw as minutes of delay. Everything sent
    here is addressed to a person who is waiting for it."""
    body = encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8"), sub["p256dh"], sub["auth"])
    req = urllib.request.Request(sub["endpoint"], data=body, method="POST", headers={
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": "86400",
        "Urgency": "high", "Authorization": authorization(sub["endpoint"], contact)})
    try:
        with send(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0


class Sender:
    """Takes notifications from the console and delivers them in the background."""

    def __init__(self, pool, contact, log=logs.line, on_gone=None):
        self.pool, self.contact, self.log, self.on_gone = pool, contact, log, on_gone
        self.q: queue.Queue = queue.Queue(maxsize=200)
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        """Starts the thread that delivers. Whoever starts it also stops it (the console's workers do both)."""
        if not self.alive():
            with self.q.mutex:              # a word to stop left from an earlier stop is not for this thread
                kept = [x for x in self.q.queue if x is not None]
                self.q.queue.clear()
                self.q.queue.extend(kept)
            self.thread = threading.Thread(target=self._run, name="sutradhar-push", daemon=True)
            self.thread.start()

    def stop(self, timeout: float = 5.0) -> bool:
        """Ends the thread once it has sent what waits in the queue. Returns whether it has ended within `timeout`
        seconds; if not, it ends when it comes to the word to stop (it is a daemon thread and holds nothing up)."""
        if self.thread is None:
            return True
        try:
            self.q.put_nowait(None)
        except queue.Full:                  # a full queue: one waiting notification gives way to the word to stop
            with contextlib.suppress(queue.Empty):
                self.q.get_nowait()
            with contextlib.suppress(queue.Full):
                self.q.put_nowait(None)
        self.thread.join(timeout)
        return not self.thread.is_alive()

    def alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def notify(self, title: str, body: str, url: str = "/waiting", tag: str = "", urgent: bool = False) -> None:
        try:
            self.q.put_nowait(({"title": title[:80], "body": body[:240], "url": url, "tag": tag}, urgent))
        except queue.Full:
            self.log("push: queue full, a notification was dropped", level=logging.WARNING)

    def deliver(self, payload: dict, urgent: bool = False) -> dict:
        """Send to every device now. Returns {endpoint host: status}."""
        out = {}
        with self.pool.connection() as c:
            subs = c.execute("select endpoint, p256dh, auth, label from push_subscriptions").fetchall()
        for s in subs:
            status = post(s, payload, self.contact(), urgent)
            host = urllib.parse.urlsplit(s["endpoint"]).netloc
            out[host] = status
            with self.pool.connection() as c:
                if status in (404, 410):                  # the browser unsubscribed or is gone
                    c.execute("delete from push_subscriptions where endpoint = %s", (s["endpoint"],))
                    if self.on_gone:
                        gone = s.get("label") or host
                        threading.Thread(target=lambda: self.on_gone(gone), daemon=True).start()
                elif 200 <= status < 300:
                    c.execute("update push_subscriptions set last_ok_at = now(), failures = 0 where endpoint = %s", (s["endpoint"],))
                else:
                    c.execute("update push_subscriptions set failures = failures + 1 where endpoint = %s", (s["endpoint"],))
            if not 200 <= status < 300:
                self.log(f"push: {host} answered {status or 'nothing'}", level=logging.WARNING)
        return out

    def _run(self) -> None:
        while True:
            item = self.q.get()
            if item is None:                              # the word to stop
                return
            payload, urgent = item
            try:
                self.deliver(payload, urgent)
            except Exception as e:                        # never let one failure stop the thread
                self.log(f"push: a notification could not be sent ({logs.where(e)})", level=logging.WARNING)
