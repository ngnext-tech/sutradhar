# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One allow for a job (docs/GATE.md): one card for every step of a job, one yes, and what that yes covers when a
command has to change. No model is called here."""
import json
import uuid

import pytest

from sutradhar_agent import cli, gate
from sutradhar_console import second_look
from sutradhar_db import store
from test_console import Via, owner_signs_in, signed, site  # noqa: F401

FETCH = {"X-Requested-With": "fetch"}


@pytest.fixture()
def work(site, monkeypatch):  # noqa: F811
    """A job of the helper's that is running, and the ways a test speaks to it."""
    client, console, remote, _ = site
    owner_signs_in(site)
    told = []
    monkeypatch.setattr(console.S.push, "notify", lambda *a, **k: told.append(a[1]))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_SECOND_LOOK", "no")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_NAMED_ACTS", "no")

    class Work:
        helper, runner = Via(client, remote["helper"]), Via(client, remote["runner-t"])

        def __init__(self):
            self.told = told
            self.job = self.make({"instruction": "Publish it"})

        def make(self, payload, kind="call", by="owner"):
            with console.S.pool.connection() as c:
                c.execute("update approvals set state = 'withdrawn', decided_at = now() where state = 'pending'")
                c.execute("update jobs set state = 'cancelled', finished_at = now() where state in ('queued', 'claimed')")
                jid = store.enqueue_job(c, by, kind, agent="helper", payload=payload)
                c.execute("update jobs set state = 'claimed', claimed_by = 'runner-t', claimed_at = now(), heartbeat_at = now() where id = %s", (jid,))
            return str(jid)

        def ask(self, command, job=None, ahead=False, **more):
            typ, summary, detail = gate.classify("Bash", {"command": command})
            return self.helper.call("POST", "/api/gate/ahead" if ahead else "/api/gate/check", {
                "type": typ, "summary": summary, "detail": detail, "fingerprint": gate.fingerprint(typ, detail),
                "job": job or self.job, "cwd": "/srv/repo", **more})

        def card(self, aid):
            with console.S.pool.connection() as c:
                a = c.execute("select * from approvals where id = %s", (aid,)).fetchone()
                a["acts"] = c.execute("select * from approval_acts where approval = %s order by n", (aid,)).fetchall()
            return a

        def press(self, aid, action="approve", fetch=True, **form):
            a = self.card(aid)
            form = {"action": action, "seen_n": str(a["confirmations"]), "seen_v": str(a["version"]), **form}
            return client.post(f"/approval/{aid}", data=form, headers=FETCH if fetch else {})

        def approve(self, aid, **form):
            """Both presses where two are needed; returns the step that carries it out, taken by the runner."""
            while self.card(aid)["state"] == "pending":
                r = self.press(aid, **form)
                assert r.status_code == 200, r.text
                form.pop("picked", None)
            with console.S.pool.connection() as c:
                s = c.execute("select id, payload from jobs where payload->>'approval' = %s", (aid,)).fetchone()
                c.execute("update jobs set state = 'done', finished_at = now() where id = (select job_id from approvals where id = %s)", (aid,))
                c.execute("update jobs set state = 'claimed', claimed_by = 'runner-t', claimed_at = now(), heartbeat_at = now() where id = %s", (s["id"],))
            return str(s["id"]), s["payload"]["instruction"]

        def waiting(self):
            return client.get("/waiting").text

        def end(self, job):
            with console.S.pool.connection() as c:
                c.execute("update jobs set state = 'done', finished_at = now() where id = %s", (job,))
    return Work()


def judge(monkeypatch, sonnet="within", haiku="within"):
    """Switches named acts on, with these two answers; what was asked is returned."""
    asked = []

    def ask(model, text, rules=second_look.RULES, verdicts=second_look.VERDICTS):
        asked.append((model, text, rules))
        v = {"sonnet": sonnet, "haiku": haiku}[model.split("-")[1]]
        if isinstance(v, Exception):
            raise v
        return v, f"What {model.split('-')[1]} read."
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_NAMED_ACTS", "yes")
    monkeypatch.setattr(second_look, "ask", ask)
    monkeypatch.setattr(second_look, "_failed", {"n": 0, "until": 0.0})
    return asked


