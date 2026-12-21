# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Which model, at which effort, does a piece of work (docs/ROUTING.md)."""
import dataclasses
import datetime as dt
import json
import os

import pytest

os.environ["NG_NEXT_SUTRADHAR_OFFERED"] = "none"


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    from sutradhar_agent import settings
    settings._cache.update(file=None, mtime=None, data={})
    return tmp_path


def test_the_work_decides_the_tier_and_the_cheapest_fit_runs_it(data):
    from sutradhar_agent import routing
    assert routing.tier_for("codereview", lines=12)[0] == 1
    assert routing.tier_for("codereview", lines=300)[0] == 2
    assert routing.tier_for("codereview", lines=3, paths=["sutradhar_agent/gate.py"])[0] == 3      # a gate: hard at any size
    assert routing.tier_for("codereview", lines=3, paths=["db/migrations/0020_x.sql"])[0] == 3
    assert routing.tier_for("talk", answer_only=True)[0] == 1 and routing.tier_for("talk")[0] == 2
    assert routing.tier_for("routine")[0] == 1 and routing.tier_for("call", chief=True)[0] == 3
    # inside a tier, the catalog's own order, the model its makers name for the work first
    assert routing.pick("claude", 0)["model"] == "haiku" and routing.pick("claude", 2)["model"] == "sonnet"
    assert routing.pick("codex", 1)["model"] == "gpt-6.1-terra" and routing.pick("codex", 3)["model"] == "gpt-6.3-astra"
    assert routing.pick("claude", 3, work="release_review")["model"] == "fable"
    # a model that cannot run here is passed over for the next
    assert routing.pick("claude", 2, can_run=lambda c, m: m != "sonnet")["model"] == "opus"


def test_retired_never_and_the_owners_never_list_are_not_picked(data):
    from sutradhar_agent import routing, settings
    codex = lambda tier: [r["model"] for r in routing.candidates("codex", tier, "", dt.date(2027, 1, 1))]
    assert "gpt-6-astra" not in sum((codex(t) for t in range(4)), [])           # marked never: the dearest of all
    assert "gpt-5.6-sol" not in sum((codex(t) for t in range(4)), [])           # retired on 23 Dec 2026
    settings.change("model_never", "sonnet")
    assert routing.pick("claude", 2)["model"] == "opus"
    with pytest.raises(ValueError):
        settings.change("model_never", "not a model!")


def test_effort_follows_the_tier_and_rises_only_on_evidence(data):
    from sutradhar_agent import routing
    sonnet, grok = routing.row_of("claude", "sonnet"), routing.row_of("grok", "grok-4.7")
    assert routing.effort_for(0, sonnet) == "low" and routing.effort_for(2, sonnet) == "medium"
    assert routing.effort_for(2, sonnet, raise_by=1) == "high"
    assert routing.effort_for(1, sonnet, raise_by=5) == "high"                  # capped at high below tier 3
    assert routing.effort_for(3, sonnet, raise_by=5) == "xhigh"                 # never max unless the owner names it
    assert routing.effort_for(3, grok, raise_by=9) == "xhigh"


def test_a_review_is_never_read_above_high_and_his_rule_for_reviews_is_a_ceiling(data):
    """A later pass of a tier 3 review rose to xhigh, which uses about twice the window of high. And a rule of the
    owner's for reviews was never read, since a review does not pass through route_job."""
    from sutradhar_agent import routing
    sonnet = routing.row_of("claude", "sonnet")
    assert routing.effort_for(3, sonnet, raise_by=1) == "xhigh"                 # other hard work still rises
    assert routing.review_effort(3, sonnet, raise_by=1) == ("high", "")         # a review's later pass does not
    assert routing.review_effort(3, sonnet, raise_by=9) == ("high", "")
    assert routing.review_effort(1, sonnet) == ("low", "") and routing.review_effort(2, sonnet) == ("medium", "")
    rules = data / "routing-rules.json"
    write = lambda *rows: rules.write_text(json.dumps(list(rows)), encoding="utf-8")
    words = "reviews do not need more than medium"
    write({"scope": {"kind": "codereview"}, "use": {"effort": "medium"}, "owner_words": words})
    got, why = routing.review_effort(3, sonnet, raise_by=1, agent="reviewer", ticket="T-0001")
    assert got == "medium" and "no higher than medium" in why and words in why, (got, why)
    # a ceiling only lowers: a small review stays at low, and nothing is said about the rule
    assert routing.review_effort(1, sonnet, agent="reviewer") == ("low", "")
    assert routing.review_effort(2, sonnet, agent="reviewer") == ("medium", "")
    # a rule cannot lift a review above high, whatever it names
    for named in ("xhigh", "max"):
        write({"scope": {"kind": "codereview"}, "use": {"effort": named}, "owner_words": words})
        assert routing.review_effort(3, sonnet, raise_by=1, agent="reviewer") == ("high", ""), named
    # his rule at high is the same as the built-in stop
    write({"scope": {"kind": "codereview"}, "use": {"effort": "high"}, "owner_words": words})
    assert routing.review_effort(3, sonnet, raise_by=1, agent="reviewer") == ("high", "")
    # not applied: a rule without his words, one for other work, one for another agent or ticket, one that has ended,
    # and a word that is not an effort
    for row in ({"scope": {"kind": "codereview"}, "use": {"effort": "low"}},
                {"scope": {"kind": "talk"}, "use": {"effort": "low"}, "owner_words": words},
                {"scope": {"kind": "codereview", "agent": "someone-else"}, "use": {"effort": "low"}, "owner_words": words},
                {"scope": {"kind": "codereview", "ticket": "T-0002"}, "use": {"effort": "low"}, "owner_words": words},
                {"scope": {"kind": "codereview", "until": "2020-01-01"}, "use": {"effort": "low"}, "owner_words": words},
                {"scope": {"kind": "codereview"}, "use": {"effort": "lowest"}, "owner_words": words}):
        write(row)
        assert routing.review_effort(3, sonnet, raise_by=1, agent="reviewer", ticket="T-0001") == ("high", ""), row
    # a rule with no kind covers every kind of work, reviews too; one scoped to this ticket covers its review
    write({"scope": {"ticket": "T-0001"}, "use": {"effort": "low"}, "owner_words": words})
    assert routing.review_effort(3, sonnet, raise_by=1, agent="reviewer", ticket="T-0001")[0] == "low"
    # a model that does not offer the ceiling gets the nearest effort below it
    assert routing.review_effort(3, {**sonnet, "efforts": ["low", "high"]}, agent="reviewer", ticket="T-0001")[0] == "low"
    write({"scope": {"kind": "codereview"}, "use": {"effort": "medium"}, "owner_words": words})
    assert routing.review_effort(3, {**sonnet, "efforts": ["low", "high"]}, agent="reviewer")[0] == "low"


