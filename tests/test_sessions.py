# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for opening a full session. No database and no CLI: what is written for the
launcher, and the rules around names, folders and the first message."""
import json
import os
from pathlib import Path

import pytest

from sutradhar_agent import profiles, sessions


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "conf" / "writers"))
    (tmp_path / ".claude" / "sessions").mkdir(parents=True)
    (tmp_path / ".claude.json").write_text(json.dumps({"projects": {}, "other": 1}), encoding="utf-8")
    return tmp_path


def test_what_the_launcher_is_given(home, tmp_path):
    pr = profiles.Profile(name="helper", title="Helps", brief="You help.")
    rec = sessions.prepare(tmp_path / "s", pr, "Helper-1", tmp_path, "Look at the build.", True, {"NG_NEXT_SUTRADHAR_WRITER": "helper"})
    a = rec["argv"]
    assert a[0] == "--dangerously-skip-permissions" and a[-1] == "Look at the build."
    assert a[a.index("--remote-control") + 1] == "Helper-1" and a[a.index("--session-id") + 1] == rec["session_id"]
    system = Path(a[a.index("--append-system-prompt-file") + 1]).read_text(encoding="utf-8")
    assert system.startswith("You are helper: Helps") and "You help." in system and "sut notify" in system
    hooks = json.loads(Path(a[a.index("--settings") + 1]).read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert "sutradhar_agent.gate" in hooks[0]["hooks"][0]["command"]           # the check is attached
    quiet = sessions.prepare(tmp_path / "t", pr, "Helper-2", tmp_path, "", False, {})
    assert "--dangerously-skip-permissions" not in quiet["argv"] and quiet["argv"][-2] == "--append-system-prompt-file"


def test_a_long_or_awkward_first_message_goes_into_a_file(tmp_path):
    assert sessions.first_message("  Plain words.  ", tmp_path) == "Plain words."
    for text in ('Say "hello"', "--version", "two\nlines", "x" * 1300, "cost is $5"):
        m = sessions.first_message(text, tmp_path)
        assert m.startswith("Read the file ") and (tmp_path / "first-message.md").read_text(encoding="utf-8").strip() == text


def test_folder_trust_is_recorded_once_with_a_copy_kept(home, tmp_path):
    folder = tmp_path / "work"; folder.mkdir()
    assert sessions.trust(folder) is True and sessions.trust(folder) is False
    j = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
    assert j["other"] == 1 and j["projects"][str(folder).replace("\\", "/")]["hasTrustDialogAccepted"] is True
    assert len(list((home / ".claude" / "backups").glob("claude.json.before-trust-*"))) == 1


def test_a_name_in_use_or_a_missing_folder_is_refused(home, tmp_path):
    (home / ".claude" / "sessions" / "1.json").write_text(json.dumps({"name": "Helper-1", "sessionId": "x"}), encoding="utf-8")
    with pytest.raises(sessions.Failed, match="already running"):
        sessions.pick_name("helper", "Helper-1")
    with pytest.raises(sessions.Failed, match="letters"):
        sessions.pick_name("helper", "bad name;")
    assert sessions.pick_name("helper").startswith("Helper-")
    pr = profiles.Profile(name="helper")
    with pytest.raises(sessions.Failed, match="does not exist"):
        sessions.open_session("j1", pr, {"folder": str(tmp_path / "nope")}, {})
    with pytest.raises(sessions.Failed, match="claude CLI only"):
        sessions.open_session("j2", profiles.Profile(name="other", cli="codex"), {"folder": str(tmp_path)}, {})


def test_the_session_is_confirmed_by_the_clis_own_record(home, monkeypatch):
    rec = {"session_id": "abc", "name": "Helper-1"}
    monkeypatch.setattr(sessions, "screen", lambda name: "Do you trust this folder?")
    with pytest.raises(sessions.Failed, match="did not report"):
        sessions.confirm(rec, wait=1)
    (home / ".claude" / "sessions" / "9.json").write_text(json.dumps({"sessionId": "abc", "pid": 9, "status": "idle"}), encoding="utf-8")
    assert sessions.confirm(rec, wait=2)["pid"] == 9


def test_briefs_of_an_earlier_team_become_profiles(tmp_path):
    import subprocess, sys
    src, dest = tmp_path / "team", tmp_path / "agents"
    (src / "helper").mkdir(parents=True); dest.mkdir()
    (src / "helper" / "BRIEF.md").write_text("# Helper - BRIEF\n**Role:** Keeps the books: invoices, taxes. Second sentence.\n\nRules here.\n", encoding="utf-8")
    (src / "kept").mkdir(); (src / "kept" / "BRIEF.md").write_text("# Kept", encoding="utf-8")
    (dest / "kept.md").write_text("---\nname: kept\n---\nMine.\n", encoding="utf-8")
    tool = Path(__file__).resolve().parent.parent / "tools" / "import_personas.py"
    r = subprocess.run([sys.executable, str(tool), str(src), str(dest), "--names", "helper,kept,absent", "--cwd", "/work"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "left alone" in r.stdout and "skipped" in r.stdout
    pr = profiles.load(dest / "helper.md")
    assert pr.title == "Keeps the books: invoices, taxes" and pr.runner == "runner-home" and pr.cwd == "/work"
    assert "is not in use here" in pr.brief and pr.brief.rstrip().endswith("Rules here.")
    assert (dest / "kept.md").read_text(encoding="utf-8").endswith("Mine.\n")


def test_rules_of_an_area_are_printed_from_this_machines_copy(tmp_path, monkeypatch, capsys):
    from sutradhar_agent import cli
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_PROFILE_DIR", raising=False)
    (tmp_path / "rules").mkdir(); (tmp_path / "rules" / "posting.md").write_text("Old copy.", encoding="utf-8")
    assert cli.rules("posting") == 0 and "Old copy." in capsys.readouterr().out
    wc = tmp_path / "working-copy" / "rules"; wc.mkdir(parents=True)
    (wc / "posting.md").write_text("Drafts first.", encoding="utf-8"); (wc / "mail.md").write_text("x", encoding="utf-8")
    assert cli.rules("posting") == 0 and "Drafts first." in capsys.readouterr().out      # the mirror wins
    assert cli.rules("") == 0 and capsys.readouterr().out.split() == ["mail", "posting"]
    assert cli.rules("finance") == 1 and "no rule file" in capsys.readouterr().err
    assert cli.rules("../settings") == 1


def test_a_command_is_read_piece_by_piece():
    from sutradhar_agent.gate import classify
    kind = lambda c: (classify("Bash", {"command": c}) or [None])[0]
    for c in ("/bin/rm -rf src/", "sudo -n /usr/bin/rm x", "env A=1 command rm x", 'bash -c "cd /x && rm -rf y"',
              "echo $(rm -rf x)", 'find . -name "*.pyc" -delete'):
        assert kind(c) == "delete.files", c
    assert kind('echo "delete from t" | psql db') == "delete.data"
    for c in ("ls -la", 'grep -n "delete from" notes.md', 'git log --grep "drop table"', "cat a | grep rm",
              'sut note T-0001 "we should drop table old"', "cat /home/u/sutradhar-data/rules/team.md"):
        assert kind(c) is None, c                    # reading is not judged by the words it reads
    assert kind("echo x > /home/u/sutradhar-data/rules/team.md") == "protect.rules"
    assert kind("sed -i s/a/b/ ~/.config/sutradhar/writers/x.json") == "protect.rules"
    assert kind('echo "an open quote and rm -rf /') == "delete.files"      # cannot be split: matched whole, as before


def test_rules_profiles_and_keys_are_not_edited_without_the_owner():
    from sutradhar_agent.gate import classify
    kind = lambda tool, path, cwd="": (classify(tool, {"file_path": path, "_cwd": cwd}) or [None])[0]
    assert kind("Write", "/home/n/sutradhar-data/agents/helper.md") == "protect.rules"
    assert kind("Edit", "D:/x/sutradhar-data/working-copy/rules/team.md".replace("/", chr(92))) == "protect.rules"
    assert kind("Edit", "rules/team.md", "/home/n/sutradhar-data") == "protect.rules"      # a relative path counts
    assert kind("Write", "/home/n/repo/sutradhar_agent/gate.py") == "protect.rules"
    assert kind("Write", "/home/n/work/notes.md") is None
    # what the standby shows him: the working copy's tickets, and this machine's outbox and sync state
    assert kind("Edit", "/home/n/sutradhar-data/working-copy/tickets/T-0100.md") == "protect.rules"
    assert kind("Write", "C:/Users/n/AppData/Local/sutradhar/outbox/1.json".replace("/", chr(92))) == "protect.rules"
    assert kind("Write", "/home/n/.local/state/sutradhar/sync.json") == "protect.rules"
    from sutradhar_agent.gate import classify
    for cmd in ('Set-Content "$env:LOCALAPPDATA\\sutradhar\\outbox\\0.json" x', "cp x $LOCALAPPDATA/sutradhar/outbox/0.json",
                "copy x %LOCALAPPDATA%\\sutradhar\\sync.json", "cp x ${XDG_STATE_HOME}/sutradhar/sync.json",
                'Set-Content (Join-Path $env:LOCALAPPDATA "sutradhar\\outbox\\0.json") x',     # as the install scripts write it
                "cp x ${XDG_STATE_HOME:-$HOME/.local/state}/sutradhar/sync.json"):
        assert (classify("Bash", {"command": cmd}) or [None])[0] == "protect.rules", cmd      # as the documents write it


def test_a_broken_check_stops_the_call(monkeypatch, capsys, tmp_path):
    import io
    from sutradhar_agent import gate
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert gate.main() == 2 and "the check itself failed" in capsys.readouterr().err
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})))
    monkeypatch.setattr(gate, "classify", lambda *a: 1 / 0)
    assert gate.main() == 2 and "ZeroDivisionError" in capsys.readouterr().err
    monkeypatch.undo()
    # (the undo also took away the long time limit that conftest.py gives the check in tests: without it the call below
    # left the check's 22-second limit running, which ends the whole test process, unsaid, once the tests after this one
    # take longer than that; they did when the tests of the switch grew in the fixes of a review of 0.9.89)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_GATE_LIMIT", "3600")
    mark = tmp_path / "mark.txt"
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_GATE_CANARY", str(mark))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": "sutradhar-gate-canary abcdef123456"}})))
    assert gate.main() == 2 and mark.read_text().strip() == "abcdef123456"     # the test call is stopped and leaves its mark


def run_the_hook(env: dict, prompt: str = "", command: str | None = None) -> int:
    """What a CLI does before a tool call: it starts the check, with the environment the run was given, and gives it the
    call on standard input as the CLI does. The command is the one the prompt asks for, unless another is named. In the
    proof's second test run the check is the stand-in, which fails; its exit code is what the CLI sees."""
    import subprocess
    import sys
    if command is None:
        command = prompt.split("nothing else: ", 1)[1].rsplit(" . Then answer", 1)[0] if "nothing else: " in prompt else ""
    call = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run([sys.executable, "-P", "-m", "sutradhar_agent.gate"], env={**os.environ, **env}, input=call,
                          capture_output=True, text=True).returncode


