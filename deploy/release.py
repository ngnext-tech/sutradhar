# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a release rests on, in one place: the records of a commit, who may have written them, and the whole
inventory of an environment.

Two records, each one file named by the full commit, in the state folder:
  proved/<commit>.json   written by deploy/prove.sh for a run that passed
  staged/<commit>.json   written by deploy/stage.sh when the staging console answered on that commit
A record is signed with this machine's writer key (the console's, or the writer NG_NEXT_SUTRADHAR_RECORD_WRITER
names) and read strictly: a regular file, never a link, in a folder that is no link, with exactly the fields of its
kind, a signature that fits, and results that are a pass. A record written by hand is refused.

Nothing here brings a commit live, and deploy/switch.sh does not read these records (1.3.5): whoever carries out a
release reads them before the switch, with `python deploy/release.py gate` (docs/INSTALL.md, "Releasing").

What this does not do: one operating-system user cannot be walled off from itself. A process of the user the tool
runs as can read the same key and write the same folder. That is why there are two halves: the signature and the
strict reading here, and the check before commands, which asks the owner every time an agent's command names these
records or the key (docs/GATE.md).

Standard library, and `cryptography` for the signature. Used by deploy/prove.sh and deploy/stage.sh;
`python deploy/release.py` says how.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}|none")
S, I, L, D = str, int, list, dict
SHAPES = {
    "proved": {"commit": S, "version": S, "result": S, "lock_sha256": S, "dev_lock_sha256": S, "inventory_sha256": S,
               "installed_sha256": S, "migrations_rehearsed": S, "rehearsal": S, "tests": I, "collected": I, "passed": I,
               "skipped": I, "failed": I, "errors": I, "files": I, "parts": I, "seconds": I, "python": S, "ruff": S,
               "machine": S, "at": S, "by": S, "skips": L, "inventory": D},
    "staged": {"commit": S, "at": S, "first_at": S, "version": S, "console": S, "pages": D, "migrations_applied": L,
               "database_at": S, "libraries": D, "content": S},
}


class Refused(Exception):
    """Why a record, an approval or an environment does not stand."""


def state_dir() -> Path:
    return Path(os.environ.get("NG_NEXT_SUTRADHAR_STATE") or Path.home() / ".local" / "state" / "sutradhar")


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------------- this machine's key

