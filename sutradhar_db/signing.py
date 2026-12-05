# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Writer identities: one Ed25519 key and one database login per writer.

A writer's credential file holds its private key and its database password. It is
read only by the process acting as that writer and is never printed or logged.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import uuid
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

WRITER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ZERO_HASH = bytes(32)


def keys_dir() -> Path:
    d = os.environ.get("NG_NEXT_SUTRADHAR_KEYS")
    return Path(d) if d else Path.home() / ".config" / "sutradhar" / "writers"


def db_role(name: str) -> str:
    return "sut_" + name.replace("-", "_")


def key_id_of(pub: bytes) -> str:
    return hashlib.sha256(pub).hexdigest()[:16]


@dataclass
class Writer:
    name: str
    key_id: str
    private: Ed25519PrivateKey
    role: str
    password: str

    @property
    def public_bytes(self) -> bytes:
        return self.private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    def sign(self, body: str) -> bytes:
        return self.private.sign(body.encode("utf-8"))


def writer_path(name: str) -> Path:
    if not WRITER_NAME.match(name):
        raise ValueError(f"bad writer name: {name!r}")
    return keys_dir() / f"{name}.json"


def load_writer(name: str) -> Writer:
    p = writer_path(name)
    if not p.is_file():
        raise FileNotFoundError(f"no credential file for writer {name!r} in {keys_dir()}")
    d = json.loads(p.read_text(encoding="utf-8"))
    priv = Ed25519PrivateKey.from_private_bytes(base64.b64decode(d["private_key"]))
    return Writer(d["writer"], d["key_id"], priv, d.get("db_role", ""), d.get("db_password", ""))


def create_writer(name: str, with_login: bool = True) -> Writer:
    """Make a new key (and a database password, for a writer on the server) and
    store them with owner-only permissions."""
    p = writer_path(name)
    if p.exists():
        raise FileExistsError(f"credential file already exists: {p}")
    priv = Ed25519PrivateKey.generate()
    raw = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    w = Writer(name, "", priv, db_role(name) if with_login else "",
               secrets.token_urlsafe(32) if with_login else "")
    w.key_id = key_id_of(w.public_bytes)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"writer": name, "key_id": w.key_id, "db_role": w.role,
                   "db_password": w.password,
                   "private_key": base64.b64encode(raw).decode()}, f)
    return w


# ---- a key kept under the operating system's protection for this user (the owner's key
# ---- on a laptop, where sign-in is by an outside identity service and there is no password)

def kept_path(name: str) -> Path:
    if not WRITER_NAME.match(name):
        raise ValueError(f"bad writer name: {name!r}")
    return keys_dir() / f"{name}.kept.json"


def _dpapi(data: bytes, entropy: bytes, protect: bool) -> bytes:
    """Windows data protection for the signed-in user: the result opens only in that
    user's sessions on this machine. Copying the file elsewhere yields nothing."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]

    def blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    (i, _k1), (e, _k2), o = blob(data), blob(entropy), Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(i), None, ctypes.byref(e), None, None, 1, ctypes.byref(o)):      # 1: never show a prompt
        raise OSError("Windows data protection refused the key")
    try:
        return ctypes.string_at(o.p, o.cb)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(o.p, ctypes.c_void_p))


def create_kept_writer(name: str) -> Writer:
    """Make a new signing key and keep it under the operating system's protection for
    this user. On Windows that is its data protection service; elsewhere, file
    permissions only, and the file says so."""
    p = kept_path(name)
    if p.exists():
        raise FileExistsError(f"a kept key already exists: {p}")
    priv = Ed25519PrivateKey.generate()
    raw = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    w = Writer(name, "", priv, "", "")
    w.key_id = key_id_of(w.public_bytes)
    scheme, box = ("windows-dpapi", _dpapi(raw, b"sutradhar/" + name.encode(), True)) if os.name == "nt"         else ("file-permissions-only", raw)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"writer": name, "key_id": w.key_id, "public_key": w.public_bytes.hex(),
                   "protection": scheme, "kept_key": base64.b64encode(box).decode()}, f)
    return w


def kept_public(name: str) -> dict | None:
    """key_id and public key of a kept writer."""
    p = kept_path(name)
    if not p.is_file():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    return {"key_id": d["key_id"], "public_key": d["public_key"]}


def load_kept_writer(name: str) -> Writer:
    d = json.loads(kept_path(name).read_text(encoding="utf-8"))
    box = base64.b64decode(d["kept_key"])
    raw = _dpapi(box, b"sutradhar/" + name.encode(), False) if d["protection"] == "windows-dpapi" else box
    return Writer(d["writer"], d["key_id"], Ed25519PrivateKey.from_private_bytes(raw), "", "")


def scram_verifier(password: str, iterations: int = 4096) -> str:
    """SCRAM-SHA-256 verifier, so the password itself never reaches the server or its log."""
    salt = os.urandom(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", "sha256").digest()
    b64 = lambda b: base64.b64encode(b).decode()
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def make_body(writer: str, ticket: str, kind: str, payload: dict,
              event_id: uuid.UUID | None = None, at: dt.datetime | None = None) -> str:
    """The exact text that is signed and stored."""
    at = at or dt.datetime.now(dt.timezone.utc)
    return canonical({
        "at": at.astimezone(dt.timezone.utc).isoformat(timespec="microseconds"),
        "id": str(event_id or uuid.uuid4()),
        "kind": kind,
        "payload": payload,
        "ticket": ticket,
        "writer": writer,
    })


def verify(pub: bytes, body: str, sig: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(sig, body.encode("utf-8"))
        return True
    except (InvalidSignature, ValueError):
        return False


def chain_hash(prev: bytes, body: str, sig: bytes) -> bytes:
    return hashlib.sha256(prev + body.encode("utf-8") + sig).digest()


def make_message(sender: str, recipient: str, thread: str, text: str, ticket: str = "",
                 message_id: uuid.UUID | None = None, at: dt.datetime | None = None) -> str:
    """The exact text of a message that is signed and stored."""
    at = at or dt.datetime.now(dt.timezone.utc)
    return canonical({
        "at": at.astimezone(dt.timezone.utc).isoformat(timespec="microseconds"),
        "id": str(message_id or uuid.uuid4()),
        "recipient": recipient, "sender": sender, "text": text,
        "thread": thread, "ticket": ticket,
    })


# ---- signed HTTP requests: how a runner or an agent proves who it is to the console

def request_string(method: str, path: str, when: str, body: bytes) -> str:
    return f"{method.upper()}\n{path}\n{when}\n{hashlib.sha256(body).hexdigest()}"


def sign_request(w: Writer, method: str, path: str, body: bytes) -> dict:
    when = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    sig = w.sign(request_string(method, path, when, body))
    return {"X-Sutradhar-Writer": w.name, "X-Sutradhar-Key": w.key_id,
            "X-Sutradhar-Time": when, "X-Sutradhar-Sig": base64.b64encode(sig).decode()}