def test_the_owners_word_comes_first_and_a_rule_needs_his_words(data):
    from sutradhar_agent import profiles, routing, runner
    pr = profiles.Profile(name="helper", cli="claude")
    job = {"kind": "talk", "agent": "helper", "created_by": "owner", "attempts": 1}
    # 1. his explicit choice in the message
    got, why = runner.route_job(job, dataclasses.replace(pr, model="opus"), {"model": "opus", "effort": "high"})
    assert (got.model, got.effort) == ("opus", "high") and "model chosen by you; effort chosen by you" in why
    # 2. a routing rule written from his words; one without them is not applied
    rules = [{"scope": {"agent": "helper"}, "use": {"model": "sonnet", "effort": "low"}},
             {"scope": {"agent": "helper", "until": "2099-01-01"}, "use": {"model": "opus", "effort": "medium"},
              "owner_words": "keep helper on Opus this month"}]
    (data / "routing-rules.json").write_text(json.dumps(rules), encoding="utf-8")
    got, why = runner.route_job(job, pr, {})
    assert (got.model, got.effort) == ("opus", "medium") and "keep helper on Opus" in why
    (data / "routing-rules.json").unlink()
    # 3. a model his profile names stands, at the tier's effort
    got, why = runner.route_job(job, dataclasses.replace(pr, model="fable"), {})
    assert (got.model, got.effort) == ("fable", "medium") and "profile names" in why
    # 4. otherwise the picker
    got, why = runner.route_job(job, pr, {})
    assert (got.model, got.effort) == ("sonnet", "medium") and "the claude model its makers name for code work" in why
    # a retry is harder than it looked: one step more effort
    got, _ = runner.route_job({**job, "attempts": 2}, pr, {})
    assert got.effort == "high"


def test_the_faster_speed_only_when_he_waits_and_allows_it(data):
    from sutradhar_agent import profiles, runner, settings
    pr = profiles.Profile(name="helper", cli="grok")
    job = {"kind": "talk", "agent": "helper", "created_by": "owner", "attempts": 1}
    assert runner.route_job(job, pr, {})[0].model == "grok-4.7"
    settings.change("fast_when", "live")
    assert runner.route_job(job, pr, {})[0].model == "grok-4.7-build-fast"
    assert runner.route_job({**job, "kind": "routine"}, pr, {})[0].model != "grok-4.7-build-fast"


def test_each_tool_is_given_its_effort_in_its_own_words(data, monkeypatch, tmp_path):
    from sutradhar_agent import adapters, profiles
    seen = []
    monkeypatch.setattr(adapters, "run_process", lambda argv, prompt, cwd, env, timeout: seen.append(argv) or (1, "", "x"))
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    for cli in ("claude", "codex", "grok"):
        pr = profiles.Profile(name="a", cli=cli, model="m", effort="high")
        try:
            adapters.ADAPTERS[cli](pr, "hi", str(tmp_path), {}, 5)
        except Exception:
            pass
    claude, codex, grok = seen[0], seen[1], seen[2]
    assert claude[claude.index("--effort") + 1] == "high"
    assert 'model_reasoning_effort="high"' in codex
    assert grok[grok.index("--reasoning-effort") + 1] == "high"


def test_a_profile_may_name_its_effort(data):
    from sutradhar_agent import profiles
    (data / "agents").mkdir()
    (data / "agents" / "a.md").write_text('---\nname: a\ncli: codex\nmodel: "gpt-6.2-sol"\neffort: "low"\n---\nHi.\n', encoding="utf-8")
    assert (profiles.all_profiles()["a"].model, profiles.all_profiles()["a"].effort) == ("gpt-6.2-sol", "low")


def test_the_model_watch_reports_new_gone_and_retiring_models(data, monkeypatch):
    from sutradhar_agent import modelwatch, routing
    monkeypatch.setattr(routing, "offered_here", lambda max_age=0: {"codex": ["gpt-6.2-sol", "gpt-7-nova", "gpt-6.2-astra-fast"],
                                                                     "grok": ["grok-4.7"]})
    monkeypatch.setattr(modelwatch, "versions", lambda: {"codex": {"here": "0.165.0", "latest": "0.175.0"}})
    r = modelwatch.report(dt.date(2026, 12, 10))
    assert r["new"] == {"codex": ["gpt-7-nova"]}                         # a fast variant is not a new model
    assert "gpt-6.1-terra" in r["gone"]["codex"]                          # the catalog has it; this machine does not
    assert {s["model"] for s in r["retiring"]} == {"gpt-5.6-sol", "gpt-5.6-terra"}
    text = modelwatch.words(r)
    assert "latest 0.175.0: an update waits for the owner's word" in text and "gpt-7-nova" in text
    assert "learn.chatgpt.com/docs/models" in text


def test_a_change_to_the_tools_own_code_is_hard_at_any_size(data):
    from sutradhar_agent import routing
    for path in ("sutradhar_db/signing.py", "sutradhar_agent/review.py", "sutradhar_agent/gate.py", "db/migrations/0020.sql",
                 "sutradhar_console/app.py", "sutradhar_agent/runner.py", "sutradhar_agent/models.json", "tools/model-watch.py",
                 "sutradhar_agent/threads/grok.py", "sutradhar_memory/load.py", "deploy/install-console.sh"):
        assert routing.tier_for("codereview", lines=1, paths=[path])[0] == 3, path
    for path in ("sutradhar_console/templates/talk.html", "sutradhar_console/static/app.css", "sutradhar_console/static/app.js",
                 "docs/ROUTING.md"):
        assert routing.tier_for("codereview", lines=3, paths=[path])[0] == 1, path
    assert routing.tier_for("codereview", lines=3, paths=["src/payments/refund.go"])[0] == 3      # another repository too
    # found by the product's review of 0.9.80: the word anywhere in a name, not only at its start
    for path in ("src/api_keys.go", "internal/store_secrets.py", "web/apikeys.ts", "lib/billing-v2/run.rb",
                 "Credentials.java", "cfg/SECRETS"):
        assert routing.tier_for("codereview", lines=3, paths=[path])[0] == 3, path
    for path in ("src/storeSecrets.py", "src/billingInfo.ts", "pkg/paymentService.go", "internal/SecretManager.py",
                 "src/UserCredentials.java", "src/apiKey.ts", "tools/format_readme.py", "bin/hello.sh", "deploy/notes.sh"):
        assert routing.tier_for("codereview", lines=3, paths=[path])[0] == 3, path
    for path in ("src/payload.py", "src/display.go", "src/keyboard.ts", "src/monkeys.py", "src/KeyboardLayout.tsx", "src/payloadParser.py"):
        assert routing.tier_for("codereview", lines=3, paths=[path])[0] == 1, path
    # found by the review after 0.9.80 shipped: names are split into words, an acronym before a word included,
    # and a word that only looks sensitive because two words were glued (PayLoad) is not
    for path in ("src/ISecretStore.java", "src/DBCredentials.go", "src/AWSSecrets.py", "src/getHTTPSSecret.py",
                 "src/HTTPSCredentials.java", "pkg/JWTKeys.go", "src/IBillingService.java", "src/XMLSecrets.go",
                 "src/billing2/run.go", "src/DisplayPay.ts"):
        assert routing.tier_for("codereview", lines=3, paths=[path])[0] == 3, path
    for path in ("ui/PayLoad.ts", "src/payLoad.ts", "src/HotKey.ts", "src/KeyWords.py", "src/secretary.py", "src/keyring_ui.py"):
        assert routing.tier_for("codereview", lines=3, paths=[path])[0] == 1, path


