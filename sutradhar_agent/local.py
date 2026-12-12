# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The laptop's side: a working copy of the ledger, an outbox for writes made while the
server is unreachable, and snapshots.

Nothing here listens for connections. Everything is a request this machine makes.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import time
import urllib.parse
import uuid
from pathlib import Path

from . import profiles, routing, settings
from .shipper import WHOLE, state_dir

KEEP_DUMPS = 14


def working_copy() -> Path:
    d = os.environ.get("NG_NEXT_SUTRADHAR_WORKING_COPY")
    return Path(d) if d else profiles.data_dir() / "working-copy"


def _write_if_changed(path: Path, text: str) -> bool:
    data = text.encode("utf-8")
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return True


# ---------------------------------------------------------------- outbox

def lane_of(envelope: dict) -> str:
    """What a write keeps its order with: an event its ticket, a message its chat thread. "*" when it cannot be told:
    such a write keeps its order with everything."""
    try:
        b = json.loads(envelope.get("body") or "")
    except (TypeError, ValueError, AttributeError):
        return "*"
    if not isinstance(b, dict):
        return "*"
    if b.get("thread"):
        return f"thread:{b['thread']}"
    return f"ticket:{b['ticket']}" if b.get("ticket") else "*"


def held_note(held: list[dict], server: str) -> str:
    """The log's line for writes kept because the server keeps failing on them, or ""."""
    if not held:
        return ""
    first = min(held, key=lambda h: h["since"])
    since = dt.datetime.fromtimestamp(first["since"]).strftime("%d %b %H:%M")
    # Which ticket or thread each waits on, so he can tell what is held ("ticket:T-0042" read as "T-0042").
    where = ", ".join(dict.fromkeys(str(h.get("lane") or "*").split(":", 1)[-1] for h in held))
    return (f"outbox: {len(held)} write(s) kept, on {where}; {server} keeps failing on them (since {since}): {first['why']}. "
            "They are sent again each round; writes on other tickets and threads go on.")


class Outbox:
    """Signed writes waiting for the server. Each already carries its own id and
    signature, so sending one twice stores it once and nobody else can alter it here."""

    def __init__(self, folder: Path | None = None):
        self.dir = folder or (state_dir() / "outbox")
        self.held: list[dict] = []          # writes the last flush kept because the server failed on them

    def add(self, path: str, envelope: dict) -> Path:
        """Keep one write, whole or not at all: it is written under a name the outbox does not read and then renamed,
        so a full disk or a crash never leaves half an envelope that stops every write behind it from being sent."""
        self.dir.mkdir(parents=True, exist_ok=True)
        f = self.dir / f"{time.time_ns():020d}-{uuid.uuid4().hex[:8]}.json"
        part = f.with_suffix(".part")
        try:
            part.write_text(json.dumps({"path": path, "envelope": envelope}), encoding="utf-8")
            os.replace(part, f)
        except BaseException:
            try:
                part.unlink()
            except OSError:
                pass
            raise
        return f

    def add_once(self, path: str, key: str, make) -> bool:
        """Add the envelope `make()` builds, once per key (one submission of a form): the same submission sent again
        (its response lost) finds the first one kept, pending, sent or refused, and adds nothing, so it is never
        signed a second time as a new write. True when it was added now. A key is remembered for 30 days.
        The envelope is kept before the key: a key with no envelope behind it would report a submission kept that never
        was. The caller's envelope carries an id fixed by the key, so if the key cannot be written after it, the same
        submission sent again adds a second copy of the same write, which the server stores once."""
        keys = self.dir / "keys"
        keys.mkdir(parents=True, exist_ok=True)
        name = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32] + ".json"
        if (keys / name).is_file():
            return False
        envelope = make()
        self.add(path, envelope)
        try:
            (keys / name).write_text(json.dumps({"key": key, "id": json.loads(envelope["body"]).get("id", "")}), encoding="utf-8")
        except OSError:
            (keys / name).unlink(missing_ok=True)       # no half-written key: the next send of it adds the same write
        old = time.time() - 30 * 86400
        for k in keys.glob("*.json"):
            try:
                if k.stat().st_mtime < old:
                    k.unlink()
            except OSError:
                pass
        return True

    def pending(self) -> list[Path]:
        return sorted(self.dir.glob("*.json")) if self.dir.is_dir() else []

    def waits(self, lane: str) -> bool:
        """Whether a new write in this lane must queue behind writes kept here (its order with them matters)."""
        lanes = {lane_of(json.loads(f.read_text(encoding="utf-8")).get("envelope") or {}) for f in self.pending()}
        return bool(lanes) and (lane in lanes or "*" in lanes or lane == "*")

    def flush(self, api) -> tuple[int, int]:
        """Send everything in order. Returns (stored, refused). Stops quietly if the
        server goes away again. A refused write is kept aside with the reason, not dropped.
        A write the server fails on (5xx: a deadlock, a restart, a missing permission) is kept and sent again next
        time, with when it began failing and why (self.held, for the log); only the writes in its lane (its ticket,
        or its chat thread) wait behind it, and the rest go on. Too many requests (429) stops the whole flush."""
        from .client import ApiError, Offline
        sent = refused = 0
        self.held, blocked = [], set()
        for f in self.pending():
            item = json.loads(f.read_text(encoding="utf-8"))
            lane = lane_of(item.get("envelope") or {})
            if blocked and (lane in blocked or lane == "*" or "*" in blocked):
                continue            # behind a write of its own lane that the server failed on: order is kept
            try:
                api.call("POST", item["path"], item["envelope"])
                f.unlink()
                sent += 1
            except Offline:
                break
            except ApiError as e:
                if e.status == 429:
                    break
                if e.status >= 500:
                    blocked.add(lane)
                    item.setdefault("failing_since", time.time())
                    item["failing"] = f"{e.status}: {' '.join(str(e.detail).split())}"[:300]
                    part = f.with_suffix(".part")
                    with contextlib.suppress(OSError):          # the mark is for the log; the write itself is kept
                        part.write_text(json.dumps(item), encoding="utf-8")
                        os.replace(part, f)
                    self.held.append({"lane": lane, "path": item["path"], "since": item["failing_since"],
                                      "why": item["failing"]})
                    continue

                bad = self.dir / "refused"
                bad.mkdir(exist_ok=True)
                item["refused"] = e.detail
                (bad / f.name).write_text(json.dumps(item), encoding="utf-8")
                f.unlink()
                refused += 1
        return sent, refused