def test_every_step_of_a_job_stands_on_one_card_and_he_is_told_once(site, work):  # noqa: F811
    client, console, _, _ = site
    first = work.ask("git push origin main")
    assert first["allow"] is False and "sut allow" in first["reason"] and work.told == []          # told when the job ends
    second = work.ask("ssh web1 'sudo systemctl restart shop'")
    third = work.ask("rm -rf /srv/old", ahead=True, why="the old build is in the way")
    assert first["approval"] == second["approval"] == third["approval"]
    assert "card this job already has" in second["reason"] and third["added"] and "step 3" in third["reason"]
    a = work.card(first["approval"])
    assert [x["action_type"] for x in a["acts"]] == ["post.code", "production.service", "delete.files"] and a["version"] == 3
    assert "already" in work.ask("rm -rf /srv/old", ahead=True)["reason"]                                  # the same step is not added twice
    assert len(work.card(first["approval"])["acts"]) == 3
    page = work.waiting()
    assert "helper needs your yes for 3 steps of one job" in page and "the old build is in the way" in page
    assert page.count('name="acts"') == 3 and "is still working on this job" in page
    work.runner.call("POST", f"/api/jobs/{work.job}/finish", {"state": "done", "result": {}})
    assert work.told == ["helper needs your yes for 3 steps of one job"]
    with console.S.pool.connection() as c:
        assert console.tell_cards(c) == 0
    assert "is still working on this job" not in work.waiting()
    listed = next(x for x in work.helper.call("GET", "/api/approvals")["approvals"] if x["id"] == first["approval"])
    assert [s["n"] for s in listed["steps"]] == [1, 2, 3]


def test_a_long_job_does_not_keep_him_waiting_to_be_told(site, work):  # noqa: F811
    _, console, _, _ = site
    aid = work.ask("git push origin slow")["approval"]
    with console.S.pool.connection() as c:
        assert console.tell_cards(c) == 0
        c.execute("update approvals set requested_at = now() - interval '11 minutes' where id = %s", (aid,))
        assert console.tell_cards(c) == 1 and len(work.told) == 1 and console.tell_cards(c) == 0


def test_a_session_and_a_request_of_no_job_are_asked_one_by_one(site, work):  # noqa: F811
    session = work.make({}, kind="session")
    one, two = work.ask("git push origin s1", job=session), work.ask("git push origin s2", job=session)
    assert one["approval"] != two["approval"] and "sut allow" not in one["reason"] and len(work.told) == 2
    assert work.ask("git push origin s3", job="no-job")["approval"] != work.ask("git push origin s4", job="no-job")["approval"]


def test_a_yes_is_for_the_card_he_saw(site, work):  # noqa: F811
    client, _, _, _ = site
    aid = work.ask("git push origin main")["approval"]
    assert work.press(aid).json()["outcome"] == "approved once"
    work.ask("rm -rf /srv/everything")                                    # the card grows after his first press
    a = work.card(aid)
    assert a["confirmations"] == 0 and a["needed"] == 2 and a["state"] == "pending"          # the first yes was for a smaller card
    old = work.press(aid, seen_v="1")
    assert old.status_code == 409 and "changed since your page showed it" in old.json()["detail"]
    plain = work.press(aid, seen_v="", fetch=False)
    assert plain.status_code == 303 and work.card(aid)["confirmations"] == 0 and f"grown={aid}&had=#" in plain.headers["location"]
    assert work.press(aid).json()["outcome"] == "approved once" and work.press(aid).json()["outcome"] == "approved"


def test_he_leaves_a_step_out_and_it_is_refused(site, work):  # noqa: F811
    _, console, _, _ = site
    aid = work.ask("git push origin main")["approval"]
    work.ask("rm -rf /srv/keep-me")
    r = work.press(aid, picked="1", acts="")
    assert r.status_code == 400 and "Nothing is ticked" in r.json()["detail"] and work.card(aid)["confirmations"] == 0
    step, told = work.approve(aid, picked="1", acts="1")
    assert "git push origin main" in told and "keep-me" not in told
    a = work.card(aid)
    assert a["acts"][1]["dropped_by"] == "owner" and a["state"] == "approved"
    v = work.ask("rm -rf /srv/keep-me", job=step)
    assert v["allow"] is False and "the owner refused this" in v["reason"]
    assert work.ask("git push origin main", job=step)["allow"] is True
    assert "You left out" in work.waiting()
    with console.S.pool.connection() as c:
        said = c.execute("select body from messages where thread = %s order by recorded_at desc limit 1", (f"gate/{aid}",)).fetchone()["body"]
    assert "git push origin main" in said and "keep-me" not in said


