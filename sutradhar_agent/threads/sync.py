# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One pass of the two-way sync, driven from the laptop over ssh.

The laptop is the machine that can reach the other, so it drives:
  1. the server compares both machines' copies over the archive and installs what it lacks;
  2. the laptop fetches from the archive the threads it lacks and installs them;
  3. if an artifact folder is named, the files in it that each machine lacks are copied from
     the other.

Nothing is deleted on either machine. A thread both machines changed is left alone and counted.
ssh is run with BatchMode, so a pass fails at once instead of waiting for a password.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import tarfile
import time
from pathlib import Path, PurePosixPath

from . import claude, grok
from .pathmap import FolderMap


class Remote:
    def __init__(self, host: str, app: str, python: str, work: str, archive: str, fmap: str, backup: str):
        self.host, self.app, self.python, self.work = host, app, python, work
        self.archive, self.fmap, self.backup = archive, fmap, backup

    def ssh(self, command: str, stdin: bytes | None = None, timeout: int = 3600) -> bytes:
        quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}    # no console flash from a scheduled run
        p = subprocess.run(["ssh", "-o", "BatchMode=yes", self.host, command], input=stdin, capture_output=True,
                           timeout=timeout, **quiet)
        if p.returncode:
            raise RuntimeError(f"on {self.host}: {command[:80]}: {p.stderr.decode('utf-8', 'replace')[-400:]}")
        return p.stdout

    def threads(self, args: str) -> bytes:
        return self.ssh(f"cd {self.app} && {self.python} -m sutradhar_agent.threads {args}")

    def tar_out(self, folder: str, names: list[str], dest: Path) -> int:
        """Fetch files below a remote folder into `dest`. Returns the number of files written."""
        if not names:
            return 0
        data = self.ssh(f"cd {folder} && tar -cf - -T -", stdin=("\n".join(names) + "\n").encode("utf-8"))
        n = 0
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            for m in tar:
                if not (m.isfile() or m.isdir()) or m.name.startswith(("/", "..")) or "/../" in m.name:
                    continue
                try:
                    tar.extract(m, dest, filter="data")
                except OSError:             # a name this machine cannot hold; that one thread is then skipped at install
                    continue
                n += m.isfile()
        return n

    def tar_in(self, folder: str, base: Path, names: list[str]) -> None:
        """Send files below `base` to a remote folder. Files already there are kept as they are."""
        if not names:
            return
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for name in names:
                tar.add(base / name, arcname=name)
        self.ssh(f"mkdir -p {folder} && tar -C {folder} -xf - --skip-old-files", stdin=buf.getvalue())


def sync_artifacts(remote: Remote, local: Path, remote_dir: str) -> dict:
    """Copy the artifact files each machine lacks from the other. A file is named by the sha256
    of its content, so a name can never stand for two contents; every file received here is
    hashed before it is kept, and every file sent is hashed before it leaves."""
    there = set(remote.ssh(f"cd {remote_dir}/sha256 2>/dev/null && find . -type f -printf '%f\\n'").decode().split())
    here = {}
    base = local / "sha256"
    if base.is_dir():
        for d in os.scandir(base):
            if d.is_dir():
                for f in os.scandir(d.path):
                    if f.is_file():
                        here[f.name] = f.path
    res = {"to_server": 0, "to_laptop": 0, "bad": 0}
    send = sorted(n for n in here if n not in there)
    good = []
    for n in send:
        if hashlib.sha256(Path(here[n]).read_bytes()).hexdigest() == n:
            good.append(f"sha256/{n[:2]}/{n}")
        else:
            res["bad"] += 1
    for i in range(0, len(good), 2000):
        remote.tar_in(remote_dir, local, good[i:i + 2000])
    res["to_server"] = len(good)
    want = sorted(f"sha256/{n[:2]}/{n}" for n in there if n not in here)
    for i in range(0, len(want), 2000):
        stage = local / ".incoming"
        shutil.rmtree(stage, ignore_errors=True)
        remote.tar_out(remote_dir, want[i:i + 2000], stage)
        for name in want[i:i + 2000]:
            p = stage / name
            if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == PurePosixPath(name).name:
                target = local / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    os.replace(p, target)
                res["to_laptop"] += 1
            else:
                res["bad"] += 1
        shutil.rmtree(stage, ignore_errors=True)
    return res


