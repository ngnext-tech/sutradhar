# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Watch a Microsoft 365 mailbox for new mail from given senders. No model. Read-only.

Made to stand in front of a routine: it prints nothing when there is nothing new, and
one line per new matching message when there is. It only ever issues GET requests.

    mail_watch.py --name NAME --mailbox ADDRESS --since 2026-11-25T10:45:00Z
                  [--from DOMAIN_OR_ADDRESS ...] [--text "phrase in subject or preview" ...]
                  [--folders inbox,junkemail] [--until 2026-12-09] [--tz ZONE] [--dry]

- `--from example.com` matches any sender at that domain; `--from a@example.com` only that address.
- `--text` matches a phrase in the subject or the preview, for bounces and automatic replies.
- What was already reported is remembered under NAME in the folder named by NG_NEXT_SUTRADHAR_STATE_DIR.
- `--until`: after that day the script says once that the watch has ended, then stays silent.
- `--tz`: the time zone the times are printed in. Not given: `timezone` in the data folder's settings.json, else UTC. A settings file that cannot be read, or a zone name the machine does not know, stops the watch with the reason.
- `--dry`: look and print, remember nothing.

Access: an app registration in the mail account, limited there to a list of mailboxes. Its file (tenant_id, client_id, client_secret, allowed_mailboxes) is
named by `--config`, or NG_NEXT_SUTRADHAR_MAIL_APP, or `mail_app_config` in the data folder's
settings.json. Nothing from that file is ever printed.

Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

GRAPH = "https://graph.microsoft.com/v1.0"


def ipv4_first() -> None:
    """Try IPv4 addresses before IPv6 ones. On a machine with no working IPv6 route each
    dead IPv6 address otherwise costs a full timeout before the working one is tried."""
    import socket
    real = socket.getaddrinfo

    def ordered(*a, **k):
        return sorted(real(*a, **k), key=lambda r: r[0] != socket.AF_INET)
    socket.getaddrinfo = ordered


def matches(sender: str, subject: str, preview: str, senders: list[str], texts: list[str]) -> bool:
    sender = sender.strip().lower()
    domain = sender.rpartition("@")[2]
    for s in (x.strip().lower() for x in senders):
        if s and (sender == s if "@" in s else domain == s or domain.endswith("." + s)):
            return True
    hay = f"{subject}\n{preview}".lower()
    return any(t.strip().lower() in hay for t in texts if t.strip())


def line(m: dict, folder: str, zone) -> str:
    when = dt.datetime.fromisoformat(m["receivedDateTime"].replace("Z", "+00:00")).astimezone(zone)
    sender = ((m.get("from") or {}).get("emailAddress") or {}).get("address", "unknown sender")
    preview = " ".join((m.get("bodyPreview") or "").split())[:220]
    return f"- {when.strftime('%Y-%m-%d %H:%M')} | {folder} | {sender} | {m.get('subject') or '(no subject)'} | {preview}"


def config_path(arg: str) -> Path:
    if arg or os.environ.get("NG_NEXT_SUTRADHAR_MAIL_APP"):
        return Path(arg or os.environ["NG_NEXT_SUTRADHAR_MAIL_APP"]).expanduser()
    data = os.environ.get("NG_NEXT_SUTRADHAR_DATA")
    if data and (Path(data) / "settings.json").is_file():
        try:
            p = json.loads((Path(data) / "settings.json").read_text(encoding="utf-8")).get("mail_app_config")
        except (OSError, ValueError, AttributeError) as e:
            sys.exit(f"settings.json cannot be read as it is ({e}): fix it, or give --config")
        if p:
            return Path(p).expanduser()
    sys.exit("no mail app is named: give --config, or set mail_app_config in settings.json")


def http(req: urllib.request.Request) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8"))
            why = err.get("error_description") or (err.get("error") or {}).get("message") or str(err)[:200]
        except (ValueError, AttributeError):
            why = e.reason
        sys.exit(f"the mail service answered {e.code}: {str(why)[:300]}")
    except (urllib.error.URLError, TimeoutError) as e:
        sys.exit(f"the mail service could not be reached: {e}")


def token(cfg: dict) -> str:
    body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": cfg["client_id"],
                                   "client_secret": cfg["client_secret"],
                                   "scope": "https://graph.microsoft.com/.default"}).encode()
    r = http(urllib.request.Request(f"https://login.microsoftonline.com/{cfg['tenant_id']}/oauth2/v2.0/token", data=body))
    return r["access_token"]


