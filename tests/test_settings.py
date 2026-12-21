# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Settings come from one file in the private data folder; every key has a default and is documented. No database."""
import json
import os
import time
from pathlib import Path

from sutradhar_agent import settings

REPO = Path(__file__).resolve().parent.parent


def test_a_value_comes_from_the_environment_then_the_runner_then_the_file_then_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    for k in settings.DEFAULTS:
        monkeypatch.delenv("NG_NEXT_SUTRADHAR_" + k.upper(), raising=False)
    assert settings.get("per_agent") == 2 and settings.get("parallel", "runner-b") == 2          # no file: the defaults
    assert settings.server() == "the server" and settings.Server() == "The server"
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"per_agent": 3, "parallel": 2, "server_name": "basement",
                             "runners": {"runner-b": {"parallel": 4, "job_timeout_seconds": "3600"}}}), encoding="utf-8")
    assert settings.get("per_agent") == 3 and settings.server() == "basement" and settings.Server() == "Basement"
    assert settings.get("parallel", "runner-b") == 4 and settings.get("parallel", "runner-a") == 2
    assert settings.get("job_timeout_seconds", "runner-b") == 3600                              # read as the default's type
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PARALLEL", "5")
    assert settings.get("parallel", "runner-b") == 5                                           # the environment comes first
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PARALLEL", "many")
    assert settings.get("parallel", "runner-b") == 4                                           # a value that cannot be read is passed over

    # The file is read again when it changes. A file that cannot be read never gives the defaults (a default may
    # open what the owner closed): what it last held stands, in this process and in a new one, and it says why.
    f.write_text(json.dumps({"per_agent": 1}), encoding="utf-8")
    os.utime(f, (time.time() + 5, time.time() + 5))
    assert settings.get("per_agent") == 1 and settings.server() == "the server" and not settings.unreadable()
    f.write_text("{ not json", encoding="utf-8")
    os.utime(f, (time.time() + 10, time.time() + 10))
    assert settings.get("per_agent") == 1 and "cannot be read as it is" in settings.unreadable()
    settings._cache.update(file=None, mtime=None, data={}, good=None, error="")     # a new process
    assert settings.get("per_agent") == 1 and settings.unreadable()
    f.write_text("[1, 2]", encoding="utf-8")                                         # not an object: the same
    os.utime(f, (time.time() + 15, time.time() + 15))
    assert settings.get("per_agent") == 1 and settings.unreadable()


def test_a_text_made_while_running_names_the_server_by_the_setting(tmp_path, monkeypatch):
    from sutradhar_agent import cli, runner, sessions
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_SERVER_NAME", raising=False)
    assert "the server is unreachable" in cli.queued()
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_SERVER_NAME", "basement")
    assert "basement is unreachable" in cli.queued() and "the server" not in cli.queued()
    for how in (runner.HOW, sessions.HOW):                      # what agents are told: the name is put in when it is used
        assert "{server}" in how and "kept on basement." in how.format(server=settings.server())


def test_every_setting_is_described():
    text = (REPO / "docs" / "SETTINGS.md").read_text(encoding="utf-8")
    missing = [k for k in settings.DEFAULTS if f"| `{k}` |" not in text]
    assert not missing, f"docs/SETTINGS.md does not describe: {', '.join(missing)}"
    for k, v in settings.DEFAULTS.items():                      # and with the default the code has
        assert f"| `{k}` | `{v}` |" in text, f"docs/SETTINGS.md gives another default for {k} than the code ({v})"