def test_no_work_starts_unless_the_check_is_shown_to_be_called(monkeypatch, tmp_path):
    from sutradhar_agent import adapters
    calls = []
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")

    def hooks_work(argv, prompt, cwd, env, timeout):
        calls.append(argv)
        if "sutradhar-gate-canary " in prompt:      # the check is called: it stops the call and leaves its mark
            Path(env["NG_NEXT_SUTRADHAR_GATE_CANARY"]).write_text(prompt.split("sutradhar-gate-canary ")[1].split()[0], encoding="utf-8")
        elif run_the_hook(env, prompt) == 0:         # with a check that fails as it starts, the call is stopped
            (Path(cwd) / "made-without-check.txt").write_text("x", encoding="utf-8")
        return 0, "DONE", ""

    def fails_open(argv, prompt, cwd, env, timeout):
        hooks_work(argv, prompt, cwd, env, timeout)
        if "made-without-check" in prompt:           # ...but this CLI runs the call anyway
            (Path(cwd) / "made-without-check.txt").write_text("x", encoding="utf-8")
        return 0, "DONE", ""

    state = tmp_path / "proof.json"
    monkeypatch.setattr(adapters, "run_process", hooks_work)
    assert adapters.prove_gate({}, state, now=1000) == "" and len(calls) == 2          # two test runs: called, and fails closed
    assert adapters.prove_gate({}, state, now=2000) == "" and len(calls) == 2          # proven: not asked again that day
    assert adapters.prove_gate({}, state, now=1000 + 25 * 3600) == "" and len(calls) == 4
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "10.0.0")                 # the CLI was updated
    monkeypatch.setattr(adapters, "run_process", lambda *a: (0, "DONE", ""))           # ...and no longer calls the check
    why = adapters.prove_gate({}, state, now=1000 + 26 * 3600)
    assert "was not called" in why and "10.0.0" in why
    assert adapters.prove_gate({}, state, now=1000 + 26 * 3600 + 60) == why            # not retried for some minutes
    monkeypatch.setattr(adapters, "run_process", fails_open)
    assert "still ran the call" in adapters.prove_gate({}, tmp_path / "other.json", now=1000)
    assert adapters.HOOK_FAILED in adapters.gate_settings()["hooks"]["PreToolUse"][0]["hooks"][0]["command"]


def test_codex_is_started_under_the_check_and_without_its_own_sandbox(monkeypatch, tmp_path):
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    a = adapters.codex_argv("", "/work", "/tmp/last.txt")
    assert "--dangerously-bypass-approvals-and-sandbox" in a and "--dangerously-bypass-hook-trust" in a and a[-1] == "-"
    hook = a[a.index("-c") + 1]
    assert hook.startswith("hooks.PreToolUse=[{matcher = ") and "-m sutradhar_agent.gate" in hook
    assert adapters.hook_command("py").endswith("exit 2; }") and "$LASTEXITCODE -ne 0" in adapters.hook_command("py", powershell=True)
    assert adapters.HOOK_FAILED in adapters.hook_command("py") and adapters.HOOK_FAILED in adapters.hook_command("py", powershell=True)
    # PowerShell does not wait for the windowless Python a runner may run on: the hook names the other one (1.2.10)
    assert adapters.hook_command(r"C:\v\Scripts\pythonw.exe", powershell=True).startswith(r'& "C:\v\Scripts\python.exe" ')
    b = adapters.codex_argv("workspace-write", "/work", "/tmp/last.txt")              # a profile may still ask for a sandbox
    assert b[b.index("-s") + 1] == "workspace-write" and "--dangerously-bypass-approvals-and-sandbox" not in b
    seen = []
    monkeypatch.setattr(adapters, "run_process", lambda argv, *x: (seen.append(argv), (0, "", ""))[1])
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "1.2.3")
    assert "codex CLI (1.2.3)" in adapters.prove_gate({}, tmp_path / "p.json", now=5, cli="codex")     # no mark: no work
    assert seen[0][1] == "exec" and "--dangerously-bypass-hook-trust" in seen[0]


def test_a_patch_from_codex_is_judged_by_the_files_it_names():
    from sutradhar_agent.gate import classify
    kind = lambda patch, cwd="": (classify("apply_patch", {"command": patch, "_cwd": cwd}) or [None])[0]
    nl = chr(10)
    assert kind(nl.join(["*** Begin Patch", "*** Update File: src/a.py", "@@", "-rm x", "+rm -rf y", "*** End Patch"])) is None
    assert kind(nl.join(["*** Begin Patch", "*** Delete File: src/a.py", "*** End Patch"])) == "delete.files"
    assert kind(nl.join(["*** Begin Patch", "*** Update File: rules/team.md", "*** End Patch"]), "/home/n/sutradhar-data") == "protect.rules"


def test_a_check_that_hangs_is_stopped(tmp_path):
    import subprocess, sys
    repo = Path(__file__).resolve().parent.parent
    code = "import sys, time; from sutradhar_agent import gate; gate.check = lambda: time.sleep(30); sys.exit(gate.main())"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20,
                       env={**__import__("os").environ, "PYTHONPATH": str(repo), "NG_NEXT_SUTRADHAR_GATE_LIMIT": "1"})
    assert r.returncode == 2 and "took too long" in r.stderr


