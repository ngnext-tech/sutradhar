#!/usr/bin/env python3
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Publish the console under a public name behind Cloudflare Access. Run it yourself, as the
owner of the Cloudflare account. It needs a credential that may edit tunnels, Access and DNS
for the zone, given in the environment and never written anywhere by this script:

    CLOUDFLARE_API_TOKEN                        a token with those three permissions (preferred), or
    CLOUDFLARE_EMAIL and CLOUDFLARE_API_KEY     the account's own key

    python deploy/cf_access_setup.py --hostname NAME --email OWNER_ADDRESS [--apply] [--dns]
    ... --block access_standby --out DIR      for the standby console's own name on the laptop

Creates, in this order, and only if missing (safe to repeat):
  1 a tunnel named for the host        2 its route: NAME -> the console on the server
  3 an Access application for NAME: one identity provider, session 24h
  4 its one rule: allow exactly OWNER_ADDRESS
  5 (only with --dns, last) the DNS record NAME -> the tunnel, proxied
Without --apply it only reports what exists and what it would do.

Prints names, ids and states only. The tunnel's token is written to a file with
owner-only permissions and never printed. The four values the console needs are written
to access-settings.json beside it.
"""
import argparse, json, os, sys, urllib.error, urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--hostname", required=True); ap.add_argument("--email", required=True)
ap.add_argument("--origin", default="http://127.0.0.1:8747")
ap.add_argument("--idp-type", default="azureAD", help="which identity provider type to allow")
ap.add_argument("--apply", action="store_true"); ap.add_argument("--dns", action="store_true")
ap.add_argument("--out", default=os.path.expanduser("~/.secrets/sutradhar-tunnel"), help="folder for the tunnel's token and the settings block")
ap.add_argument("--block", default="access", help="settings block to write: access (main console) or access_standby (laptop)")
a = ap.parse_args()
HOST, DRY = a.hostname.lower(), not a.apply
TUN = "sutradhar-" + HOST.split(".")[0]
if os.environ.get("CLOUDFLARE_API_TOKEN"):
    H = {"Authorization": "Bearer " + os.environ["CLOUDFLARE_API_TOKEN"].strip(), "Content-Type": "application/json"}
elif os.environ.get("CLOUDFLARE_EMAIL") and os.environ.get("CLOUDFLARE_API_KEY"):
    H = {"X-Auth-Email": os.environ["CLOUDFLARE_EMAIL"].strip(), "X-Auth-Key": os.environ["CLOUDFLARE_API_KEY"].strip(),
         "Content-Type": "application/json"}
else:
    sys.exit("no Cloudflare credential: set CLOUDFLARE_API_TOKEN, or CLOUDFLARE_EMAIL and CLOUDFLARE_API_KEY, for this command only")


def call(method, path, body=None):
    req = urllib.request.Request("https://api.cloudflare.com/client/v4/" + path, method=method, headers=H,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        d = json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as err:
        d = json.load(err)
    if not d.get("success"):
        sys.exit(f"FAILED {method} {path.split('?')[0]}: {[x.get('message') for x in d.get('errors', [])]}")
    return d["result"]


def secret(name, value):
    os.makedirs(a.out, mode=0o700, exist_ok=True)
    p = os.path.join(a.out, name)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600); os.write(fd, value.encode()); os.close(fd)
    return p


zone = next((z for z in call("GET", "zones?per_page=50") if HOST.endswith("." + z["name"])), None)
if not zone:
    sys.exit("no zone on this account covers " + HOST)
zid, aid = zone["id"], zone["account"]["id"]
print("zone", zone["name"], "| mode:", "DRY RUN" if DRY else "APPLY")

# 1 tunnel
tuns = [t for t in call("GET", f"accounts/{aid}/cfd_tunnel?is_deleted=false&name={TUN}") if t["name"] == TUN]
if tuns: tid = tuns[0]["id"]; print("1 tunnel", TUN, "exists, status", tuns[0]["status"])
elif DRY: tid = None; print("1 would create tunnel", TUN)
else: tid = call("POST", f"accounts/{aid}/cfd_tunnel", {"name": TUN, "config_src": "cloudflare"})["id"]; print("1 tunnel created:", TUN)
# 2 route
if DRY: print("2 would set route:", HOST, "->", a.origin, "; anything else 404")
else:
    call("PUT", f"accounts/{aid}/cfd_tunnel/{tid}/configurations",
         {"config": {"ingress": [{"hostname": HOST, "service": a.origin}, {"service": "http_status:404"}]}})
    print("2 route set:", HOST, "->", a.origin, "; anything else 404")
    print("  tunnel token written to", secret("tunnel-token", call("GET", f"accounts/{aid}/cfd_tunnel/{tid}/token")))
# 3 Access application
team = call("GET", f"accounts/{aid}/access/organizations")["auth_domain"]
idps = [i for i in call("GET", f"accounts/{aid}/access/identity_providers") if i["type"] == a.idp_type]
if len(idps) != 1:
    sys.exit(f"expected exactly one identity provider of type {a.idp_type}, found {len(idps)}")
apps = call("GET", f"accounts/{aid}/access/apps?per_page=100")
print("  Access applications now:", sorted(x.get("name", "") for x in apps))
app = next((x for x in apps if x.get("domain") == HOST), None)
if app: print("3 Access application exists:", app["name"])
elif DRY: print("3 would create Access application for", HOST, "| sign-in:", idps[0]["name"], "only | session 24h")
else:
    app = call("POST", f"accounts/{aid}/access/apps", {
        "name": "sutradhar console" if a.block == "access" else "sutradhar " + HOST.split(".")[0], "domain": HOST, "type": "self_hosted", "session_duration": "24h",
        "allowed_idps": [idps[0]["id"]], "auto_redirect_to_identity": True,
        "http_only_cookie_attribute": True, "app_launcher_visible": False})
    print("3 Access application created:", app["name"], "| sign-in:", idps[0]["name"], "only")
# 4 its one rule
if app:
    pols = call("GET", f"accounts/{aid}/access/apps/{app['id']}/policies")
    if not pols and not DRY:
        call("POST", f"accounts/{aid}/access/apps/{app['id']}/policies", {
            "name": "sutradhar-allow-owner", "decision": "allow", "precedence": 1,
            "include": [{"email": {"email": a.email}}]})
        pols = call("GET", f"accounts/{aid}/access/apps/{app['id']}/policies")
    for p in pols:
        kinds = sorted({k for rule in p.get("include", []) for k in rule})
        exact = p.get("include") == [{"email": {"email": a.email}}]
        print("4 rule:", p["name"], p["decision"], "| include kinds", kinds, "| exactly the owner's address:", exact,
              "| require/exclude:", len(p.get("require") or []), len(p.get("exclude") or []))
    ok = len(pols) == 1 and pols[0]["decision"] == "allow" and pols[0].get("include") == [{"email": {"email": a.email}}]
    if not DRY:
        if not ok:
            sys.exit("the Access rule is not exactly 'allow the owner's address'. Stopping before any DNS record.")
        f = secret("access-settings.json", json.dumps({a.block: {"hostname": HOST, "team": team, "aud": app["aud"], "email": a.email.lower()}}))
        print("  console settings written to", f, "| team", team)
        print("  rollback: DELETE accounts/<account>/access/apps/" + app["id"], "and the tunnel", TUN)
elif DRY: print("4 would add one rule: allow exactly the owner's address")
# 5 DNS, last, and only when asked
recs = call("GET", f"zones/{zid}/dns_records?name={HOST}")
print("5 DNS records for the name now:", [(r["type"], "tunnel" if r["content"].endswith(".cfargotunnel.com") else "other", "proxied" if r["proxied"] else "dns-only") for r in recs] or "none")
if a.dns and not DRY and not recs:
    call("POST", f"zones/{zid}/dns_records", {"type": "CNAME", "name": HOST, "content": f"{tid}.cfargotunnel.com", "proxied": True,
                                              "comment": "Sutradhar console, via tunnel, behind Access"})
    print("5 DNS record created:", HOST, "-> tunnel, proxied")
elif a.dns and recs: print("5 left as it is")
else: print("5 DNS record not requested in this run")
