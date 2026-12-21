# Contributing

Changes are welcome: a fix, a test, a document made clearer, an adapter for another command-line agent, an install script for another kind of machine.

## Before you start

- Read `docs/state/NOW.md` (what is built, the known limits, the open design questions) and `docs/DESIGN.md` (the guardrails that bind everything in this repository).
- For anything larger than a fix, open an issue first and say what you want to change and why. It saves you work if the answer is "not this way".
- No private data in this repository, ever: no names of people or clients, no keys, no ticket content, nothing that describes one installation. Examples in code, tests and documents are made up.
- A behaviour another owner could reasonably want different is a setting (`docs/SETTINGS.md`), not a constant in code.
- A change comes with its test. `sh deploy/prove.sh` proves a commit: in a checkout of its own at that commit, in an environment built from the two lock files, on a PostgreSQL of its own, with every test that was collected matched to one that ran (`docs/INSTALL.md`, "Tests"). By hand, on a machine with PostgreSQL's server programs: `MADE=$(deploy/testpg.sh start) && eval "$MADE"`, then `python -m pytest -q tests`. The suite makes a database only in a PostgreSQL it has found to be one `deploy/testpg.sh` made, and stops otherwise. A test that is for one operating system carries `@pytest.mark.only_on("nt")` (the name `os.name` gives); that mark skips it elsewhere, and a proof takes a skip for such a test from the mark alone. Any other skip (a missing browser, a missing program, whatever its message says) fails the proof.
- A package is added or moved to another version in `requirements.txt` (what is needed) and in `requirements.lock` (exactly which, with everything it needs); what only the tests need, in `requirements-dev.txt` and `requirements-dev.lock`. A proof runs in an environment built from the locks and fails when they do not name everything, or when the environment holds anything besides.
- A release is a commit that was proved on the machine it goes live on and that answered on that machine's staging console (`deploy/prove.sh` and `deploy/stage.sh` sign the records; `python deploy/release.py gate` reads them). The switch scripts do not ask for the records yet: the order prove, stage, switch is kept by whoever carries out the release (`docs/INSTALL.md`, "Releasing"). A proof that failed is mended in the commit, never gone round.
- A mistake found while you work is written into `docs/ops/MISTAKES.md` in the same commit as its fix, as a lesson that holds for any installation.
- When behaviour changes, the document that describes it changes in the same commit.

## The licence of what you contribute

Sutradhar is licensed under the GNU Affero General Public License, version 3 or (at your option) any later version (`LICENSE`). What you contribute comes in under the same licence. You keep the copyright in your work. There is no contributor licence agreement to sign.

## Sign-off: the Developer Certificate of Origin

Every commit you offer carries a line that says who certifies it:

```
Signed-off-by: Your Name <you@example.org>
```

`git commit -s` adds it from your git settings. Use the name you are known by and an address you can be reached at; a no-reply address from your code host is accepted. With that line you certify the Developer Certificate of Origin, version 1.1, whose text follows (also at https://developercertificate.org). A commit without the line is not merged. No program checks it; the maintainer reads it at review.

```
Developer Certificate of Origin
Version 1.1

Copyright (C) 2004, 2006 The Linux Foundation and its contributors.

Everyone is permitted to copy and distribute verbatim copies of this
license document, but changing it is not allowed.


Developer's Certificate of Origin 1.1

By making a contribution to this project, I certify that:

(a) The contribution was created in whole or in part by me and I
    have the right to submit it under the open source license
    indicated in the file; or

(b) The contribution is based upon previous work that, to the best
    of my knowledge, is covered under an appropriate open source
    license and I have the right under that license to submit that
    work with modifications, whether created in whole or in part
    by me, under the same open source license (unless I am
    permitted to submit under a different license), as indicated
    in the file; or

(c) The contribution was provided directly to me by some other
    person who certified (a), (b) or (c) and I have not modified
    it.

(d) I understand and agree that this project and the contribution
    are public and that a record of the contribution (including all
    personal information I submit with it, including my sign-off) is
    maintained indefinitely and may be redistributed consistent with
    this project or the open source license(s) involved.
```

## Security

Do not open a public issue for something that lets one person read or change another's ledger, or that gets past the check before commands. Report it in private, as `SECURITY.md` says.

## Contact

The address is in `README.md`, under "Contact".

## A new source file

A new source file starts with two lines, as every file here does: `Copyright 2026 NG-NeXT Tech Private Limited` and `SPDX-License-Identifier: AGPL-3.0-or-later`, in the comment form of its language. A test fails when one is missing. The company's name is written NG-NeXT, exactly so.