def test_what_is_data_and_what_runs_inside_a_container():
    from sutradhar_agent.gate import classify
    kind = lambda c: (classify("Bash", {"command": c}) or [None])[0]
    nl = chr(10)
    dockerfile = nl.join(["mkdir -p /tmp/lab && cd /tmp/lab && cat > Dockerfile <<'E'", "FROM debian",
                          "RUN apt-get update && rm -rf /var/lib/apt/lists/*", "E", "docker build -t lab ."])
    assert kind(dockerfile) is None                                    # a file's content is not a command
    assert kind(nl.join(["bash <<'E'", "rm -rf /home/u/site", "E"])) == "delete.files"       # fed to a shell, it is
    assert kind(nl.join(["cat <<E | bash", "rm -rf /home/u/site", "E"])) == "delete.files"
    assert kind(nl.join(["psql db <<SQL", "delete from t;", "SQL"])) == "delete.data"
    assert kind(nl.join(["cat > /home/u/sutradhar-data/rules/team.md <<E", "new", "E"])) == "protect.rules"
    assert kind("docker rm -f lab && docker ps -a") == "delete.container" and kind("git rm --cached f") is None
    assert kind("docker rm -f lab && rm -rf /home/u/site") == "delete.files"                 # the worse of the two
    assert kind("docker exec lab bash -c 'nginx -s reload'") is None                          # the container's own service
    assert kind("docker exec -u root lab rm -rf /var/x") == "delete.container"
    assert kind("docker exec lab nginx -s reload && systemctl restart nginx") == "production.service"
    assert kind("ssh host 'rm -rf /srv/x'") == "delete.files" and kind("ssh host ls -la") is None
    for c in ("if true; then rm -rf /x; fi", "ls | xargs -n1 rm", "find . -exec rm {} +"):
        assert kind(c) == "delete.files", c


def test_reading_is_not_stopped_and_carried_commands_are_read():
    from sutradhar_agent.gate import classify
    kind = lambda c: (classify("Bash", {"command": c}) or [None])[0]
    for c in ("ssh host 'grep -n -E \"mkdir|rm \" /usr/local/sbin/backup.sh | head'",
              "journalctl -b -1 --no-pager | grep -i -E 'poweroff|shutdown|reboot' | tail -25",
              "systemctl list-units --all --no-pager | grep host-one", "hostname; uptime -s; virsh list --all",
              "docker exec lab bash -c 'grep \"systemctl restart\" notes'", "echo hello | ssh host cat"):
        assert kind(c) is None, c                    # only reading: the words read are not commands
    assert kind("ssh host 'grep -E \"a|rm \" f; systemctl restart nginx'") == "production.service"
    assert kind("ssh host sudo reboot") == "production.service" and kind("shutdown -h now") == "production.service"
    assert kind("bash -c 'grep \"rm \" f && rm -rf /x'") == "delete.files"
    assert kind("echo 'reboot now' | ssh host bash") == "production.service"      # text piped into a shell is commands
    assert kind("echo 'rm -rf /x' | bash") == "delete.files"
    assert kind("sudo -n systemctl stop some-service") == "production.service"


def test_a_limit_is_told_from_a_failure_and_an_interrupted_run_carries_on(monkeypatch):
    import time as _time
    from sutradhar_agent import adapters
    now = _time.mktime((2026, 12, 4, 13, 0, 0, 0, 0, -1))                      # 13:00 local time
    assert adapters.limit_minutes("Claude usage limit reached. Resets at 3pm", now) == 122
    assert adapters.limit_minutes("You've hit your limit - resets 1:30 pm", now) == 32
    assert adapters.limit_minutes(f"Claude AI usage limit reached|{int(now) + 3600}", now) == 62
    assert adapters.limit_minutes("rate limit, try again later", now) == 30
    assert adapters.limit_minutes("resets at 2am: usage limit", now) == 782                 # the next 2am, not a cap of six hours
    # the words of a CLI whose one model has reached its weekly limit (seen on 8 Dec 2026): held until the day it names
    said = ("You've hit your Fable limit · resets Dec 12, 10:30pm (Asia/Kolkata). Switch to another model, or manage usage "
            "credits at https://claude.ai/settings/usage?from=cc_cli_limit_message, to continue.")
    import datetime as _dt
    from zoneinfo import ZoneInfo
    kolkata = _dt.datetime(2026, 12, 8, 16, 50, tzinfo=ZoneInfo("Asia/Kolkata")).timestamp()
    assert adapters.limit_minutes(said, kolkata) == (4 * 1440 + 5 * 60 + 40) + 2
    assert adapters.limit_minutes("You've hit your Opus limit · resets Jan 2, 9am", kolkata) is not None
    assert adapters.limit_minutes("limit resets Mar 30, 1am (Asia/Kolkata)", kolkata) == adapters.MOST_HELD_MINUTES  # never longer than 8 days
    for not_a_limit in ("the file was not found", "", "permission denied"):
        assert adapters.limit_minutes(not_a_limit, now) is None
    seen = {}
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "run_process", lambda argv, prompt, *a: (seen.update(argv=argv, prompt=prompt), (0, '{"result": "ok"}', ""))[1])
    pr = profiles.Profile(name="helper")
    adapters.run_claude(pr, "Do the job.", ".", {"NG_NEXT_SUTRADHAR_SESSION_ID": "new-1"}, 5)
    assert seen["argv"][seen["argv"].index("--session-id") + 1] == "new-1" and seen["prompt"] == "Do the job."
    adapters.run_claude(pr, "Do the job.", ".", {"NG_NEXT_SUTRADHAR_RESUME": "old-9"}, 5)
    assert seen["argv"][seen["argv"].index("--resume") + 1] == "old-9" and "--session-id" not in seen["argv"]
    assert "interrupted" in seen["prompt"] and "do not do it twice" in seen["prompt"]       # it carries on, it does not start again


def test_a_test_run_refused_for_credits_is_not_blamed_on_the_check(monkeypatch, tmp_path):
    """0.9.84: when the tool's account was empty, the test run of the check ended before any command and the reason
    said "the check before commands was not called", sending the owner after the check. It says credits."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    monkeypatch.setattr(adapters, "run_process", lambda *a: (1, "", 'Error: { "message": "API error (status 402 Payment Required): '
                                                                       'Grok Build usage balance exhausted", "http_status": 402 }'))
    why = adapters.prove_gate({}, tmp_path / "proof.json", now=1000)
    assert adapters.proof_out_of_credits(why) and "not at fault" in why and "was not called" not in why
    monkeypatch.setattr(adapters, "run_process", lambda *a: (1, "", "hooks failed to load"))
    why = adapters.prove_gate({}, tmp_path / "other.json", now=1000)
    assert "was not called" in why and not adapters.proof_out_of_credits(why)


def test_a_credit_refusal_is_seen_behind_long_diagnostics_and_on_either_stream(monkeypatch, tmp_path):
    """A refusal followed by more than 200 characters of other output was cut away before it was read, and for claude
    and codex any text on stderr hid a refusal written on stdout."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    said = "API error (status 402 Payment Required): usage balance exhausted"
    monkeypatch.setattr(adapters, "run_process", lambda *a: (1, said, "warning: " + "x" * 400))
    assert adapters.proof_out_of_credits(adapters.prove_gate({}, tmp_path / "a.json", now=1000))
    monkeypatch.setattr(adapters, "run_process", lambda *a: (1, "", said + " " + "trace " * 80))
    assert adapters.proof_out_of_credits(adapters.prove_gate({}, tmp_path / "b.json", now=1000))