def test_sutradhars_own_small_jobs_use_the_tool_the_owner_chose_and_none_is_assumed(monkeypatch, tmp_path):
    import json as _json
    from sutradhar_agent import adapters, runner
    said = []
    monkeypatch.setattr(runner, "log", lambda *a: said.append(" ".join(str(x) for x in a)))
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    calls = []

    def ran(argv, prompt, cwd, env, timeout):
        calls.append(argv)
        if argv[0] == "codex":                                             # codex writes its last message to the file named after -o
            Path(argv[argv.index("-o") + 1]).write_text("from codex", encoding="utf-8")
            return 0, "", ""
        return 0, _json.dumps({"result": "from claude"}), ""
    monkeypatch.setattr(adapters, "run_process", ran)

    # An installation of its own. Until 1.3.5 this test passed only after a file whose fixture had left
    # NG_NEXT_SUTRADHAR_DATA set for the rest of the run, and failed when run alone.
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_HELPER_TOOL")                    # no answer: nothing is started
    assert settings.DEFAULTS["helper_tool"] == "ask" and settings.helper_tool() == ""
    assert runner.helper("split this", str(tmp_path), 30) == "" and calls == []
    assert "no helper tool is chosen" in said[-1]
    runner.helper("again", str(tmp_path), 30)
    assert len(said) == 1                                                  # said once, not on every message

    monkeypatch.setenv("NG_NEXT_SUTRADHAR_HELPER_TOOL", "something-else")  # a word the code does not know is no answer either
    assert settings.helper_tool() == "" and runner.helper("x", str(tmp_path), 30) == "" and calls == []

    monkeypatch.setenv("NG_NEXT_SUTRADHAR_HELPER_TOOL", "codex")
    assert runner.helper("split this", str(tmp_path), 30) == "from codex"
    assert calls[-1][0] == "codex" and "hooks.PreToolUse=" in " ".join(calls[-1])   # the check is attached
    assert "done with codex" in said[-1]

    monkeypatch.setenv("NG_NEXT_SUTRADHAR_HELPER_TOOL", "Claude")
    assert runner.helper("split this", str(tmp_path), 30) == "from claude"
    assert calls[-1][0] == "claude" and "--settings" in calls[-1]

    monkeypatch.setattr(runner, "gate_unproven", lambda cli="claude": "the check is not proven")   # not proven: not used
    before = len(calls)
    assert runner.helper("split this", str(tmp_path), 30) == "" and len(calls) == before



def test_helper_tools_are_tried_in_the_order_the_owner_gave(tmp_path, monkeypatch):
    from sutradhar_agent import adapters, runner
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_HELPER_TOOL", "codex, grok ,abacus, codex")
    assert settings.helper_tools() == ["codex", "grok"] and settings.helper_tool() == "codex"
    tried = []
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(runner, "gate_unproven", lambda cli="claude": "")
    monkeypatch.setattr(adapters, "helper_text", lambda tool, *a: (tried.append(tool), "" if tool == "codex" else "split")[1])
    runner.HELPER_SAID["why"] = None
    assert runner.helper("x", str(tmp_path), 10) == "split" and tried == ["codex", "grok"]    # codex gave nothing: grok answered
    monkeypatch.setattr(adapters, "helper_text", lambda tool, *a: "")
    assert runner.helper("x", str(tmp_path), 10) == "" and "no helper tool could answer" in runner.HELPER_SAID["why"]


def test_a_typed_value_is_checked_before_it_is_kept(tmp_path, monkeypatch):
    p = settings.parse
    assert p("parallel", " 4 ") == 4 and p("poll_seconds", "0.5") == 0.5 and p("copy_transcripts", "ALL") == "all"
    assert p("helper_tool", "Codex; grok, codex") == "codex, grok" and p("helper_tool", "ask") == "ask"
    assert p("blocked_sites", "https://Example.org/x, other.example") == "example.org, other.example"
    assert p("source_url", "https://example.org/copy") == "https://example.org/copy" and p("server_name", "  the  box ") == "the box"
    for key, bad in (("parallel", "0"), ("parallel", "2.5"), ("poll_seconds", "never"), ("copy_transcripts", "some"),
                     ("refuse_browser_name", "maybe"), ("helper_tool", "gemini"), ("blocked_sites", "nothing"),
                     ("source_url", "javascript:alert(1)"), ("server_name", "x" * 81), ("no_such", "1")):
        try:
            p(key, bad)
        except ValueError as e:
            assert str(e), key
        else:
            raise AssertionError(f"{key}={bad!r} was taken")


