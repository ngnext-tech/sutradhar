# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The standby console: the owner's answer page on the laptop, for when the server
cannot be reached.

It listens on this machine only. The owner reaches it under its own public name, through
a tunnel this machine dials out (nothing can connect in), behind the same Cloudflare
Access sign-in as the main console; every request is checked here against that sign-in.
There is no password.

It reads the working copy, and an answer given here is signed with the owner's key and
put in the outbox; the laptop's runner sends it to the server when that is reachable
again. While the server is reachable this console takes no work and points at the
main one.

The owner's key on this machine is kept under Windows' own protection for the signed-in
user. It is made the first time the owner signs in here.

    python -m sutradhar_console.standby [--port 8747]
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import urllib.request
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from sutradhar_agent import about, local, settings
from sutradhar_agent.client import ApiError, Client, Offline, console_url
from sutradhar_db import signing

from . import access, decisions

HERE = Path(__file__).resolve().parent
VERSION = (HERE.parent / "VERSION").read_text(encoding="utf-8").strip()
BLOCK = "access_standby"
SUBMISSION = re.compile(r"[A-Za-z0-9-]{8,64}")                           # as the main console reads it
UUID_TEXT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")     # a write's id, as signed
# A write the page showed: its id and the digest of its signed body (an id is the writer's to choose, and a second write
# under a stored id is refused while the first stands, so the id alone does not say what was shown).
SHOWN_WRITE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:[0-9a-f]{32}")


def body_digest(body: str) -> str:
    """The digest a shown write is named by: of its signed body, as the server stores it (app.shown_writes_stored)."""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]
STANDBY_WRITES = uuid.UUID("5b0d6a1e-3c2f-4e8b-9a71-0984c0ffee04")      # a write's id from its form submission
LOOPBACK = ("127.0.0.1", "::1")
# How the web server is run. proxy_headers off: the tunnel program adds the visitor's
# address in a header, and the server would otherwise report that as the caller, so the
# "this machine only" rule would turn away every request that came through the tunnel.
SERVER = dict(host="127.0.0.1", log_config=None, access_log=False, proxy_headers=False)

templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals["made"] = about.foot
templates.env.globals["new_sub"] = lambda: str(uuid.uuid4())     # a submission id made with the page (0.9.88)
templates.env.filters["machine_words"] = about.machine_words      # base.html names machines without "runner-"


class State:
    probe: tuple = (0.0, False)


