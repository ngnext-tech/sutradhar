# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the files the owner may open from the console. No database."""
from pathlib import Path

import pytest

from sutradhar_console import files


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / "sutradhar" / "work").mkdir(parents=True)
    (tmp_path / "sutradhar" / "work" / "report.md").write_text("# Report", encoding="utf-8")
    (tmp_path / ".config" / "sutradhar").mkdir(parents=True)
    (tmp_path / ".config" / "sutradhar" / "push-key.json").write_text("{}", encoding="utf-8")
    (tmp_path / "old" / "secrets").mkdir(parents=True)
    (tmp_path / "old" / "secrets" / "app.json").write_text("{}", encoding="utf-8")
    (tmp_path / "old" / "KEYS.md").write_text("x", encoding="utf-8")
    return tmp_path


def test_what_is_served_and_what_never_is(home):
    ok = files.allowed(str(home / "sutradhar" / "work" / "report.md"))
    assert ok.name == "report.md" and files.is_text(ok) and files.media_type(ok) in ("text/markdown", "application/octet-stream")
    for bad, why in ((home / ".config" / "sutradhar" / "push-key.json", "hidden folders"),
                     (home / "old" / "secrets" / "app.json", "may hold a secret"),
                     (home / "old" / "KEYS.md", "may hold a secret"),
                     (home / "sutradhar" / "work" / "absent.md", "no such file"),
                     (home.parent / "outside.txt", "only files inside the home folder"),
                     (home / "sutradhar" / "work" / ".." / ".." / ".config" / "sutradhar" / "push-key.json", "hidden folders")):
        with pytest.raises(ValueError, match=why):
            files.allowed(str(bad))
    with pytest.raises(ValueError, match="full path"):
        files.allowed("report.md")
    with pytest.raises(ValueError):
        files.allowed("")


def test_an_attached_file_is_kept_under_a_safe_name(home):
    f = files.save("C:\\Users\\someone\\My Report (final).pdf", b"%PDF-1.4 ...")
    assert f.name == "My Report (final).pdf" and f.read_bytes().startswith(b"%PDF") and files.allowed(str(f)) == f
    assert files.save("../../evil name;rm.txt", b"x").name == "evil name_rm.txt"
    for name, data, why in (("empty.txt", b"", "empty"), ("api-token.txt", b"x", "may hold a secret")):
        with pytest.raises(ValueError, match=why):
            files.save(name, data)
    assert files.human(900) == "900 bytes" and files.human(5 * 1024 * 1024) == "5.0 MB"


def test_the_owner_gives_a_file_in_pieces(home):
    import asyncio

    async def pieces(*parts):
        for p in parts:
            yield p

    def take(upload, offset, *parts, **kw):
        return asyncio.run(files.take_piece(upload, offset, pieces(*parts), **kw))

    up = "ab" * 12
    assert take(up, 0, b"first ", b"half ") == 11 and files.held(up) == 11
    with pytest.raises(files.Held) as again:              # the same piece sent twice is refused, and says what is held
        take(up, 0, b"first half ")
    assert again.value.have == 11
    assert take(up, 11, b"and the rest") == 23
    f = files.finish(up, "Screen Shot 2026 (1).png")
    assert f.name == "Screen_Shot_2026_(1).png" and " " not in str(f.name) and f.read_bytes() == b"first half and the rest"
    assert files.held(up) == 0 and files.allowed(str(f)) == f and files.in_store(str(f)) == f

    # A name that looks like a secret would never be served back: it is given a plain one.
    two = "cd" * 12
    take(two, 0, b"x")
    assert files.finish(two, "api-token.png").name == "file.png"
    # A piece that breaks part-way leaves what was held, no more.
    three = "ef" * 12
    take(three, 0, b"kept")
    with pytest.raises(ValueError, match="disk is too full"):
        take(three, 4, b"y" * 10, free=files.KEEP_FREE + 5)
    assert files.held(three) == 4
    for bad in ("", "../../x", "zz" * 12):
        with pytest.raises(ValueError):
            files.held(bad)
    with pytest.raises(ValueError, match="empty"):
        files.finish("12" * 12, "nothing.txt")
    with pytest.raises(ValueError, match="given through the console"):
        files.in_store(str(home / "sutradhar" / "work" / "report.md"))
    # Pieces of an upload never finished are cleared after two days.
    import time
    files.clear_stale(time.time() + 3 * 86400)
    assert files.held(three) == 0