def one_pass(remote: Remote, state: Path, map_file: Path, backup: Path, root: Path | None = None,
             artifacts: tuple[Path, str] | None = None, apply: bool = True, log=print, bring_back: bool = False,
             tools: tuple = ("claude",), grok_root: Path | None = None, remote_grok: str = "~/.grok",
             grok_routine: bool = False) -> dict:
    """`tools` names the CLIs whose threads this pass carries. Grok is carried only when it is
    named: its sessions are installed into the Grok folder of each machine (`grok_root` here,
    `remote_grok` there)."""
    state.mkdir(parents=True, exist_ok=True)
    out = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "applied": apply}
    root = root or Path.home() / ".claude" / "projects"
    grok_root = grok_root or Path.home() / ".grok"
    with_grok = "grok" in tools
    live = ""
    if not bring_back:
        # what each machine holds now, so that a thread removed on a machine is not brought back from the archive
        here_now = {"claude": sorted(claude.threads(root))}
        if with_grok:
            here_now["grok"] = sorted(grok.threads(grok_root, fingerprint_on=False))
        remote.ssh(f"mkdir -p {remote.work} && cat > {remote.work}/live-laptop.json",
                   stdin=json.dumps(here_now).encode("utf-8"))
        live = f" --live-laptop {remote.work}/live-laptop.json --live-home ~/.claude/projects"
        if with_grok:
            live += f" --live-home-grok {remote_grok}"
    # the laptop's folder map is the one that is edited; the server gets a copy when it changed
    local_map = map_file.read_bytes()
    if remote.ssh(f"cat {remote.fmap} 2>/dev/null || true") != local_map:
        remote.ssh(f"mkdir -p $(dirname {remote.fmap}) && cat > {remote.fmap}.tmp && mv {remote.fmap}.tmp {remote.fmap}", stdin=local_map)
        out["map_sent"] = True
    plan_file = f"{remote.work}/plan-latest.json"
    summary = remote.threads(f"plan --laptop {remote.archive}/runner-laptop --home {remote.archive}/runner-home "
                             f"--map {remote.fmap} --out {plan_file} --cache {remote.work}/plan-cache.json"
                             f" --tools {','.join(tools)}" + (" --grok-routine" if grok_routine else "") + live)
    out["plan"] = json.loads(summary)
    there = remote.threads(f"install --plan {plan_file} --side server --source {remote.archive}/runner-laptop "
                           f"--backup {remote.backup}/claude --grok-root {remote_grok} "
                           f"--report {remote.work}/install-server-latest.json --json"
                           + (" --apply" if apply else ""))
    out["server"] = json.loads(there)
    plan = json.loads(remote.ssh(f"cat {plan_file}"))
    (state / "plan-latest.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    todo = [t for t in plan["threads"] if "laptop" in t["install_on"] and "server" in t]
    names = []
    for t in todo:
        d, name = t["server"]["rel"].split("/", 1)
        names.append(f"{t['tool']}/{d}/{name}")            # a Claude transcript; for Grok, the session's folder
        if t["tool"] == "claude" and t["server"]["subs"]:
            names.append(f"{t['tool']}/{d}/{t['session']}")
    stage = state / "incoming"
    shutil.rmtree(stage, ignore_errors=True)
    remote.tar_out(f"{remote.archive}/runner-home", names, stage)
    fmap = FolderMap(plan["map"])
    held = claude.threads(root) if todo else {}
    grok_held = grok.threads(grok_root, fingerprint_on=False) if any(t["tool"] == "grok" for t in todo) else {}
    results = []
    for t in todo:
        src_dir = stage / t["tool"] / t["server"]["dir"]
        if t["tool"] == "grok":
            try:
                results.append(grok.install(t["session"], src_dir / t["session"], t["server"]["cwd"], grok_root, "laptop", fmap,
                                            backup / "grok", apply, here=grok_held.get(t["session"], []),
                                            include_temp=True, create_workdir=apply))       # the plan already left one-shot runs out
            except Exception as e:
                results.append({"session": t["session"], "tool": "grok", "action": "error", "why": repr(e)})
            continue
        try:
            results.append(claude.install(t["session"], src_dir, t["server"]["cwd"], root, "laptop", fmap, backup / "claude",
                                          apply, here=held.get(t["session"], [])))
        except Exception as e:          # one bad thread must not stop the rest; it is reported
            results.append({"session": t["session"], "action": "error", "why": repr(e)})
    shutil.rmtree(stage, ignore_errors=True)
    count: dict = {}
    for r in results:
        count[r["action"]] = count.get(r["action"], 0) + 1
    out["laptop"] = {"count": count, "folders_made": sorted({r["made_folder"] for r in results if r.get("made_folder")})}
    (state / "install-laptop-latest.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    if artifacts and apply:
        out["artifacts"] = sync_artifacts(remote, artifacts[0], artifacts[1])
    with open(state / "sync.log", "a", encoding="utf-8") as f:
        f.write(json.dumps(out, ensure_ascii=False) + "\n")
    return out