def test_his_model_for_a_message_keeps_its_tool(data):
    """Found by the review of 0.9.81: Opus chosen beside Send, and a rule moving the agent to grok, started grok with
    `-m opus`. His model keeps its own tool; no tool is started with another tool's model."""
    import dataclasses
    from sutradhar_agent import profiles, runner
    (data / "routing-rules.json").write_text(json.dumps([{"scope": {"agent": "helper", "kind": "talk"}, "use": {"cli": "grok"},
                                                          "owner_words": "use grok when I talk to helper"}]), encoding="utf-8")
    try:
        pr = profiles.Profile(name="helper", cli="claude")
        job = {"kind": "talk", "agent": "helper", "created_by": "owner", "attempts": 1}
        got, why = runner.route_job(job, dataclasses.replace(pr, model="opus"), {"model": "opus"})
        assert (got.cli, got.model) == ("claude", "opus"), (got, why)
        got, _ = runner.route_job(job, pr, {})
        assert got.cli == "grok" and got.model != "opus"
        # a model of another tool given with sut call --model, or written in a profile, is not started either
        call = {"kind": "call", "agent": "helper", "created_by": "chief", "attempts": 1}
        for p in (dataclasses.replace(pr, model="grok-4.7"), dataclasses.replace(pr, model="grok-4.7-build-fast")):
            got, why = runner.route_job(call, p, {"model": p.model})
            assert got.cli == "claude" and not got.model.startswith("grok"), (got, why)
            got, why = runner.route_job(call, p, {})
            assert got.cli == "claude" and not got.model.startswith("grok"), (got, why)
        # ... and the profile's own model still stands when a call names another tool's model
        got, why = runner.route_job(call, dataclasses.replace(pr, model="opus"), {"model": "grok-4.7"})
        assert (got.cli, got.model) == ("claude", "opus") and "the model its profile names" in why, (got, why)
        # an ask split from his message (marked by a runner's intake) is his: his name on his choice
        ask = {"kind": "call", "agent": "helper", "created_by": "runner-t", "attempts": 1}
        _, why = runner.route_job(ask, dataclasses.replace(pr, model="opus"), {"model": "opus", "route_as": "talk"})
        assert "model chosen by you" in why
        _, why = runner.route_job({**ask, "created_by": "chief"}, dataclasses.replace(pr, model="opus"),
                                  {"model": "opus", "route_as": "talk"})
        assert "model chosen by chief" in why          # an agent cannot mark its own call as his
    finally:
        (data / "routing-rules.json").unlink()


def test_a_fast_model_belongs_to_its_own_tool(data):      # (an installation of its own: run alone, it had none until 1.3.5)
    """Found by the review of 0.9.81: a rule naming grok's fast model, with no tool, started claude with that name."""
    from sutradhar_agent import routing
    fast = next(r["fast_model"] for r in routing.catalog()["models"] if r.get("cli") == "grok" and r.get("fast_model"))
    assert routing.belongs_elsewhere("claude", fast) and not routing.belongs_elsewhere("grok", fast)


def test_sutradhars_own_small_jobs_use_the_catalogs_light_model(data, monkeypatch, tmp_path):
    from sutradhar_agent import adapters
    seen = []
    monkeypatch.setattr(adapters, "run_process", lambda argv, prompt, cwd, env, timeout: seen.append(argv) or (0, "{}", ""))
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    adapters.helper_text("claude", "split this", str(tmp_path), {}, 5)
    adapters.helper_text("codex", "split this", str(tmp_path), {}, 5)
    assert seen[0][seen[0].index("--model") + 1] == "haiku" and seen[0][seen[0].index("--effort") + 1] == "low"
    # Luna at the effort its makers give light work ("start Luna at High"), not one fixed for every model
    assert seen[1][seen[1].index("-m") + 1] == "gpt-6-luna" and 'model_reasoning_effort="high"' in seen[1]


def test_an_effort_chosen_alone_still_lets_the_picker_choose_the_model(data):
    from sutradhar_agent import profiles, runner
    got, why = runner.route_job({"kind": "call", "agent": "a", "created_by": "owner", "attempts": 1},
                                profiles.Profile(name="a", cli="claude"), {"effort": "high"})
    assert (got.model, got.effort) == ("sonnet", "high") and "effort chosen by you" in why and "its makers name for code work" in why


def test_a_rule_never_puts_one_tools_model_on_another(data):
    from sutradhar_agent import profiles, runner
    (data / "routing-rules.json").write_text(json.dumps([{"scope": {"agent": "helper"}, "use": {"cli": "codex", "model": "opus"},
                                                          "owner_words": "codex, opus"}]), encoding="utf-8")
    got, _ = runner.route_job({"kind": "call", "agent": "helper", "created_by": "owner", "attempts": 1},
                              profiles.Profile(name="helper", cli="claude"), {})
    assert (got.cli, got.model) == ("codex", "gpt-6.2-sol")


def test_a_review_that_meets_an_empty_balance_is_held_as_out_of_credits(data):
    from types import SimpleNamespace as NS
    from sutradhar_agent import runner
    said = NS(limit=None, error="", text="", said="ERROR: Your workspace is out of credits. Ask your workspace owner to refill.")
    assert runner.limit_of(said)["how"] == "credits"
    assert runner.limit_of(NS(limit=None, error="boom", text="")) is None


