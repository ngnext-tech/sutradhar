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