def test_a_change_keeps_the_old_file_and_never_writes_over_one_it_cannot_read(tmp_path, monkeypatch):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"access": {"team": "t"}, "per_agent": 3}), encoding="utf-8")
    assert settings.change("parallel", 4, "runner-b") is True and settings.change("parallel", 4, "runner-b") is False
    data = json.loads(f.read_text(encoding="utf-8"))
    assert data == {"access": {"team": "t"}, "per_agent": 3, "runners": {"runner-b": {"parallel": 4}}}   # nothing else touched
    assert settings.get("parallel", "runner-b") == 4
    assert len(list((tmp_path / "settings-backups").glob("settings.json.*"))) == 1
    assert settings.changes()[0] == {**settings.changes()[0], "key": "parallel", "runner": "runner-b", "before": None, "after": 4}
    f.write_text("{ broken", encoding="utf-8")
    try:
        settings.change("per_agent", 2)
    except ValueError as e:
        assert "not written over" in str(e)
    assert f.read_text(encoding="utf-8") == "{ broken"


def test_a_runner_takes_its_values_from_the_server_and_leaves_its_own_alone(tmp_path, monkeypatch):
    from sutradhar_agent.local import Sync
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_HELPER_TOOL", raising=False)       # the environment would come first
    f = tmp_path / "data" / "settings.json"
    f.write_text(json.dumps({"copy_transcripts": "all", "runners": {"runner-l": {"parallel": 3}}}), encoding="utf-8")
    said = {"values": {"helper_tool": "grok"}}

    class Api:
        def call(self, method, path, data=None, timeout=30):
            if path.startswith("/api/next-ticket-id"):
                return {"id": "T-9999"}
            return {"cursor": "", "ids": [], "files": [], "tickets": [], "settings": {"runner": "runner-l", "values": said["values"]}}

    sync = Sync(Api(), tmp_path / "wc", tmp_path / "sync.json")
    (tmp_path / "wc" / "tickets").mkdir(parents=True)
    sync.pull()
    data = json.loads(f.read_text(encoding="utf-8"))
    assert data["runners"]["runner-l"] == {"parallel": 3, "helper_tool": "grok"} and data["copy_transcripts"] == "all"
    assert settings.helper_tools("runner-l") == ["grok"] and sync.state["settings_taken"] == ["helper_tool"]
    said["values"] = {}                                       # taken out on the server: taken out here too
    sync.pull()
    assert json.loads(f.read_text(encoding="utf-8"))["runners"]["runner-l"] == {"parallel": 3}   # the hand-set value stays
    f.write_text("{ broken", encoding="utf-8")
    said["values"] = {"parallel": 5}
    sync.pull()                                               # the copy still syncs; the unreadable file is left alone
    assert "not written over" in sync.state["settings_problem"] and f.read_text(encoding="utf-8") == "{ broken"


def test_a_runners_entry_that_is_not_an_object_is_passed_over(tmp_path, monkeypatch):
    """The setting "runners": {"runner-t": 5} stopped settings.get for that runner, and with it the
    runner's own loop."""
    from sutradhar_agent import settings
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_PARALLEL", raising=False)
    for held in ({"parallel": 3, "runners": {"runner-t": 5}}, {"parallel": 3, "runners": 5}):
        (tmp_path / "settings.json").write_text(json.dumps(held), encoding="utf-8")
        settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
        assert settings.get("parallel", "runner-t") == 3 and settings.for_runner("runner-t") == {}


