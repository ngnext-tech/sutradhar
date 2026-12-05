# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Records another tool wrote to re-make a lost thread are not read as conversation."""
import json

from sutradhar_memory import parse

SID = "11111111-2222-3333-4444-555555555555"


def test_rebuilt_records_are_skipped_and_what_follows_is_read():
    rebuilt = {"type": "user", "uuid": "u1", "sessionId": SID, "rebuiltFromCorpus": True, "timestamp": "2026-08-18T10:00:00Z",
               "cwd": "/home/me/x", "message": {"role": "user", "content": "a prompt from the lost thread"}}
    real = {"type": "user", "uuid": "u2", "sessionId": SID, "timestamp": "2026-12-05T10:00:00Z", "cwd": "/home/me/x",
            "message": {"role": "user", "content": "typed after the thread was resumed"}}
    lines = [json.dumps(rebuilt, separators=(",", ":")), json.dumps(real, separators=(",", ":"))]
    assert parse.REBUILT_MARK in lines[0] and parse.REBUILT_MARK not in lines[1]
    said = [m["text"] for m in parse.claude(lines, f"proj/{SID}.jsonl") if "key" in m]
    assert said == ["typed after the thread was resumed"]
    # the mark inside something a person typed is escaped in the file and does not hide the record
    quoted = dict(real, uuid="u3", message={"role": "user", "content": 'look for "rebuiltFromCorpus":true in the file'})
    line = json.dumps(quoted, separators=(",", ":"))
    assert parse.REBUILT_MARK not in line
    assert len([m for m in parse.claude([line], f"proj/{SID}.jsonl") if "key" in m]) == 1
