# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the work a finished ticket shows, and for what is said of versions. No database, no network."""
import datetime as dt
import os
import shutil
import subprocess

import pytest

from sutradhar_agent.notes import take_notes
from sutradhar_console import commits, files, proof, results, versions

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the paths are those of the server")
NONE = lambda t: False


@pytest.fixture
def made(tmp_path, monkeypatch):
    """A home folder with a client's folder whose name holds a space, and a folder that is the first word of it."""
    monkeypatch.setattr(files, "home", lambda: tmp_path)
    work = tmp_path / "Client Work" / "brochure v4"
    work.mkdir(parents=True)
    (tmp_path / "Client").mkdir()
    for name in ("ivory.pdf", "royal.pdf", "plan.png", "run.log"):
        (work / name).write_bytes(b"x" * 2048)
    return tmp_path, work


def test_a_path_with_spaces_is_read_whole_and_a_part_of_it_is_never_taken_for_it(made):
    """16 Dec 2026: three finished brochures stood in a folder with a space in its name. The closing check cut each path
    at the space, found the folder before it, and wrote "is there" three times; no file had been looked at."""
    home, work = made
    pdf = f"{work}/ivory.pdf"
    assert results.paths_in(pdf) == [pdf]
    assert results.paths_in(f"Made {pdf} and {work}/royal.pdf, both read.") == [pdf, f"{work}/royal.pdf"]
    assert results.paths_in(f"see ({work}/plan.png).") == [f"{work}/plan.png"]
    gone = f"{work}/purple.pdf"
    assert results.paths_in(gone) == []                                # not the folder "Client", which is there
    assert results.paths_in(f"{home}/Client Work Two Parts/a.pdf") == []
    ok = proof.check_entry(pdf, NONE)
    assert ok == [(pdf, "ok", "is there")] and proof.check_entry(gone, NONE) == []
    note = proof.closing_note(proof.judge([pdf], NONE))
    assert note == f"Checked at closing. Confirmed by a check made now: {pdf}: is there."       # as written, capitals too
    assert proof.judge([gone], NONE)["unchecked"] == [gone]            # so a fresh reader is asked to look
    # nor a folder for a file whose own name holds the space (a review of 1.0.7)
    assert results.paths_in(f"{home}/Client final.pdf") == [] and proof.judge([f"{home}/Client final.pdf"], NONE)["confirmed"] == []
    assert results.paths_in(f"made {home}/Client final v2.pdf today") == []
    (home / "Client final.pdf").write_bytes(b"x")
    assert results.paths_in(f"made {home}/Client final.pdf today") == [f"{home}/Client final.pdf"]
    assert results.paths_in(f"{work}/plan.png beside old.png") == [f"{work}/plan.png"]
    # a path in a sentence still ends where the sentence goes on
    assert results.paths_in(f"{home}/Client at commit 0123abc") == [f"{home}/Client"]


def test_the_files_of_finished_work_are_those_made_to_be_looked_at(made, monkeypatch):
    home, work = made
    monkeypatch.setattr(results, "can_draw", lambda: True)
    got = results.of_ticket([f"{work}/run.log", f"{work}/ivory.pdf", f"{work}/plan.png", f"{work}/ivory.pdf"])
    assert [(c["name"], c["kind"], c["size"]) for c in got] == [("ivory.pdf", "PDF", "2.0 KB"), ("plan.png", "Picture", "2.0 KB")]
    assert got[0]["picture"].startswith("/file/preview?path=") and got[1]["picture"].startswith("/file?path=")
    os.utime(work / "ivory.pdf", (1, 1))                               # made anew: another address, so no old picture is shown
    assert results.card(f"{work}/ivory.pdf")["picture"] != got[0]["picture"]
    monkeypatch.setattr(results, "can_draw", lambda: False)
    assert results.card(f"{work}/ivory.pdf")["picture"] == ""          # no drawing program: the file, with its kind
    (home / ".keys").mkdir()
    (home / ".keys" / "a.pdf").write_bytes(b"x")
    assert results.card(f"{home}/.keys/a.pdf") is None                 # never what the console would not serve
    body = f"Ready in two colours.\n\n- Ivory: `{work}/ivory.pdf`\n\n**Details, for the record**\n- Plan: `{work}/plan.png`"
    assert [c["name"] for c in results.in_answer(body)] == ["ivory.pdf"]
    assert [c["name"] for c in results.in_answer(f"Looked.\n\nDetails, for the record\n- `{work}/plan.png`")] == ["plan.png"]
    assert results.in_answer("Nothing was made. `~/nothing-here.pdf`") == []