def test_a_runner_says_once_that_its_own_settings_file_cannot_be_read_and_tells_the_console(tmp_path, monkeypatch):
    """The runner's half of the broken-file line had no test; taking the field out of the
    claim, or the log line, left the suite green."""
    import inspect
    from sutradhar_agent import runner, settings
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    f = tmp_path / "settings.json"
    f.write_text('{"copy_transcripts": "all"}', encoding="utf-8")
    settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
    said = []
    told = runner.file_note("", said.append)
    assert told == "" and said == [] and runner.claim_body(told)["settings_unreadable"] is False
    f.write_text('{"copy_transcripts": "none",}', encoding="utf-8")         # the hand edit that leaves a stray comma
    os.utime(f, (time.time() + 5, time.time() + 5))
    told = runner.file_note(told, said.append)
    told = runner.file_note(told, said.append)                             # the next pass: said once, not again
    assert len(said) == 1 and "cannot be read as it is" in said[0] and "what it last held" in said[0], said
    assert runner.claim_body(told) == {"version": runner.about.VERSION, "commit": runner.about.commit(), "settings_unreadable": True,
                                       "settings_file": settings.file_id()} and len(settings.file_id()) == 16
    assert settings.copy_transcripts() == "all"                            # what it last held, and the log says so
    f.write_text('{"copy_transcripts": "none"}', encoding="utf-8")
    os.utime(f, (time.time() + 10, time.time() + 10))
    told = runner.file_note(told, said.append)
    assert said[-1] == "settings file reads again" and runner.claim_body(told)["settings_unreadable"] is False
    loop = inspect.getsource(runner.main)                                  # the loop uses both, on every pass
    assert "told_file = file_note(told_file, log)" in loop and 'claim_body(told_file)' in loop


def test_a_value_for_a_runner_is_refused_when_runners_is_not_an_object(tmp_path, monkeypatch):
    """The write side of "runners": 5 raised AttributeError, a 500 on the page."""
    import pytest
    from sutradhar_agent import settings
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    for held in ('{"runners": 5}', '{"runners": []}'):
        (tmp_path / "settings.json").write_text(held, encoding="utf-8")
        settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
        with pytest.raises(ValueError, match="is not an object; it is not written over"):
            settings.change("parallel", 2, "runner-t")
        assert (tmp_path / "settings.json").read_text(encoding="utf-8") == held


def test_the_check_command_fails_below_python_3_11():
    """Below 3.11 `python -P` cannot start, so no agent work runs; a warning was not enough."""
    from sutradhar_agent import doctor
    assert doctor.python_line((3, 10, 12))[0] == "FAIL" and "3.11 or later" in doctor.python_line((3, 10, 12))[2]
    assert doctor.python_line((3, 11, 0))[0] == "ok" and doctor.python_line((3, 12, 3))[0] == "ok"


def test_a_change_is_refused_when_its_copy_or_its_record_cannot_be_written(tmp_path, monkeypatch):
    """A full disk or a folder of another user gave a 500, or a value stored unrecorded."""
    import pytest
    from sutradhar_agent import settings
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("folder modes are not enforced here")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    f = tmp_path / "settings.json"
    f.write_text('{"parallel": 2}', encoding="utf-8")
    kept = tmp_path / "settings-backups"
    kept.mkdir()
    os.chmod(kept, 0o500)                                                  # the copy cannot be written
    try:
        settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
        with pytest.raises(ValueError, match="not written over"):
            settings.change("parallel", 3)
        assert json.loads(f.read_text(encoding="utf-8")) == {"parallel": 2}
    finally:
        os.chmod(kept, 0o700)
    log = kept / "changes.jsonl"
    log.write_text("", encoding="utf-8"); os.chmod(log, 0o400)             # only the record cannot be written
    try:
        with pytest.raises(ValueError, match="not written over"):
            settings.change("parallel", 3)
        assert json.loads(f.read_text(encoding="utf-8")) == {"parallel": 2}, "never stored unrecorded"
    finally:
        os.chmod(log, 0o600)
    assert settings.change("parallel", 3) and json.loads(f.read_text(encoding="utf-8")) == {"parallel": 3}


