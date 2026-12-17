# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The README is the first thing a newcomer reads, and no rule tied it to the work: it stood
at 0.8.0 for 125 commits while the tool went to 0.9.40. These checks need no database."""
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
README = (REPO / "README.md").read_text(encoding="utf-8")


def test_the_readme_states_the_version_in_use():
    version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    said = re.search(r"^Status: (\d+\.\d+\.\d+)\b", README, re.M)
    assert said, "the README has no line that starts with 'Status: ' and a version"
    assert said.group(1) == version, f"the README says {said.group(1)}, VERSION says {version}: bring the README up to date"


def test_the_readme_names_every_document_and_every_package():
    missing = [f"docs/{f.name}" for f in sorted((REPO / "docs").glob("*.md")) if f"docs/{f.name}" not in README]
    missing += [f"{d.name}/" for d in sorted(REPO.iterdir())
                if d.is_dir() and (d / "__init__.py").is_file() and f"`{d.name}/`" not in README]
    missing += [p for p in ("docs/state/NOW.md", "docs/INSTALL.md", "docs/ops/MISTAKES.md", "db/migrations/", "`LICENSE`", "`CONTRIBUTING.md`", "`SECURITY.md`", "`TRADEMARKS.md`", "`SETUP-PROMPT.md`") if p not in README]
    assert not missing, f"the README does not mention: {', '.join(missing)}"


def test_no_document_says_nothing_is_built():
    """A status line written before the build must not outlive it."""
    stale = [f.name for f in sorted((REPO / "docs").glob("*.md"))
             if re.search(r"^Status:.*(not built|nothing below is built|not yet built)", f.read_text(encoding="utf-8"), re.M | re.I)]
    assert not stale, f"a status line still says nothing is built: {', '.join(stale)}"


def test_no_tracked_file_uses_one_owners_own_word_for_the_server():
    """The machine that holds the ledger is "the server" in every text; what one installation
    calls it comes from the setting `server_name`. Not read: `db/migrations/` (a migration that
    was applied is not rewritten)."""
    word = "work" + "horse"             # in two pieces, so that this file does not hold it
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("this copy is not a git checkout")
    found = []
    for name in filter(None, out.decode("utf-8").split("\0")):
        if name.startswith("db/migrations/") or not (REPO / name).is_file():
            continue
        data = (REPO / name).read_bytes()
        if b"\0" in data:               # a binary file
            continue
        if word in name.lower() or word in data.decode("utf-8", "replace").lower():
            found.append(name)
    assert not found, f"write \"the server\" (or use settings.server()) in: {', '.join(found)}"


def test_every_environment_variable_carries_the_prefix():
    """The tool's variables are NG_NEXT_SUTRADHAR_<NAME>. A name without the prefix is one the
    code does not read: a document or a service file that uses it sets nothing. Not read:
    `db/migrations/` (a migration that was applied is not rewritten)."""
    bare = re.compile(r"(?<![A-Za-z0-9_])" + "SUTRADHAR" + "_")        # in two pieces, so that this file does not hold it
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("this copy is not a git checkout")
    found = []
    for name in filter(None, out.decode("utf-8").split("\0")):
        if name.startswith("db/migrations/") or not (REPO / name).is_file():
            continue
        data = (REPO / name).read_bytes()
        if b"\0" in data:               # a binary file
            continue
        if bare.search(data.decode("utf-8", "replace")):
            found.append(name)
    assert not found, f"an environment variable without the NG_NEXT_ prefix is named in: {', '.join(found)}"


def _tracked():
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("this copy is not a git checkout")
    return [n for n in filter(None, out.decode("utf-8").split("\0")) if (REPO / n).is_file()]


def test_every_source_file_says_whose_it_is_and_under_which_licence():
    """Two lines at the top of every source file: the copyright line and the licence tag. Not read:
    `db/migrations/` (a migration that was applied is not rewritten), documents, data and images."""
    kinds = (".py", ".sh", ".ps1", ".cmd", ".js", ".css", ".html")
    missing = []
    for name in _tracked():
        if name.startswith("db/migrations/") or not (name.endswith(kinds) or name == "bin/sut"):
            continue
        top = (REPO / name).read_text(encoding="utf-8", errors="replace")[:400]
        if "Copyright 2026 NG-NeXT Tech Private Limited" not in top or "SPDX-License-Identifier: AGPL-3.0-or-later" not in top:
            missing.append(name)
    assert not missing, f"no copyright line and licence tag at the top of: {', '.join(missing)}"


def test_the_makers_name_is_written_one_way():
    """NG-NeXT, exactly so. A name of a variable (capitals and underscores), a web address and an
    account name are other things and are not read as the name."""
    name = "NG-" + "NeXT"
    other = re.compile("ng-" + "next", re.I)
    found = []
    for path in _tracked():
        data = (REPO / path).read_bytes()
        if b"\0" in data:
            continue
        if any(m.group(0) != name for m in other.finditer(data.decode("utf-8", "replace"))):
            found.append(path)
    assert not found, f"the maker's name is written another way in: {', '.join(found)}"


def test_the_owner_is_asked_before_any_transcript_is_copied():
    """The set-up prompt asks, the guides say what is copied and that the default copies nothing,
    and no install script or service file switches the copying on by itself."""
    from sutradhar_agent import settings
    assert settings.DEFAULTS["copy_transcripts"] == "ask"
    prompt = (REPO / "SETUP-PROMPT.md").read_text(encoding="utf-8")
    asked = [line for line in prompt.splitlines() if line.startswith("| If there is a runner: may it copy session transcripts")]
    assert len(asked) == 1 and "started by hand" in asked[0] and asked[0].rstrip().endswith("no restart |")
    assert "| No (`none`)" in asked[0], "the default offered to the owner is not to copy"
    assert "No transcript is copied without the owner's answer" in prompt
    for doc, words in (("docs/INSTALL.md", ("### What a runner copies to the server, and only if you say so", "Coming from a version before 0.9.49")),
                       ("docs/SETTINGS.md", ("## Copying session transcripts", "sessions started by hand")),
                       ("README.md", ("Until they have answered, nothing is copied",))):
        text = (REPO / doc).read_text(encoding="utf-8")
        assert all(w in text for w in words), f"{doc} does not say it"
    for f in sorted((REPO / "deploy").iterdir()):
        if f.is_file():
            assert "copy_transcripts" not in f.read_text(encoding="utf-8", errors="replace").lower(), f"{f.name} answers for the owner"


def test_the_names_file_claims_the_project_name_and_not_the_bare_word():
    names = (REPO / "TRADEMARKS.md").read_text(encoding="utf-8")
    for text in (names, README):
        assert '"Sutradhar by NG-NeXT"' in text
        assert "other projects also use" in text
        assert '"Sutradhar" as the name of this software' not in text
    assert "we claim nothing over their use of it" in names
    assert 'the name "Sutradhar by NG-NeXT" or NG-NeXT' in names


IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp")
FIRST_MIGRATION_READ = 19          # the migrations before it were applied before the rule below was read there


def public_files():
    """Every text file of the repository a stranger reads, as (path, its name in the repository)."""
    for path in sorted(REPO.rglob("*")):
        rel = path.relative_to(REPO).as_posix()
        if not path.is_file() or path.suffix in IMAGES or rel.startswith((".venv/", ".git/", ".pytest_cache/")) \
                or "__pycache__" in rel or path.suffix == ".pyc":
            continue
        if rel.startswith("db/migrations/") and int(path.name[:4]) < FIRST_MIGRATION_READ:
            continue
        yield path, rel


def test_the_public_text_rule_reads_the_files_a_review_found_unread():
    """The rule below read only .md, .py, .html, .cmd and .sh files: a review id put into bin/sut, the console's
    app.js or a new migration passed it. Each of those is read now."""
    seen = [rel for _, rel in public_files()]
    for rel in ("bin/sut", "sutradhar_console/static/app.js", "db/migrations/0023_a_closed_ticket_starts_no_bound_reply.sql"):
        assert rel in seen, rel
    assert "db/migrations/0011_connected_jobs.sql" not in seen


def test_no_text_points_at_one_installations_tickets_or_reviews():
    """A document, the mistakes log, a code comment or a test's docstring named a ticket of the installation the work
    was done for, or a review run there by its id and finding number: a stranger reading the repository finds neither,
    so the text says nothing to him. It describes the case instead. A review named by its place ("the third review of
    a version, finding 10") is the same. Read everywhere, the project's own state (docs/state/) included, every text
    file whatever its kind: the ledger command (bin/sut, which has no suffix), the console's script and styles, the
    install scripts and units, and each migration from the first one written after this rule (0019); a migration
    that was applied before it is not rewritten, so it alone is not read. Only images are not read."""
    review = re.compile(r"\b[Rr]eviews? [0-9a-f]{8}\b")
    ticket = re.compile(r"\(T-\d{4}[;) ]|\"\"\"T-\d{4}|\bkept for 0\.\d+\.\d+ \(T-")
    finding = re.compile(r"^- Happened \(#\d|\b[0-9a-f]{8} #\d|\breview of \d+\.\d+\.\d+ ?[,(] ?findings? \d"
                         r"|(?:[Ss]econd-model|[Tt]hird|[Ll]ast|[Ff]inal|[Ff]irst) review of \d+\.\d+\.\d+", re.M)
    found = []
    for path, rel in public_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for rx in (review, ticket, finding):
            m = rx.search(text)
            if m:
                found.append(f"{rel}:{text.count(chr(10), 0, m.start()) + 1}: {m.group(0)}")
    assert not found, "describe the case instead of naming a ticket or review of one installation: " + "; ".join(found)


def test_the_database_document_names_what_an_answer_carries():
    """An owner-signed change marked as his Answer starts work and is refused without the version of the ticket it was
    given on, yet DATABASE.md gave a change only its fields and a note: the keys that decide it were in the code alone."""
    import ast
    doc = (REPO / "docs" / "DATABASE.md").read_text(encoding="utf-8")
    read = set()
    for name in ("sutradhar_console/app.py", "sutradhar_console/decisions.py", "sutradhar_console/standby.py"):
        for node in ast.walk(ast.parse((REPO / name).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in ("payload", "p"):
                key = node.slice.value if isinstance(node.slice, ast.Constant) else None
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" \
                    and isinstance(node.func.value, ast.Name) and node.func.value.id in ("payload", "p") \
                    and node.args and isinstance(node.args[0], ast.Constant):
                key = node.args[0].value
            else:
                continue
            if key in ("via", "seen", "sub", "seen_writes"):
                read.add(key)
    assert read >= {"via", "seen", "sub", "seen_writes"}, read
    missing = [k for k in sorted(read) if f"`payload.{k}`" not in doc]
    assert not missing, f"DATABASE.md does not name: {missing}"


def test_each_known_limit_the_state_file_names_is_stated_where_it_points():
    """The state file pointed a limit left for a later release at a document that did not hold it; and the check passed while
    the named limit's own sentence was gone, if any other sentence of the document named the version. Each limit in
    the state file carries a mark, and each document it names holds that mark at the sentence that states it."""
    now = (REPO / "docs" / "state" / "NOW.md").read_text(encoding="utf-8")
    m = re.search(r"Known limits, to be lifted in (a later release|\d+\.\d+\.\d+): (.*?)\. (?:Then|Release|Found)", now, re.S)
    assert m, "NOW.md has no known-limits sentence"
    version, text = m.group(1), m.group(2)
    for part in text.split("; "):
        docs = re.findall(r"`(docs/[A-Z]+\.md)`", part)
        keys = re.findall(r"<!-- limit:([a-z0-9-]+) -->", part)
        assert docs and keys, f"each limit names its document and carries its mark: {part[:80]}"
        for doc in docs:
            body = (REPO / doc).read_text(encoding="utf-8")
            for key in keys:
                # The same mark in the document, at the sentence that states this limit, and that sentence says when
                # it is lifted: removing the sentence (or its "to be lifted") fails here, whatever else the document says.
                at = body.find(f"<!-- limit:{key} -->")
                assert at >= 0, f"{doc} does not state the limit {key}: {part[:80]}"
                assert version in body[at:at + 700], f"{doc}: the limit {key} does not say it is lifted in {version}"


def test_the_set_up_ticket_asks_for_what_the_set_up_says_to_do():
    """The set-up ticket said "Owner answers" while the step beside it says to close it with Already done, not
    Answer (an Answer starts a model run, or is refused with nobody to take it)."""
    setup = (REPO / "SETUP-PROMPT.md").read_text(encoding="utf-8")
    line = next(l for l in setup.splitlines() if l.startswith('bin/sut new --title "Sutradhar is installed"'))
    assert "Already done" in line and "answer" not in line.lower(), line


def test_the_install_guide_says_one_thing_about_an_old_standbys_answer():
    """INSTALL said an Answer from a standby before 0.9.84 is only recorded, and then that it is refused; it carries no
    mark of an Answer, so it is stored and never refused."""
    text = (REPO / "docs" / "INSTALL.md").read_text(encoding="utf-8")
    assert "is refused the same way" not in text and "may be refused or only recorded" not in text
    assert "never refuses it" in text


def test_no_name_is_given_to_two_functions_of_one_file():
    """1.1.9: a new function took the name of one far above it in the same long file, and every caller of the old one
    called the new. Python says nothing."""
    import ast
    import collections
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    for f in sorted(p for d in ("sutradhar_agent", "sutradhar_console", "sutradhar_db", "sutradhar_memory") for p in (root / d).rglob("*.py")):
        n = collections.Counter(x.name for x in ast.parse(f.read_text(encoding="utf-8")).body if isinstance(x, (ast.FunctionDef, ast.ClassDef)))
        assert not [k for k, v in n.items() if v > 1], f