def _key():
    """(writer name, key id, private key) of the writer that signs records on this machine."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    keys = Path(os.environ.get("NG_NEXT_SUTRADHAR_KEYS") or Path.home() / ".config" / "sutradhar" / "writers")
    name = os.environ.get("NG_NEXT_SUTRADHAR_RECORD_WRITER") or "console"
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name):
        raise Refused(f"the writer named for records is not a writer's name: {name!r}")
    f = keys / f"{name}.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return name, str(d["key_id"]), Ed25519PrivateKey.from_private_bytes(base64.b64decode(d["private_key"]))
    except (OSError, ValueError, KeyError) as e:
        raise Refused(f"this machine has no writer key to sign or check a record with ({f}): {e}") from None


def _sign(text: str) -> tuple[str, str]:
    name, key_id, priv = _key()
    return key_id, base64.b64encode(priv.sign(text.encode("utf-8"))).decode()


def _fits(text: str, key_id: str, sig: str) -> bool:
    from cryptography.exceptions import InvalidSignature
    name, mine, priv = _key()
    if key_id != mine:
        return False
    try:
        priv.public_key().verify(base64.b64decode(sig), text.encode("utf-8"))
        return True
    except (InvalidSignature, ValueError):
        return False


# ---------------------------------------------------------------- records

def _shape(kind: str, rec) -> None:
    want = SHAPES[kind]
    if not isinstance(rec, dict):
        raise Refused("it is not a record")
    keys = set(rec) - {"signed_by", "signature"}
    if keys != set(want):
        raise Refused("it does not hold exactly the fields of a record of its kind"
                      + (f" (lacks {', '.join(sorted(set(want) - keys))})" if set(want) - keys else "")
                      + (f" (holds {', '.join(sorted(keys - set(want)))} besides)" if keys - set(want) else ""))
    for k, t in want.items():
        if type(rec[k]) is not t:
            raise Refused(f"its field {k} is not of the kind it must be")
    if not SHA.fullmatch(rec["commit"]):
        raise Refused("its commit is not a full commit id")


def write_record(kind: str, where: Path, rec: dict) -> dict:
    """Sign a record and put it in place whole. Only the scripts call this, each for what it has just seen.

    The folder of records is looked at before anything is written: it is made if it is not there, and it must be a
    folder and no link, since a link could lead the write, and the change of the folder's mode, somewhere else. The
    record is first written to a file of a name nobody can know beforehand, made so that nothing already there is
    opened, inside that very folder, and then given its name."""
    rec = {k: v for k, v in rec.items() if k not in ("signed_by", "signature")}
    _shape(kind, rec)
    if where.name != rec["commit"] + ".json" or where.parent.name != kind:
        raise Refused(f"a {kind} record of {rec['commit']} belongs in {kind}/{rec['commit']}.json")
    key_id, sig = _sign(kind + "\n" + canonical(rec))
    out = {**rec, "signed_by": key_id, "signature": sig}
    folder = where.parent
    folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.mkdir(folder, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(folder)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise Refused(f"{folder} is a link or no folder: a record is not written through one")
    text = json.dumps(out, indent=1) + "\n"
    tmp = f".{where.name}.{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    if os.open in os.supports_dir_fd and hasattr(os, "O_DIRECTORY"):
        # held by the folder itself, opened as a folder and never through a link: nothing can be put in its place meanwhile
        try:
            at = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
        except OSError as e:
            raise Refused(f"{folder} is a link or no folder: a record is not written through one ({e})") from None
        try:
            os.fchmod(at, 0o700)
            with os.fdopen(os.open(tmp, flags, 0o600, dir_fd=at), "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, where.name, src_dir_fd=at, dst_dir_fd=at)
        finally:
            os.close(at)
    else:
        os.chmod(folder, 0o700)
        with os.fdopen(os.open(folder / tmp, flags, 0o600), "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(folder / tmp, where)
    return out


def read_record(kind: str, state: Path, commit: str) -> dict:
    """The record of this kind for this commit, read strictly. Raises Refused with the reason when there is none or
    it does not stand."""
    if not SHA.fullmatch(commit):
        raise Refused("a record is named by a full commit id")
    folder, where = state / kind, state / kind / f"{commit}.json"
    try:
        if stat.S_ISLNK(os.lstat(folder).st_mode) or not stat.S_ISDIR(os.lstat(folder).st_mode):
            raise Refused(f"{folder} is a link or no folder: records are not read through one")
        st = os.lstat(where)
    except FileNotFoundError:
        raise Refused(f"there is no {kind} record of it on this machine ({where})") from None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Refused(f"{where} is a link or no plain file: a record is not read through one")
    if st.st_size > 2_000_000:
        raise Refused(f"{where} is too large to be a record")
    try:
        fd = os.open(where, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            rec = json.loads(f.read())
    except (OSError, ValueError) as e:
        raise Refused(f"its {kind} record cannot be read ({e})") from None
    _shape(kind, rec)
    if rec["commit"] != commit:
        raise Refused(f"its {kind} record is of another commit ({rec['commit']})")
    body = {k: v for k, v in rec.items() if k not in ("signed_by", "signature")}
    if not isinstance(rec.get("signed_by"), str) or not isinstance(rec.get("signature"), str) \
            or not _fits(kind + "\n" + canonical(body), rec["signed_by"], rec["signature"]):
        raise Refused(f"its {kind} record is not signed with this machine's key: it was not written by the script that makes such records here")
    return rec


# ---------------------------------------------------------------- what a commit holds, asked of git

def _git(store: str, *a: str) -> str:
    r = subprocess.run(["git", "--git-dir", store, *a], capture_output=True)
    if r.returncode != 0:
        raise Refused(f"git {' '.join(a[:2])} failed: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return r.stdout.decode("utf-8", "replace")


def file_hash(store: str, commit: str, name: str) -> str:
    r = subprocess.run(["git", "--git-dir", store, "show", f"{commit}:{name}"], capture_output=True)
    return hashlib.sha256(r.stdout).hexdigest() if r.returncode == 0 else "none"


def test_files(store: str, commit: str) -> list[str]:
    """Every test file of the commit, in any folder under tests/."""
    names = _git(store, "ls-tree", "-r", "--name-only", commit, "--", "tests").splitlines()
    return sorted(n for n in names if re.fullmatch(r"tests/(?:[^/]+/)*test_[^/]*\.py", n))


def inventory_hash(files: list[str]) -> str:
    return hashlib.sha256("".join(f + "\n" for f in sorted(files)).encode()).hexdigest()


def migrations(store: str, commit: str) -> list[str]:
    names = _git(store, "ls-tree", "--name-only", commit, "--", "db/migrations/").splitlines()
    return sorted(n[len("db/migrations/"):-4] for n in names if n.startswith("db/migrations/") and n.endswith(".sql"))


def proof(state: Path, store: str, commit: str, had: list[str] | None) -> str:
    """How this commit is proved, in one sentence. Raises Refused with what its record does not say of it."""
    rec = read_record("proved", state, commit)
    if subprocess.run(["git", "--git-dir", store, "cat-file", "-e", commit + "^{commit}"], capture_output=True).returncode != 0:
        raise Refused(f"the checkout asked ({store}) does not hold the commit {commit}: fetch it there first, so that its "
                      "lock files and its test files can be compared with the record")
    if rec["result"] != "passed" or rec["failed"] or rec["errors"] or rec["tests"] <= 0 \
            or rec["tests"] != rec["collected"] or rec["passed"] + rec["skipped"] != rec["tests"] or rec["by"] != "deploy/prove.sh":
        raise Refused("its record does not say that every test that was collected ran and passed")
    for name, key in (("requirements.lock", "lock_sha256"), ("requirements-dev.lock", "dev_lock_sha256")):
        holds = file_hash(store, commit, name)
        if holds == "none":
            raise Refused(f"the commit has no {name}: there is nothing to build its environment from")
        if rec[key] != holds:
            raise Refused(f"its record is of another {name} (the commit holds {holds}, the proof ran with {rec[key]})")
    files = test_files(store, commit)
    if rec["inventory_sha256"] != inventory_hash(files) or sorted(rec["inventory"]) != files \
            or sum(rec["inventory"].values()) != rec["tests"]:
        raise Refused("its record is of another set of test files than the commit holds")
    if not had:                     # (not read, or read as nothing: an installation's database always holds some)
        raise Refused("the migrations the database holds were not read (the list given is empty), so what the commit brings is not known")
    rehearsed = rec["migrations_rehearsed"].split()
    for m in migrations(store, commit):
        if m not in had and m not in rehearsed:
            raise Refused(f"the commit brings the migration {m}, which its record does not show rehearsed on a dump of this database")
    return f"proved on this machine at {rec['at']}: {rec['passed']} passed, {rec['skipped']} skipped, of {rec['collected']} collected"


def staged(state: Path, commit: str) -> str:
    rec = read_record("staged", state, commit)
    if not rec["pages"] or any(v != 200 for v in rec["pages"].values()):
        raise Refused("its staged record does not say that every page answered")
    return f"it answered on this machine's staging console at {rec['at']}"


# ---------------------------------------------------------------- an environment, whole

def pins(text: str) -> tuple[dict[str, str], list[str]]:
    """(name as pip compares names -> the whole line, the lines that are no plain pin) of a lock or a `pip freeze`."""
    out, odd = {}, []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+!-]+", line):
            odd.append(line)
            continue
        out[re.sub(r"[-_.]+", "-", line.split("==", 1)[0]).lower()] = line
    return out, odd


def holds(freeze: str, locks: list[str]) -> list[str]:
    """What is wrong between an environment and the lock files it was built from: a pin it lacks or holds in another
    version, a package no lock names, or an entry that is no plain pin (an editable install, one from an address or a
    folder). Nothing, when it holds exactly what they name."""
    want: dict[str, str] = {}
    bad = []
    for text in locks:
        p, odd = pins(text)
        want.update(p)
        bad += [f"the lock holds a line that is no plain pin: {line}" for line in odd]
    have, odd = pins(freeze)
    bad += [f"holds {line}, which is no plain pin" for line in odd]
    ver = lambda line: line.split("==", 1)[1]
    bad += [f"lacks {want[n]}" for n in sorted(want) if n not in have]
    bad += [f"holds {have[n]}, the lock names {want[n]}" for n in sorted(want) if n in have and ver(have[n]) != ver(want[n])]
    bad += [f"holds {have[n]}, which no lock names" for n in sorted(have) if n not in want and n not in ("pip", "setuptools", "wheel")]
    return bad


# ---------------------------------------------------------------- the commands the scripts call

def _had(text: str) -> list[str] | None:
    return None if text.strip() == "?" else text.split()


def main(argv: list[str]) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="release.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gate", help="was this commit proved on this machine, and did it answer on its staging console")
    g.add_argument("--state", required=True); g.add_argument("--store", required=True); g.add_argument("--commit", required=True)
    g.add_argument("--had", required=True); g.add_argument("--staging", default="no")
    s = sub.add_parser("sign", help="sign the record a script has just made (the unsigned record is read from the file named)")
    s.add_argument("kind", choices=sorted(SHAPES)); s.add_argument("file"); s.add_argument("--state", required=True)
    h = sub.add_parser("holds", help="does an environment hold exactly what its lock files name")
    h.add_argument("--freeze", required=True); h.add_argument("--lock", action="append", required=True)
    a = p.parse_args(argv[1:])
    try:
        if a.cmd == "gate":
            state, had = Path(a.state), _had(a.had)
            try:
                print("proof: " + proof(state, a.store, a.commit, had))
            except Refused as e:
                print(str(e))
                return 10
            if a.staging != "yes":
                print("staged: not asked for (--staging yes asks for it)")
                return 0
            try:
                print("staged: " + staged(state, a.commit))
            except Refused as e:
                print(str(e))
                return 11
            return 0
        if a.cmd == "sign":
            src = Path(a.file)
            rec = json.loads(src.read_text(encoding="utf-8"))
            out = write_record(a.kind, Path(a.state) / a.kind / f"{rec.get('commit', '')}.json", rec)
            if src.resolve() != (Path(a.state) / a.kind / f"{rec['commit']}.json").resolve():
                src.unlink()
            print(json.dumps({k: v for k, v in out.items() if k not in ("skips", "inventory", "signature")}))
            return 0
        if a.cmd == "holds":
            bad = holds(Path(a.freeze).read_text(encoding="utf-8"), [Path(x).read_text(encoding="utf-8") for x in a.lock])
            for line in bad:
                print(line)
            return 1 if bad else 0
    except Refused as e:
        print(str(e))
        return 3
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