def test_a_save_that_cannot_be_recorded_pushes_no_kept_copy_out_and_says_which_part_failed(tmp_path, monkeypatch):
    """The kept copy was made, and older copies pushed out, before the record of changes was opened, so a save refused
    for its record still lost a kept copy; and the refusal always blamed the settings file."""
    import pytest
    from sutradhar_agent import settings
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("file modes are not enforced here")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "KEPT_COPIES", 2)
    f = tmp_path / "settings.json"
    f.write_text('{"parallel": 2}', encoding="utf-8")
    kept = tmp_path / "settings-backups"
    kept.mkdir()
    for n in (1, 2):
        (kept / f"settings.json.20261201-00000{n}.000000000").write_text("{}", encoding="utf-8")
    log = kept / "changes.jsonl"
    log.write_text("", encoding="utf-8"); os.chmod(log, 0o400)
    try:
        settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
        with pytest.raises(ValueError) as refused:
            settings.change("parallel", 3)
        assert str(refused.value).startswith(settings.RECORD_WORDS)
        assert sorted(p.name for p in kept.glob("settings.json.*")) == [
            "settings.json.20261201-000001.000000000", "settings.json.20261201-000002.000000000"], "no copy made, none pushed out"
    finally:
        os.chmod(log, 0o600)
    os.chmod(kept, 0o500)
    try:
        with pytest.raises(ValueError) as refused:
            settings.change("parallel", 3)
        assert str(refused.value).startswith(settings.KEPT_WORDS)
    finally:
        os.chmod(kept, 0o700)


def test_a_full_disk_while_the_record_is_written_is_said_not_a_500(tmp_path, monkeypatch):
    """A full disk while the line of the record is written out raised after the save (a 500), or, once caught, left a
    change in force with no record to undo it. The line is written before the change takes effect: no line, no change."""
    import builtins
    from sutradhar_agent import settings
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    (tmp_path / "settings.json").write_text('{"parallel": 2}', encoding="utf-8")
    settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
    real_open = Path.open

    class Full:
        def __init__(self, f):
            self.f = f
        def write(self, s):
            return len(s)                    # taken into the buffer
        def tell(self):
            return 0
        def truncate(self, n):
            return n
        def flush(self):
            raise OSError(28, "No space left on device")
        def close(self):                     # as a real buffered file: what is held is written out at close
            try:
                self.flush()
            finally:
                self.f.close()
        def __enter__(self):
            return self
        def __exit__(self, *a):
            self.close()

    monkeypatch.setattr(Path, "open", lambda self, *a, **k: Full(real_open(self, *a, **k)) if self.name == "changes.jsonl" else real_open(self, *a, **k))
    import pytest
    with pytest.raises(ValueError) as refused:
        settings.change("parallel", 3)
    assert str(refused.value).startswith(settings.RECORD_WORDS)
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"parallel": 2}
    assert not list(tmp_path.glob(".settings.json.*.tmp"))


def test_an_absurdly_long_length_of_time_is_refused_in_words():
    """A length with very many digits raised decimal.InvalidOperation (a 500), and one that fits the digits but not the
    range the queue can use was stored and broke the sweep."""
    import pytest
    from sutradhar_console.app import parse_duration
    for said in ("9" * 40 + ".5 seconds", "9" * 5000 + " minutes"):     # too long to round; too long to read as a number
        with pytest.raises(ValueError, match="sensible size"):
            parse_duration(said, "minutes")
    assert parse_duration("2 hours", "minutes") == "120"
    with pytest.raises(ValueError, match="a year or less"):  # fits the digits, not the range the sweep can use
        parse_duration("999999999999999999999999 minutes", "minutes")


def test_a_stored_length_too_long_for_the_database_still_lets_the_sweep_run(monkeypatch):
    """A value saved before the limit existed went to PostgreSQL as an interval it cannot hold, every minute, and the
    sweep that hands back stale jobs and writes late outcomes stopped."""
    from sutradhar_console import app
    monkeypatch.setattr(app.settings, "get", lambda k, *a: 999999999999999999999999 if k == "stale_job_minutes" else 0)
    asked = []

    class Stop(Exception):
        pass

    class C:
        def execute(self, sql, args=()):
            asked.append(args)
            raise Stop

    import pytest
    with pytest.raises(Stop):
        app.sweep(C(), 0.0)
    minutes = int(asked[0][0].split()[0])
    assert 1 <= minutes <= 366 * 24 * 60


