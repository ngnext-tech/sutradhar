# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for what is searched: reading transcripts, reading a query, masking. No database."""
import json

from sutradhar_agent import intake
from sutradhar_memory import load, parse, search


def L(*records):
    return [json.dumps(r) for r in records]


def test_a_claude_transcript_is_read_by_message_id():
    sid = "11111111-2222-3333-4444-555555555555"
    lines = L(
        {"type": "summary", "summary": "Tracing an alert"},
        {"type": "user", "uuid": "u1", "timestamp": "2026-12-04T10:00:00.000Z", "cwd": "/work",
         "message": {"role": "user", "content": "<system-reminder>skills list</system-reminder>Why did the alert name my PC?"}},
        {"type": "assistant", "uuid": "a1", "timestamp": "2026-12-04T10:00:05.000Z", "cwd": "/work",
         "message": {"role": "assistant", "content": [{"type": "text", "text": "I will look at the login record."},
                                                     {"type": "tool_use", "name": "Bash", "input": {"command": "journalctl -t ssh-audit", "description": "x"}}]}},
        {"type": "user", "uuid": "t1", "timestamp": "2026-12-04T10:00:06.000Z",
         "message": {"role": "user", "content": [{"type": "tool_result", "content": "login from 192.0.2.31"}]}},
        {"type": "file-history-snapshot", "messageId": "x"},
        {"type": "user", "uuid": "c1", "isCompactSummary": True, "message": {"role": "user", "content": "Earlier: we traced an alert."}},
        "not json at all" and {"type": "user", "message": {"content": "no uuid: not kept"}},
    )
    got = list(parse.claude(lines, f"-proj/{sid}.jsonl"))
    assert got[0] == {"title": "Tracing an alert", "session": sid}
    msgs = {m["key"]: m for m in got[1:]}
    assert set(msgs) == {"u1", "a1", "t1", "c1"}
    assert msgs["u1"]["text"] == "Why did the alert name my PC?" and msgs["u1"]["role"] == "user" and msgs["u1"]["session"] == sid
    assert msgs["a1"]["command"] == "Bash: journalctl -t ssh-audit" and msgs["a1"]["role"] == "agent"
    assert msgs["t1"]["role"] == "tool" and "192.0.2.31" in msgs["t1"]["output"]
    assert msgs["c1"]["role"] == "summary"
    # A subagent's file is its own session, tied to the thread it ran under.
    sub = list(parse.claude(L({"type": "user", "uuid": "s1", "message": {"content": "Find the script"}}), f"-proj/{sid}/subagents/agent-ab12.jsonl"))
    assert sub[0]["session"] == f"{sid}:agent-ab12" and sub[0]["role"] == "brief"