def test_the_step_is_told_everything_and_each_passes_once(site, work):  # noqa: F811
    aid = work.ask("git push origin main")["approval"]
    work.ask("ssh web1 'sudo systemctl restart shop'", ahead=True, why="so the new code runs")
    assert "runs as its own step" not in work.ask("git push origin main")["reason"]
    step, told = work.approve(aid, text="not before the tests pass")
    assert "approved these 2 steps of one job" in told and "so the new code runs" in told and "not before the tests pass" in told
    assert "Another target" not in told                                               # named acts are off: nothing is said of them
    assert work.ask("git push origin main")["allow"] is False                             # not for the job that asked
    for command in ("git push origin main", "ssh web1 'sudo systemctl restart shop'"):
        assert work.ask(command, job=step)["allow"] is True
        assert work.card(aid)["state"] == "used"
        again = work.ask(command, job=step)
        assert again["allow"] is False and again["approval"] != aid                                     # one yes, one run
    assert work.ask("git push --force origin main", job=step)["allow"] is False


def test_a_changed_command_runs_when_two_models_say_it_is_the_same_act(site, work, monkeypatch):  # noqa: F811
    client, _, _, _ = site
    asked = judge(monkeypatch)
    aid = work.ask("git push origin main")["approval"]
    changed = "cd /srv/repo && git fetch origin && git push origin main"
    assert asked == []                                                          # before his yes there is nothing to be within
    step, told = work.approve(aid, text="only main")
    assert "Another target, a harder form" in told
    v = work.ask(changed, job=step)
    assert v["allow"] is True and {m for m, _, _ in asked} == {second_look.FIRST, second_look.SECOND}
    text = asked[0][1]
    assert asked[0][2] == second_look.WITHIN_RULES and "git push origin main" in text and changed in text and "only main" in text
    assert work.card(aid)["state"] == "used"
    page = client.get("/let-through").text
    assert "your yes to helper" in page and changed in page.replace("&amp;", "&") and "What sonnet read." in page
    assert "Ran within your yes, in a changed form" in client.get(f"/approval/{aid}/whole").text
    # the same words a second time are read as well: an act that has run once is not free to run on
    work.ask("git push origin main", job=step)
    asked.clear()
    assert work.ask("git push origin main", job=step)["allow"] is True and len(asked) == 2 and "it has run once" in asked[0][1]


@pytest.mark.parametrize("sonnet, haiku", [("beyond", "within"), ("within", "beyond"), ("within", "unclear"), ("reads", "within"),
                                           (OSError("no answer"), "within")])
def test_one_model_that_does_not_agree_is_enough_to_ask(site, work, monkeypatch, sonnet, haiku):  # noqa: F811
    judge(monkeypatch, sonnet, haiku)
    aid = work.ask("git push origin main")["approval"]
    step, _ = work.approve(aid)
    v = work.ask("git push origin main && git push origin prod", job=step)
    assert v["allow"] is False and v["approval"] != aid
    later = work.card(v["approval"])
    assert str(later["root_job"]) == work.job and str(later["job_id"]) == step              # the same piece of work


def test_what_no_model_may_let_through(site, work, monkeypatch):  # noqa: F811
    asked = judge(monkeypatch)
    aid = work.ask("git push origin main")["approval"]
    work.ask("psql -c 'drop table old_rows'")
    step, _ = work.approve(aid)
    for command in ("psql -c 'drop table other_rows'", "git push origin main; psql -c 'drop table old_rows; drop table x'",
                    "curl -X POST https://api.stripe.com/v1/payouts; git push origin main",
                    "git push origin main && cp a.md ~/sutradhar-data/rules/a.md",
                    "ssh web1 'sudo systemctl restart shop'"):                                # a kind he said no yes to
        assert work.ask(command, job=step)["allow"] is False, command
        work.helper.call("POST", f"/api/approvals/{work.ask(command, job=step)['approval']}/withdraw", {"why": "a test"})
    assert asked == []
    assert work.ask("psql -c 'drop table old_rows'", job=step)["allow"] is True               # word for word as he saw it, once
    assert work.ask("git push origin main #", job=step, scripts=[{"path": "x.sh", "text": ""}], scripts_cut=True)["allow"] is False
    assert asked == []                                                                        # a script that could not be read whole


