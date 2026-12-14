# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Which files are never shown to the owner through the console, whoever asks and whichever machine they are on.

One rule, written once: the console applies it to a file on the server (`sutradhar_console/files.py`), and a runner
applies it to a file on its own machine before it sends one (`bring.py`). A file in a folder or with a name that
starts with a dot (keys, logins, tool settings) and a file whose name says it holds a secret are never sent. The
name is all that is read: this is not a search for secrets inside files.
"""
from __future__ import annotations

import re

# A kind of file that holds a key is refused with anything after its extension too (`server.pem.bak`, `wg0.conf~`,
# `shadow-`): until 0.9.97 the extension had to end the name, and a copy of a private key was served (a review of
# 0.9.97). A word such as "token" is refused wherever it stands in a name, also inside a longer word: refusing a
# file that holds none costs a rename, serving one that does cannot be taken back.
AFTER = r"(?:$|[.~_-])"
SECRET = re.compile(r"secret|credential|passw|token|private|\.(?:pem|key|p12|pfx|kdbx|ovpn|jks|keystore|ppk)" + AFTER
                    + r"|id_rsa|id_ed25519|id_ecdsa|id_dsa|^keys?\.md$"
                    r"|\.env" + AFTER + r"|mailbox_app\.json|wallet|wg\d*\.conf" + AFTER + r"|htpasswd|shadow" + AFTER, re.I)
HIDDEN = "files in hidden folders (keys, logins, tool settings) are never served"
NAMED_SECRET = "this file's name says it may hold a secret; such files are never served"


def refused(parts) -> str:
    """Why a path with these parts (its folders and its name, below the folder it is allowed in) is never served;
    "" when nothing in its name says so."""
    # (the name is all that is read: a file named plainly that holds a secret is not known by this rule)
    for part in parts:
        if str(part).startswith("."):
            return HIDDEN
        if SECRET.search(str(part)):
            return NAMED_SECRET
    return ""
