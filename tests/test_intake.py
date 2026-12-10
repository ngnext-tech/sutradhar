# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for intake: binding a short reply and splitting a run-on message. No database, no model."""
from sutradhar_agent import intake

TWO = [{"id": "T-0101", "title": "Post the reply", "next_step": "Say yes to post it"},
       {"id": "T-0102", "title": "Fix the form", "next_step": "Yes or no to the fix"}]
ONE = TWO[:1]


def test_a_short_reply_is_bound_by_rule_or_not_at_all():
    assert intake.resolve("yes", ONE) == ("bind", ["T-0101"])                 # one thing pending: it is that
    assert intake.resolve("yes", TWO) == ("which", [])                        # two pending: nothing is guessed
    assert intake.resolve("post all", TWO) == ("bind", ["T-0101", "T-0102"])  # "all" means all
    assert intake.resolve("2", TWO) == ("bind", ["T-0102"]) and intake.resolve("1 and 2", TWO)[1] == ["T-0101", "T-0102"]
    assert intake.resolve("yes T-0102", TWO) == ("bind", ["T-0102"])
    assert intake.resolve("yes to T-0999", ONE) == ("which", [])              # names something not pending here
    assert intake.resolve("3", TWO) == ("which", []) and intake.resolve("2", ONE) == ("which", [])
    assert intake.resolve("yes", []) == ("none", [])
    text = intake.which_text(TWO)
    assert "1. T-0101: Say yes to post it" in text and "2. T-0102" in text and "nothing was assumed" in text
    assert intake.bound_text("  yes ", ONE) == 'Your reply "yes" was recorded as your answer on: T-0101 (Post the reply).'


def test_what_counts_as_a_short_reply():
    for t in ("yes", "Post all", "ok do it", "no skip", "2", "T-0102 yes", "go ahead"):
        assert intake.is_short_reply(t), t
    for t in ("?", "", "what happened to the brief", "yes please go ahead with the first one and also check the server"):
        assert not intake.is_short_reply(t), t


def test_a_bare_approval_is_read_with_a_phones_apostrophe():
    for t in ("approved", "It's approved", "It\u2019s approved", "yes, approved!", "ok approved it"):
        assert intake.is_bare_approval(t), t
    for t in ("approved the plan, now deploy it", "not approved", "is it approved"):
        assert not intake.is_bare_approval(t), t


def test_a_split_is_trusted_only_where_it_is_his_own_words():
    msg = "Post the launch article on LinkedIn today, also check why Bing is not showing us well and put that in my todo"
    assert intake.needs_split(msg) and not intake.needs_split("yes") and not intake.needs_split("fix the contact form on the site")
    raw = ('Sure. [{"words": "Post the launch article on LinkedIn today", "title": "Post the launch article", "done_means": "It is posted", "lane": "social"},'
           ' {"words": "check why Bing  is not showing us well", "title": "Find why Bing hides us", "done_means": "The reason is found", "lane": "Web!"},'
           ' {"words": "remind me about the tax filing", "title": "made up", "done_means": "x", "lane": "finance"},'
           ' {"words": "Post the launch article on LinkedIn", "title": "the same again", "done_means": "x", "lane": "social"}]')
    asks, leftover = intake.read_split(raw, msg)
    assert [a["words"] for a in asks] == ["Post the launch article on LinkedIn today", "check why Bing is not showing us well"]
    assert asks[1]["lane"] == "web" and leftover == "put in my todo"         # the last clause is shown, not lost
    text = intake.listing(asks, ["T-0201", "T-0202"], leftover)
    assert "1. T-0201: Post the launch article" in text and 'your words: "check why Bing is not showing us well"' in text
    assert 'Not placed in any ticket' in text and '"put in my todo"' in text
    assert intake.read_split("no json here", msg) == ([], "")                 # nothing to trust: the agent gets it whole
    whole = intake.read_split('[{"words": "' + msg + '", "title": "t"}]', msg)
    assert len(whole[0]) == 1 and whole[1] == ""
    assert "copied exactly" in intake.split_prompt(msg) and msg in intake.split_prompt(msg)