S = State()
app = FastAPI(title="Sutradhar standby", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.middleware("http")
async def signed_in_owner_only(request: Request, call_next):
    """Three rules. The connection must come from this machine (the tunnel program runs
    here). A request under the public name must carry a valid Access statement for the
    owner. A request to this machine's own address gets the health line and nothing else:
    the browser is sent to the public name, where the sign-in is."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
    if request.client is None or request.client.host not in LOOPBACK:
        return JSONResponse({"detail": "the standby console answers this machine only"}, status_code=403)
    conf = access.settings(BLOCK)
    if conf and host == conf["hostname"]:
        try:
            request.state.owner = access.admit(request.headers.get("cf-access-jwt-assertion") or "", conf)
        except ValueError as err:
            return JSONResponse({"detail": f"refused: {err}"}, status_code=403)
    elif host in ("127.0.0.1", "localhost", "::1"):
        if request.url.path != "/api/health":
            if not conf:
                return JSONResponse({"detail": "the standby console's sign-in is not set up on this machine"}, status_code=503)
            return RedirectResponse(f"https://{conf['hostname']}{request.url.path}", status_code=303)
    else:
        return JSONResponse({"detail": "the standby console does not answer to that name"}, status_code=403)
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


def owner_key() -> signing.Writer:
    """The owner's key on this machine; made at the owner's first sign-in here."""
    if signing.kept_public("owner") is None:
        try:
            return signing.create_kept_writer("owner")
        except FileExistsError:
            pass
    return signing.load_kept_writer("owner")


def key_registered() -> bool:
    """True once the server has confirmed it knows this machine's owner key. Asked
    with a request signed by that key; a yes is remembered."""
    w = owner_key()
    m = registered_marker()
    if m.is_file() and m.read_text(encoding="utf-8").strip() == w.key_id:
        return True
    if not home_reachable():
        return False
    api = Client.__new__(Client)
    api.w, api.url = w, console_url()
    try:
        ok = api.call("GET", "/api/whoami", timeout=6).get("writer") == "owner"
    except (ApiError, Offline):
        return False
    if ok:
        m.write_text(w.key_id + "\n", encoding="utf-8")
    return ok


# ---------------------------------------------------------------- the working copy

FRONT = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.S)


FIELD_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")      # as the server takes them (app.FIELD_NAME)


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
        if not FIELD_NAME.fullmatch(k) or k in f:
            continue            # only a plain name, as written, and only its first line: nothing shows over a field
        try:
            f[k] = json.loads(v) if v[:1] in ('"', "[") else v
        except ValueError:
            f[k] = v
    f["_log"] = m.group(2).partition("## Log")[2].strip()
    f["_queued"] = []
    return f


def queued_events() -> list[dict]:
    """Writes waiting in the outbox, oldest first, as their signed bodies."""
    out = []
    for p in local.Outbox().pending():
        item = json.loads(p.read_text(encoding="utf-8"))
        if item.get("path") == "/api/events":
            out.append({**json.loads(item["envelope"]["body"]), "_digest": body_digest(item["envelope"]["body"])})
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
    seqs = synced_seqs()
    for p in sorted(d.glob("T-*.md")) if d.is_dir() else []:
        t = read_ticket(p)
        if t:
            t["_seq"] = seqs.get(p.stem)       # the ticket as this copy shows it; an Answer says so
            out[p.stem] = t
    for e in queued_events():
        if not UUID_TEXT.fullmatch(str(e.get("id") or "")):
            continue            # no well-formed id: it cannot be named in his Answer, so it is not shown either
        t = out.get(e["ticket"])
        if e["kind"] == "ticket.created":
            t = out[e["ticket"]] = {**e["payload"]["fields"], "_log": "", "_queued": [], "_seq": 0}
        elif t is None:
            continue
        elif e["kind"] == "ticket.changed":
            # A plain field of the ticket, never this page's own marks: a queued `sut set T-x _seq=99999` would
            # otherwise make the page, and the Answer given on it, claim a version of the ticket he never read; and a
            # name the server refuses ("next_step " with a space) would show beside, or over, the real field.
            t.update({k: v for k, v in (e["payload"].get("set") or {}).items() if FIELD_NAME.fullmatch(str(k))})
        t["_queued"].append(e)
    for t in out.values():
        # What this page shows, said in its Answer: the event number of the last refresh, and the queued writes of
        # others it already applied ("12+id,id"). The server does not count those as changed after he read it; a
        # write queued after the page was drawn is not in the list, and still refuses his answer.
        # Only writes this page applied (a change, a new ticket): a queued import is not shown, so it is not named, and
        # the server counts it as a change after he read the ticket.
        # His own included: what a queued write says of its writer is not checked here, so one that claims to be his
        # is named like any other, and the server refuses the Answer if it was not stored (his real ones are, first).
        ids = [f"{e.get('id')}:{e.get('_digest')}" for e in t.get("_queued", []) if e.get("id")
               and e.get("_digest") and e.get("kind") in ("ticket.changed", "ticket.created")]
        t["_seen"] = (str(t["_seq"]) + ("+" + ",".join(ids) if ids else "")) if t.get("_seq") is not None else None
    return out


def synced_seqs() -> dict:
    """Each ticket's event number on the server at this machine's last refresh (kept by the sync, local.Sync)."""
    try:
        seqs = json.loads((local.state_dir() / "sync.json").read_text(encoding="utf-8")).get("seqs")
    except (OSError, ValueError, AttributeError):
        return {}
    return seqs if isinstance(seqs, dict) else {}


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


# ---------------------------------------------------------------- the owner

def owner(request: Request) -> str:
    if not getattr(request.state, "owner", ""):
        raise HTTPException(403, "sign in under the standby console's public name")
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
            raise HTTPException(403, "cross-site request refused")
    return "owner"


@app.post("/logout")
def logout(_: str = Depends(owner)):
    return RedirectResponse("/cdn-cgi/access/logout", status_code=303)


@app.get("/sw.js")
def service_worker():
    return FileResponse(HERE / "static" / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health():
    return {"ok": True, "standby": True, "version": VERSION}


# ---------------------------------------------------------------- pages

def page(request: Request, name: str, **ctx) -> HTMLResponse:
    registered = key_registered()            # also makes the key at the first sign-in
    pub = signing.kept_public("owner") or {}
    return templates.TemplateResponse(request, name, {
        "version": VERSION, "home_up": home_reachable(), "home_url": console_url(),
        "registered": registered, "public_key": pub.get("public_key", ""),
        "synced": synced(), "queued": len(local.Outbox().pending()), "refused": refused_events(),
        "say": say, "server_name": settings.server(), "server_name_cap": settings.Server(),
        # the console's own frame (base.html): its sidebar, with the pages only the server serves shown as needing it
        "standby": True, "tab": "waiting",
        "waiting_count": sum(1 for t in tickets().values() if t.get("status") == "waiting-owner"), **ctx})


@app.get("/", response_class=HTMLResponse)
def home(_: str = Depends(owner)):
    return RedirectResponse("/waiting", status_code=303)


@app.get("/waiting", response_class=HTMLResponse)
def waiting(request: Request, _: str = Depends(owner)):
    # A field the working copy holds as something other than words (a list, a number) is drawn as it is stored, and
    # one it holds as nothing as nothing: such a ticket must not take the page away, least of all while the server is
    # away, and what it asks must not be hidden from him while his answer still counts as given to it (reviews of 0.9.90).
    def word(v) -> str:
        return v if isinstance(v, str) else "" if v is None else json.dumps(v, ensure_ascii=False)
    rows = [{"id": i, "title": word(t.get("title")), "lane": word(t.get("lane")), "priority": word(t.get("priority")),
             "needs": word(t.get("next_step")), "seen": t.get("_seen")}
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
    # The form carries its submission id from the page itself, so an Answer sent again after a lost response is one
    # write even with the page's script off (0.9.88); the script, when it runs, sends its own.
    return page(request, "standby_ticket.html", t=t, tid=tid, sub=str(uuid.uuid4()))


def stale_code() -> str:
    """Why this standby takes no answer, or "": its files were updated to another version while it kept running the
    code it started with. That code may record his Answer in a way the server no longer acts on (before 0.9.84 an
    Answer was only recorded, and started no work), so it is restarted first."""
    try:
        on_disk = (Path(about.__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if on_disk and on_disk != about.VERSION:
        return (f"This standby console runs {about.VERSION}, but its files are now {on_disk}. Your answer was not "
                "taken: restart the standby (the scheduled task \"Sutradhar standby\") and answer again.")
    return ""


@app.post("/ticket/{tid}/answer")
def answer(request: Request, tid: str, action: str = Form(...), text: str = Form(""), seen: str = Form(""),
           sub: str = Form(""), _: str = Depends(owner)):
    if home_reachable():
        raise HTTPException(409, f"{settings.Server()} is reachable again. Answer in the main console.")
    stale = stale_code()
    if stale:
        raise HTTPException(409, stale)
    if not key_registered():
        raise HTTPException(409, f"This machine's owner key is not registered on {settings.server()} yet, "
                                 "so an answer given here could not be stored.")
    t = tickets().get(tid)
    if not t:
        raise HTTPException(404, "that ticket is not in the working copy")
    try:
        kind, payload = decisions.owner_change(t, action, text)
    except ValueError as err:
        raise HTTPException(400, str(err))
    if payload.get("via") == "answer":
        # An Answer is his approval of what he read: which version of the ticket that was goes with his words, and
        # the server refuses it if someone else changed the ticket after that (it is then kept aside here, with why).
        shown, _, writes = seen.strip().partition("+")
        ids = [w for w in writes.split(",") if w] if writes else []
        if not re.fullmatch(r"[0-9]{1,18}", shown) or not all(SHOWN_WRITE.fullmatch(w) for w in ids):     # plain digits only
            raise HTTPException(409, f"This page does not say which version of {tid} it showed. Your answer was not "
                                     "taken: reload the page and answer again.")
        payload["seen"] = int(shown)
        if ids:
            payload["seen_writes"] = ids        # the queued writes of others his page showed applied
    w = owner_key()
    if SUBMISSION.fullmatch(sub or ""):
        # the same submission is the same action and words: a form sent again with other words is a new write
        h = hashlib.sha256(f"{action}\n{text.strip()}".encode("utf-8")).hexdigest()[:16]
        sub = f"{sub[:47]}-{h}"
        # One submission of the form, one signed write, whatever is retried: the page sends the same id again when
        # its response was lost, and a second write signed now (a new id, a new time) would start the work twice.
        # Its id is the submission's own, and the first one made is the one kept and sent.
        if payload.get("via") == "answer":
            payload["sub"] = sub
        local.Outbox().add_once("/api/events", f"{tid}:{sub}", lambda: Client._envelope(w, signing.make_body(
            w.name, tid, kind, payload, event_id=uuid.uuid5(STANDBY_WRITES, f"{tid}:{sub}"))))
    else:
        local.Outbox().add("/api/events", Client._envelope(w, signing.make_body(w.name, tid, kind, payload)))
    status = payload["set"]["status"] if kind == "ticket.changed" else t.get("status", "")
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"ticket": tid, "queued": True, "status": status})
    return RedirectResponse(request.headers.get("referer") or "/waiting", status_code=303)


def keep_tunnel(exe: str, token_file: Path) -> None:
    """Run the tunnel program as a child of this console, with no window, and start it
    again if it stops. It dials out to Cloudflare; it opens no port on this machine."""
    pidfile = token_file.with_name("standby-tunnel.pid")
    if pidfile.is_file() and os.name == "nt":       # a child left behind by an earlier run of this console
        subprocess.run(["taskkill", "/PID", pidfile.read_text().strip(), "/F", "/FI", "IMAGENAME eq cloudflared.exe"],
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    while True:
        child = subprocess.Popen(
            [exe, "tunnel", "--no-autoupdate", "--metrics", "127.0.0.1:0", "run", "--token-file", str(token_file)],
            stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stdout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        pidfile.write_text(str(child.pid))
        print(f"{dt.datetime.now().isoformat(timespec='seconds')} tunnel started (pid {child.pid})", flush=True)
        child.wait()
        print(f"{dt.datetime.now().isoformat(timespec='seconds')} tunnel stopped (exit {child.returncode}); starting it again in 15 s", flush=True)
        time.sleep(15)


def main() -> int:
    import argparse
    import uvicorn
    conf_dir = signing.keys_dir().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8747)
    ap.add_argument("--log", default="", help="append output to this file (needed when started without a window)")
    ap.add_argument("--tunnel-token", default=str(conf_dir / "standby-tunnel-token"))
    ap.add_argument("--cloudflared", default="", help="path of the tunnel program; default: found on PATH or in the state folder")
    a = ap.parse_args()
    if a.log:
        Path(a.log).parent.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(a.log, "a", buffering=1, encoding="utf-8")
    print(f"{dt.datetime.now().isoformat(timespec='seconds')} {about.line()}: standby console on 127.0.0.1:{a.port}", flush=True)
    from sutradhar_agent.shipper import state_dir
    exe = a.cloudflared or shutil.which("cloudflared") or str(state_dir() / "bin" / "cloudflared.exe")
    if Path(a.tunnel_token).is_file() and Path(exe).is_file():
        threading.Thread(target=keep_tunnel, args=(exe, Path(a.tunnel_token)), daemon=True).start()
    else:
        print("no tunnel: the token file or the tunnel program is missing; the standby cannot be reached to sign in", flush=True)
    # The address is fixed here on purpose: this console never listens beyond this machine.
    uvicorn.run(app, port=a.port, **SERVER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