@pytest.mark.parametrize("work", [
    "FAILED tests/test_pay.py::test_refill - AssertionError: got API error (status 402 Payment Required)",
    'captured: {"message": "Grok Build usage balance exhausted", "http_status": 402}',
    "the fixture answers: usage balance exhausted; the client must show the refill page",
])
def test_a_credits_message_in_the_work_is_not_the_tools_account(data, work):
    """A failing test printed a captured "API error (status 402 Payment Required)" or "usage balance exhausted"; the
    words were read from the job's text and error together, so the tool was marked out of credits and ordinary work
    held for eight days. Only the CLI's own report says so: the work's words, in its text or the tail of its session
    output, are no limit at all."""
    from types import SimpleNamespace as NS
    from sutradhar_agent import runner
    assert runner.limit_of(NS(limit=None, error=work, text=work, said="")) is None
    assert runner.limit_of(NS(limit=None, error="", text=work, said="exited with code 1")) is None
    own = NS(limit=None, error=work, text="", said="Error: Internal error: { \"message\": \"API error (status 402 Payment "
                                                    "Required): Grok Build usage balance exhausted\", \"http_status\": 402 }")
    assert runner.limit_of(own)["how"] == "credits"


def test_each_cli_keeps_its_own_complaint_apart_from_the_work(monkeypatch, tmp_path):
    """What each adapter gives as the CLI's own report: codex's closing ERROR lines, not an ERROR line of the work's in
    its session output; claude's result
    only when its record says error; grok's error field and stderr, not the model's text."""
    from sutradhar_agent import adapters, profiles
    work = "exec pytest\nFAILED test_pay - API error (status 402 Payment Required): usage balance exhausted"
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "run_process", lambda *a, **k: (1, "", work + "\nERROR: Your workspace is out of credits.\ntokens used 9"))
    res = adapters.run_codex(profiles.Profile(name="x", cli="codex"), "go", str(tmp_path), {}, 60)
    assert res.said == "ERROR: Your workspace is out of credits." and "402" in res.error
    monkeypatch.setattr(adapters, "run_process", lambda *a, **k: (1, "", work))
    assert adapters.run_codex(profiles.Profile(name="x", cli="codex"), "go", str(tmp_path), {}, 60).said == ""
    # A failing test's own "ERROR:" line in the session output is the work's, not codex's: only the closing ones count.
    printed = "exec pytest\nERROR: API error (status 402 Payment Required)\n1 failed in 0.2s\ncodex\nThe test failed.\ntokens used\n9,120"
    monkeypatch.setattr(adapters, "run_process", lambda *a, **k: (1, "", printed))
    assert adapters.run_codex(profiles.Profile(name="x", cli="codex"), "go", str(tmp_path), {}, 60).said == ""
    both = "exec pytest\nERROR: API error (status 402 Payment Required)\nERROR: network disconnected\ntokens used\n9,120"
    monkeypatch.setattr(adapters, "run_process", lambda *a, **k: (1, "", both))      # the work's line, then codex's own
    assert adapters.run_codex(profiles.Profile(name="x", cli="codex"), "go", str(tmp_path), {}, 60).said == "ERROR: network disconnected"
    stopped = "exec pytest\nERROR: API error (status 402 Payment Required): usage balance exhausted"
    monkeypatch.setattr(adapters, "run_process", lambda *a, **k: (-9, "", stopped))      # cut off by the time limit
    assert adapters.run_codex(profiles.Profile(name="x", cli="codex"), "go", str(tmp_path), {}, 60).said == ""
    answer = json.dumps({"type": "result", "is_error": False, "result": work})
    monkeypatch.setattr(adapters, "run_process", lambda *a, **k: (0, answer, ""))
    assert adapters.run_claude(profiles.Profile(name="x", cli="claude"), "go", str(tmp_path), {}, 60).said == ""
    failed = json.dumps({"type": "result", "is_error": True, "result": "API Error: Credit balance is too low"})
    monkeypatch.setattr(adapters, "run_process", lambda *a, **k: (1, failed, ""))
    assert "Credit balance is too low" in adapters.run_claude(profiles.Profile(name="x", cli="claude"), "go", str(tmp_path), {}, 60).said
    monkeypatch.setattr(adapters, "_grok_call", lambda *a, **k: (0, {"text": work}, ""))
    assert adapters.run_grok(profiles.Profile(name="x", cli="grok"), "go", str(tmp_path), {}, 60).said == ""
    # Grok's own reason first, long diagnostics after it: the reason is still read (it was cut to the last 800 characters).
    from sutradhar_agent import runner
    long = (1, {"error": "API error (status 402 Payment Required): Grok Build usage balance exhausted"}, "trace line\n" * 200)
    monkeypatch.setattr(adapters, "_grok_call", lambda *a, **k: long)
    res = adapters.run_grok(profiles.Profile(name="x", cli="grok"), "go", str(tmp_path), {}, 60)
    assert runner.limit_of(res)["how"] == "credits" and len(res.error) <= 800


def test_each_piece_comes_from_the_first_that_gives_it(data):
    from sutradhar_agent import profiles, runner
    pr = profiles.Profile(name="helper", cli="claude")
    job = {"kind": "call", "agent": "helper", "created_by": "owner", "attempts": 1}
    write = lambda rules: (data / "routing-rules.json").write_text(json.dumps(rules), encoding="utf-8")
    write([{"scope": {"agent": "helper"}, "use": {"model": "opus"}, "owner_words": "keep helper on Opus"}])
    got, why = runner.route_job(job, pr, {"effort": "low"})                       # an effort alone keeps the rule's model
    assert (got.cli, got.model, got.effort) == ("claude", "opus", "low") and "keep helper on Opus" in why
    got, _ = runner.route_job(job, dataclasses.replace(pr, cli="codex"), {"cli": "codex"})   # his tool is not replaced
    assert (got.cli, got.model) == ("codex", "gpt-6.2-sol")                       # and opus is not a codex model
    write([{"scope": {"agent": "helper"}, "use": {"cli": "codex"}, "owner_words": "helper on codex"}])
    got, _ = runner.route_job(job, pr, {})
    assert (got.cli, got.model) == ("codex", "gpt-6.2-sol")                       # a tool alone gets the picker's model
    write([{"scope": {"agent": "helper", "until": "next month"}, "use": {"model": "opus"}, "owner_words": "opus for now"}])
    got, why = runner.route_job(job, pr, {})
    assert got.model == "opus" and "'next month' is not a date" in why