# ---------------------------------------------------------------- working copy

class Sync:
    def __init__(self, api, folder: Path | None = None, state: Path | None = None):
        self.api = api
        self.dir = folder or working_copy()
        # One working copy per machine, whoever is asking: the runner fills it, agents use it.
        self.state_path = state or (state_dir() / "sync.json")
        self.state = {"cursor": "", "reserved": []}
        if self.state_path.is_file():
            self.state.update(json.loads(self.state_path.read_text(encoding="utf-8")))

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        _write_if_changed(self.state_path, json.dumps(self.state))

    def pull(self) -> int:
        """Bring the working copy up to date. Returns how many files changed."""
        if not (self.dir / "tickets").is_dir() or not isinstance(self.state.get("seqs"), dict):
            # The copy is gone, or it is from before each ticket's event number was kept: fetch everything again.
            self.state["cursor"], self.state["seqs"] = "", {}
        r = self.api.call("GET", "/api/sync?since=" + urllib.parse.quote(self.state["cursor"]), timeout=120)
        changed = 0
        for t in r["tickets"]:
            changed += _write_if_changed(self.dir / "tickets" / f"{t['id']}.md", t["text"])
            # The ticket as this copy shows it: an Answer given on the standby says so, and the server refuses it
            # when someone else changed the ticket after that (docs/INTAKE.md).
            self.state["seqs"][t["id"]] = t.get("last_seq")
        mirrored: dict[str, set] = {"agents": set(), "rules": set()}
        for f in r["files"]:
            folder, _, name = f["path"].partition("/")
            if folder in mirrored and name and "/" not in name and not name.startswith("."):
                mirrored[folder].add(name)
                changed += _write_if_changed(self.dir / folder / name, f["text"])
        for folder, names in mirrored.items():     # these two folders mirror the server exactly
            if (self.dir / folder).is_dir():
                for old in (self.dir / folder).glob("*.md"):
                    if old.name not in names:
                        old.unlink()
                        changed += 1
        if r.get("catalog_unreadable") or (isinstance(r.get("catalog"), dict) and routing.catalog_problem(r["catalog"])):
            r = {**r, "catalog_unreadable": r.get("catalog_unreadable") or routing.catalog_problem(r["catalog"])}
            # the server's catalog is broken: keep the copy this machine has
            self.state["catalog_problem"] = f"the server's model catalog {r['catalog_unreadable']}; the copy here is kept"
        elif "catalog" in r:                       # the server's model catalog, or none: then this machine's own or the shipped one
            self.state.pop("catalog_problem", None)
            mine = self.dir / "models.json"
            if isinstance(r["catalog"], dict):
                changed += _write_if_changed(mine, json.dumps(r["catalog"], indent=1, ensure_ascii=False) + "\n")
            elif mine.is_file():
                mine.unlink()
                changed += 1
        if "gate" in r:                            # the owner's saved rules, for checks made offline
            changed += _write_if_changed(self.dir / "gate-rules.json", json.dumps(r["gate"], indent=1, sort_keys=True))
        own = r.get("settings")                    # what the owner set for this runner on the server's Settings page
        if isinstance(own, dict) and own.get("runner") and isinstance(own.get("values"), dict):
            before = settings.load()
            try:                                   # a file that cannot be read is left alone; the copy still syncs
                self.state["settings_taken"] = settings.take_for_runner(own["runner"], own["values"],
                                                                        self.state.get("settings_taken") or [])
                self.state.pop("settings_problem", None)
            except (ValueError, OSError) as e:
                self.state["settings_problem"] = str(e)
            changed += settings.load() != before
        self.state["cursor"] = r["cursor"] or self.state["cursor"]
        self._drop_used()
        while len(self.state["reserved"]) < 5:     # ticket numbers to use while offline
            self.state["reserved"].append(self.api.call("GET", "/api/next-ticket-id")["id"])
        _write_if_changed(self.dir / "SYNCED", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds") + "\n")
        self._save()
        return changed

    def _drop_used(self) -> None:
        """A reserved number that already names a ticket is not free: a ticket written as a
        file and imported can carry one. Handing it out again would make two tickets of one number."""
        self.state["reserved"] = [i for i in self.state["reserved"]
                                  if not (self.dir / "tickets" / f"{i}.md").is_file()]

    def take_reserved_id(self) -> str | None:
        self._drop_used()
        if not self.state["reserved"]:
            return None
        tid = self.state["reserved"].pop(0)
        self._save()
        return tid


# ---------------------------------------------------------------- snapshots

def fetch_dump(api, folder: Path) -> str:
    """Download the newest nightly dump if this machine does not have it. Keeps 14."""
    from .client import ApiError
    dumps = folder / "dumps"
    dumps.mkdir(parents=True, exist_ok=True)
    try:
        name = api.call("GET", "/api/backup/name")["name"]
    except ApiError as e:
        if e.status == 404:
            return ""
        raise
    if not name.startswith("sutradhar-") or not name.endswith(".dump") or "/" in name or "\\" in name:
        raise ValueError(f"unexpected dump name: {name!r}")
    target = dumps / name
    if not target.is_file():
        tmp = dumps / (name + ".part")
        api.download("/api/backup/latest", tmp)
        os.replace(tmp, target)
    for old in sorted(dumps.glob("sutradhar-*.dump"))[:-KEEP_DUMPS]:
        old.unlink()                               # the fifteenth-newest night and older
    return name


def mirror_archive(api, folder: Path) -> tuple[int, int]:
    """Copy what is new in the server's session archive. Returns (files, bytes)."""
    root = folder / "archive"
    files = total = 0
    for t in api.call("GET", "/api/archive/list", timeout=120)["files"]:
        if t["runner"] == api.w.name:
            continue                               # this machine's own sessions: the originals are here
        dest = root / t["runner"] / t["tool"] / Path(*t["path"].split("/"))
        have = dest.stat().st_size if dest.is_file() else 0
        q = urllib.parse.urlencode({"runner": t["runner"], "tool": t["tool"], "path": t["path"]})
        if dest.name in WHOLE.get(t["tool"], ()):    # rewritten in place by its CLI: fetched whole when its size changed
            if have == t["bytes"]:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = api.call_bytes("GET", f"/api/archive/file?{q}&offset=0")
            tmp = dest.with_name(dest.name + ".incoming")
            tmp.write_bytes(data)
            os.replace(tmp, dest)
            files, total = files + 1, total + len(data)
            continue
        if have >= t["bytes"]:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "ab") as out:
            while have < t["bytes"]:
                data = api.call_bytes("GET", f"/api/archive/file?{q}&offset={have}")
                if not data:
                    break
                out.write(data)
                have += len(data)
                total += len(data)
        files += 1
    return files, total