def test_an_answer_the_server_failed_on_stays_in_the_outbox(tmp_path, monkeypatch):
    """A deadlock or a restart on the server answered 5xx, and the outbox put the owner's answer aside as refused:
    it was never sent again. Only a refusal of the write itself is put aside."""
    from sutradhar_agent.client import ApiError
    from sutradhar_agent.local import Outbox
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_STATE", str(tmp_path / "state"))
    box = Outbox()
    box.add("/api/events", {"x": 1})

    class Api:
        status = 503

        def call(self, *a):
            raise ApiError(self.status, "deadlock detected")

    api = Api()
    assert box.flush(api) == (0, 0) and len(box.pending()) == 1
    api.status = 422
    assert box.flush(api) == (0, 1) and box.pending() == []


def test_a_write_the_server_keeps_failing_on_holds_only_its_own_ticket_and_is_logged(tmp_path, monkeypatch):
    """One Answer the server kept failing on (a database role missing a permission: a 503 each time) stood at the head
    of the outbox: every write behind it, agents' notes on other tickets included, waited, every new write from the
    machine went into the outbox though the server answered, and the log said nothing. Now only its own ticket waits
    behind it, the rest goes on, and the log says which write is kept and why."""
    import json
    from sutradhar_agent.client import ApiError
    from sutradhar_agent.local import Outbox, held_note, lane_of
    from sutradhar_db import signing
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_STATE", str(tmp_path / "state"))
    box = Outbox()
    env = lambda tid, text: {"body": signing.make_body("helper", tid, "ticket.note", {"text": text}), "sig": "", "key_id": ""}
    box.add("/api/events", env("T-0001", "answer"))          # the server fails on this one
    box.add("/api/events", env("T-0002", "other ticket"))
    box.add("/api/events", env("T-0001", "after the answer"))

    class Api:
        sent: list = []

        def call(self, method, path, envelope):
            text = json.loads(envelope["body"])["payload"]["text"]
            if text == "answer":
                raise ApiError(503, "permission denied for table jobs")
            self.sent.append(text)
            return {}

    api = Api()
    assert box.flush(api) == (1, 0) and api.sent == ["other ticket"]
    kept = [json.loads(f.read_text(encoding="utf-8")) for f in box.pending()]
    assert [json.loads(k["envelope"]["body"])["payload"]["text"] for k in kept] == ["answer", "after the answer"]
    assert "permission denied" in kept[0]["failing"] and kept[0]["failing_since"] > 0
    note = held_note(box.held, "the server")
    assert "1 write(s) kept, on T-0001;" in note and "permission denied" in note and "other tickets" in note   # names it
    assert box.waits(lane_of(env("T-0001", "x"))) and not box.waits(lane_of(env("T-0002", "x")))


def test_the_answer_setting_is_yes_or_no():
    import pytest
    from sutradhar_agent import settings
    assert settings.DEFAULTS["answer_starts_work"] == "yes" and settings.parse("answer_starts_work", " No ") == "no"
    with pytest.raises(ValueError):
        settings.parse("answer_starts_work", "sometimes")


