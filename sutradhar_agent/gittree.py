# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Git's own hashes, computed without git, so the console can tell that a tree it was sent is the tree of a
commit (docs/REVIEW.md): the commit object hashes to the commit's id and names a tree; the files of the archive
hash, git's way, to that same tree. An archive git would not have written (a path twice, a file where a folder is,
a link leaving the tree, a device) is refused, with the reason."""
from __future__ import annotations

import hashlib
import posixpath
import re
import tarfile

HEX40 = re.compile(r"[0-9a-f]{40}")


class Refused(ValueError):
    """The archive is not one `git archive` of a commit would have written."""


def _obj(kind: str, data: bytes) -> bytes:
    return hashlib.sha1(kind.encode() + b" " + str(len(data)).encode() + b"\0" + data).digest()


def _b(name: str) -> bytes:
    return name.encode("utf-8", "surrogateescape")    # git allows any bytes in a name


def commit_id(commit_object: bytes) -> str:
    return _obj("commit", commit_object).hex()


def commit_tree(commit_object: bytes) -> str:
    first = commit_object.split(b"\n", 1)[0]
    tree = first[5:].decode("ascii", "replace").strip() if first.startswith(b"tree ") else ""
    return tree if HEX40.fullmatch(tree) else ""


def commit_parents(commit_object: bytes) -> list[str]:
    """The parent commits a commit object names, from its header (the lines before the first blank one)."""
    out = []
    for line in commit_object.split(b"\n\n", 1)[0].split(b"\n"):
        if line.startswith(b"parent "):
            p = line[7:].decode("ascii", "replace").strip()
            if HEX40.fullmatch(p):
                out.append(p)
    return out


def ancestors_shown(head: str, objects: list[bytes]) -> set[str]:
    """The commits among `objects` proven to be ancestors of `head`, head included: each one's id is the hash of
    its object, and a path of parent links through them leads to it from head. Anything else sent is dropped."""
    by_id = {commit_id(o): o for o in objects}
    seen, todo = set(), [head]
    while todo:
        c = todo.pop()
        if c in seen or c not in by_id:
            continue
        seen.add(c)
        todo.extend(commit_parents(by_id[c]))
    return seen


def leaves_tree(name: str, target: str) -> bool:
    """Whether a link at `name` pointing at `target` reaches outside the tree."""
    if target.startswith("/"):
        return True
    parts = posixpath.normpath(posixpath.join(posixpath.dirname(name), target)).split("/")
    return parts[0] == ".."


MOST_BYTES = 500 * 2**20                    # a tree larger than this is not hashed, nor reviewed
MOST_ENTRIES = 200000


def _blob(f, size: int) -> bytes:
    """git's id of a file, read in pieces."""
    h = hashlib.sha1(b"blob " + str(size).encode() + b"\0")
    while True:
        piece = f.read(1 << 20)
        if not piece:
            return h.digest()
        h.update(piece)


def archive_tree(path, gitlinks: dict | None = None) -> str:
    """The id of the tree the files of this tar archive make, as git computes it. `gitlinks`: submodules
    ({path: commit id}), which `git archive` writes as empty folders. Raises Refused for anything git would
    not have written."""
    return archive_index(path, gitlinks)[0]


def archive_index(path, gitlinks: dict | None = None) -> tuple[str, dict]:
    """The tree's id and its files: {path: (mode, blob id)}, submodules included."""
    flat: dict = {}
    root: dict = {}
    seen: set = set()
    total = 0
    with tarfile.open(path) as tf:
        for m in tf:
            total += max(m.size, 0)
            if total > MOST_BYTES or len(seen) > MOST_ENTRIES:
                raise Refused(f"the tree is larger than a review takes ({MOST_BYTES // 2**20} MB, {MOST_ENTRIES} entries)")
            name = m.name.strip("/")
            if not name:
                continue
            parts = name.split("/")
            if m.name.startswith("/") or any(p in ("", ".", "..") for p in parts):
                raise Refused(f"a path that leaves the tree: {name!r}")
            if name in seen:
                raise Refused(f"a path written twice: {name!r}")
            seen.add(name)
            node = root
            for p in parts[:-1]:
                node = node.setdefault(p, {})
                if not isinstance(node, dict):
                    raise Refused(f"a file where a folder is: {name!r}")
            leaf = parts[-1]
            if m.isdir():
                if not isinstance(node.setdefault(leaf, {}), dict):
                    raise Refused(f"a folder where a file is: {name!r}")
                continue
            if leaf in node:
                raise Refused(f"a path written twice: {name!r}")
            if m.isfile():
                node[leaf] = (b"100755" if m.mode & 0o111 else b"100644", _blob(tf.extractfile(m), m.size))
                flat[name] = node[leaf]
            elif m.issym():                     # hashed as git stores it, wherever it points (leaves_tree says)
                node[leaf] = (b"120000", _obj("blob", _b(m.linkname)))
                flat[name] = node[leaf]
            else:
                raise Refused(f"an entry git does not write (hard link or device): {name!r}")
    for link, sha in (gitlinks or {}).items():
        if not HEX40.fullmatch(str(sha)):
            raise Refused(f"a submodule without a commit id: {link!r}")
        parts = str(link).strip("/").split("/")
        node = root
        for p in parts[:-1]:
            node = node.setdefault(p, {})
            if not isinstance(node, dict):
                raise Refused(f"a submodule under a file: {link!r}")
        if node.get(parts[-1], {}) != {}:      # git archive writes a submodule as an empty folder, or not at all
            raise Refused(f"a submodule over files: {link!r}")
        node[parts[-1]] = (b"160000", bytes.fromhex(sha))
        flat[str(link).strip("/")] = node[parts[-1]]
    return _tree(root).hex(), flat


def _tree(node: dict) -> bytes:
    entries = []
    for name, v in node.items():
        if isinstance(v, dict):
            if not v:
                continue                            # git keeps no empty folder
            entries.append((_b(name) + b"/", b"40000", _b(name), _tree(v)))
        else:
            entries.append((_b(name), v[0], _b(name), v[1]))
    entries.sort(key=lambda e: e[0])
    return _obj("tree", b"".join(mode + b" " + name + b"\0" + sha for _, mode, name, sha in entries))
