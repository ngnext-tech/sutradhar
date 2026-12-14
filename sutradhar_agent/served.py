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

SECRET = re.compile(r"secret|credential|passw|token|private|\.pem$|\.key$|\.p12$|\.pfx$|id_rsa|id_ed25519|^keys?\.md$"
                    r"|\.env($|\.)|mailbox_app\.json|\.kdbx$|wallet|\.ovpn$|wg\d*\.conf$|htpasswd|shadow$", re.I)
HIDDEN = "files in hidden folders (keys, logins, tool settings) are never served"
NAMED_SECRET = "this file's name says it may hold a secret; such files are never served"


def refused(parts) -> str:
    """Why a path with these parts (its folders and its name, below the folder it is allowed in) is never served;
    "" when nothing in its name says so."""
    for part in parts:
        if str(part).startswith("."):
            return HIDDEN
        if SECRET.search(str(part)):
            return NAMED_SECRET
    return ""
