# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The folder map between a Windows machine (the laptop) and a Linux one (the server).

The map is data, kept outside the repository because folder names are private. Its shape:

    {"laptop_home": "C:\\Users\\name", "server_home": "/home/name",
     "holding": "/home/name/laptop-only", "returning": "C:\\Users\\name\\server-only",
     "pairs": [["C:\\Users\\name", "/home/name"], ["D:\\work", "/home/name", "to_linux"], ...],
     "out_of_scope": ["D:\\private"]}

A pair says "this laptop folder is that server folder". Everything below a paired folder maps
the same way. The longest paired folder wins; where two pairs are equally long the first in the
file wins. A third item limits a pair to one direction: "to_linux" or "to_windows". That is how
two laptop folders can lead to one server folder while the way back stays unambiguous.

A laptop folder under no pair goes to the holding folder (`holding/<drive>/<path>`), and a
server folder under no pair goes to the returning folder (`returning\\<path>`), so that every
path has exactly one image and its image leads back to it.

The two home keys are for the person who reads the file; the mapping itself uses only the pairs,
`holding` and `returning`. A file written before the second home key had its present name is
read as it is.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

_WIN = re.compile(r"^(?:\\\\\?\\)?[A-Za-z]:[\\/]")


def is_windows(p: str) -> bool:
    return bool(_WIN.match(p or ""))


def is_linux(p: str) -> bool:
    return (p or "").startswith("/")


def norm_windows(p: str) -> str:
    """`\\\\?\\D:\\x\\` -> `D:\\x`. A drive root keeps its backslash."""
    if p.startswith("\\\\?\\"):
        p = p[4:]
    p = p.replace("/", "\\")
    p = p[0].upper() + p[1:]
    return p.rstrip("\\") if len(p) > 3 else p[:2] + "\\"


def norm_linux(p: str) -> str:
    return p.rstrip("/") or "/"


def _under_w(folder: str, p: str) -> bool:
    f, q = folder.lower(), p.lower()
    return q == f or q.startswith(f if f.endswith("\\") else f + "\\")


def _under_l(folder: str, p: str) -> bool:
    return p == folder or p.startswith(folder if folder.endswith("/") else folder + "/")


class FolderMap:
    def __init__(self, data: dict):
        self.data = data
        self.holding = norm_linux(data["holding"])
        self.returning = norm_windows(data["returning"])
        self.pairs = []
        for item in data.get("pairs", []):
            w, l = norm_windows(item[0]), norm_linux(item[1])
            self.pairs.append((w, l, item[2] if len(item) > 2 else "both"))
        self.out = [norm_windows(p) for p in data.get("out_of_scope", [])]

    @classmethod
    def load(cls, path) -> "FolderMap":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def to_linux(self, p: str) -> str:
        """The server folder for a laptop folder. A path that is not a Windows path is returned as it is."""
        if not is_windows(p):
            return p
        p = norm_windows(p)
        best = None
        for w, l, mode in self.pairs:
            if mode != "to_windows" and _under_w(w, p) and (best is None or len(w) > len(best[0])):
                best = (w, l)
        if _under_w(self.returning, p) and (best is None or len(self.returning) > len(best[0])):
            return norm_linux("/" + p[len(self.returning):].replace("\\", "/").lstrip("/"))
        if best:
            rest = p[len(best[0]):].replace("\\", "/").lstrip("/")
            return norm_linux(best[1] + ("/" + rest if rest else ""))
        rest = p[3:].replace("\\", "/")
        return norm_linux(f"{self.holding}/{p[0]}" + ("/" + rest if rest else ""))

    def to_windows(self, p: str) -> str:
        """The laptop folder for a server folder. A path that is not a Linux path is returned as it is."""
        if not is_linux(p):
            return p
        p = norm_linux(p)
        best = None
        for w, l, mode in self.pairs:
            if mode != "to_linux" and _under_l(l, p) and (best is None or len(l) > len(best[1])):
                best = (w, l)
        if _under_l(self.holding, p) and p != self.holding and (best is None or len(self.holding) > len(best[1])):
            drive, _, rest = p[len(self.holding) + 1:].partition("/")
            if len(drive) == 1 and drive.isalpha():
                return norm_windows(f"{drive}:\\" + rest.replace("/", "\\"))
        if best:
            rest = p[len(best[1]):].lstrip("/").replace("/", "\\")
            return norm_windows(best[0] + ("\\" + rest if rest else ""))
        return norm_windows(self.returning + p.replace("/", "\\"))

    def with_pair(self, windows: str, linux: str) -> "FolderMap":
        """A copy of the map in which this one pair comes first, so that it wins both ways.
        Used for a thread that already has a working folder on each machine."""
        if not (is_windows(windows) and is_linux(linux)):
            return self
        data = dict(self.data)
        data["pairs"] = [[norm_windows(windows), norm_linux(linux)]] + [list(x) for x in self.data.get("pairs", [])]
        m = FolderMap(data)
        m.pairs.sort(key=lambda x: 0)       # keeps the file order; the new pair is first
        return m

    def learn(self, folder: str) -> list | None:
        """Make sure a folder has an image that leads back to it, adding a pair if it does not.

        `D:\\work\\new` maps to `/home/me/new` through a one-way pair, but the way back would be
        `C:\\Users\\me\\new`; the pair added here makes the way back exact. If the image already
        belongs to another folder, the holding (or returning) folder is used instead, so two
        folders never share one image. Returns the pair added, or None."""
        if is_windows(folder):
            w = norm_windows(folder)
            l = self.to_linux(w)
            if self.to_windows(l).lower() == w.lower():
                return None
            if any(pw.lower() == w.lower() and mode == "to_linux" for pw, pl, mode in self.pairs):
                return None                 # two laptop folders lead to one on purpose
            if any(pl == l and pw.lower() != w.lower() and mode != "to_linux" for pw, pl, mode in self.pairs):
                rest = w[3:].replace("\\", "/")
                l = norm_linux(f"{self.holding}/{w[0]}" + ("/" + rest if rest else ""))
        elif is_linux(folder):
            l = norm_linux(folder)
            w = self.to_windows(l)
            if self.to_linux(w) == l:
                return None
            if any(pw.lower() == w.lower() and pl != l and mode != "to_windows" for pw, pl, mode in self.pairs):
                w = norm_windows(self.returning + l.replace("/", "\\"))
        else:
            return None
        self.pairs.append((w, l, "both"))
        self.data.setdefault("pairs", []).append([w, l])
        return [w, l]

    def to(self, side: str, p: str) -> str:
        """`side` is the machine the path is for: "laptop" or "server". Any name that is not
        "laptop" is taken as the server, so a plan written with an older name for it still works."""
        return self.to_windows(p) if side == "laptop" else self.to_linux(p)

    def out_of_scope(self, p: str) -> bool:
        w = norm_windows(p) if is_windows(p) else self.to_windows(p) if is_linux(p) else ""
        return bool(w) and any(_under_w(o, w) for o in self.out)


def encode_claude(folder: str) -> str:
    """The folder name Claude Code files a working folder's sessions under: every character
    that is not a letter or a digit becomes a dash."""
    return re.sub(r"[^A-Za-z0-9]", "-", folder)
