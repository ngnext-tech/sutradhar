# Security

## Reporting a problem

Do not open a public issue for something that lets one person read or change another's ledger, that gets past the check before commands, or that gets past the console's sign-in.

Write to `sales@ngnext.tech`, the company's public contact address, with "Sutradhar security" in the subject. Say which version (`sut --version`, or the foot of a console page), what you did and what happened. Please give us time to fix it before you make it public.

## What to expect

Sutradhar is made by NG-NeXT Tech Private Limited and is in daily use by its maker. A report is read by a person. No time to a fix is promised here; a fix is published in this repository, and the mistake behind it is written up in `docs/ops/MISTAKES.md`.

## Which version

Only the newest version gets fixes. The version is in `VERSION` and in the status line of `README.md`.

## Known gaps

Stated where they are: in the limits of `docs/GATE.md`, and in `docs/SESSIONS.md`. Until 0.9.88 a session an agent opened (`sut open`) marked the folder it named as trusted in the CLI's own file at launch, and the owner was told after; since 0.9.88 a session queued by anyone but the owner, in a folder not trusted yet, waits for his approval of that folder at the check before it opens, and that approval is asked every time (no "never ask" for it).