def test_grok_helper_jobs_use_its_cheapest_model_and_fast_needs_the_machine(data, monkeypatch, tmp_path):
    from sutradhar_agent import adapters, profiles, routing, runner, settings
    assert routing.light("grok")["model"] == "grok-4.7" and routing.light("claude")["model"] == "haiku"
    settings.change("fast_when", "live")
    monkeypatch.setattr(routing, "offered_check", lambda cli, m: m != "grok-4.7-build-fast")
    job = {"kind": "talk", "agent": "a", "created_by": "owner", "attempts": 1}
    assert runner.route_job(job, profiles.Profile(name="a", cli="grok"), {})[0].model == "grok-4.7"



def test_a_tool_with_no_model_for_the_tier_gets_its_nearest_not_its_bare_default(data):
    from sutradhar_agent import profiles, runner
    got, why = runner.route_job({"kind": "routine", "agent": "g", "created_by": "owner", "attempts": 1},
                                profiles.Profile(name="g", cli="grok"), {})
    assert got.model == "grok-4.7" and "it has none for tier 1" in why


def test_a_tool_whose_every_model_is_excluded_is_refused_not_run_bare(data):
    from sutradhar_agent import profiles, routing, runner, settings
    assert routing.fit_models("grok", 1) == ["grok-4.7"]                 # no tier 1 model: the next stronger tier's
    assert "haiku" not in routing.fit_models("claude", 2)                   # never a lighter tier for a review
    assert routing.fit_models("claude", 1, can_run=lambda c, m: m != "sonnet")[0] == "opus"
    settings.change("model_never", "grok-4.7")
    with pytest.raises(runner.RefusedRoute):
        runner.route_job({"kind": "call", "agent": "g", "created_by": "owner", "attempts": 1}, profiles.Profile(name="g", cli="grok"), {})
    assert routing.light("grok").get("refuse") and routing.fit_models("grok", 2) == []


def test_the_fast_model_respects_the_never_list(data, monkeypatch):
    from sutradhar_agent import profiles, runner, settings
    settings.change("fast_when", "live")
    settings.change("model_never", "grok-4.7-build-fast")
    job = {"kind": "talk", "agent": "a", "created_by": "owner", "attempts": 1}
    assert runner.route_job(job, profiles.Profile(name="a", cli="grok"), {})[0].model == "grok-4.7"


def test_a_broader_rule_before_the_rule_for_reviews_does_not_hide_its_ceiling(data):
    """Only the first rule of his that covered a review was read: a rule with no kind before the rule for reviews
    covered the review first, named no effort, and the review's ceiling was lost. Only an effort is read for a review,
    so the first covering rule that names one is read, and the routing document says so."""
    from pathlib import Path
    from sutradhar_agent import routing
    sonnet = routing.row_of("claude", "sonnet")
    words = "reviews do not need more than medium"
    (data / "routing-rules.json").write_text(json.dumps([
        {"scope": {}, "use": {"cli": "codex"}, "owner_words": "use codex"},
        {"scope": {"kind": "codereview"}, "use": {"effort": "medium"}, "owner_words": words}]), encoding="utf-8")
    effort, why = routing.review_effort(3, sonnet, agent="reviewer")
    assert effort == "medium" and words in why
    doc = (Path(__file__).resolve().parent.parent / "docs" / "ROUTING.md").read_text(encoding="utf-8")
    assert "the first that names an effort is read" in doc and "limit:review-effort" not in doc



def test_the_model_its_makers_name_for_the_work_runs_it_at_their_effort_and_price_plays_no_part(data):
    """The owner's word of 12 Dec 2026: model and effort are chosen by what each model is good at, from the makers'
    own pages, not by price. A fix-check pass is its own kind of work, not a release read again at the top tier."""
    import json
    from sutradhar_agent import routing
    own = {"tiers": {"1": {"effort": "low"}, "2": {"effort": "medium"}, "3": {"effort": "high"}}, "models": [
        {"cli": "codex", "model": "cheap-generalist", "tiers": [2], "in": 0.1, "out": 0.1},
        {"cli": "codex", "model": "dear-but-right", "tiers": [2], "in": 99, "out": 99,
         "effort_by_work": {"code": "medium", "review": "medium", "fix_check": "medium"}},
        {"cli": "codex", "model": "cheap-planner", "tiers": [3], "in": 0.1, "out": 0.1},
        {"cli": "codex", "model": "release-reader", "tiers": [3], "in": 50, "out": 50,
         "effort_by_work": {"release_review": "high", "plan": "high"}},
        {"cli": "claude", "model": "light-one", "tiers": [0], "effort_by_work": {"light": "low"}}]}
    (data / "models.json").write_text(json.dumps(own), encoding="utf-8")
    assert routing.pick("codex", 2, work="code")["model"] == "dear-but-right"          # named for the work, though dearer
    assert "its makers name for code work" in routing.pick("codex", 2, work="code")["why"]
    assert routing.pick("codex", 2)["model"] == "cheap-generalist"                     # no work named: the catalog's order
    assert routing.pick("codex", 3, work="plan")["model"] == "release-reader"
    assert routing.pick("codex", 3, work="plan")["effort"] == "high"
    assert routing.effort_for(2, routing.row_of("codex", "dear-but-right"), work="fix_check") == "medium"
    assert routing.effort_for(2, routing.row_of("codex", "cheap-generalist"), work="fix_check") == "medium"   # the tier's
    # the kind of work, from the facts the tier is made of
    assert routing.work_for("codereview", 3) == "release_review" and routing.work_for("codereview", 2) == "review"
    assert routing.work_for("codereview", 3, second_pass=True) == "fix_check"
    assert routing.work_for("talk", 1, answer_only=True) == "question" and routing.work_for("call", 3, chief=True) == "plan"
    assert routing.work_for("intake", 0) == "light" and routing.work_for("call", 2) == "code"
    # a later pass of an ordinary change is tier 2: not a release read again at tier 3 (a hard one stays tier 3)
    assert routing.tier_for("codereview", lines=300, paths=["web/page.html"], second_pass=True)[0] == 2
    assert routing.light("claude")["model"] == "light-one"