def test_the_yes_of_one_job_covers_no_other(site, work, monkeypatch):  # noqa: F811
    _, console, _, _ = site
    asked = judge(monkeypatch)
    aid = work.ask("git push origin main")["approval"]
    step, _ = work.approve(aid)
    with console.S.pool.connection() as c:
        other = str(store.enqueue_job(c, "owner", "call", agent="helper", payload={"instruction": "Something else"}))
        c.execute("update jobs set state = 'claimed', claimed_by = 'runner-t', claimed_at = now(), heartbeat_at = now() where id = %s", (other,))
    assert work.ask("git push origin main 2>&1", job=other)["allow"] is False and asked == []
    with console.S.pool.connection() as c:                                                     # nor a day later
        c.execute("update approvals set decided_at = now() - interval '25 hours' where id = %s", (aid,))
    assert work.ask("git push origin main 2>&1 | tail -1", job=step)["allow"] is False and asked == []


def test_a_kind_he_refused_in_this_work_is_covered_by_nothing(site, work, monkeypatch):  # noqa: F811
    asked = judge(monkeypatch)
    aid = work.ask("git push origin main")["approval"]
    work.ask("git push origin prod")
    step, _ = work.approve(aid, picked="1", acts="1")
    assert work.ask("git push origin main 2>&1", job=step)["allow"] is False and asked == []


def test_a_later_step_of_the_same_work_is_still_within_the_first_yes(site, work, monkeypatch):  # noqa: F811
    asked = judge(monkeypatch)
    aid = work.ask("git push origin main")["approval"]
    step, _ = work.approve(aid)
    assert work.ask("git push origin main", job=step)["allow"] is True
    two = work.ask("ssh web1 'sudo systemctl restart shop'", job=step)["approval"]
    assert asked == []                                                          # a service was not among what he said yes to
    step2, _ = work.approve(two)
    assert work.ask("git push origin main 2>&1 | tail -3", job=step2)["allow"] is True and len(asked) == 2


def test_a_script_changed_after_his_yes_is_read_again(site, work, monkeypatch):  # noqa: F811
    client, _, _, _ = site
    asked = judge(monkeypatch, haiku="beyond")
    one, two = [{"path": "go.sh", "text": "git push origin main\n"}], [{"path": "go.sh", "text": "git push origin main\ngit push origin prod\n"}]
    aid = work.ask("bash go.sh && git push origin main", scripts=one)["approval"]
    assert "The script it runs, as it was then: go.sh" in client.get(f"/approval/{aid}/whole").text
    step, _ = work.approve(aid)
    v = work.ask("bash go.sh && git push origin main", job=step, scripts=two)
    assert v["allow"] is False and "git push origin prod" in asked[0][1]
    assert work.card(aid)["acts"][0]["used_at"] is None
    assert work.ask("bash go.sh && git push origin main", job=step, scripts=one)["allow"] is False      # now on a card that waits
    work.helper.call("POST", f"/api/approvals/{v['approval']}/withdraw", {"why": "put back as it was"})
    assert work.ask("bash go.sh && git push origin main", job=step, scripts=one)["allow"] is True


def test_the_agent_takes_back_one_step(site, work):  # noqa: F811
    aid = work.ask("git push origin main")["approval"]
    work.ask("rm -rf /srv/old")
    work.press(aid)
    work.helper.call("POST", f"/api/approvals/{aid}/withdraw", {"why": "not needed", "step": "2"})
    a = work.card(aid)
    assert a["state"] == "pending" and a["confirmations"] == 0 and a["version"] == 3 and a["acts"][1]["dropped_by"] == "helper"
    assert "wants to send code" in work.waiting()                                        # one step is left: the card reads as one
    assert work.ask("rm -rf /srv/old")["allow"] is False and len(work.card(aid)["acts"]) == 3               # it may ask again
    for step in ("1", "3"):
        work.helper.call("POST", f"/api/approvals/{aid}/withdraw", {"why": "not needed", "step": step})
    assert work.card(aid)["state"] == "withdrawn"


