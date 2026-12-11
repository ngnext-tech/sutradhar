# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for what stands behind "done". No database, no network."""
import subprocess

from sutradhar_console import proof

UP = lambda url: (True, "answered 200")
DOWN = lambda url: (False, "answered 404")
EXISTS = lambda t: t == "T-0001"


def test_evidence_is_checked_by_rule_where_it_can_be(tmp_path):
    made = tmp_path / "report.md"
    made.write_text("x", encoding="utf-8")
    here = str(made).replace("\\", "/")
    j = proof.judge(["The page is live: https://example.org/contact returns the form", "I read the log and it says ok"], EXISTS, UP)
    assert j["confirmed"] == ["https://example.org/contact: answered 200"] and j["failed"] == []
    assert j["unchecked"] == ["I read the log and it says ok"]                 # a sentence cannot be checked by rule
    j = proof.judge(["Live at https://example.org/gone."], EXISTS, DOWN)
    assert j["failed"] == ["https://example.org/gone.: answered 404"] and "does not hold" in proof.refusal(j)
    assert proof.judge(["see T-0001 and T-9999"], EXISTS, UP)["failed"] == ["T-9999: no such ticket"]
    note = proof.closing_note(proof.judge(["https://example.org/a", "trust me"], EXISTS, UP))
    assert note.startswith("Checked at closing.") and "confirmed by a check made now" in note.lower() and "closer's word" in note
    assert proof.closing_note({"confirmed": [], "failed": [], "unchecked": []}) == ""
    # A path that is not on this machine may be on another: neither confirmed nor failed.
    assert proof.judge(["the log /var/log/no-such-file-anywhere.log on the other server says ok"], EXISTS, UP)["failed"] == []


def test_a_commit_named_beside_its_repository_must_be_in_it(tmp_path, monkeypatch):
    import os, pytest
    if os.name == "nt":
        pytest.skip("paths in evidence are those of the server")
    repo = tmp_path / "home" / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(proof, "PATH", proof.re.compile(r"(/\S*repo)\b"))
    monkeypatch.setattr(proof, "commit_exists", lambda r, sha: sha == "abc1234")
    where = str(repo).replace("\\", "/")
    good = proof.check_entry(f"fixed in {where} commit abc1234", EXISTS, UP)
    bad = proof.check_entry(f"fixed in {where} commit fffffff", EXISTS, UP)
    assert ("commit abc1234", "ok", "is in that repository") in good
    assert ("commit fffffff", "failed", "is not in that repository") in bad


def test_what_counts_as_outbound():
    for t in ("Yes to post this reply on X?", "Review and send the 4 first emails", "Approve the newsletter", "Reply to the publisher"):
        assert proof.is_outbound(t), t
    for t in ("Say yes to read the shutdown records", "Decide the backup schedule", "Pick restore or retire for the old site"):
        assert not proof.is_outbound(t), t
    assert proof.MARK in proof.REVIEW_CLOSING and proof.MARK in proof.REVIEW_OUTBOUND
    assert "{tid}" in proof.REVIEW_CLOSING and "Do not rewrite the draft" in proof.REVIEW_OUTBOUND


def test_an_address_that_wants_another_method_answers(monkeypatch):
    """0.9.84: closing a ticket on "an empty POST to the form's address answers 400" was refused, because the check
    fetches with GET and the address said 405. A 405 means the address is there and takes another method."""
    import io
    import urllib.error
    import urllib.request

    def said(code):
        def urlopen(req, timeout=0):
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b""))
        return urlopen
    monkeypatch.setattr(urllib.request, "urlopen", said(405))
    ok, why = proof.url_answers("https://form.example/api/contact")
    assert ok and why == "answers, takes another method (405 to a GET)"
    monkeypatch.setattr(urllib.request, "urlopen", said(404))
    assert proof.url_answers("https://form.example/api/contact") == (False, "answered 404")
