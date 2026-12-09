# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Git's own hashes, computed without git, so the console can tell that a tree it was sent is the tree of a
commit (docs/REVIEW.md): the commit object hashes to the commit's id, and names a tree; the files of the archive
hash, git's way, to that same tree."""
from __future__ import annotations

import hashlib
import tarfile


def _obj(kind: str, data: bytes) -> bytes:
    return hashlib.sha1(kind.encode() + b" " + str(len(data)).encode() + b"\0" + data).digest()


def commit_id(commit_object: bytes) -> str:
    return _obj("commit", commit_object).hex()


def commit_tree(commit_object: bytes) -> str:
    first = commit_object.split(b"\n", 1)[0]
    return first[5:].decode("ascii", "replace").strip() if first.startswith(b"tree ") else ""


def archive_tree(path) -> str:
    """The id of the tree the files of this tar archive make, as git would compute it; "" if it has anything git would
    not have put there (a device, a hard link, a path that leaves the tree)."""
    root: dict = {}
    with tarfile.open(path) as tf:
        for m in tf:
            name = m.name.strip("/")
            if not name or name.startswith("/") or ".." in name.split("/"):
                return ""
            parts = name.split("/")
            if m.isdir():
                node = root
                for p in parts:
                    node = node.setdefault(p, {})
                continue
            if m.isfile():
                data = tf.extractfile(m).read()
                mode = b"100755" if m.mode & 0o111 else b"100644"
                sha = _obj("blob", data)
            elif m.issym():
                mode, sha = b"120000", _obj("blob", m.linkname.encode())
            else:
                return ""
            node = root
            for p in parts[:-1]:
                node = node.setdefault(p, {})
                if not isinstance(node, dict):
                    return ""
            node[parts[-1]] = (mode, sha)
    return _tree(root).hex() if root else ""


def _tree(node: dict) -> bytes:
    entries = []
    for name, v in node.items():
        if isinstance(v, dict):
            if not v:
                continue                            # git keeps no empty folder
            entries.append((name + "/", b"40000", name, _tree(v)))
        else:
            entries.append((name, v[0], name, v[1]))
    entries.sort(key=lambda e: e[0].encode())
    return _obj("tree", b"".join(mode + b" " + name.encode() + b"\0" + sha for _, mode, name, sha in entries))