def test_the_catalog_is_checked_as_often_as_the_owner_set_weekly_unless_he_changes_it(data, monkeypatch, capsys):
    """The owner's word of 12 Dec 2026: the catalog and its rule update by themselves, how often a setting, weekly by
    default. The routine runs daily; its script starts the model only when the check is due."""
    from sutradhar_agent import modelwatch, settings
    base = {"versions": {}, "new": {}, "gone": {}, "retiring": [], "sources": {}}
    assert settings.get("model_catalog_every") == 7
    assert not modelwatch.due({**base, "catalog_age_days": 6}) and modelwatch.due({**base, "catalog_age_days": 7})
    assert modelwatch.due({**base, "catalog_age_days": None})                       # never checked
    assert modelwatch.due({**base, "catalog_age_days": 1, "new": {"codex": ["gpt-7"]}})   # something changed: now
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_MODEL_CATALOG_EVERY", "1")
    assert modelwatch.due({**base, "catalog_age_days": 1})
    monkeypatch.setattr(modelwatch, "report", lambda: {**base, "catalog_age_days": 0})
    assert modelwatch.main(["--if-due"]) == 0 and capsys.readouterr().out == ""      # not due: nothing, so no model starts
    monkeypatch.setattr(modelwatch, "report", lambda: {**base, "catalog_age_days": 3})
    modelwatch.main(["--if-due"])
    assert "Model watch" in capsys.readouterr().out


def test_a_later_pass_of_a_hard_change_stays_with_the_strong_model(data):
    """Found in review: with a later pass always tier 2, an open fix first on a ticket let a hard change added after it
    be read only by a tier 2 model."""
    from sutradhar_agent import routing
    assert routing.tier_for("codereview", lines=600, paths=["sutradhar_agent/gate.py"], second_pass=True)[0] == 3
    assert routing.tier_for("codereview", lines=600, paths=["web/page.html"], second_pass=True)[0] == 2
    assert routing.work_for("codereview", 3, second_pass=True) == "fix_check"


def test_the_shipped_catalog_says_what_each_model_it_offers_is_good_at_from_its_makers():
    """The catalog shipped with the code named no kind of work for any model, so an installation without its own chose
    inside a tier by the catalog's order alone. Every model it offers for a tier now says what its makers say it is
    good at and where they say it, and names efforts only of kinds the picker knows and that the model offers."""
    from sutradhar_agent import routing
    rows = json.loads(routing.PACKAGE_CATALOG.read_text(encoding="utf-8"))["models"]
    offered = [r for r in rows if r.get("tiers") and not r.get("never")]
    assert offered
    for r in offered:
        assert r.get("good_at") and r.get("src"), r["model"]
    for r in rows:
        for work, effort in (r.get("effort_by_work") or {}).items():
            assert work in routing.WORK_KINDS and effort in (r.get("efforts") or routing.EFFORTS), (r["model"], work)
    assert any((r.get("effort_by_work") or {}).get("release_review") for r in offered)


def test_the_owners_files_are_protected_wherever_the_data_folder_is(monkeypatch):
    """The check knew the owner's files (rules, profiles, routines, settings, the model catalog) only under a data
    folder named sutradhar-data, while the install guide lets an installation keep it anywhere."""
    from sutradhar_agent import gate
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", r"C:\Work\TeamData")
    for path in (r"C:\Work\TeamData\working-copy\models.json", "C:/Work/TeamData/models.json",
                 r"C:\Work\TeamData\rules\team.md", r"C:\Work\TeamData\settings.json"):
        assert gate.protected(path), path
    assert not gate.protected(r"C:\Work\TeamData\notes\today.md") and not gate.protected(r"C:\Work\Other\models.json")
    assert gate.protected(r"D:\x\sutradhar-data\models.json")           # the usual name still counts
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_WORKING_COPY", r"C:\Work\Mirror")      # a working copy kept elsewhere
    assert gate.protected(r"C:\Work\Mirror\models.json") and gate.protected(r"C:\Work\Mirror\tickets\T-0001.md")


def test_none_in_the_settings_file_reads_as_none_and_a_catalogs_tiers_are_checked(tmp_path, monkeypatch):
    """"none" in the file, which the document allows for window_wait_at, was read as no value and the default (90)
    applied; and a catalog whose tiers were a list passed the checks and broke the picker."""
    import json as _json
    from sutradhar_agent import routing, settings
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    (tmp_path / "settings.json").write_text(_json.dumps({"window_wait_at": "none", "long_job_minutes": "never"}), encoding="utf-8")
    settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
    assert settings.get("window_wait_at") == 0 and settings.get("long_job_minutes") == 0
    assert routing.catalog_problem({"models": [{"cli": "claude", "model": "sonnet", "tiers": [2]}], "tiers": []})
    assert "Medium" in routing.catalog_problem({"models": [], "tiers": {"2": {"effort": "Medium"}}})
    assert routing.catalog_problem({"models": [{"cli": "claude", "model": "x", "effort_by_work": {"code": "hgih"}}]})


def test_a_write_to_the_owners_files_by_a_relative_path_is_asked(monkeypatch):
    """13 Dec 2026: "cp -n work/x.md routines/x.md", run in the data folder, put a schedule in place without the check
    asking; the rule knew the owner's files only by a path that names the data folder (0.9.88)."""
    from sutradhar_agent.gate import classify
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", "/home/someone/agent-data")
    asked = lambda cmd, cwd: (classify("Bash", {"command": cmd, "_cwd": cwd}) or [None])[0]
    data = "/home/someone/agent-data"
    assert asked("cp -n work/a.md routines/a.md", data) == "protect.rules"
    assert asked("mv draft.md rules/team.md", data) == "protect.rules"
    assert asked("echo x > settings.json", data) == "protect.rules"
    assert asked('cp work/x.md "routines/x.md"', data) == "protect.rules"       # quoted, still a path
    assert asked('git commit -m "update routines"', data) is None              # a message, not a path
    assert asked("cd /home/someone/agent-data && cp x.md agents/", "/tmp") == "protect.rules"
    assert asked("cd ../agent-data; tee routines/r.md < x", "/home/someone/work") == "protect.rules"
    # reads, writes elsewhere, and the same names in another folder are not asked
    assert asked("cat routines/a.md", data) is None
    assert asked("cp a.md work/b.md", data) is None
    assert asked("cp -n work/a.md routines/a.md", "/home/someone/project") is None


# ---------------------------------------------------------------- the maker chosen by what the work needs (0.9.97)