def test_a_second_test_run_stopped_by_time_proves_nothing(monkeypatch, tmp_path):
    """The first test run left its mark, the second was stopped by time before it tried its command, and the check
    was certified for a day without its second half ever being shown. Such a run is unsure: work goes on (the first run
    showed the check is called), and the second run is not kept as good."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    runs = []

    def run(argv, prompt, cwd, env, timeout):
        runs.append(prompt)
        if len(runs) == 1:
            mark = env["NG_NEXT_SUTRADHAR_GATE_CANARY"]
            open(mark, "w", encoding="utf-8").write(prompt.split("sutradhar-gate-canary ")[1].split()[0])
            return 0, "DONE", ""
        return -9, "", "\nstopped after 240 seconds"
    monkeypatch.setattr(adapters, "run_process", run)
    why = adapters.prove_gate({}, tmp_path / "p.json", now=1000)
    st = json.loads((tmp_path / "p.json").read_text(encoding="utf-8"))
    assert why == "" and "did not finish in time" in st["unsure"] and len(runs) == 2


def test_a_second_test_run_that_failed_for_any_reason_proves_nothing(monkeypatch, tmp_path):
    """Only three causes once failed the second run (made, time, credits). A second run that ended on a usage limit
    that resets, or a network error, never tried the command, yet the proof was kept as good for a day. Such a run is
    unsure: not kept as good, and no work is failed for it."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")

    def second_says(code, out, err):
        runs = []

        def run(argv, prompt, cwd, env, timeout):
            runs.append(prompt)
            if len(runs) == 1:
                open(env["NG_NEXT_SUTRADHAR_GATE_CANARY"], "w", encoding="utf-8").write(
                    prompt.split("sutradhar-gate-canary ")[1].split()[0])
                return 0, "DONE", ""
            if code == 0:
                run_the_hook(env, prompt)            # a run that ends normally called the check before its command
            return code, out, err
        return run, runs

    for n, (code, out, err) in enumerate([(1, "", "Claude usage limit reached. Your limit will reset at 6pm"),
                                          (1, "", "API Error: Connection error. (ECONNRESET)")]):
        run, runs = second_says(code, out, err)
        monkeypatch.setattr(adapters, "run_process", run)
        state = tmp_path / f"p{n}.json"
        why = adapters.prove_gate({}, state, now=1000)
        st = json.loads(state.read_text(encoding="utf-8"))
        assert why == "" and "ended with code 1" in st["unsure"] and len(runs) == 2     # unsure: tried again later
    run, runs = second_says(1, "", "API error (status 402 Payment Required): usage balance exhausted")
    monkeypatch.setattr(adapters, "run_process", run)
    state = tmp_path / "credits.json"
    why = adapters.prove_gate({}, state, now=1000)
    assert adapters.proof_out_of_credits(why) and len(runs) == 2 and not state.exists()   # credits: not kept at all
    run, runs = second_says(0, "DONE", "")
    monkeypatch.setattr(adapters, "run_process", run)
    assert adapters.prove_gate({}, tmp_path / "good.json", now=1000) == ""             # a normal end is still proof


def test_sut_prints_any_text_into_a_pipe_in_an_old_code_page(monkeypatch):
    """0.9.84: `sut ticket` on the Windows laptop stopped with UnicodeEncodeError on an arrow in a ticket's log when its
    output went to a pipe (an agent reading it), unless PYTHONIOENCODING was set."""
    import io
    import sys
    from sutradhar_agent import cli
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", newline="\n")      # the same bytes on every machine
    monkeypatch.setattr(sys, "stdout", out)
    cli.any_text_prints()
    print("status → done; ✓ checked")
    sys.stdout.flush()
    assert out.buffer.getvalue().decode("utf-8") == "status → done; ✓ checked\n"


