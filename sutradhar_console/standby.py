# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The standby console: the owner's answer page on the laptop, for when the server
cannot be reached.

It listens on this machine only. It reads the working copy, and an answer given here is
signed with the owner's key and put in the outbox; the laptop's runner sends it to the
server when that is reachable again. While the server is reachable this console
takes no work and points at the main one.

The owner's key on this machine rests encrypted under a password chosen here. It is
unlocked into this process's memory at sign-in and forgotten at sign-out or restart.

    python -m sutradhar_console.standby [--port 8747]
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.request
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from sutradhar_agent import local
from sutradhar_agent.client import ApiError, Client, Offline, console_url
from sutradhar_db import signing

from . import decisions

HERE = Path(__file__).resolve().parent
VERSION = (HERE.parent / "VERSION").read_text(encoding="utf-8").strip()
COOKIE = "sutradhar_standby"
SESSION_HOURS = 12
LOOPBACK = ("127.0.0.1", "::1")

templates = Jinja2Templates(directory=HERE / "templates")


class State:
    owner: signing.Writer | None = None     # unlocked key, in memory only
    sessions: dict = {}
    failures: list = []
    probe: tuple = (0.0, False)
    lock = threading.Lock()


S = State()
app = FastAPI(title="Sutradhar standby", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.middleware("http")
async def this_machine_only(request: Request, call_next):
    """Refuse anything that is not a browser on this machine talking to this machine by
    its own name. The second half stops a web page from reaching us under another name."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if (request.client is None or request.client.host not in LOOPBACK
            or host not in ("127.0.0.1", "localhost", "::1")):
        return JSONResponse({"detail": "the standby console answers this machine only"}, status_code=403)
    return await call_next(request)


# ---------------------------------------------------------------- the server

def home_reachable() -> bool:
    now = time.time()
    if now - S.probe[0] < 5:
        return S.probe[1]
    try:
        with urllib.request.urlopen(console_url() + "/api/health", timeout=2.5) as r:
            ok = bool(json.loads(r.read()).get("ok"))
    except Exception:
        ok = False
    S.probe = (now, ok)
    return ok


def registered_marker() -> Path:
    return signing.keys_dir() / "owner.registered"


def key_registered() -> bool:
    """True once the server has confirmed it knows this machine's owner key. Asked
    once, with a request signed by that key; the answer is remembered."""
    pub = signing.locked_public("owner")
    if not pub:
        return False
    m = registered_marker()
    if m.is_file() and m.read_text(encoding="utf-8").strip() == pub["key_id"]:
        return True
    if S.owner is None or not home_reachable():
        return False
    api = Client.__new__(Client)
    api.w, api.url = S.owner, console_url()
    try:
        ok = api.call("GET", "/api/whoami", timeout=6).get("writer") == "owner"
    except (ApiError, Offline):
        return False
    if ok:
        m.write_text(pub["key_id"] + "\n", encoding="utf-8")
    return ok


# ---------------------------------------------------------------- the working copy

FRONT = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.S)


def read_ticket(path: Path) -> dict | None:
    m = FRONT.match(path.read_text(encoding="utf-8").replace("\r\n", "\n"))
    if not m:
        return None
    f: dict = {}
    for line in m.group(1).split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, _, v = line.partition(":")
        v = v.strip()
        try:
            f[k.strip()] = json.loads(v) if v[:1] in ('"', "[") else v
        except ValueError:
            f[k.strip()] = v
    f["_log"] = m.group(2).partition("## Log")[2].strip()
    f["_queued"] = []
    return f


def queued_events() -> list[dict]:
    """Writes waiting in the outbox, oldest first, as their signed bodies."""
    out = []
    for p in local.Outbox().pending():
        item = json.loads(p.read_text(encoding="utf-8"))
        if item.get("path") == "/api/events":
            out.append(json.loads(item["envelope"]["body"]))
    return out


def refused_events() -> list[dict]:
    d = local.Outbox().dir / "refused"
    out = []
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        item = json.loads(p.read_text(encoding="utf-8"))
        if item.get("path") == "/api/events":
            out.append({**json.loads(item["envelope"]["body"]), "refused": item.get("refused", "")})
    return out


def tickets() -> dict[str, dict]:
    """Every ticket in the working copy, with the queued writes already applied so that
    what was answered here does not ask again."""
    out = {}
    d = local.working_copy() / "tickets"
    for p in sorted(d.glob("T-*.md")) if d.is_dir() else []:
        t = read_ticket(p)
        if t:
            out[p.stem] = t
    for e in queued_events():
        t = out.get(e["ticket"])
        if e["kind"] == "ticket.created":
            t = out[e["ticket"]] = {**e["payload"]["fields"], "_log": "", "_queued": []}
        elif t is None:
            continue
        elif e["kind"] == "ticket.changed":
            t.update(e["payload"]["set"])
        t["_queued"].append(e)
    return out


def synced() -> str:
    f = local.working_copy() / "SYNCED"
    return f.read_text(encoding="utf-8").strip() if f.is_file() else ""


def say(e: dict) -> str:
    p = e["payload"]
    if e["kind"] == "ticket.note":
        return p.get("text", "")
    if e["kind"] == "ticket.changed":
        return p.get("note") or "; ".join(f"{k} → {v}" for k, v in p["set"].items())
    return "opened"


# ---------------------------------------------------------------- the owner's session

class NeedLogin(Exception):
    pass


@app.exception_handler(NeedLogin)
def need_login(request: Request, exc: NeedLogin):
    return RedirectResponse("/login" if signing.locked_public("owner") else "/setup", status_code=303)


def owner(request: Request) -> str:
    if S.owner is None or S.sessions.get(request.cookies.get(COOKIE) or "", 0) < time.time():
        raise NeedLogin()
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
            raise HTTPException(403, "cross-site request refused")
    return "owner"


def throttled() -> bool:
    now = time.time()
    S.failures[:] = [t for t in S.failures if now - t < 300]
    return len(S.failures) >= 8


def enter(request: Request, w: signing.Writer) -> RedirectResponse:
    token = secrets.token_urlsafe(32)
    with S.lock:
        S.owner = w
        S.sessions.clear()                  # one browser at a time holds the unlocked key
        S.sessions[token] = time.time() + SESSION_HOURS * 3600
    resp = RedirectResponse("/waiting", status_code=303)
    resp.set_cookie(COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, samesite="strict")
    return resp


def gate(request: Request, mode: str, error: str = "", status: int = 200) -> HTMLResponse:
    return templates.TemplateResponse(request, "login.html",
                                      {"mode": mode, "error": error, "version": VERSION}, status_code=status)


@app.get("/setup", response_class=HTMLResponse)
def setup_form(request: Request):
    if signing.locked_public("owner"):
        return RedirectResponse("/login", status_code=303)
    return gate(request, "standby-setup")


@app.post("/setup")
def setup(request: Request, password: str = Form(...), again: str = Form(...)):
    if signing.locked_public("owner"):
        return RedirectResponse("/login", status_code=303)
    if len(password) < 12:
        return gate(request, "standby-setup", "Use at least 12 characters.", 400)
    if password != again:
        return gate(request, "standby-setup", "The two entries differ.", 400)
    return enter(request, signing.create_locked_writer("owner", password))


@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    if not signing.locked_public("owner"):
        return RedirectResponse("/setup", status_code=303)
    return gate(request, "standby-login")


@app.post("/login")
def login(request: Request, password: str = Form(...)):
    if not signing.locked_public("owner"):
        return RedirectResponse("/setup", status_code=303)
    if throttled():
        return gate(request, "standby-login", "Too many attempts. Wait five minutes.", 429)
    w = signing.unlock_writer("owner", password)
    if w is None:
        S.failures.append(time.time())
        return gate(request, "standby-login", "That did not match.", 401)
    return enter(request, w)


@app.post("/logout")
def logout(_: str = Depends(owner)):
    with S.lock:
        S.owner = None
        S.sessions.clear()
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


@app.get("/sw.js")
def service_worker():
    return FileResponse(HERE / "static" / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health():
    return {"ok": True, "standby": True, "version": VERSION}


# ---------------------------------------------------------------- pages

def page(request: Request, name: str, **ctx) -> HTMLResponse:
    pub = signing.locked_public("owner") or {}
    return templates.TemplateResponse(request, name, {
        "version": VERSION, "home_up": home_reachable(), "home_url": console_url(),
        "registered": key_registered(), "public_key": pub.get("public_key", ""),
        "synced": synced(), "queued": len(local.Outbox().pending()), "refused": refused_events(),
        "say": say, **ctx})


@app.get("/", response_class=HTMLResponse)
def home(_: str = Depends(owner)):
    return RedirectResponse("/waiting", status_code=303)


@app.get("/waiting", response_class=HTMLResponse)
def waiting(request: Request, _: str = Depends(owner)):
    rows = [{"id": i, "title": t.get("title", ""), "lane": t.get("lane", ""), "priority": t.get("priority", ""),
             "needs": t.get("next_step", "")}
            for i, t in tickets().items() if t.get("status") == "waiting-owner"]
    urgent = [r for r in rows if r["priority"] == "urgent"]
    lanes: dict[str, list] = {}
    for r in sorted(rows, key=lambda r: (r["lane"], r["id"])):
        if r["priority"] != "urgent":
            lanes.setdefault(r["lane"], []).append(r)
    return page(request, "standby.html", urgent=urgent, lanes=lanes, total=len(rows))


@app.get("/ticket/{tid}", response_class=HTMLResponse)
def ticket(request: Request, tid: str, _: str = Depends(owner)):
    t = tickets().get(tid)
    if not t:
        raise HTTPException(404, "that ticket is not in the working copy")
    return page(request, "standby_ticket.html", t=t, tid=tid)


@app.post("/ticket/{tid}/answer")
def answer(request: Request, tid: str, action: str = Form(...), text: str = Form(""),
           _: str = Depends(owner)):
    if home_reachable():
        raise HTTPException(409, "The server is reachable again. Answer in the main console.")
    if not key_registered():
        raise HTTPException(409, "This machine's owner key is not registered on the server yet, "
                                 "so an answer given here could not be stored.")
    t = tickets().get(tid)
    if not t:
        raise HTTPException(404, "that ticket is not in the working copy")
    try:
        kind, payload = decisions.owner_change(t, action, text)
    except ValueError as err:
        raise HTTPException(400, str(err))
    w = S.owner
    local.Outbox().add("/api/events", Client._envelope(w, signing.make_body(w.name, tid, kind, payload)))
    status = payload["set"]["status"] if kind == "ticket.changed" else t.get("status", "")
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"ticket": tid, "queued": True, "status": status})
    return RedirectResponse(request.headers.get("referer") or "/waiting", status_code=303)


def main() -> int:
    import argparse
    import uvicorn
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8747)
    ap.add_argument("--log", default="", help="append output to this file (needed when started without a window)")
    a = ap.parse_args()
    if a.log:
        Path(a.log).parent.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(a.log, "a", buffering=1, encoding="utf-8")
    print(f"{dt.datetime.now().isoformat(timespec='seconds')} standby console {VERSION} on 127.0.0.1:{a.port}")
    # The address is fixed here on purpose: this console never listens beyond this machine.
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_config=None, access_log=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
