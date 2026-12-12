# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The model watch's script, for a routine's `script: model-watch.py` (docs/ROUTINES.md, docs/ROUTING.md). It prints
nothing, so no model starts, unless the catalog is due its check: `model_catalog_every` days (weekly by default), or a
change the machine already shows. `--always` prints the report every time, as before 0.9.86."""
import sys

from sutradhar_agent.modelwatch import main

raise SystemExit(main(sys.argv[1:] if "--always" in sys.argv[1:] else ["--if-due", *sys.argv[1:]]))