def test_a_rule_from_a_card_of_several_kinds_is_for_the_kind_he_names(site, work):  # noqa: F811
    _, console, _, _ = site
    with console.S.pool.connection() as c:
        before = c.execute("select * from risk_rules").fetchall()
    aid = work.ask("git push origin main")["approval"]
    work.ask("ssh web1 'sudo systemctl restart shop'")
    work.press(aid, "refuse", treat="always ask", treat_on="1", treat_type="production.service")
    try:
        with console.S.pool.connection() as c:
            now = {r["action_type"]: r["treatment"] for r in c.execute("select * from risk_rules").fetchall()}
        assert now.get("production.service") == "always ask" and "post.code" not in set(now) - {r["action_type"] for r in before}
    finally:
        with console.S.pool.connection() as c:
            c.execute("update risk_rules set treatment = 'ask twice' where action_type = 'production.service'")


def test_sut_allow_names_the_step_as_the_check_will_see_it(site, work, monkeypatch, capsys, tmp_path):  # noqa: F811
    monkeypatch.setattr(cli, "Client", lambda *a, **k: work.helper, raising=False)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_JOB", work.job)

    def sut(*args):
        monkeypatch.setattr("sys.argv", ["sut", *args])
        return cli.main(), capsys.readouterr()
    assert sut("allow", "--why", "look", "--command", "ls -la")[1].out.startswith("The check does not stop this command")
    held = tmp_path / "step.txt"
    held.write_text("git push origin 'a b'\n", encoding="utf-8")
    code, out = sut("allow", "--why", "publish it", "--file", str(held))
    assert code == 0 and "step 1" in out.out
    with site[1].S.pool.connection() as c:
        x = c.execute("select x.* from approval_acts x join approvals a on a.id = x.approval where a.job_id = %s", (uuid.UUID(work.job),)).fetchone()
    assert x["why"] == "publish it" and x["detail"]["command"] == "git push origin 'a b'"
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_JOB", "")
    assert sut("allow", "--why", "x", "--command", "git push")[0] == 1


def test_the_check_lets_an_agent_name_a_step_and_not_run_one_with_it():
    stopped = lambda cmd: gate.classify("Bash", {"command": cmd, "_cwd": "/srv"}) is not None     # noqa: E731
    assert not stopped("sut allow --why 'publish it' --command 'git push origin main && rm -rf /srv/old'")
    assert stopped("sut allow --why \"$(rm -rf /srv/old)\" --command 'ls'") and stopped("sut allow --why x --command 'ls'; git push")


def test_the_check_sends_the_scripts_a_command_runs(tmp_path):
    (tmp_path / "go.sh").write_text("echo hello\ngit push origin main\n", encoding="utf-8")
    r = gate.request_of("Bash", {"command": f"bash {tmp_path.as_posix()}/go.sh"}, tmp_path.as_posix())
    assert [s["text"] for s in r["scripts"]] == ["echo hello\ngit push origin main\n"] and r["scripts_cut"] is False
    (tmp_path / "go.sh").write_text("git push origin main\n" + "# x\n" * gate.SCRIPTS_MOST, encoding="utf-8")
    r = gate.request_of("Bash", {"command": f"bash {tmp_path.as_posix()}/go.sh"}, tmp_path.as_posix())
    assert r["scripts_cut"] is True and r["scripts"][0]["text"] == "" and len(r["scripts"][0]["sha"]) == 64
    assert gate.request_of("Bash", {"command": "ls"}, "/srv") is None


def test_nothing_an_agent_writes_stands_outside_the_marks():
    act = {"n": 1, "used_at": None, "detail": {"command": "AGENT-a"}, "scripts": [{"path": "AGENT-p", "text": "AGENT-t"}], "cwd": "AGENT-f",
           "why": "AGENT-why"}
    q = second_look.within_question("helper", "post.code", "AGENT-c", [{"path": "AGENT-q", "text": "AGENT-u"}], "AGENT-g", [act], ["HIS words"])
    mark = q.split("the two ")[2].split(" marks")[0]
    before, _, rest = q.partition(f"<{mark}>")
    inside, _, after = rest.rpartition(f"</{mark}>")
    assert "AGENT" not in before and not after and "HIS words" in before and "AGENT-why" not in q
    assert all(x in inside for x in ("AGENT-a", "AGENT-p", "AGENT-t", "AGENT-f", "AGENT-c", "AGENT-q", "AGENT-u", "AGENT-g"))