def run_forever(api, snapshots: Path | None, log=print, every: float = 180.0) -> None:
    """The laptop's background loop: replay the outbox, refresh the working copy, and
    keep the snapshots current. Quiet while the server is unreachable."""
    from .client import ApiError, Offline
    sync, outbox, last_mirror, told_held = Sync(api), Outbox(), 0.0, 0.0
    while True:
        try:
            sent, refused = outbox.flush(api)
            if sent or refused:
                log(f"outbox: {sent} stored on {settings.server()}, {refused} refused (kept in outbox/refused)")
            note = held_note(outbox.held, settings.server())
            if note and time.time() >= told_held:
                log(note)
                told_held = time.time() + 600       # said again every ten minutes while it lasts
            told_catalog = sync.state.get("catalog_problem", "")
            n = sync.pull()
            if n:
                log(f"working copy: {n} file(s) updated")
            if sync.state.get("catalog_problem", "") != told_catalog and sync.state.get("catalog_problem"):
                log(sync.state["catalog_problem"])          # said once when it starts, not on every pass
            if snapshots:
                name = fetch_dump(api, snapshots)
                if time.time() - last_mirror > 1800:
                    files, total = mirror_archive(api, snapshots)
                    last_mirror = time.time()
                    if files:
                        log(f"snapshots: newest dump {name or 'none yet'}; archive mirror +{files} file(s), {total / 1048576:.1f} MB")
        except Offline:
            pass
        except (ApiError, OSError, ValueError) as e:
            log(f"laptop sync: {e!r}")
        time.sleep(every)
