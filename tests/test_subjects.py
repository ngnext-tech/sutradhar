# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The owner's cards for his clients and projects (docs/SUBJECTS.md), and the rules by which a runner sends a file
from its own machine (docs/CONSOLE.md, "A file on another machine"). No database: the console's part of both is
tested in tests/test_console.py. Every name here is made up."""
import os
import sys
from pathlib import Path

import pytest

from sutradhar_agent import bring, served, settings, subjects


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_PROFILE_DIR", raising=False)
    (tmp_path / "data").mkdir()
    return tmp_path / "data"


def cards_for_tests(folder: str = "/work/example-villa") -> list:
    return [subjects.Subject(name="example-client", title="Asha Example", kind="client", names=["Mrs Example"],
                             notes="Never draft a chaser for her; the owner calls.\nShe pays on the 5th."),
            subjects.Subject(name="example-villa", title="Example villa interiors", kind="project",
                             names=["Example villa", "villa job"], client="example-client", folder=folder,
                             runner="runner-laptop", agent="builder", notes="Drawings are in the folder drawings."),
            subjects.Subject(name="example-shop", title="Corner shop refit", kind="project", folder="/work/shop",
                             runner="runner-home", agent="helper")]


def test_a_card_is_kept_as_a_file_and_read_back_as_it_was_written(data):
    for s in cards_for_tests("D:\\work\\example-villa"):
        subjects.save(s)
    cards = subjects.all_subjects()
    assert sorted(cards) == ["example-client", "example-shop", "example-villa"] and subjects.unreadable() == {}
    v = cards["example-villa"]
    assert (v.folder, v.runner, v.machine(), v.agent, v.client) == ("D:\\work\\example-villa", "runner-laptop", "laptop",
                                                                    "builder", "example-client")
    assert v.names == ["Example villa", "villa job"] and v.notes == "Drawings are in the folder drawings."
    # what is written is bytes whose fingerprint is known before any read of the file, and only a file that still
    # carries it is read as the saved card
    assert subjects.read_saved("example-villa", subjects.sha_of(v)).notes == v.notes
    assert subjects.read_saved("example-villa", "0" * 64) is None and subjects.read_saved("example-villa", "") is None
    assert subjects.read_saved("no-such-card", subjects.sha_of(v)) is None
    # a changed card keeps the copy it replaces, and a card set aside is moved, never destroyed
    v.notes = "Drawings are in the folder plans."
    subjects.save(v)
    kept = list((data / "subjects" / "earlier").glob("example-villa-*.md"))
    assert len(kept) == 1 and "folder drawings" in kept[0].read_text(encoding="utf-8")
    subjects.save(v)                                            # saved again unchanged: no second copy
    assert len(list((data / "subjects" / "earlier").glob("*.md"))) == 1
    gone = subjects.set_aside("example-shop")
    assert gone.parent.name == "removed" and gone.is_file() and "example-shop" not in subjects.all_subjects()
    with pytest.raises(ValueError):
        subjects.set_aside("example-shop")
    # a file that cannot be used is left out and said, with the reason
    (data / "subjects" / "broken.md").write_text("---\nname: other\ntitle: \"X\"\n---\n", encoding="utf-8")
    (data / "subjects" / "no-machine.md").write_text('---\nname: no-machine\ntitle: "No machine"\nfolder: "/x/y"\n---\nA.\n',
                                                     encoding="utf-8")
    bad = subjects.unreadable()
    assert "name must equal the file name" in bad["broken.md"] and "which machine the folder is on" in bad["no-machine.md"]
    assert "broken" not in subjects.all_subjects() and "no-machine" not in subjects.all_subjects()


@pytest.mark.parametrize("change, why", [
    ({"kind": "person"}, "kind is one of"), ({"title": ""}, "a title"), ({"title": "ab"}, "at least 3"),
    ({"names": ["ok name", "x"]}, "names is a list"), ({"names": "Example"}, "names is a list"),
    ({"runner": "laptop"}, "runner is a runner's name"), ({"folder": "/x", "runner": ""}, "which machine"),
    ({"agent": "Not A Name"}, "agent is the name"), ({"client": "example-villa"}, "cannot be its own client"),
    ({"notes": "fine\n---\nname: other"}, "three hyphens"), ({"notes": "x" * 8001}, "at most 8000"),
    ({"notes": "", "folder": "", "runner": "", "agent": ""}, "a card says something"),
    ({"kind": "client", "client": "example-client"}, "only a project names its client"),
])
def test_a_card_that_cannot_be_used_is_refused_with_the_reason(change, why):
    s = cards_for_tests()[1]
    for k, v in change.items():
        setattr(s, k, v)
    with pytest.raises(ValueError, match=why):
        subjects.check(s)


def test_a_request_names_a_card_by_whole_words_and_nothing_else():
    cards = {s.name: s for s in cards_for_tests()}
    found = lambda text: [(s.name, said) for s, said in subjects.match(text, cards)]
    assert found("Send the plan for the example villa today") == [("example-villa", "Example villa")]
    assert found("the EXAMPLE   VILLA  INTERIORS quote") == [("example-villa", "Example villa interiors")]   # the longest name
    assert found("Mrs Example called about the villa job") == [("example-client", "Mrs Example"), ("example-villa", "villa job")]
    # inside a longer word or number it is not the name; nor is a card's file name, which nobody says
    assert found("examplevilla, the Example villas, villa jobs2") == []
    assert found("example-villa") == []         # its words stand with spaces between them, as he writes them
    assert found("(Example villa), and more") == [("example-villa", "Example villa")]      # marks around it do not hide it
    assert found("") == [] and found("nothing of his") == []
    # letters of any script are letters: a name is not found inside a longer word written in another alphabet
    cards["example-shop"].names = ["\u0915\u093e\u092e \u0918\u0930", "caf\u00e9"]
    assert found("\u0915\u093e\u092e \u0918\u0930 \u0915\u093e \u0928\u0915\u094d\u0936\u093e") == [("example-shop", "\u0915\u093e\u092e \u0918\u0930")]
    assert found("the caf\u00e9s reopened") == [] and found("At the CAF\u00c9.") == [("example-shop", "caf\u00e9")]
    # a name too short to mean anything is never matched, even if a file carries it
    cards["example-shop"].names = ["sh"]
    assert found("sh") == []


def test_where_the_work_lives_is_one_place_or_none():
    cards = {s.name: s for s in cards_for_tests()}
    place = lambda *names: subjects.placing([cards[n] for n in names], cards)
    assert place("example-villa")[0].name == "example-villa"
    # a client alone: the one project on record for them
    assert place("example-client")[0].name == "example-villa"
    # the client and their project: still one place
    assert place("example-client", "example-villa")[0].name == "example-villa"
    # two projects in different folders place nothing, and say why
    got, why = place("example-villa", "example-shop")
    assert got is None and "different folders" in why and "Corner shop refit" in why
    # a client with two projects, none of them named: nothing, and why
    cards["example-shop"].client = "example-client"
    got, why = place("example-client")
    assert got is None and "2 projects on record" in why
    # a card with no folder places nothing and gives no reason: there is nothing to say
    cards["example-villa"].folder = cards["example-shop"].folder = ""
    assert place("example-villa") == (None, "")


def test_what_the_agent_is_told_is_the_card_and_its_clients_rules():
    cards = {s.name: s for s in cards_for_tests()}
    found = subjects.match("the villa job needs its second invoice", cards)
    text = subjects.told(found, cards, here="runner-laptop", agent="builder",
                         history={"example-villa": ["- Earlier work: two sessions."]})
    assert "### Example villa interiors (project)" in text and 'Named in the request as: "villa job".' in text
    assert "The work lives in `/work/example-villa` on laptop." in text and "do not look" not in text
    assert "Usually done by: builder. That is you." in text and "- Earlier work: two sessions." in text
    # the client's card comes with the project: its rules hold for it
    assert "### Asha Example (client)" in text and "Not named itself: it is the client of a project that is." in text
    assert "> Never draft a chaser for her; the owner calls." in text
    # on another machine the agent is told the folder is not there, and who works where it is
    away = subjects.told(found, cards, here="runner-home", agent="helper")
    assert "You are running on home, where that folder is not: do not look for it here" in away
    assert 'To pass work to it: `sut call builder "..."`.' in away
    # a client named alone, placed by their one project: the project is told too, and said not to be named
    only = subjects.match("Mrs Example rang", cards)
    place, _ = subjects.placing([s for s, _ in only], cards)
    text = subjects.told(only, cards, placed=place)
    assert "it is the one project on record for a client that is" in text and "`/work/example-villa`" in text
    # cards that place nothing say so, with the reason
    both = subjects.match("Example villa and the corner shop refit", cards)
    text = subjects.told(both, cards, why_unplaced="they live in different folders")
    assert "was not chosen from the cards: they live in different folders" in text
    assert subjects.told([], cards) == ""


def test_two_cards_never_answer_to_the_same_words():
    cards = {s.name: s for s in cards_for_tests()}
    cards["example-shop"].names = ["EXAMPLE  villa"]
    clash = {k: v for k, v in subjects.answers_to(cards).items() if len(v) > 1}
    assert clash == {"example villa": ["example-villa", "example-shop"]}


# ---------------------------------------------------------------- a file this machine sends at the owner's asking

@pytest.fixture
def machine(tmp_path, monkeypatch, data):
    """A runner's machine: a home folder, an agent's folder beside it, and a folder nobody named."""
    home = tmp_path / "home"
    (home / "docs").mkdir(parents=True)
    (home / "docs" / "plan.txt").write_text("The plan.", encoding="utf-8")
    (home / ".keys").mkdir()
    (home / ".keys" / "note.txt").write_text("hidden", encoding="utf-8")
    (home / "docs" / "passwords.txt").write_text("named as a secret", encoding="utf-8")
    (home / "docs" / "empty.txt").write_text("", encoding="utf-8")
    work = tmp_path / "work" / "agent"
    work.mkdir(parents=True)
    (work / "report.md").write_text("# Report", encoding="utf-8")
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "x.txt").write_text("not his to send", encoding="utf-8")
    (data / "agents").mkdir()
    (data / "agents" / "builder.md").write_text(
        f'---\nname: builder\ntitle: "Builds"\ncli: claude\nrunner: runner-laptop\ncwd: {__import__("json").dumps(str(work))}\n---\nBuilds.\n',
        encoding="utf-8")
    (data / "agents" / "afar.md").write_text(
        f'---\nname: afar\ntitle: "Elsewhere"\ncli: claude\nrunner: runner-home\ncwd: {__import__("json").dumps(str(other))}\n---\nAfar.\n',
        encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: home)
    return {"home": home, "work": work, "other": other, "data": data}


def test_a_runner_sends_only_a_file_its_own_rules_let_it_send(machine, monkeypatch):
    home, work, other = machine["home"], machine["work"], machine["other"]
    ok = lambda p: bring.check(str(p), "runner-laptop")
    assert ok(home / "docs" / "plan.txt") == ((home / "docs" / "plan.txt").resolve(), "")
    assert ok(work / "report.md")[0] == (work / "report.md").resolve()          # the folder of an agent of this machine
    # what is never sent, each with its reason in plain words
    assert "outside the folders laptop sends files from" in ok(other / "x.txt")[1]      # an agent of another machine's folder
    assert "hidden folders" in ok(home / ".keys" / "note.txt")[1]
    assert "may hold a secret" in ok(home / "docs" / "passwords.txt")[1]
    assert ok(home / "docs" / "absent.txt") == (None, "there is no such file on laptop")
    assert ok(home / "docs") == (None, "that is a folder on laptop, not a file")
    assert ok(home / "docs" / "empty.txt") == (None, "the file is empty")
    assert ok("docs/plan.txt")[1] == "that is not a full path on laptop" and ok("")[1] == "no file was named"
    assert ok("D:\\work\\plan.txt" if os.name != "nt" else "/work/plan.txt")[0] is None     # the other kind of machine's path
    with monkeypatch.context() as m:
        m.setattr(bring, "UP_TO", 4)
        assert "larger than" in ok(home / "docs" / "plan.txt")[1]
    # the setting: home only, or never
    written = [1_800_000_000.0]

    def said(word):
        """The machine's settings file says this now. Its time moves each time: the file is read again when its
        time has changed, and two writes in one tick of the clock carry the same time."""
        f = machine["data"] / "settings.json"
        f.write_text(__import__("json").dumps({"files_from": word}), encoding="utf-8")
        written[0] += 10
        os.utime(f, (written[0], written[0]))
    said("home")
    assert ok(home / "docs" / "plan.txt")[1] == "" and "its home folder only" in ok(work / "report.md")[1]
    said("never")
    assert "says never" in ok(home / "docs" / "plan.txt")[1] and bring.roots("runner-laptop") == []
    # a word the code does not know sends nothing
    said("everything")
    assert settings.files_from() == "never"
    assert settings.parse("files_from", " Work ") == "work"
    with pytest.raises(ValueError):
        settings.parse("files_from", "all")


@pytest.mark.skipif(sys.platform == "win32", reason="making a link needs a right a test user on Windows may not have")
def test_a_link_out_of_the_folders_is_followed_before_the_rule_is_read(machine):
    home, other = machine["home"], machine["other"]
    (home / "docs" / "innocent.txt").symlink_to(other / "x.txt")
    (home / "docs" / "to-keys").symlink_to(home / ".keys")
    assert "outside the folders" in bring.check(str(home / "docs" / "innocent.txt"), "runner-laptop")[1]
    assert "hidden folders" in bring.check(str(home / "docs" / "to-keys" / "note.txt"), "runner-laptop")[1]


def test_a_card_of_this_machine_opens_its_folder_and_one_of_another_does_not(machine):
    other = machine["other"]

    class Console:
        def call(self, method, path, data=None, timeout=30):
            assert (method, path) == ("GET", "/api/subjects")
            return {"subjects": [{"name": "here", "runner": "runner-laptop", "folder": str(other)},
                                 {"name": "afar", "runner": "runner-home", "folder": str(machine["work"].parent)}]}
    assert bring.check(str(other / "x.txt"), "runner-laptop", Console())[0] == (other / "x.txt").resolve()
    assert other.resolve() in bring.roots("runner-laptop", Console())
    assert machine["work"].parent.resolve() not in bring.roots("runner-laptop", Console())
    # a card that names a whole drive or the top of the file system opens nothing
    class Wide(Console):
        def call(self, method, path, data=None, timeout=30):
            return {"subjects": [{"name": "wide", "runner": "runner-laptop", "folder": Path(str(other)).anchor}]}
    assert Path(Path(str(other)).anchor) not in bring.roots("runner-laptop", Wide())


def test_the_rule_for_what_is_never_served_is_written_once():
    from sutradhar_console import files
    assert files.SECRET is served.SECRET
    assert served.refused(["work", "plan.pdf"]) == ""
    assert served.refused(["work", ".git", "config"]) == served.HIDDEN
    assert served.refused(["work", "api-token.txt"]) == served.NAMED_SECRET
    # a kind of file that holds a key is refused with anything after its extension too (a review of 0.9.97: a copy of
    # a private key, `server.pem.bak`, was served because the extension had to end the name)
    # (and the first fix let a letter, a digit or a space after it through: `server.pem1`, `KEYS.md.bak`)
    for name in ("server.pem", "server.pem.bak", "site.key.old", "wg0.conf", "wg0.conf~", "wg0.conf.bak", "shadow", "shadow.bak",
                 "shadow-", "store.p12_old", "vault.kdbx.1", "home.ovpn.txt", "prod.env.local", "x.env", "id_ecdsa", "KEYS.md",
                 "server.pem1", "server.pemold", "server.pem - Copy", "wg0.conf1", "shadow1", "KEYS.md.bak", "x.env1",
                 "report.keynote", "shadows.png", "tokenizer.py"):
        assert served.refused(["work", name]) == served.NAMED_SECRET, name
    # and what merely looks near is not: refusing costs a rename, but a rule that refuses everything is switched off
    for name in ("plan.pdf", "keyboard.md", "environment.md", "monkey.txt", "site.conf", "pemberton.txt", "keys-of-the-city.md"):
        assert served.refused(["work", name]) == "", name