def fetch(tok: str, mailbox: str, folder: str, since: str) -> list[dict]:
    q = urllib.parse.urlencode({"$filter": f"receivedDateTime gt {since}", "$orderby": "receivedDateTime",
                                "$top": "100", "$select": "id,subject,from,receivedDateTime,bodyPreview"})
    url, out = f"{GRAPH}/users/{urllib.parse.quote(mailbox)}/mailFolders/{folder}/messages?{q}", []
    while url and len(out) < 500:
        r = http(urllib.request.Request(url, headers={"Authorization": "Bearer " + tok,
                                                      "Prefer": 'outlook.body-content-type="text"'}))
        out += r.get("value", [])
        url = r.get("@odata.nextLink")
    return out


def zone_for(tz: str):
    """The zone times are printed in: --tz, else `timezone` in the data folder's settings.json, else UTC when none is
    set. A file that cannot be read or a name the machine does not know stops the watch with the reason: a guessed
    UTC would print every time wrong without a word."""
    from zoneinfo import ZoneInfo
    if not tz:
        f = Path(os.environ["NG_NEXT_SUTRADHAR_DATA"]) / "settings.json" if os.environ.get("NG_NEXT_SUTRADHAR_DATA") else None
        try:
            tz = (json.loads(f.read_text(encoding="utf-8")).get("timezone") if f and f.is_file() else "") or "UTC"
        except (OSError, ValueError, AttributeError) as e:
            sys.exit(f"settings.json cannot be read as it is ({e}): fix it, or give --tz")
    try:
        return ZoneInfo(tz)
    except Exception:
        pass
    try:
        ZoneInfo("Europe/Paris")              # does this Python know any zone at all? (Windows without tzdata knows none)
    except Exception:
        if tz.upper() == "UTC":
            return dt.timezone.utc
        sys.exit(f"this Python has no time zone data, so {tz!r} cannot be used: install it (pip install tzdata), or give --tz UTC")
    sys.exit(f"no time zone is called {tz!r} on this machine: correct it in settings.json, or give --tz")


def zone_name(zone) -> str:
    """The name a report gives its zone: "Asia/Kolkata", or "UTC" for the stand-in used without zone data."""
    return getattr(zone, "key", None) or str(zone)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", required=True); ap.add_argument("--mailbox", required=True)
    ap.add_argument("--since", required=True, help="first look starts here, e.g. 2026-11-25T10:45:00Z")
    ap.add_argument("--from", dest="senders", action="append", default=[])
    ap.add_argument("--text", dest="texts", action="append", default=[])
    ap.add_argument("--folders", default="inbox,junkemail"); ap.add_argument("--until", default="")
    ap.add_argument("--tz", default=""); ap.add_argument("--config", default="")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    if not a.senders and not a.texts:
        sys.exit("give at least one --from or --text")
    zone = zone_for(a.tz)              # the installation's own time zone, as its routines use it
    state_dir = Path(os.environ.get("NG_NEXT_SUTRADHAR_STATE_DIR") or Path.home() / ".local" / "state" / "sutradhar" / "routines")
    state_file = state_dir / f"mail-watch-{a.name}.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
    if a.until and dt.datetime.now(zone).date() > dt.date.fromisoformat(a.until):
        if not state.get("ended"):
            print(f"The watch '{a.name}' ended on {a.until}. Its routine can be turned off.")
            if not a.dry:
                state_dir.mkdir(parents=True, exist_ok=True)
                state_file.write_text(json.dumps({**state, "ended": True}), encoding="utf-8")
        return 0

    ipv4_first()
    cfg = json.loads(config_path(a.config).read_text(encoding="utf-8-sig"))
    mailbox = a.mailbox.strip().lower()
    if mailbox not in [m.strip().lower() for m in cfg.get("allowed_mailboxes", [])]:
        sys.exit(f"{a.mailbox} is not in the list of mailboxes this app may read")
    since, seen = state.get("since") or a.since, set(state.get("seen") or [])
    tok, found, newest = token(cfg), [], since
    for folder in [f.strip() for f in a.folders.split(",") if f.strip()]:
        for m in fetch(tok, mailbox, folder, since):
            newest = max(newest, m["receivedDateTime"])
            sender = ((m.get("from") or {}).get("emailAddress") or {}).get("address", "")
            if m["id"] not in seen and matches(sender, m.get("subject") or "", m.get("bodyPreview") or "", a.senders, a.texts):
                found.append((m["receivedDateTime"], line(m, folder, zone), m["id"]))
    found.sort()
    if found:
        print(f"{len(found)} new in {a.mailbox} (times are {zone_name(zone)}; columns: received | folder | sender | subject | first words):")
        print("\n".join(text for _, text, _ in found))
    if not a.dry:
        # Look again from just before the newest mail seen, and remember what was reported,
        # so nothing is missed at the boundary and nothing is said twice.
        back = (dt.datetime.fromisoformat(newest.replace("Z", "+00:00")) - dt.timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        state_dir.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({"since": max(back, a.since) if found or newest != since else since,
                                          "seen": (list(seen) + [i for _, _, i in found])[-800:]}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