def test_a_save_cut_off_before_the_file_is_replaced_is_not_shown_as_made_and_leaves_no_copy(tmp_path, monkeypatch):
    """A stop between writing the record and replacing the file left Changes
    saying a value was saved that the file never held; and each refused save after its copy left that copy behind."""
    import pytest
    from sutradhar_agent import settings
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    f = tmp_path / "settings.json"
    f.write_text('{"parallel": 2}', encoding="utf-8")
    settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
    assert settings.change("parallel", 3)
    kept = tmp_path / "settings-backups"
    copies = sorted(kept.glob("settings.json.*"))

    real = settings.os.replace
    def stop(*a, **k):
        raise KeyboardInterrupt("the machine stopped")         # not an error the save handles: nothing is taken back
    monkeypatch.setattr(settings.os, "replace", stop)
    with pytest.raises(KeyboardInterrupt):
        settings.change("parallel", 4)
    def refuse(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(settings.os, "replace", refuse)
    for _ in range(3):
        with pytest.raises(ValueError):
            settings.change("parallel", 5)
    monkeypatch.setattr(settings.os, "replace", real)
    assert json.loads(f.read_text(encoding="utf-8")) == {"parallel": 3}
    assert sorted(kept.glob("settings.json.*")) == copies, "a save that did not finish leaves no copy"
    shown = settings.changes()
    assert shown[0]["after"] == 4 and shown[0]["made"] is False
    assert shown[1]["after"] == 3 and shown[1]["made"] is True
    assert settings.change("parallel", 6)
    shown = settings.changes()
    assert [c["after"] for c in shown[:3]] == [6, 4, 3] and [c["made"] for c in shown[:3]] == [True, False, True]


def test_a_change_the_file_does_not_hold_says_which_cause_when_the_record_knows(tmp_path, monkeypatch):
    """A save made on the page and later replaced by a hand edit of the file was marked Not in force, "this save was
    cut off before the file was written, so the file never held it": false, the file held it and the hand edit
    replaced it. A save now marks the record once the file holds it, so the page says which: written and changed
    outside the page since, or cut off before it was written. A change recorded before saves were marked is said
    with both causes, since its record cannot tell them apart."""
    from pathlib import Path
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    f = tmp_path / "settings.json"
    f.write_text('{"parallel": 2}', encoding="utf-8")
    settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
    assert settings.change("parallel", 3)
    f.write_text('{"parallel": 4}', encoding="utf-8")                  # the owner's hand edit, after the save
    settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
    last = settings.changes()[0]
    assert last["after"] == 3 and last["made"] is False and last["later"] is False and last["written"] is True
    assert settings.change("parallel", 5)
    earlier = settings.changes()[1]
    assert earlier["after"] == 3 and earlier["made"] is False and earlier["later"] is True and earlier["written"] is True
    # a save cut off between the record and the file: recorded, never marked written
    import pytest
    real = settings.os.replace
    def cut(*a, **k):
        raise KeyboardInterrupt                     # the process stopped there: nothing after it ran
    monkeypatch.setattr(settings.os, "replace", cut)
    with pytest.raises(KeyboardInterrupt):
        settings.change("parallel", 7)
    monkeypatch.setattr(settings.os, "replace", real)
    settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
    shown = settings.changes()[0]
    assert shown["after"] == 7 and shown["made"] is False and shown["written"] is False
    # the file replaced but the mark never written (the process stopped between them), then a hand edit: nothing is
    # proved, so no cause is named, never "it was not written"
    def no_mark(*a, **k):
        raise OSError(28, "No space left on device")
    settings.change("parallel", 8)
    f.write_text('{"parallel": 9}', encoding="utf-8")
    settings._cache.update(file=None, mtime=None, data={}, good=None, error="")
    log = tmp_path / "settings-backups" / "changes.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text("\n".join(l for l in lines if l != lines[-1] or '"written"' not in l) + "\n", encoding="utf-8")
    assert settings.changes()[0]["after"] == 8 and settings.changes()[0]["written"] is False
    repo = Path(__file__).resolve().parent.parent
    page = (repo / "sutradhar_console" / "templates" / "settings.html").read_text(encoding="utf-8")
    assert "<b>Changed since:</b> this save was written" in page and "Not written" not in page and "cut off" not in page
    assert "Either this save was not written, or the setting was changed outside this page; this page cannot tell which." in page
    for doc in ("SETTINGS.md", "CONSOLE.md"):
        text = (repo / "docs" / doc).read_text(encoding="utf-8")
        assert "**Changed since**" in text and "**Not held**" in text and "**Not written**" not in text, doc

def test_a_digit_that_is_no_number_is_refused_in_words_he_can_read():
    """A fix-check of 0.9.89 found a count checked with isdigit() and then given to int(): "²" is a digit to the one
    and no number to the other. The same pair stood here; the refusal was Python's own ("invalid literal for int()"),
    not the sentence the setting promises."""
    import pytest
    for key, bad, says in (("parallel", "²", "a whole number from 1 to"), ("window_wait_at", "9²%", "a whole number of percent"),
                           ("probe_minutes", "15, ³", "up to eight whole numbers"), ("parallel", "1" * 13, "a whole number from 1 to")):
        with pytest.raises(ValueError, match=says):
            settings.parse(key, bad)
    assert settings.parse("parallel", "4") == 4 and settings.parse("window_wait_at", "90%") == 90