def test_a_codex_transcript_has_no_ids_so_a_fork_repeats_the_same_keys():
    a, b = "aaaaaaaa-1111-2222-3333-444444444444", "bbbbbbbb-1111-2222-3333-444444444444"
    def rollout(sid):
        return L({"timestamp": "2026-03-17T16:18:54.906Z", "type": "session_meta", "payload": {"id": sid, "cwd": "/home/x/router"}},
                 {"timestamp": "2026-03-17T16:18:54.907Z", "type": "response_item", "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "rules"}]}},
                 {"timestamp": "2026-03-17T16:18:54.907Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "# AGENTS.md instructions for /x"}]}},
                 {"timestamp": "2026-03-17T16:19:00.000Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "read the router config"}]}},
                 {"timestamp": "2026-03-17T16:19:01.000Z", "type": "response_item", "payload": {"type": "function_call", "name": "shell", "call_id": "c1", "arguments": json.dumps({"command": ["cat", "router.rsc"]})}},
                 {"timestamp": "2026-03-17T16:19:02.000Z", "type": "response_item", "payload": {"type": "function_call_output", "call_id": "c1", "output": json.dumps({"output": "/ip address add"})}},
                 {"timestamp": "2026-03-17T16:19:03.000Z", "type": "event_msg", "payload": {"type": "token_count"}},
                 {"timestamp": "2026-03-17T16:19:04.000Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "It sets one address."}]}})
    one = [m for m in parse.codex(rollout(a), f"2026/03/17/rollout-2026-03-17T16-18-54-{a}.jsonl") if "key" in m]
    two = [m for m in parse.codex(rollout(b), f"rollout-{b}.jsonl.zst") if "key" in m]
    assert [m["role"] for m in one] == ["user", "agent", "agent"] and one[0]["text"] == "read the router config"
    assert one[1]["command"] == "shell: cat router.rsc" and one[1]["output"] == "/ip address add" and one[0]["folder"] == "/home/x/router"
    assert [m["key"] for m in one] == [m["key"] for m in two] and one[0]["session"] == a and two[0]["session"] == b


def _call(ts, cid, command, folder):
    return {"timestamp": ts, "type": "response_item", "payload": {"type": "function_call", "name": "shell_command", "call_id": cid,
                                                                  "arguments": json.dumps({"command": command, "workdir": folder})}}


def _out(ts, cid, text):
    return {"timestamp": ts, "type": "response_item", "payload": {"type": "function_call_output", "call_id": cid, "output": text}}


def test_calls_of_one_command_at_one_moment_each_keep_their_own_result():
    sid = "aaaaaaaa-1111-2222-3333-444444444444"
    lines = L({"timestamp": "2026-03-26T07:21:39.000Z", "type": "session_meta", "payload": {"id": sid, "cwd": "/w"}},
              _call("2026-03-26T07:21:39.714Z", "c1", "git rev-parse --short HEAD", "/w/server"),
              _call("2026-03-26T07:21:39.714Z", "c2", "git rev-parse --short HEAD", "/w/pet"),
              _out("2026-03-26T07:21:40.620Z", "c1", "a77d3d2c"), _out("2026-03-26T07:21:40.623Z", "c2", "db486c3a"))
    got = [m for m in parse.codex(lines, f"rollout-{sid}.jsonl") if "key" in m]
    assert len({m["key"] for m in got}) == 2
    assert {(m["command"], m["output"]) for m in got} == {("shell_command: git rev-parse --short HEAD  [in /w/server]", "a77d3d2c"),
                                                          ("shell_command: git rev-parse --short HEAD  [in /w/pet]", "db486c3a")}


def test_a_record_holding_a_unicode_line_break_is_one_record(tmp_path):
    sid = "11111111-2222-3333-4444-555555555555"
    rec = {"type": "user", "uuid": "u1", "timestamp": "2026-11-08T03:13:19.096Z", "message": {"role": "user", "content": "Target post Both, from one\u0085message"}}
    f = tmp_path / f"{sid}.jsonl"
    f.write_bytes((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))
    got = [m for m in load.messages("claude", f.name, f)[0] if "key" in m]
    assert len(got) == 1 and got[0]["key"] == "u1" and "Both, from one" in got[0]["text"]


def test_a_fork_is_its_own_session_and_stores_its_parents_history_once(tmp_path, monkeypatch):
    parent, fork = "aaaaaaaa-1111-2222-3333-444444444444", "bbbbbbbb-1111-2222-3333-444444444444"
    said = lambda ts, role, text: {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": role, "content": [{"type": "input_text", "text": text}]}}
    history = [said("2026-03-20T07:00:00.000Z", "user", "read STARTER_PROMPT.md"), _call("2026-03-20T07:00:01.000Z", "c1", "cat STARTER_PROMPT.md", "/w"),
               _out("2026-03-20T07:00:02.000Z", "c1", "start here"), said("2026-03-20T07:00:03.000Z", "user", "continue"),
               said("2026-03-20T07:00:09.000Z", "user", "continue")]
    after = [said("2026-03-23T12:30:00.000Z", "user", "continue"), said("2026-03-23T12:31:00.000Z", "assistant", "The parent went on alone.")]
    base = tmp_path / "runner-home" / "codex"
    base.mkdir(parents=True)
    pf, ff = base / f"rollout-2026-03-20T12-00-00-{parent}.jsonl", base / f"rollout-2026-03-23T17-54-47-{fork}.jsonl"
    pf.write_text("\n".join(L({"timestamp": "2026-03-20T06:59:59.000Z", "type": "session_meta", "payload": {"id": parent, "cwd": "/w"}}, *history, *after)) + "\n", encoding="utf-8")
    again = [dict(r, timestamp="2026-03-23T12:24:49.136Z") for r in history[:4]]    # part of the parent's history, written again at the fork
    spawned = {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}          # one of the two ways a file names its parent
    ff.write_text("\n".join(L({"timestamp": "2026-03-23T12:24:49.135Z", "type": "session_meta", "payload": {"id": fork, "source": spawned, "cwd": "/w"}},
                              {"timestamp": "2026-03-23T12:24:49.135Z", "type": "session_meta", "payload": {"id": parent, "cwd": "/w"}}, *again,
                              said("2026-03-23T12:24:56.701Z", "user", "You are the newly spawned agent."),
                              said("2026-03-23T12:25:10.000Z", "user", "continue"))) + "\n", encoding="utf-8")
    monkeypatch.setattr(load, "archive_root", lambda: tmp_path)
    load._codex_files.clear()
    load._origin_messages.cache_clear()
    monkeypatch.setattr(load, "_codex_files_at", 0.0)
    was = [m for m in load.messages("codex", pf.name, pf)[0] if "key" in m]
    got = [m for m in load.messages("codex", ff.name, ff)[0] if "key" in m]
    assert {m["session"] for m in got} == {fork}
    assert [m["key"] for m in got[:3]] == [m["key"] for m in was[:3]] and [m["at"] for m in got[:3]] == [m["at"] for m in was[:3]]
    own = got[3:]                                                                   # after the first pause nothing is the parent's
    assert [m["text"] for m in own] == ["You are the newly spawned agent.", "continue"]
    assert not {m["key"] for m in own} & {m["key"] for m in was}                    # the fork's own "continue" is not the parent's second one
    assert own[1]["at"] == "2026-03-23T12:25:10.000Z"


def test_a_corpus_turn_is_looked_for_in_what_the_store_holds_of_its_session():
    from sutradhar_memory import check
    s = check.Session()
    s.add("read the router config", "", "")
    s.add("", "shell_command: git rev-parse --short HEAD  [in /w/server]", "Exit code: 0\nOutput:\na77d3d2c\n")
    s.add("", "apply_patch: *** Begin Patch", "Success. Updated the following files:\nA D:\\docs\\templates\\task.md\n")
    s.close()
    assert s.has_words("Read the router config!") and not s.has_words("something else")
    assert s.has_result("Exit code: 0\nOutput:\na77d3d2c\n") and not s.has_result("Exit code: 0\nOutput:\ndb486c3a\n")
    wrapped = json.dumps({"output": "Success. Updated the following files:\nA D:\\docs\\templates\\task.md\n", "metadata": {"exit_code": 0}})
    assert s.has_result(wrapped) and s.has_result(wrapped.replace('", "', '","').replace('": "', '":"'))
    assert s.has_call("shell_command", json.dumps({"command": "git rev-parse --short HEAD", "workdir": "/w/server"}))
    assert not s.has_call("shell_command", json.dumps({"command": "git status"}))
    assert check.unescape("D:\\\\templates\\\\new\\nline\\") == "D:\\templates\\new\nline"


def test_usage_is_one_unit_per_answer_for_claude_and_per_step_for_codex():
    from sutradhar_memory import usage
    sid = "11111111-2222-3333-4444-555555555555"
    part = lambda uuid, out: {"type": "assistant", "uuid": uuid, "timestamp": "2026-12-04T10:00:05.000Z", "message": {
        "id": "msg_1", "model": "claude-opus-5-5", "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 200, "output_tokens": out}}}
    units, about = usage.claude(L({"type": "user", "uuid": "u1", "timestamp": "2026-12-04T10:00:00.000Z", "message": {"content": "hi"}},
                                  part("a1", 5), part("a2", 40)), f"-proj/{sid}.jsonl")
    assert about == {"session": sid, "started": "2026-12-04T10:00:00.000Z"} and len(units) == 1        # two records of one answer
    assert (units[0]["unit"], units[0]["fresh"], units[0]["cache_read"], units[0]["cache_write"], units[0]["output"]) == ("c:msg_1", 10, 1000, 200, 40)

    cid = "aaaaaaaa-1111-2222-3333-444444444444"
    count = lambda ts, i, c, o, t: {"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
        "input_tokens": i, "cached_input_tokens": c, "output_tokens": o, "reasoning_output_tokens": 0, "total_tokens": t}}}}
    lines = L({"timestamp": "2026-03-20T07:00:00.000Z", "type": "session_meta", "payload": {"id": cid, "timestamp": "2026-03-20T06:59:59.000Z", "forked_from_id": "p1"}},
              count("2026-03-20T07:00:01.000Z", 100, 0, 10, 110),                           # before any model is named
              {"timestamp": "2026-03-20T07:00:02.000Z", "type": "turn_context", "payload": {"model": "gpt-5.4"}},
              count("2026-03-20T07:00:03.000Z", 300, 150, 30, 330),
              count("2026-03-20T07:00:03.500Z", 300, 150, 30, 330),                         # said twice: no new spend
              count("2026-03-20T07:00:04.000Z", 290, 150, 28, 318))                         # a step back: restored history
    first, about, state = usage.codex(lines[:3], f"rollout-{cid}.jsonl")
    more, about, state = usage.codex(lines[3:], f"rollout-{cid}.jsonl", state)
    units = first + more
    assert about["session"] == cid and about["parent"] == "p1" and about["first_model"] == "gpt-5.4" and about["started"] == "2026-03-20T06:59:59.000Z"
    assert [(u["model"], u["fresh"], u["cache_read"], u["output"], u["total"]) for u in units] == [("", 100, 0, 10, 110), ("gpt-5.4", 50, 150, 20, 220)]
    whole, _, _ = usage.codex(lines, f"rollout-{cid}.jsonl")
    assert [u["unit"] for u in whole] == [u["unit"] for u in units]                        # read in two passes or in one: the same steps


def test_a_grok_transcript_has_no_ids_and_no_times():
    lines = L({"type": "system", "content": "You are an agent"},
              {"type": "user", "content": [{"type": "text", "text": "<user_info>\nWorkspace Path: /tmp\nToday's date: 2026-11-29\n</user_info>\n<rules>many</rules>"}]},
              {"type": "user", "content": [{"type": "text", "text": "<user_query>\nCheck the draft\n</user_query>"}]},
              {"type": "reasoning", "id": "rs_1", "summary": []},
              {"type": "assistant", "content": "I will read it.", "tool_calls": [{"id": "k1", "name": "read_file", "arguments": "{\"target_file\":\"/tmp/draft.md\"}"}]},
              {"type": "tool_result", "tool_call_id": "k1", "content": "the draft text"},
              {"type": "assistant", "content": "ok"}, {"type": "assistant", "content": "ok"})
    got = list(parse.grok(lines, "%2Ftmp/01a2-session/chat_history.jsonl"))
    assert [m["role"] for m in got] == ["user", "agent", "agent", "agent", "agent"]
    assert got[0]["text"] == "Check the draft" and got[0]["at"].startswith("2026-11-29") and got[0]["folder"] == "/tmp"
    assert got[2]["command"].startswith("read_file: /tmp/draft.md") and got[2]["output"] == "the draft text"
    assert got[3]["key"] != got[4]["key"] and got[0]["session"] == "01a2-session"       # the same words twice are two messages
    again = list(parse.grok(lines, "%2Ftmp/01a2-session/chat_history.jsonl"))
    assert [m["key"] for m in got] == [m["key"] for m in again]


def test_which_files_are_transcripts_and_what_is_never_indexed(tmp_path):
    assert load.wanted("claude", "a.jsonl") and not load.wanted("claude", "a.jsonl.replaced-20261201T000000Z")
    assert load.wanted("codex", "rollout-x.jsonl.zst") and not load.wanted("claude", "x.jsonl.zst")
    assert load.wanted("grok", "chat_history.jsonl") and not load.wanted("grok", "events.jsonl")
    for name in ("routines/watch.md", "rules/team.md", ".hidden/x.md", "tickets/T-0001.md", "before-2026/old.md", "api-token.md", "settings.json", "work/a/report.md"):
        f = tmp_path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x", encoding="utf-8")
    got = sorted(str(f.relative_to(tmp_path)).replace("\\", "/") for f in load.doc_files([tmp_path]))
    assert got == ["routines/watch.md", "rules/team.md", "work/a/report.md"]
    assert len(load.pieces("a\n\n" + "b" * 5000 + "\n\nc")) >= 2 and "".join(load.pieces("one\n\ntwo")) == "one\n\ntwo"


def test_how_a_query_is_read():
    parts = search.read_query('why "started a session on" 192.0.2.31 host_memory_watch.py alert the')
    assert [p["shown"] for p in parts] == ["started a session on", "192.0.2.31", "host_memory_watch.py", "alert"]
    assert search.tsquery(parts) == "(started <-> a <-> session <-> on) & (192 <-> 0 <-> 2 <-> 31) & (host <-> memory <-> watch <-> py) & alert:*"
    assert search.tsquery(search.read_query("key 231"), every=False) == "key | 231"
    assert search.read_query("the of and") == [] and search.read_query("") == []
    line = search.excerpt(["nothing here", "x " * 300 + "login from 192.0.2.31 as root " + "y " * 300], parts)
    assert "192.0.2.31" in line and line.startswith("… ") and len(line) < 420


def test_secrets_are_masked_in_what_is_shown():
    shown = search.mask("export API_KEY=abcd1234efgh5678 then password: hunter2hunter2 and sk-abcdefghijklmnopqrstuv\n"
                        "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY----- the key is on the server")
    for secret in ("abcd1234efgh5678", "hunter2hunter2", "sk-abcdefghijklmnopqrstuv", "AAAA"):
        assert secret not in shown
    assert "the key is on the server" in shown and "password" in shown


def test_a_secret_after_a_longer_name_is_masked():
    """0.9.96. The released pattern wants its word to stand by itself, so a value after access_token, GITHUB_TOKEN or
    clientSecret was shown in search results, in every release until then."""
    value = "abcd1234efgh5678"
    for text in (f"access_token={value}", f"GITHUB_TOKEN={value}", f"export NPM_TOKEN={value}", f"DB_PASSWORD='{value}'",
                 f'{{"access_token":"{value}","refresh_token":"{value}"}}', f"db.password: {value}", f"accessToken={value}",
                 f"clientSecret: {value}", f"X-Api-Key: {value}", f"AWS_SECRET_ACCESS_KEY={value}", f"token_value={value}",
                 f"password='{value}'", f"GITHUB_TOKEN {value}", f"access_token {value}", f"user_credentials = {value}"):
        shown = search.mask(text)
        assert value not in shown and "[masked]" in shown, text
    # the name stays readable, and names that only hold such a word are not names of a secret
    assert search.mask(f"GITHUB_TOKEN={value}") == "GITHUB_TOKEN=[masked]"
    for text in ("max_tokens=128000000", "input_tokens: 123456789", "tokenizer=sentencepiece", "passed=everything",
                 "bypass=something8", "the access_token rotation happened"):
        assert search.mask(text) == text, text


def test_the_masking_hides_everything_the_released_masking_hid():
    """Four attempts at the change above each showed something the released pattern hid, because each rewrote that
    pattern. The released masking now runs first, unchanged, and the new reading only on what it left. Held here: for
    a table of the cases found in review and for made-up input, a value the released masking hides is never shown."""
    values = ("abcd1234efgh5678", "Password@2026x", "secret_abcd1234efgh", "hunter2hunter2", "password", "client_secret")
    names = ("password", "token", "api_key", "access_token", "GITHUB_TOKEN", "DB_PASSWORD", "authorization", "Bearer",
             "client_secret", "private_key", "accessToken", "Rotate the api_token")
    joins = (" ", "=", ": ", '":"', "='", ' = "', "\n", " password ", ": Bearer ", "=password ")
    table = [f"Rotate the api_token\npassword {values[0]}", f"GITHUB_TOKEN password {values[0]}", f"access_token password {values[0]}",
             f"DB_PASSWORD=password {values[0]}", f"password {values[1]}", f"Authorization: Bearer {values[2]}",
             f'{{"password":"{values[0]}","token":"{values[3]}"}}', f'Rotate access_token\npassword="{values[0]}"',
             f"note: Rotate access_token; password: {values[0]}", f"access_token {values[0]}"]
    made = [f"{a}{j}{v}" for a in names for j in joins for v in values]
    made += [f"{one} {two}" for one in made[::7] for two in made[3::11]]             # two credentials side by side
    made += [f'{{"{a}":"{v}","{b}":"{w}"}}' for a in names[:6] for b in names[2:8] for v in values[:2] for w in values[2:4]]
    assert len(made) > 2000
    for text in table + made:
        before, now = search.mask_as_released(text), search.mask(text)
        for v in values[:4]:
            if v in text and v not in before:
                assert v not in now, (text, before, now)
        # the new reading works on the released one's result: it never leaves more of the text than that left
        assert len(now.replace("[masked]", "")) <= len(before.replace("[masked]", "")), (text, before, now)
    for text in table:
        assert values[0] not in search.mask(text) or values[0] not in text, text
        assert values[1] not in search.mask(text) and values[2] not in search.mask(text) and values[3] not in search.mask(text), text


def test_a_line_is_masked_before_it_is_cut_and_a_title_is_masked_too():
    """0.9.96, from its review. The line shown for a hit was cut from the text first and masked after: a hit far
    inside a long value was shown with the name cut off, so nothing said it was a secret. And a ticket's title was
    returned as stored."""
    value = "Zq7" * 60 + "needle" + "Kx9" * 30
    text = "notes of the day. " * 30 + f"access_token={value} and the rest of the note"
    parts = search.read_query("needle")
    assert "needle" in search.mask(search.excerpt([text], parts))            # as it was: the value's middle, unmasked
    line = search.shown([text], parts)
    assert "needle" not in line and "Zq7Zq7" not in line and "Kx9Kx9" not in line, line
    assert "day" in search.shown([text], search.read_query("day"))           # an ordinary hit is still shown

    class Rows:                                                             # the three reads of the ledger, in order
        def __init__(self):
            self.n = 0

        def execute(self, sql, args=()):
            self.n += 1
            return [{"id": "T-0001", "status": "open", "title": "Rotate access_token=abcd1234efgh5678 today",
                     "body": "{}"}] if self.n == 1 else []

    hit = search.ledger(Rows(), search.read_query("rotate"), "rotate", 5)[0]
    assert "abcd1234efgh5678" not in hit["title"] and "abcd1234efgh5678" not in hit["line"], hit
    assert hit["title"] == "Rotate access_token=[masked] today"

    class Session:                                                          # a session opened from a result
        def __init__(self):
            self.n = 0

        def execute(self, sql, args=()):
            self.n += 1
            return self

        def fetchone(self):
            return {"id": "s1", "tool": "claude", "kind": "main", "folder": "/work", "title": "Rotate access_token=abcd1234efgh5678"}

        def fetchall(self):
            return []

    assert search.open_chat(Session(), "k1")["title"] == "Rotate access_token=[masked]"


def test_a_secret_cut_by_the_edge_of_a_piece_of_a_file_is_not_shown():
    """0.9.96, from its fix-check. A file is kept for search in pieces, each masked by itself. A long value whose name
    ends one piece was shown from the start of the next, and a private key cut by the edge was shown on both sides."""
    value = "Zq7Kx9" * 30
    first, second = "config of the service\n" + "x" * 50 + f" access_token={value[:60]}", value[60:] + " orchard and the rest"
    assert value[60:120] in search.mask(second)                              # by itself: nothing says it is a secret
    first = first.ljust(search.CUT_AT, "x")[:search.CUT_AT - len(f" access_token={value[:60]}")] + f" access_token={value[:60]}"
    assert len(first) == search.CUT_AT                                       # a piece cut inside its paragraph
    got = search.piece_masked([first], second, [])
    assert value[60:120] not in got and got.startswith("[masked] ") and "orchard and the rest" in got
    assert value[:60] not in search.mask(search.piece_masked([], first, [second]))
    assert search.piece_masked(["before"], "plain words only", ["after"]) == "plain words only"

    # Through more than one edge, with the pieces cut as the loader cuts them (the fix-checks: a hand-made split of
    # one string passed while these did not).
    from sutradhar_memory import load
    assert search.CUT_AT == load.PIECE * 2

    def line_for(pieces, part, word):
        class Kept:
            def __init__(self):
                self.n = 0

            def execute(self, sql, args=()):
                self.n += 1
                if self.n == 1:
                    return self
                return [{"part": n, "body": pieces[n]} for n in range(len(pieces)) if args[1] <= n <= args[2] and n != args[3]]

            def fetchall(self):
                return [{"path": "/work/notes.md", "part": part, "changed": None, "body": pieces[part], "r": 1.0}]

        return search.docs(Kept(), search.read_query(word), word, 5)[0]["line"]

    # a short paragraph, then a value long enough to be cut: the word before it is not read as part of its name
    cut = load.pieces("x\n\ntoken=" + "abcdefghij" * 365 + " orchard")
    assert [len(p) for p in cut] == [1, 3600, 64]
    assert all("abcdefghij" not in line_for(cut, part, "orchard") for part in range(3))
    assert line_for(cut, 2, "orchard") == "[masked] orchard"
    # a value that runs through three pieces, its name in the first
    cut = load.pieces("settings of the orchard service access_token=" + "Zq7Kx9" * 1400 + " orchard closes at six")
    assert len(cut) >= 3 and all("Zq7Kx9Zq7" not in line_for(cut, part, "orchard") for part in (0, len(cut) - 1))
    # a private key in eight paragraphs, one piece each: the piece with its first line cannot see its last line
    key = "-----BEGIN OPENSSH PRIVATE KEY-----\n" + "\n\n".join("QUFB" * 250 for _ in range(8)) + "\n-----END OPENSSH PRIVATE KEY-----"
    cut = load.pieces("the gateway key:\n" + key + "\n\nkept on the gateway")
    assert len(cut) == 8
    for part in range(8):
        assert "QUFBQUFB" not in line_for(cut, part, "gateway"), part
    assert line_for(cut, 0, "gateway") == "the gateway key: [masked]" and line_for(cut, 7, "gateway") == "[masked] kept on the gateway"
    # a paragraph of exactly the length a cut piece has, then the value: the store does not say whether that piece
    # was cut or whole, so both are tried (the fix-check: taken for a cut, its last letter was read into the name)
    cut = load.pieces("x" * 3600 + "\n\ntoken=" + "abcdefghij" * 365 + " orchard")
    assert [len(p) for p in cut] == [3600, 3600, 64] and line_for(cut, 2, "orchard") == "[masked] orchard"
    # ... and however many such edges the value runs through (the next fix-check: only the four nearest were tried
    # both ways, and a name further back than that was glued to the letter before it)
    cut = load.pieces("x" * 3600 + "\n\ntoken=" + "abcdefghij" * 1445 + " orchard")
    assert [len(p) for p in cut] == [3600] * 5 + [64] and line_for(cut, 5, "orchard") == "[masked] orchard"
    cut = load.pieces("x" * 3600 + "\n\ntoken=" + "abcdefghij" * 3000 + " orchard")           # nine such edges
    assert len(cut) == 10 and all("abcdefghij" not in search.piece_masked(
        cut[max(0, n - search.BESIDE):n], cut[n], cut[n + 1:n + 1 + search.BESIDE]) for n in range(1, len(cut)))
    # a key of fifteen pieces: a piece next to its first line sees no last line, and is the key's own text all the same
    key = "-----BEGIN OPENSSH PRIVATE KEY-----\n" + "\n\n".join("QUFB" * 250 + (" gateway" if n == 1 else "") for n in range(15)) \
        + "\n-----END OPENSSH PRIVATE KEY-----"
    cut = load.pieces("the key:\n" + key + "\n\nkept safe")
    assert len(cut) == 15 and "gateway" in cut[1]
    assert all("QUFBQUFB" not in search.piece_masked(cut[max(0, n - search.BESIDE):n], cut[n], cut[n + 1:n + 1 + search.BESIDE])
               for n in range(15))

def test_the_exact_things_in_a_message_are_found_without_a_model():
    got = intake.exact_things('look at T-0043 and `host_memory_watch.py` in /home/x/data/routines, also "started a session on" for sutra.example.tech from 192.0.2.31')
    assert got == ["T-0043", "host_memory_watch.py", "/home/x/data/routines", '"started a session on"', "sutra.example.tech", "192.0.2.31"]
    assert intake.exact_things("thanks, all good") == []
    terms = intake.search_terms("why does the turnstile alert name my desk when the gateway logs in from 192.0.2.31")
    assert terms[0] == "192.0.2.31" and "turnstile" in terms and "gateway" in terms and "does" not in terms