def test_the_folders_a_message_names_are_read_as_written():
    win, lin = "D:" + chr(92) + "projects" + chr(92) + "reader", "/home/me/projects/site"
    assert intake.named_folders(f"T-0042 in {win}") == [win]
    assert intake.named_folders(f"do it in {lin}, not in ~/old/place.") == [lin, "~/old/place"]
    spaced = "D:" + chr(92) + "House Drawings"
    assert intake.named_folders(f'the drawings are in "{spaced}" and in `{lin}`') == [spaced, lin]
    # not paths: a choice written with a slash, a web address, a date, a fraction
    assert intake.named_folders("yes and/or no, see https://example.com/a/b on 5/12, about 1/2 of it") == []


def test_folders_come_only_from_past_sessions_and_the_model_may_pick_only_from_them():
    hits = [{"folder": "/home/me/site", "session": "s1", "at": "2026-11-02 10:00", "title": "Fix the form", "tool": "claude"},
            {"folder": "/home/me/site", "session": "s2", "at": "2026-12-01 09:00", "title": "New landing page", "tool": "codex"},
            {"folder": "/home/me/site", "session": "s2", "at": "2026-12-01 09:05", "title": "New landing page", "tool": "codex"},
            {"folder": "/home/me/router", "session": "s3", "at": "2026-12-04 08:00", "title": "Router rules", "tool": "codex"},
            {"folder": "/home/me", "session": "s4", "at": "2026-12-05 08:00", "title": "A job of the agent", "tool": "claude"},
            {"folder": "/gone/away", "session": "s5", "at": "2026-12-05 08:00", "title": "x", "tool": "claude"},
            {"folder": "", "session": "s6", "at": "", "title": "", "tool": "claude"}]
    here = lambda p: p if p in ("/home/me/site", "/home/me/router", "/home/me") else ""
    cands = intake.folder_candidates(hits, here, home="/home/me/")
    assert [(c["folder"], c["sessions"]) for c in cands] == [("/home/me/site", 2), ("/home/me/router", 1)]   # the agent's own folder and a folder that is not here are left out
    assert cands[0]["last"] == "2026-12-01 09:05" and cands[0]["titles"] == ["Fix the form", "New landing page"]
    text = intake.folder_prompt("Put the new price on the landing page", cands)
    assert "1. /home/me/site (2 past session(s) matched, the last on 2026-12-01: Fix the form; New landing page)" in text
    assert "2. /home/me/router" in text and "0 is a good answer" in text
    ok = '{"folder": 1, "why": "the landing page lives in the site project"}'
    assert intake.read_folder_choice(ok, cands) == ("/home/me/site", "the landing page lives in the site project")
    for bad in ('{"folder": 0, "why": "a general question"}', '{"folder": 3}', '{"folder": "/etc"}', "the site folder", "", '{"folder": -1}'):
        assert intake.read_folder_choice(bad, cands) == ("", ""), bad
    assert intake.folder_candidates([], here) == []


def test_the_listing_says_where_an_ask_starts_when_it_is_not_the_agents_own_folder():
    asks = [{"title": "Fix the form", "words": "fix the form on the site", "folder": "/home/me/site"},
            {"title": "Say what T-0044 was", "words": "tell me what was 0044", "folder": ""}]
    text = intake.listing(asks, ["T-0301", "T-0302"], "")
    assert "1. T-0301: Fix the form" in text and "   starts in: `/home/me/site`" in text and text.count("starts in:") == 1
    assert "If a folder is wrong, send the ticket number and the right folder." in text
    assert "folder is wrong" not in intake.listing([{"title": "a", "words": "b c"}, {"title": "d", "words": "e f"}], ["T-1", "T-2"], "")