def test_every_capability_the_shipped_catalog_records_has_its_makers_statement(data):
    """The owner's rule of 13 Dec 2026: a capability is confirmed in the makers' own documents before it is recorded,
    each with its source, none from memory. So the shipped catalog names, for every input, output and strength of
    every model, a statement with the page's address and its words; and a catalog that records one without is not a
    catalog the picker reads."""
    import copy
    from urllib.parse import urlparse
    from sutradhar_agent import routing
    cat = json.loads(routing.PACKAGE_CATALOG.read_text(encoding="utf-8"))
    assert not routing.catalog_problem(cat)
    hosts = {urlparse(u).netloc for us in cat["sources"].values() for u in us}
    seen = 0
    for r in cat["models"]:
        for kind in routing.CAPABILITIES:
            for c in r.get(kind, []):
                s = routing.statement_of(cat, r, c)
                assert s, f"{r['model']} records {c} with no statement of its maker"
                assert urlparse(s["url"]).netloc in hosts, f"{r['model']}: {s['url']} is not one of its makers' pages"
                seen += 1
    assert seen > 40
    # a word in a model's row with no statement behind it: the whole catalog is passed over, never half-read
    loose = copy.deepcopy(cat)
    loose["models"][0]["strengths"] = loose["models"][0]["strengths"] + ["security"]
    assert "'security' with no statement" in routing.catalog_problem(loose)
    loose = copy.deepcopy(cat)
    loose["said"]["a1"] = {"url": "from memory", "words": "it reads images"}
    assert routing.catalog_problem(loose)
    # what no page states is not recorded: nothing here says a model is strong at security, or makes images or video
    assert not any("security" in r.get("strengths", []) for r in cat["models"])
    assert all(r.get("outputs", ["text"]) == ["text"] for r in cat["models"])


def test_the_needs_of_a_job_are_read_from_its_attachments_its_lane_and_its_words(data):
    from sutradhar_agent import routing
    n = routing.needs_of("Look at this clip and tell me what breaks.\nAttached: `/files/2026/run one.MP4` (4 MB)")
    assert n["inputs"] == ["video"] and "run one.MP4" in n["why"][0]
    n = routing.needs_of("Attached: `C:\\files\\scan.pdf` (1 MB)\nAttached: `/files/shot.png` (9 KB)\nsummarise both")
    assert set(n["inputs"]) == {"pdf", "image"} and n["strengths"] == ["extraction"]
    assert routing.needs_of("fix the login bug", lane="")["strengths"] == ["code"]
    assert routing.needs_of("look at the queue", lane="engineering")["strengths"] == ["code"]          # the lane says it
    assert routing.needs_of("please generate an image of the stall")["outputs"] == ["image"]
    assert routing.needs_of("the decoder ring", attachments=["notes.txt"])["why"] == []                 # 'code' is a word, not a part of one
    assert routing.must(routing.needs_of("Attached: `a.png`")) == [("inputs", "image")]
    # a catalog that says nothing of needs reads none: the picker then chooses as before 0.9.97
    (data / "models.json").write_text(json.dumps({"models": [{"cli": "claude", "model": "sonnet", "tiers": [2]}]}), encoding="utf-8")
    assert routing.needs_of("Attached: `a.mp4`", lane="engineering")["why"] == []


def test_maker_then_model_then_effort_by_what_the_work_needs_and_his_word_still_comes_first(data):
    """An agent on one maker's tool is given a recording. No model of its tool is said by its makers to take
    video; one of another maker is. The work goes there, on that model, at that model's effort for the work, when
    that maker is switched on and can run now; and never past the owner's own choice, rule or profile."""
    from sutradhar_agent import profiles, routing, runner, settings
    pr = profiles.Profile(name="helper", cli="claude")
    job = {"kind": "call", "agent": "helper", "created_by": "helper", "attempts": 1}
    clip = routing.needs_of("What goes wrong in this clip?\nAttached: `/files/run.mp4` (4 MB)")
    got, why = runner.route_job(job, pr, {}, clip, ["codex", "grok"])
    assert (got.cli, got.model, got.effort) == ("codex", "gpt-6.3-astra", "medium")
    assert "no claude model that can run here is said by its makers to take" in why and "video input (the attached run.mp4)" in why
    # with no other maker that can run now, the agent's own tool does it, and the reason says what is missing
    got, why = runner.route_job(job, pr, {}, clip, [])
    assert (got.cli, got.model) == ("claude", "sonnet") and "no claude model that can run here is said by its makers to take video" in why
    # the other maker's model that takes it is out by itself: the work stays
    got, _ = runner.route_job(job, pr, {}, clip, ["codex"], {("codex", "gpt-6.3-astra")})
    assert got.cli == "claude"
    # a PDF given to an agent on codex goes to claude, whose makers say every model of theirs reads one
    scan = routing.needs_of("Attached: `/files/scan.pdf`")
    got, why = runner.route_job(job, dataclasses.replace(pr, cli="codex"), {}, scan, ["claude", "grok"])
    assert (got.cli, got.model) == ("claude", "sonnet") and "takes pdf" in why
    # an image is taken by the agent's own tool: nothing moves, and the reason still says what the work brought
    shot = routing.needs_of("Attached: `/files/shot.png`")
    got, why = runner.route_job(job, pr, {}, shot, ["codex", "grok"])
    assert (got.cli, got.model) == ("claude", "sonnet") and "its makers say takes image" in why
    # his own word comes first: a tool or a model for the message, a rule of his, a model his profile names
    got, _ = runner.route_job(job, dataclasses.replace(pr, cli="grok"), {"cli": "grok"}, clip, ["codex"])
    assert got.cli == "grok"
    got, _ = runner.route_job(job, pr, {"model": "opus"}, clip, ["codex"])
    assert (got.cli, got.model) == ("claude", "opus")
    got, _ = runner.route_job(job, dataclasses.replace(pr, model="fable"), {}, clip, ["codex"])
    assert (got.cli, got.model) == ("claude", "fable")
    (data / "routing-rules.json").write_text(json.dumps(
        [{"scope": {"agent": "helper"}, "use": {"cli": "grok"}, "owner_words": "helper stays on grok"}]), encoding="utf-8")
    got, _ = runner.route_job(job, pr, {}, clip, ["codex"])
    assert got.cli == "grok"
    (data / "routing-rules.json").unlink()
    # the setting: never keeps every agent on its own tool; strengths also moves work for the stronger fit
    (data / "settings.json").write_text(json.dumps({"maker_by_need": "never"}), encoding="utf-8")
    settings._cache.update(file=None, mtime=None, data={})
    assert runner.route_job(job, pr, {}, clip, ["codex"])[0].cli == "claude"
    words = routing.needs_of("research this and find sources")
    assert words["strengths"] == ["research"] and not routing.must(words)
    assert runner.route_job(job, pr, {}, words, ["codex"])[0].cli == "claude"
    (data / "settings.json").write_text(json.dumps({"maker_by_need": "strengths"}), encoding="utf-8")
    settings._cache.update(file=None, mtime=None, data={})
    hard = {**job, "kind": "call"}
    chief = dataclasses.replace(pr, chief=True)                         # tier 3: fable against gpt-6.3-astra
    got, why = runner.route_job(hard, chief, {}, words, ["codex"])
    assert (got.cli, got.model) == ("codex", "gpt-6.3-astra") and "more of the strengths" in why
    assert runner.route_job(hard, chief, {}, routing.needs_of("plan the week"), ["codex"])[0].cli == "claude"   # a tie stays home
    assert settings.parse("maker_by_need", " Inputs ") == "inputs" and settings.parse("makers_on", "Codex; grok") == "codex, grok"
    for key, bad in (("maker_by_need", "always"), ("makers_on", "gemini")):
        with pytest.raises(ValueError):
            settings.parse(key, bad)
    (data / "settings.json").write_text(json.dumps({"makers_on": "grok"}), encoding="utf-8")
    settings._cache.update(file=None, mtime=None, data={})
    assert settings.makers_on() == ["grok"] and settings.maker_by_need() == "inputs"