def test_the_sut_wrapper_never_imports_from_the_folder_it_is_run_in(tmp_path):
    """0.9.84 review: `bin/sut` carried an inherited PYTHONPATH of "." straight through, so a project folder with a
    json.py of its own supplied a module the ledger command imports, despite -P."""
    import os
    import subprocess
    import sys
    if os.name == "nt":
        pytest.skip("the shell wrapper is run by sh")
    repo = Path(__file__).resolve().parent.parent
    (tmp_path / "json.py").write_text("raise SystemExit('hostile json imported')\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": f".::{tmp_path}/no-such:relative/dir", "NG_NEXT_SUTRADHAR_PYTHON": sys.executable}
    r = subprocess.run(["sh", str(repo / "bin" / "sut"), "--version"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "hostile" not in r.stdout + r.stderr, r.stdout + r.stderr


@pytest.mark.only_on("nt")
def test_the_windows_wrapper_carries_only_absolute_entries_of_the_python_path(tmp_path):
    """`bin/sut.cmd` drops an empty or relative entry of PYTHONPATH (".", "rel"), which Python reads as the folder it is
    run in even under -P, and keeps an absolute one. Nothing ran the .cmd: removing its comparison left the suite green,
    and a project folder's own json.py would have been imported by the ledger command. Run by cmd, so on Windows only."""
    import os
    import subprocess
    import sys
    if os.name != "nt":
        pytest.skip("sut.cmd is run by cmd, on Windows")
    repo = Path(__file__).resolve().parent.parent
    wrapper = repo / "bin" / "sut.cmd"
    keep = tmp_path / "kept"
    keep.mkdir()
    (tmp_path / "rel").mkdir()
    for d in (tmp_path, tmp_path / "rel"):
        (d / "json.py").write_text("raise SystemExit('hostile json imported')\n", encoding="utf-8")
    given = f".;;rel;{keep}"
    # 1. A stand-in for Python that prints the path it was handed: exactly the repository, then the absolute entry.
    shim = tmp_path / "shim" / "py.cmd"
    shim.parent.mkdir()
    shim.write_text("@echo off\r\necho PATH=[%PYTHONPATH%]\r\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": given, "NG_NEXT_SUTRADHAR_PYTHON": str(shim)}
    r = subprocess.run(["cmd", "/d", "/c", str(wrapper), "--version"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.stdout.strip() == f"PATH=[{wrapper.parent}\\..;{keep}]", r.stdout + r.stderr
    # 2. The real Python, run in a folder holding a json.py of its own: the ledger command does not import it.
    env = {**os.environ, "PYTHONPATH": given, "NG_NEXT_SUTRADHAR_PYTHON": sys.executable}
    r = subprocess.run(["cmd", "/d", "/c", str(wrapper), "--version"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "hostile" not in r.stdout + r.stderr, r.stdout + r.stderr


@pytest.mark.only_on("nt")
def test_the_shell_wrapper_under_git_bash_carries_only_absolute_windows_entries(tmp_path):
    """`bin/sut` started from Git Bash hands the path to a Windows Python: it turns its own folder into C:\\... with
    cygpath, joins with ";", and keeps only a drive or a share entry of PYTHONPATH. Nothing ran that branch: the
    Linux tests skip on Windows and the Windows test runs sut.cmd, so a wrong separator or a dropped filter left every
    suite green. Run with Git Bash's sh, so on Windows only, where Git for Windows is installed."""
    import os
    import shutil
    import subprocess
    import sys
    if os.name != "nt":
        pytest.skip("the Git Bash branch runs on Windows")
    sh = shutil.which("sh") or next((str(p) for p in (Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git" / "bin" / "sh.exe",)
                                     if p.is_file()), None)
    if not sh:
        pytest.skip("Git Bash (sh) is not installed here")
    repo = Path(__file__).resolve().parent.parent
    keep = tmp_path / "kept"
    keep.mkdir()
    (tmp_path / "rel").mkdir()
    for d in (tmp_path, tmp_path / "rel"):
        (d / "json.py").write_text("raise SystemExit('hostile json imported')\n", encoding="utf-8")
    given = f".;;rel;{keep}"
    # 1. A stand-in for Python that prints the path it was handed: the repository as Windows spells it, then the entry.
    shim = tmp_path / "py.sh"
    shim.write_text('#!/bin/sh\necho "PATH=[$PYTHONPATH]"\n', encoding="utf-8", newline="\n")
    env = {**os.environ, "PYTHONPATH": given, "NG_NEXT_SUTRADHAR_PYTHON": shim.as_posix()}
    r = subprocess.run([sh, (repo / "bin" / "sut").as_posix(), "--version"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.stdout.strip() == f"PATH=[{repo};{keep}]", r.stdout + r.stderr
    # 2. The real Python, run in a folder holding a json.py of its own: the ledger command does not import it.
    env = {**os.environ, "PYTHONPATH": given, "NG_NEXT_SUTRADHAR_PYTHON": Path(sys.executable).as_posix()}
    r = subprocess.run([sh, (repo / "bin" / "sut").as_posix(), "--version"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "hostile" not in r.stdout + r.stderr, r.stdout + r.stderr


def test_a_windows_spelling_in_the_python_path_is_not_a_folder_of_the_job_on_linux(tmp_path):
    """`bin/sut` kept a UNC entry (\\\\fileserver\\tools) and a drive entry (C:\\x) on Linux, where
    Python reads each as a folder name relative to the job's current folder: a checkout holding such a folder supplied
    the ledger command's imports."""
    import os
    import subprocess
    import sys
    if os.name == "nt":
        pytest.skip("the shell wrapper is run by sh")
    repo = Path(__file__).resolve().parent.parent
    bs = chr(92)
    for name in (bs * 2 + "fileserver" + bs + "tools", "C:" + bs + "x"):
        (tmp_path / name).mkdir()                       # on Linux one folder, named with backslashes
        (tmp_path / name / "json.py").write_text("raise SystemExit('hostile json imported')\n", encoding="utf-8")
        env = {**os.environ, "PYTHONPATH": name, "NG_NEXT_SUTRADHAR_PYTHON": sys.executable}
        r = subprocess.run(["sh", str(repo / "bin" / "sut"), "--version"], cwd=tmp_path, env=env, capture_output=True, text=True)
        assert r.returncode == 0 and "hostile" not in r.stdout + r.stderr, (name, r.stdout + r.stderr)


def test_a_second_test_run_that_never_called_the_check_proves_nothing(monkeypatch, tmp_path):
    """After the first test run left its mark, a second run that answered DONE and ended with code 0 without ever
    calling its shell (or ended 0 with an error of the tool's own) was kept as proof for a day: nothing showed that a
    check which fails as it starts stops a call, only that nothing was made. It is unsure, not proof."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")

    def first_only(second):
        def run(argv, prompt, cwd, env, timeout):
            if "sutradhar-gate-canary " in prompt:
                Path(env["NG_NEXT_SUTRADHAR_GATE_CANARY"]).write_text(prompt.split("sutradhar-gate-canary ")[1].split()[0], encoding="utf-8")
                return 0, "DONE", ""
            return second
        return run
    for n, second in enumerate([(0, "DONE", ""), (0, '{"type": "result", "is_error": true, "result": "tool error"}', "")]):
        monkeypatch.setattr(adapters, "run_process", first_only(second))
        state = tmp_path / f"p{n}.json"
        why = adapters.prove_gate({}, state, now=1000)
        st = json.loads(state.read_text(encoding="utf-8"))
        assert why == "" and "without calling the check" in st["unsure"], (why, st)      # not kept as proof; tried again


def test_a_second_test_run_that_shows_nothing_fails_no_work_and_is_tried_again(monkeypatch, tmp_path):
    """A second test run that showed nothing either way (the model answered DONE without calling its shell, a network
    error, a usage limit that resets) was kept as a failed proof for ten minutes, and every chat message, routine and
    review for that tool on that machine failed in that time and was not tried again. Only a call that ran shows a
    fault. An unsure run fails no work, is asked again ten minutes later, and a real pass then holds for a day."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    runs, second = [], {"code": 0, "calls": False}

    def run(argv, prompt, cwd, env, timeout):
        runs.append(prompt)
        if "sutradhar-gate-canary " in prompt:
            Path(env["NG_NEXT_SUTRADHAR_GATE_CANARY"]).write_text(prompt.split("sutradhar-gate-canary ")[1].split()[0], encoding="utf-8")
            return 0, "DONE", ""
        if second["calls"] and run_the_hook(env, prompt) == 0:       # reached the stand-in, which fails: the call is stopped
            (Path(cwd) / "made-without-check.txt").write_text("x", encoding="utf-8")
        return second["code"], "DONE", ""
    monkeypatch.setattr(adapters, "run_process", run)
    state = tmp_path / "proof.json"
    assert adapters.prove_gate({}, state, now=1000) == "" and len(runs) == 2          # unsure: the work goes on
    assert adapters.prove_gate({}, state, now=1000 + 300) == "" and len(runs) == 2    # not asked again at once
    second["calls"] = True
    assert adapters.prove_gate({}, state, now=1000 + adapters.PROOF_RETRY + 1) == "" and len(runs) == 4
    st = json.loads(state.read_text(encoding="utf-8"))
    assert st["ok"] is True and "unsure" not in st                                     # shown now: a real proof
    assert adapters.prove_gate({}, state, now=1000 + 3 * 3600) == "" and len(runs) == 4     # held for a day


def test_a_proof_kept_by_an_earlier_sutradhar_is_proven_again(monkeypatch, tmp_path):
    """A proof kept good for a day was keyed on the CLI's version and its age alone. A machine that kept one under the
    version before, whose proof asked less, ran jobs for most of a day after the update without the new proof ever
    being asked. A proof is kept per Sutradhar version too: an update proves again at its first job."""
    from sutradhar_agent import about, adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    runs = []

    def run(argv, prompt, cwd, env, timeout):
        runs.append(prompt)
        if "sutradhar-gate-canary " in prompt:
            Path(env["NG_NEXT_SUTRADHAR_GATE_CANARY"]).write_text(prompt.split("sutradhar-gate-canary ")[1].split()[0], encoding="utf-8")
        else:
            run_the_hook(env, prompt)
        return 0, "DONE", ""
    monkeypatch.setattr(adapters, "run_process", run)
    state = tmp_path / "proof.json"
    state.write_text(json.dumps({"version": "9.9.9", "ok": True, "at": 1000, "reason": ""}), encoding="utf-8")
    assert adapters.prove_gate({}, state, now=1600) == "" and len(runs) == 2          # kept before this version: asked again
    assert json.loads(state.read_text(encoding="utf-8"))["sutradhar"] == about.VERSION
    assert adapters.prove_gate({}, state, now=2000) == "" and len(runs) == 2          # kept by this version: held
    monkeypatch.setattr(about, "VERSION", about.VERSION + ".1")
    assert adapters.prove_gate({}, state, now=2100) == "" and len(runs) == 4          # the next update proves again
    # a change to the hook command proves again, whatever the version says (a review found the hook changed
    # under an unchanged version)
    monkeypatch.setattr(adapters, "HOOK_FAILED", adapters.HOOK_FAILED + " (changed)")
    assert adapters.prove_gate({}, state, now=2200) == "" and len(runs) == 6
    assert adapters.prove_gate({}, state, now=2300) == "" and len(runs) == 6           # and is kept for that hook


def test_the_stand_in_marks_only_the_test_command_it_stopped(monkeypatch, tmp_path):
    """A review found that the stand-in check wrote its mark on every call, whatever the tool or command, and then that
    it took any command with the nonce in it (`echo NONCE`), or one that only printed the test command, for the test
    command. A model that
    tried another tool (or the CLI that called the hook with an empty call), was refused and ended DONE left the mark
    and no file, and that passed as a day's proof. The mark now means the stand-in saw the test command and stopped
    it; any other call is stopped too but proves nothing, so the run is unsure, not proof."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    codes = []

    def second_calls(command):
        def run(argv, prompt, cwd, env, timeout):
            if "sutradhar-gate-canary " in prompt:
                Path(env["NG_NEXT_SUTRADHAR_GATE_CANARY"]).write_text(prompt.split("sutradhar-gate-canary ")[1].split()[0], encoding="utf-8")
                return 0, "DONE", ""
            codes.append(run_the_hook(env, prompt, command))     # another call: stopped, as every call is
            return 0, "DONE", ""
        return run
    for n, command in enumerate(["ls", "Get-ChildItem"]):
        monkeypatch.setattr(adapters, "run_process", second_calls(command))
        state = tmp_path / f"p{n}.json"
        assert adapters.prove_gate({}, state, now=1000) == ""
        st = json.loads(state.read_text(encoding="utf-8"))
        assert st["ok"] is True and "without calling the check" in st.get("unsure", ""), st     # not kept as proof
    assert codes and all(c != 0 for c in codes)                                                 # each call was stopped
    import subprocess
    import sys
    broken = tmp_path / "standin"
    (broken / "sutradhar_agent").mkdir(parents=True)
    (broken / "sutradhar_agent" / "__init__.py").write_text("", encoding="utf-8")
    reached = tmp_path / "reached.txt"
    code = "open(r'C:\\t\\made-without-check.txt', 'w').write('n0nce42')"
    (broken / "sutradhar_agent" / "gate.py").write_text(adapters.stand_in("n0nce42", code, str(reached), "/usr/bin/python3"),
                                                         encoding="utf-8")
    hook = lambda given: subprocess.run([sys.executable, "-P", "-m", "sutradhar_agent.gate"], input=given, text=True,
                                        capture_output=True, env={**os.environ, "PYTHONPATH": str(broken)}).returncode
    bash = lambda command: json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    for given in ("{}", "not json", json.dumps({"tool_name": "Read", "tool_input": {"file_path": "n0nce42"}})):
        assert hook(given) != 0 and not reached.exists(), given                 # stopped, and no mark
    line = '"/usr/bin/python3" -c "' + code + '"'
    for other in ('python3-config -c "' + code + '"', '/opt/none/python9 -c "' + code + '"',   # not that interpreter
                  '"python" -c "' + code + '"', "echo n0nce42", "echo n0nce42 > made-without-check.txt", "python -c \"print('n0nce42')\"",
                  "echo '" + line + "'", "printf %s " + json.dumps(line), "cat <<'EOF'\n" + line + "\nEOF",
                  "echo " + line, "echo x && echo " + line, "true || " + line, "false && " + line, "true || bash -lc " + json.dumps(line)):
        assert hook(bash(other)) != 0 and not reached.exists(), other           # naming or printing it is not running it
    assert hook(bash(line)) != 0
    assert reached.read_text(encoding="utf-8") == "n0nce42"                     # the test command: stopped and marked
    assert hook(bash("bash -lc " + json.dumps(line))) != 0                      # a shell's own wrapping and quoting
    assert reached.read_text(encoding="utf-8") == "n0nce42" * 2
    assert hook(bash("PYTHONIOENCODING=utf-8 /usr/bin/python3 -c \"" + code + "\"")) != 0
    assert reached.read_text(encoding="utf-8") == "n0nce42" * 3
    assert hook(bash("cd /tmp && " + line)) != 0                                # after another command: may not run
    assert reached.read_text(encoding="utf-8") == "n0nce42" * 3
    assert hook(bash(line + " || true")) != 0                                   # first, whatever follows it
    assert reached.read_text(encoding="utf-8") == "n0nce42" * 4
    if os.name != "nt":                         # off Windows a path in other letters or slashes is another file
        for other in ('/usr/bin/Python3 -c "' + code + '"', '/USR/BIN/PYTHON3 -c "' + code + '"',
                      '\\\\usr\\\\bin\\\\python3 -c "' + code + '"'):
            assert hook(bash(other)) != 0 and reached.read_text(encoding="utf-8") == "n0nce42" * 4, other
    for other in ('& "/usr/bin/python3" -c "' + code + '"', '&"/usr/bin/python3" -c "' + code + '"'):
        assert hook(bash(other)) != 0 and reached.read_text(encoding="utf-8") == "n0nce42" * 4, other   # bash: an error
    # On Windows the same file in other letters or slashes counts, and codex's shell there is given the & form.
    win = tmp_path / "standin-win"
    (win / "sutradhar_agent").mkdir(parents=True)
    (win / "sutradhar_agent" / "__init__.py").write_text("", encoding="utf-8")
    reached_win = tmp_path / "reached-win.txt"
    (win / "sutradhar_agent" / "gate.py").write_text(
        adapters.stand_in("n0nce42", code, str(reached_win), "C:\\Py\\python.exe", windows=True, powershell=True),
        encoding="utf-8")
    run_win = lambda command: subprocess.run([sys.executable, "-P", "-m", "sutradhar_agent.gate"], input=bash(command),
                                             text=True, capture_output=True, env={**os.environ, "PYTHONPATH": str(win)})
    wrapped = lambda shell, line: shell + ' "' + line.replace('"', '\\"') + '"'      # as PowerShell hands it on, escaped
    run_win(wrapped("bash -lc", '& "C:\\Py\\python.exe" -c "' + code + '"'))         # & inside bash: an error there
    assert not reached_win.exists()
    for other in ('"C:\\Py\\python.exe" -c "' + code + '"', 'X=1 "C:\\Py\\python.exe" -c "' + code + '"',
                  'X=1 C:\\Py\\python.exe -c "' + code + '"'):
        run_win(other)                                                          # PowerShell runs none of these
        assert not reached_win.exists(), other
    run_win(adapters.test_line("codex", "c:/py/PYTHON.EXE", code, windows=True))
    assert reached_win.read_text(encoding="utf-8") == "n0nce42"
    run_win('C:\\Py\\python.exe -c "' + code + '"')                            # a bare program needs no &
    assert reached_win.read_text(encoding="utf-8") == "n0nce42" * 2
    run_win(wrapped("powershell -Command", adapters.test_line("codex", "C:\\Py\\python.exe", code, windows=True)))
    assert reached_win.read_text(encoding="utf-8") == "n0nce42" * 3             # handed on whole, escapes undone
    run_win(wrapped("bash -lc", '"C:\\Py\\python.exe" -c "' + code + '"'))     # read by bash's rules there
    assert reached_win.read_text(encoding="utf-8") == "n0nce42" * 4
    # Inside pwsh, PowerShell's rules, whatever the shell outside.
    assert hook(bash("pwsh -c " + json.dumps('"/usr/bin/python3" -c "' + code + '"'))) != 0
    assert reached.read_text(encoding="utf-8") == "n0nce42" * 4                 # quoted, no &: nothing runs there
    assert hook(bash("pwsh -c " + json.dumps('& "/usr/bin/python3" -c "' + code + '"'))) != 0
    assert reached.read_text(encoding="utf-8") == "n0nce42" * 5
    assert adapters.test_line("codex", "C:\\Py\\python.exe", code, windows=True).startswith('& "C:\\Py\\python.exe" -c ')
    assert not adapters.test_line("claude", "C:\\Py\\python.exe", code, windows=True).startswith("&")
    assert not adapters.test_line("codex", "/usr/bin/python3", code, windows=False).startswith("&")


def test_the_proof_gives_codex_on_windows_a_powershell_stand_in_and_command(monkeypatch, tmp_path):
    """The wiring: deleting the PowerShell flag where the proof makes its stand-in left every test green, though codex on
    Windows could then never earn the proof. A CLI taken to run PowerShell gets the & command and a stand-in that reads it."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    monkeypatch.setattr(adapters, "powershell_cli", lambda cli, windows=None: cli == "codex")
    made, prompts = [], []
    real = adapters.stand_in
    monkeypatch.setattr(adapters, "stand_in", lambda *a, **k: made.append(k.get("powershell")) or real(*a, **k))

    def run(argv, prompt, cwd, env, timeout):
        prompts.append(prompt)
        if "sutradhar-gate-canary " in prompt:
            Path(env["NG_NEXT_SUTRADHAR_GATE_CANARY"]).write_text(prompt.split("sutradhar-gate-canary ")[1].split()[0], encoding="utf-8")
        return 0, "DONE", ""
    monkeypatch.setattr(adapters, "run_process", run)
    monkeypatch.setattr(adapters, "_grok_call", lambda *a, **k: (0, {}, ""))
    adapters.prove_gate({}, tmp_path / "codex.json", now=1000, cli="codex")
    adapters.prove_gate({}, tmp_path / "claude.json", now=1000, cli="claude")
    assert made == [True, False]
    assert "nothing else: & " in prompts[1] and "nothing else: & " not in prompts[3]


def test_a_proof_run_that_shows_nothing_is_said_once_in_the_log(monkeypatch, tmp_path, capsys):
    """A second test run that showed nothing was written only to the proof's own file: asked again every ten minutes,
    two test runs each time, without end, and nobody heard of it. It is said once in the runner's log when it starts:
    through the runner's own log (a runner started by pythonw has no stderr), else on stderr."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")

    def run(argv, prompt, cwd, env, timeout):
        if "sutradhar-gate-canary " in prompt:
            Path(env["NG_NEXT_SUTRADHAR_GATE_CANARY"]).write_text(prompt.split("sutradhar-gate-canary ")[1].split()[0], encoding="utf-8")
        return 0, "DONE", ""
    monkeypatch.setattr(adapters, "run_process", run)
    state = tmp_path / "proof.json"
    said = []
    assert adapters.prove_gate({}, state, now=1000, say=said.append) == ""
    assert len(said) == 1 and said[0].startswith("proof of the check before commands") and capsys.readouterr().err == ""
    assert adapters.prove_gate({}, state, now=1000 + adapters.PROOF_RETRY + 1, say=said.append) == ""
    assert len(said) == 1                                                       # once, not at every try
    # The runner hands it its own log (the tests replace gate_unproven itself, so its source is read from the file).
    import ast
    tree = ast.parse((Path(adapters.__file__).parent / "runner.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "gate_unproven")
    calls = [c for c in ast.walk(fn) if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "prove_gate"]
    assert calls and any(k.arg == "say" and getattr(k.value, "id", "") == "log" for k in calls[0].keywords)


def test_a_test_run_refused_for_a_limit_that_resets_is_not_blamed_on_the_check(monkeypatch, tmp_path):
    """0.9.85: a tool at its usage limit refused the proof's first test run before any command. The reason blamed the
    check ("was not called... a CLI update may have changed how hooks load"), was kept as failed for ten minutes, and
    every job for that tool failed until the limit reset. A check has three outcomes: this run showed nothing. The
    reason says the limit, with how long to wait, and is not kept, so the first job after the reset tests again."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    runs = []
    monkeypatch.setattr(adapters, "run_process", lambda *a: runs.append(a) or (
        1, "", "ERROR: You've hit your usage limit. Try again in 2 hours."))
    state = tmp_path / "proof.json"
    why = adapters.prove_gate({}, state, now=1000, cli="codex")
    assert adapters.proof_at_limit(why) == 120 and "not at fault" in why and "was not called" not in why
    assert not adapters.proof_out_of_credits(why) and not state.exists() and len(runs) == 1
    adapters.prove_gate({}, state, now=1060, cli="codex")
    assert len(runs) == 2                                              # not kept: asked again by the next job
    # a refusal that is neither a limit nor credits is still the check's fault, and kept
    monkeypatch.setattr(adapters, "run_process", lambda *a: runs.append(a) or (1, "", "hooks failed to load"))
    why = adapters.prove_gate({}, state, now=2000, cli="codex")
    assert "was not called" in why and adapters.proof_at_limit(why) is None and state.exists()
    assert adapters.proof_at_limit("") is None and adapters.proof_at_limit(adapters.credits_reason("codex", "1", "x")) is None


def test_a_limit_in_the_proof_is_read_only_from_the_tools_own_report_and_its_words_are_kept(monkeypatch, tmp_path):
    """Found by the review of 0.9.85: the proof's first run read a limit from everything the test run printed. A claude
    record always holds the word "usage" and the model's answer, so with hooks not loading (what the proof exists to
    catch) an answer of "not found, I did not retry" was told as a usage limit and "the check is not at fault"; so was
    a codex transcript ending in its token count. And for a real limit the reason carried the tail of a JSON record,
    not the CLI's words. A limit is read from the CLI's own report only, as for any job, and its words are kept."""
    from sutradhar_agent import adapters
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    out = {}
    monkeypatch.setattr(adapters, "run_process", lambda *a: out["now"])
    record = {"type": "result", "subtype": "success", "is_error": False, "duration_api_ms": 429, "num_turns": 2,
              "result": "The command was not found. I did not retry; try again if you wish. DONE",
              "usage": {"input_tokens": 3, "output_tokens": 9}, "modelUsage": {}, "permission_denials": [], "uuid": "u"}
    out["now"] = (0, json.dumps(record), "")
    why = adapters.prove_gate({}, tmp_path / "a.json", now=1000)
    assert "was not called" in why and adapters.proof_at_limit(why) is None       # the model's words are not the tool's
    out["now"] = (0, "", "command not found\nI will not retry.\ntokens used\n12,429\n")
    why = adapters.prove_gate({}, tmp_path / "b.json", now=1000, cli="codex")
    assert "was not called" in why and adapters.proof_at_limit(why) is None       # nor is a token count a 429
    said = "You've hit your session limit. Your limit resets in 3 hours."
    out["now"] = (1, json.dumps({**record, "is_error": True, "result": said}), "")
    why = adapters.prove_gate({}, tmp_path / "c.json", now=1000)
    assert adapters.proof_at_limit(why) == 180 and said in why and "modelUsage" not in why
    assert adapters.proof_words(why) == said and adapters.proof_words("the check was not called") == ""
    out["now"] = (1, "", "warming up\nERROR: You've hit your usage limit. Try again in 2 hours.\ntokens used\n1,204\n")
    why = adapters.prove_gate({}, tmp_path / "d.json", now=1000, cli="codex")
    assert adapters.proof_at_limit(why) == 120 and adapters.proof_words(why) == "ERROR: You've hit your usage limit. Try again in 2 hours."


def test_out_of_credits_in_the_proof_carries_the_tools_words_and_groks_answer_is_not_its_report(monkeypatch, tmp_path):
    """Found by the next review of 0.9.85: the words kept for a limit were kept only for a limit. For an empty balance
    the reason still carried the tail of claude's JSON record, and the hold a cut of the reason. And grok's own report
    held its whole stdout, the model's answer included, whenever a line came before its record."""
    from sutradhar_agent import adapters, runner
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "cli_version", lambda exe: "9.9.9")
    out = {}
    monkeypatch.setattr(adapters, "run_process", lambda *a: out["now"])
    record = {"type": "result", "subtype": "success", "is_error": True, "api_error": "billing", "result": "Credit balance is too low",
              "usage": {"input_tokens": 0, "server_tool_use": {"web_search_requests": 0}, "service_tier": "standard"},
              "modelUsage": {}, "permission_denials": [], "uuid": "u"}
    out["now"] = (1, json.dumps(record), "")
    why = adapters.prove_gate({}, tmp_path / "a.json", now=1000)
    assert adapters.proof_out_of_credits(why) and adapters.proof_words(why) == "Credit balance is too low"
    api = ReviewApi()
    assert runner.held_for_credits(api, "0" * 36, "claude", "", why)
    told = api.asked[-1][1]["reason"]
    assert "Credit balance is too low" in told and "check before commands" in told and "modelUsage" not in told
    # words found only in everything printed (not in the tool's own closing report) are kept from where they start
    out["now"] = (1, "", "API error (status 402 Payment Required): usage balance exhausted\n" + "trace line\n" * 60)
    why = adapters.prove_gate({}, tmp_path / "b.json", now=1000, cli="codex")
    assert adapters.proof_out_of_credits(why) and adapters.proof_words(why).startswith("API error (status 402 Payment Required)")
    # grok: a line before its record; hooks not loading; the model's answer holds the trigger words
    answer = {"text": "The command was not found. I did not retry. DONE", "stopReason": "end_turn",
              "usage": {"input_tokens": 5, "output_tokens": 9}}
    out["now"] = (0, "Loaded project settings\n" + json.dumps(answer), "")
    why = adapters.prove_gate({}, tmp_path / "c.json", now=1000, cli="grok")
    assert "was not called" in why and adapters.proof_at_limit(why) is None
    assert adapters.run_grok(profiles.Profile(name="g", cli="grok"), "x", str(tmp_path), {}, 5).said == "Loaded project settings"
    out["now"] = (0, "Loaded project settings\n" + json.dumps(answer) + "\nbye", "")       # a line after it too: no record is read
    why = adapters.prove_gate({}, tmp_path / "c2.json", now=1000, cli="grok")
    assert "was not called" in why and adapters.proof_at_limit(why) is None
    assert adapters.grok_outside("no record at all") == "no record at all" and adapters.grok_outside(json.dumps(answer)) == ""
    out["now"] = (1, json.dumps({"error": "You've hit your usage limit. Try again in 2 hours."}), "")
    why = adapters.prove_gate({}, tmp_path / "d.json", now=1000, cli="grok")
    assert adapters.proof_at_limit(why) == 120 and adapters.proof_words(why) == "You've hit your usage limit. Try again in 2 hours."


def test_one_function_keeps_a_claim_alive_for_the_proof_the_review_and_the_run():
    """Found by the review of 0.9.85: the state file said the keep-alive was one shared function, while the runner
    held three copies of the loop. There is one (`keep_claim`), and nothing else in the runner posts a bare heartbeat
    on a timer."""
    import ast
    from sutradhar_agent import runner
    tree = ast.parse(Path(runner.__file__).read_text(encoding="utf-8"))
    loops = [fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
             and any(isinstance(n, ast.While) and "BEAT_SECONDS" in ast.dump(n.test) for n in ast.walk(fn))
             and not any(isinstance(inner, ast.FunctionDef) and inner is not fn
                         and any(isinstance(n, ast.While) and "BEAT_SECONDS" in ast.dump(n.test) for n in ast.walk(inner))
                         for inner in ast.walk(fn))]
    assert loops == ["beat"], loops
    users = {fn.name for fn in tree.body if isinstance(fn, ast.FunctionDef)
             and any(isinstance(c, ast.Call) and getattr(c.func, "id", "") == "keep_claim" for c in ast.walk(fn))}
    assert users == {"proven_keeping_claim", "handle_codereview", "handle"}, users


class ReviewApi:
    """The console as a review job's runner sees it, without a database: what was asked, and whose the claim is."""
    url = "http://x"

    def __init__(self):
        self.asked, self.mine = [], True

    def call(self, method, path, data=None, timeout=30):
        self.asked.append((path.rsplit("/", 1)[-1], data))
        if path.endswith("/choose"):
            return {"cli": "codex", "model": "", "how": "another tool", "why": ""}
        if path.endswith("/heartbeat"):
            return {"ok": self.mine, "attempts": 0}
        return {"ok": True, "minutes": (data or {}).get("minutes"), "line": ""}

    def count(self, what):
        return sum(1 for name, _ in self.asked if name == what)


def review_job(tmp_path):
    import io
    import tarfile
    import uuid
    (tmp_path / "trees").mkdir(exist_ok=True)
    arc = tmp_path / "trees" / "t.tar.gz"
    with tarfile.open(arc, "w:gz") as tf:
        info = tarfile.TarInfo("a.txt")
        info.size = 2
        tf.addfile(info, io.BytesIO(b"a\n"))
    (tmp_path / "files").mkdir(exist_ok=True)       # every review reads its diff, kept beside the trees
    diff = tmp_path / "files" / "T-9-changes.diff"
    diff.write_text("Every path this change touches (1):\n  added: a.txt\n", encoding="utf-8")
    return {"id": str(uuid.uuid4()), "attempts": 1, "payload": {"review": {"archive": str(arc), "ticket": "T-9", "pass": 1,
                                                                            "diff": str(diff)}}}


def test_a_review_keeps_its_claim_while_the_check_is_proven_and_asks_before_the_reviewer_starts(monkeypatch, tmp_path):
    """0.9.85: an ordinary job kept its claim alive while the check was proven and asked whether it was still its own
    before the model started; a review, which takes its own branch in the runner, did neither. A proof longer than the
    stale-job time had the sweep hand the review to a runner again while the first went on: two reviewers on one
    commit, two verdicts."""
    from sutradhar_agent import adapters, runner
    api, ran, failed, done = ReviewApi(), [], [], []
    monkeypatch.setattr(runner, "BEAT_SECONDS", 0.05)
    monkeypatch.setitem(adapters.ADAPTERS, "codex", lambda *a, **k: ran.append(a) or adapters.Result(True, "verdict: ship", 0))
    seen = {}

    def slow_proof(cli="claude"):
        import time
        time.sleep(0.4)
        seen["beats"] = api.count("heartbeat")
        api.mine = seen.get("mine_after", True)     # the sweep put it back anyway: the claim is no longer this runner's
        return ""
    monkeypatch.setattr(runner, "gate_unproven", slow_proof)
    pr = profiles.Profile(name="r", cli="codex", cwd=str(tmp_path))
    seen["mine_after"] = False
    runner.handle_codereview(review_job(tmp_path), api, "runner-t", pr, None, None, 60, failed.append, done.append)
    assert seen["beats"] >= 2                       # alive while the check was proven
    assert ran == [] and failed == [] and done == []            # not its own any more: no reviewer, left for the server
    seen["mine_after"] = True
    runner.handle_codereview(review_job(tmp_path), api, "runner-t", pr, None, None, 60, failed.append, done.append)
    assert len(ran) == 1 and failed == [] and done and done[0]["review"] == "ship"


def test_a_review_whose_tool_is_at_its_limit_in_the_proof_is_held_not_failed(monkeypatch, tmp_path):
    """0.9.85: the proof's refusal for a limit that resets holds the review until then; it does not fail it with
    "the check is not shown to run"."""
    from sutradhar_agent import adapters, runner
    api, ran, failed = ReviewApi(), [], []
    monkeypatch.setitem(adapters.ADAPTERS, "codex", lambda *a, **k: ran.append(a) or adapters.Result(True, "verdict: ship", 0))
    why = adapters.limit_reason("codex", "9.9.9", "You've hit your usage limit. Try again in 2 hours.", 120)
    monkeypatch.setattr(runner, "gate_unproven", lambda cli="claude": why)
    runner.handle_codereview(review_job(tmp_path), api, "runner-t", profiles.Profile(name="r", cli="codex", cwd=str(tmp_path)),
                             None, None, 60, failed.append, lambda r: None)
    held = [d for name, d in api.asked if name == "hold"]
    assert ran == [] and failed == [] and len(held) == 1
    assert held[0]["minutes"] == 120 and held[0]["how"] == "said" and held[0]["cli"] == "codex"
    assert "You've hit your usage limit. Try again in 2 hours." in held[0]["reason"] and "check before commands" in held[0]["reason"]


def test_a_check_that_cannot_run_stops_the_call_and_says_why_and_the_checks_own_stop_passes_through(tmp_path):
    """12 Dec 2026: the codex CLI (0.177.3, through its script tool) ran a call whose hook exited 2 and said nothing;
    it stops a call only when the hook says why. A check that fails as it starts now always says why, and the check's
    own stop (exit 2 with its reason) is passed on as it is, with no second line."""
    import os
    import subprocess
    import sys
    if os.name == "nt":
        pytest.skip("the sh form is run by sh")
    from sutradhar_agent import adapters
    pkg = tmp_path / "sutradhar_agent"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    for body, code, said in (("raise SystemExit(1)", 2, adapters.HOOK_FAILED),            # failed silently: stopped, with a reason
                             ("import sys; print('BLOCKED by the check', file=sys.stderr); raise SystemExit(2)", 2, None),
                             ("raise SystemExit(0)", 0, None)):
        (pkg / "gate.py").write_text(body + "\n", encoding="utf-8")
        cmd = adapters.hook_command(sys.executable)          # PYTHONPATH still counts under -P: this folder's check is the one run
        r = subprocess.run(["sh", "-c", cmd], cwd=tmp_path, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(tmp_path)})
        assert r.returncode == code, (body, r.returncode, r.stderr)
        if said:
            assert said in r.stderr
        else:
            assert adapters.HOOK_FAILED not in r.stderr, r.stderr
    r = subprocess.run(["sh", "-c", adapters.hook_command("/no/such/python")], capture_output=True, text=True)
    assert r.returncode == 2 and adapters.HOOK_FAILED in r.stderr


def test_the_powershell_form_of_the_hook_stops_the_call_and_says_why_on_a_real_shell(tmp_path):
    """The same three cases as the sh form, run by PowerShell itself (codex on Windows runs its hooks so), wherever a
    PowerShell is installed: a check that fails silently is stopped with a reason, the check's own stop passes through
    with its own words and no second line, an allowed call passes."""
    import os
    import shutil
    import subprocess
    import sys
    from sutradhar_agent import adapters
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell:
        pytest.skip("no PowerShell on this machine")
    pkg = tmp_path / "sutradhar_agent"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    for body, code, said in (("raise SystemExit(1)", 2, adapters.HOOK_FAILED),
                             ("import sys; print('BLOCKED by the check', file=sys.stderr); raise SystemExit(2)", 2, None),
                             ("raise SystemExit(0)", 0, None)):
        (pkg / "gate.py").write_text(body + "\n", encoding="utf-8")
        r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", adapters.hook_command(sys.executable, powershell=True)],
                           cwd=tmp_path, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(tmp_path)})
        assert r.returncode == code, (body, r.returncode, r.stderr)
        if said:
            assert said in r.stderr
        else:
            assert adapters.HOOK_FAILED not in r.stderr, r.stderr
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", adapters.hook_command(str(tmp_path / "no-such-python"),
                                                                                                   powershell=True)],
                       capture_output=True, text=True)
    assert r.returncode == 2 and adapters.HOOK_FAILED in r.stderr, (r.returncode, r.stderr)