def test_what_became_of_a_ticket_is_said_in_words():
    paths = ["/home/x/My Work/a.pdf"]
    plain = "PLAIN: the new brochure is ready in three colours. He sends it. TECHNICAL, checked today: 8 pages each."
    assert results.words(paths, "Three files built", [plain]) == "The new brochure is ready in three colours. He sends it."
    assert results.words(paths, "Three files built", []) == "Three files built"
    assert results.words(["It runs on both machines"], "", []) == "It runs on both machines"
    assert results.words(["owner said it is done, 2026-12-16: Closed as done, with no words added."], "", []) == ""
    assert results.words(paths, "", []) == ""
    long = "One thing was done here and it took a while to say so in full. " * 8
    assert len(results.short(long)) <= 260 and results.short(long).endswith(".")
    assert results.pages_of(["https://a.example/x/script.js", "Live: https://a.example/.", "https://b.example/"]) == [
        {"href": "https://a.example/", "name": "a.example"}, {"href": "https://b.example/", "name": "b.example"}]


def test_a_pdf_is_drawn_once_and_kept_out_of_reach(made, monkeypatch):
    if not shutil.which("pdftoppm"):
        pytest.skip("needs pdftoppm")
    home, work = made
    with pytest.raises(ValueError, match="could not be drawn"):
        results.preview(f"{work}/ivory.pdf")                           # two kilobytes of x
    with pytest.raises(ValueError):
        results.preview(f"{work}/plan.png")
    (work / "real.pdf").write_bytes(
        b"%PDF-1.1\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 300]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")
    out = results.preview(f"{work}/real.pdf")
    assert out.read_bytes()[:3] == b"\xff\xd8\xff" and results.preview(f"{work}/real.pdf") == out
    with pytest.raises(ValueError):
        files.allowed(str(out))


def test_the_history_is_read_from_the_repository_itself(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*a):
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", *a],
                       check=True, capture_output=True)

    def commit(version, message, n):
        (repo / "VERSION").write_text(version + "\n")
        (repo / "f").write_text(str(n))
        git("add", "-A")
        git("commit", "-q", "-m", message)

    git("init", "-q")
    commit("1.0.1", "1.0.1: the first\n\nWhat it brought, over\ntwo lines.\n\nCo-Authored-By: A <a@example.org>", 1)
    commit("1.0.1", "1.0.1: from its review", 2)
    commit("1.0.2", "1.0.2: the second", 3)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    monkeypatch.setattr(commits, "REPO", repo)
    monkeypatch.setattr(versions.about, "commit", lambda: head)
    monkeypatch.setattr(versions, "_kept", {})
    two, one = versions.history()
    assert (two["version"], two["title"], two["about"], two["head"]) == ("1.0.2", "The second", [], head)
    assert (one["version"], one["title"], one["about"]) == ("1.0.1", "The first", ["What it brought, over two lines."])
    assert one["day"] == one["commits"][-1]["day"]                     # the day of the commit that wrote the number, as its title is
    assert [k["title"] for k in one["commits"]] == ["1.0.1: from its review", "1.0.1: the first"]
    monkeypatch.setattr(versions.about, "commit", lambda: "")
    assert versions.history() == []                                    # not a checkout: nothing is said


def test_a_machine_is_on_a_version_only_by_its_own_word():
    at = dt.datetime(2026, 12, 16, 4, 7, tzinfo=dt.timezone.utc)
    said = "{} started again after the switch: Sutradhar 1.0.6, NG-NeXT Tech Private Limited, commit " + "a" * 40 + "; the commit the switch moved to."
    notes = [{"writer": "runner-a", "at": at, "text": said.format("runner-a")},
             {"writer": "helper", "at": at, "text": said.format("runner-b")}]                # an agent says it for a machine
    assert versions.arrivals(notes) == {"a" * 40: [{"runner": "runner-a", "at": at}]}
    me = {"name": "server", "version": "1.0.7", "commit": "a" * 40, "heard": at}
    on = {"name": "laptop", "version": "1.0.7", "commit": "a" * 40, "heard": at}
    assert versions.verdict([me, on]) == (True, "Every machine reports 1.0.7, the same commit.")
    assert versions.verdict([me, {**on, "commit": ""}]) == (True, "Every machine reports 1.0.7; laptop did not say from which commit.")
    ok, why = versions.verdict([me, {**on, "version": "1.0.6", "commit": "b" * 40}])
    assert not ok and "laptop runs 1.0.6" in why
    ok, why = versions.verdict([me, {**on, "commit": "b" * 40}])
    assert not ok and "another commit" in why
    ok, why = versions.verdict([me, {**on, "heard": None}])                                  # silence is never agreement
    assert not ok and why == "Not known for laptop: no report since the console last started."


def test_the_private_notes_are_one_rule_in_one_place():
    from sutradhar_agent import runner
    assert runner.take_notes is take_notes
    assert take_notes("Done.\n\n<thread-notes>\nPurpose: x\n</thread-notes>") == ("Done.", "Purpose: x")