def test_the_runner_moves_work_only_to_a_maker_on_record_as_able_to_run_here_and_in_window(data):
    """Which other makers work may go to is read from the record of what each tool can do (`sut tools`) and from the
    usage windows, never guessed: a tool with no record on this machine, one out of credits, and one whose window is
    nearly full are not moved to; and when the console cannot say, nothing moves."""
    from sutradhar_agent import runner
    from sutradhar_agent.client import Offline

    class Api:
        full = set()
        rows = [{"runner": "runner-t", "cli": "claude", "model": "", "state": "usable", "acts_as": "usable"},
                {"runner": "runner-t", "cli": "codex", "model": "", "state": "usable", "acts_as": "usable"},
                {"runner": "runner-t", "cli": "codex", "model": "gpt-6.2-sol", "state": "limited", "acts_as": "limited"},
                {"runner": "runner-u", "cli": "grok", "model": "", "state": "usable", "acts_as": "usable"}]

        def call(self, method, path, data=None, timeout=30):
            if path == "/api/tools":
                return {"tools": self.rows}
            if path.startswith("/api/limits/window"):
                return {"full": {"until": 1, "window": "5-hour", "used": 0.95} if path.split("cli=")[1].split("&")[0] in self.full else None}
            if path.startswith("/api/tickets/"):
                return {"fields": {"lane": "engineering"}}
            if path.startswith("/api/threads"):
                # asked for by its id, never read from the newest few of the thread (a review of 0.9.97)
                assert path == "/api/threads?thread=agent/helper&message=m1", path
                return {"messages": [{"id": "m1", "text": "see this\nAttached: `/files/a.mov` (1 MB)"}]}
            raise AssertionError(path)

    api = Api()
    assert runner.makers_now(api, "runner-t", "claude") == (["codex"], {("codex", "gpt-6.2-sol")})    # grok never ran here
    api.full = {"codex"}
    assert runner.makers_now(api, "runner-t", "claude") == ([], {("codex", "gpt-6.2-sol")})           # its window is nearly full
    api.full, api.rows = set(), [{**api.rows[1], "state": "credits", "acts_as": "credits"}]
    assert runner.makers_now(api, "runner-t", "claude")[0] == []                                          # out of credits
    def down(*a, **k):
        raise Offline("unplugged")
    api.call = down
    assert runner.makers_now(api, "runner-t", "claude") == ([], set())
    # the needs of a turn of a thread are read from the message it was made for, and the ticket's lane
    api = Api()
    n = runner.job_needs(api, {"kind": "talk", "ticket_id": "T-0001"}, {"thread": "agent/helper", "message": "m1"})
    assert n["inputs"] == ["video"] and n["strengths"] == ["code"]
    assert runner.job_needs(api, {"kind": "codereview"}, {"instruction": "Attached: `a.mov`"}) is None   # a review is not routed so
    assert runner.job_needs(api, {"kind": "call"}, {"instruction": "say hello"}) is None                # nothing needed


def test_a_platform_profile_names_a_drafter_and_a_checker_of_another_maker(data):
    """The platform and its context decide who drafts and who checks (the owner's word of 13 Dec 2026). A check by the maker that drafted, or
    one that looks for nothing, is a check in name only: such a profile is not used, and is not passed over silently."""
    from sutradhar_agent import platforms
    d = data / "platforms"
    d.mkdir()
    head = lambda **kw: "---\n" + "\n".join(f"{k}: {json.dumps(v)}" for k, v in kw.items()) + "\n---\n"
    (d / "example-network.md").write_text(head(name="example-network", title="Posts for the example network", draft="grok",
                                               check="claude", check_model="opus",
                                               looks_for=["social judgement: how it reads to a colleague", "no private detail"])
                                          + "Plain, first person, no slogans.\n", encoding="utf-8")
    (d / "same-maker.md").write_text(head(name="same-maker", draft="grok", check="Grok", looks_for=["facts"]) + "Short.\n", encoding="utf-8")
    (d / "no-check.md").write_text(head(name="no-check", draft="grok", check="claude", looks_for=[]) + "Short.\n", encoding="utf-8")
    (d / "wrong-model.md").write_text(head(name="wrong-model", draft="codex", draft_model="opus", check="claude",
                                           looks_for=["facts"]) + "Short.\n", encoding="utf-8")
    got = platforms.all_platforms()
    assert list(got) == ["example-network"]
    pf = got["example-network"]
    assert (pf.draft, pf.check, pf.check_model) == ("grok", "claude", "opus")
    bad = platforms.unreadable()
    assert "another maker than the draft" in bad["same-maker.md"] and "looks_for" in bad["no-check.md"]
    assert "model of another tool" in bad["wrong-model.md"]
    draft, check = platforms.draft_brief(pf, "the new booking page", "T-0001"), platforms.check_brief(pf, "T-0001")
    for brief in (draft, check):
        assert "Nothing is posted, sent or published by you" in brief and "Plain, first person, no slogans." in brief
    assert "DRAFT (example-network):" in draft and "status=waiting-outside" in draft and "the new booking page" in draft
    assert "social judgement: how it reads to a colleague" in check and "status=waiting-owner" in check
    assert "you do not rewrite it" in check and "the new booking page" not in check       # it reads the draft, not the ask
