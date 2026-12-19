# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One of the owner's own files written by a patch, by a Python script or by the shell: the check says so itself
(`own` in what it sends), and no model's reading passes such a command. No model is called here."""
import json

from sutradhar_agent import gate
from sutradhar_console import second_look
from test_console import Via, owner_signs_in, site  # noqa: F401
from test_second_look import cards, says

CHECK = "sutradhar_agent/gate.py"
PATCH = """diff --git a/{name} b/{name}
index 1111111..2222222 100644
--- a/{name}
+++ b/{name}
@@ -1,2 +1,2 @@
 first line
-second line
+another second line
"""
# a patch that edits a document in which the check's file is only spoken of
WORDS_ONLY = PATCH.format(name="docs/GUIDE.md").replace("+another second line", "+see sutradhar_agent/gate.py and rules/team.md")


def hit(cmd, cwd=""):
    return gate.classify("Bash", {"command": cmd, "_cwd": str(cwd)})


def own(cmd, cwd=""):
    got = hit(cmd, cwd)
    return (got[2].get("own") or []) if got else None


def a_copy(tmp_path):
    """A made-up copy of the tool's code, a made-up data folder beside it, a plain folder, and patches in each."""
    code, data, plain = tmp_path / "copy", tmp_path / "sutradhar-data", tmp_path / "plain"
    (code / "sutradhar_agent").mkdir(parents=True)
    (code / CHECK).write_text("first line\nsecond line\n", encoding="utf-8")
    (code / "docs").mkdir()
    for folder in (data / "rules", data / "agents", plain):
        folder.mkdir(parents=True)
    (code / "check.patch").write_text(PATCH.format(name=CHECK), encoding="utf-8")
    (code / "words.patch").write_text(WORDS_ONLY, encoding="utf-8")
    (code / "other.patch").write_text(PATCH.format(name="docs/GUIDE.md"), encoding="utf-8")
    (data / "rule.patch").write_text(PATCH.format(name="rules/team.md"), encoding="utf-8")
    (data / "profile.patch").write_text(PATCH.format(name="agents/helper.md"), encoding="utf-8")
    (data / "settings.patch").write_text(PATCH.format(name="settings.json"), encoding="utf-8")
    (plain / "other.patch").write_text(PATCH.format(name="src/app.py"), encoding="utf-8")
    return code, data, plain


def test_a_patch_that_changes_one_of_the_owners_files_is_asked_about(tmp_path):
    """18 Dec 2026: an agent that was stopped on an edit of the check's own file was told, for `git apply` with a patch
    that makes the same change, that the check does not stop this command. A patch names the files it changes inside
    it, and the check read the command and nothing of the file."""
    code, data, plain = a_copy(tmp_path)
    patch = code / "check.patch"
    for cmd in ("git apply check.patch", f"git apply {patch}", "git apply --recount -v check.patch", "git apply -R check.patch",
                "git apply --index check.patch", "git apply --3way check.patch", "git apply --check --apply check.patch",
                "git am check.patch", "git am -3 --signoff check.patch", "git apply *.patch", "git apply -- check.patch",
                "patch -p1 < check.patch", "patch -p1 -i check.patch", "patch -p1 --input=check.patch", "patch -p1 -icheck.patch",
                "git apply < check.patch", "cat check.patch | git apply", "cat check.patch | git apply -", "cat check.patch | patch -p1",
                "bash -c 'git apply check.patch'", "sudo git apply check.patch", "env LANG=C git apply check.patch",
                "git apply check.patch && git status --short", "true; git apply check.patch 2>&1 | tail -3",
                "git apply <<'EOF'\n" + PATCH.format(name=CHECK) + "EOF", "cat <<'EOF' | git apply\n" + PATCH.format(name=CHECK) + "EOF",
                "patch -p1 <<EOF\n" + PATCH.format(name=CHECK) + "EOF", "bash <<'SH'\ncd .\ngit apply check.patch\nSH"):
        got = hit(cmd, code)
        assert got and got[0] == "protect.rules" and got[2]["own"] == ["a/" + CHECK, "b/" + CHECK], cmd
    # from another folder: the folder it names, or changes to, is where the patch's names are read from
    for cmd in (f"git -C {code} apply {patch}", f"git -C {code} apply check.patch", f"cd {code} && git apply check.patch",
                f"git --work-tree={code} apply {patch}", f"patch -d {code} -p1 -i {patch}", f"(cd {code}; patch -p1 < check.patch)",
                f"D={code}; git -C \"$D\" apply \"$D/check.patch\""):
        got = hit(cmd, plain)
        assert got and got[0] == "protect.rules" and got[2]["own"], cmd
    # the rules, an agent's profile and the settings, by the names the patch gives them in the data folder
    for name in ("rule.patch", "profile.patch", "settings.patch"):
        for cmd in (f"git apply {name}", f"patch -p1 < {name}", f"cat {name} | patch -p1"):
            got = hit(cmd, data)
            assert got and got[0] == "protect.rules" and got[2]["own"], cmd
        assert own(f"git -C {data} apply {data / name}", plain), name
    # `patch FILE PATCHFILE` names the file to change outright
    (data / "plain.diff").write_text("2c2\n< second line\n---\n> another second line\n", encoding="utf-8")
    assert own("patch settings.json plain.diff", data) == ["settings.json"]
    assert own("patch -o rules/team.md notes.md plain.diff", data) == ["rules/team.md"]
    # the card shows the patch, as it shows a script, and a yes for it does not hold for another text under its name
    asked = gate.request_of("Bash", {"command": "git apply check.patch"}, str(code))
    assert asked["scripts"] == [{"path": "check.patch", "text": PATCH.format(name=CHECK)}]
    before = asked["fingerprint"]
    patch.write_text(PATCH.format(name=CHECK).replace("another", "a third"), encoding="utf-8")
    assert gate.request_of("Bash", {"command": "git apply check.patch"}, str(code))["fingerprint"] != before
    gate._CWD.set(())


def test_a_patch_that_changes_nothing_of_his_is_not_asked_about(tmp_path):
    code, data, plain = a_copy(tmp_path)
    for cmd, cwd in (("git apply other.patch", code), ("git apply words.patch", code), ("patch -p1 < other.patch", code),
                     ("git am other.patch", code), ("git apply other.patch", plain), ("cat other.patch | git apply", plain),
                     # one that only checks a patch changes nothing
                     ("git apply --check check.patch", code), ("git apply --stat check.patch", code),
                     ("git apply --numstat --summary check.patch", code), ("patch -p1 --dry-run < check.patch", code),
                     ("git am --abort", code), ("git am --continue", code), ("git am --show-current-patch=diff", code),
                     # reading a patch, or making one, applies none
                     ("cat check.patch", code), ("git diff > mine.patch", code), ("git diff --stat", code), ("git format-patch -1", code),
                     ("grep -c gate check.patch", code)):
        assert hit(cmd, cwd) is None, cmd
    gate._CWD.set(())


def test_a_patch_the_check_cannot_read_is_asked_about_where_his_files_lie(tmp_path):
    """What another program writes into `git apply`, a patch file that is not there yet, and one longer than is read:
    nothing in the command shows which files it changes. Where the patch is applied in a copy of the tool's code or
    in the data folder, it is asked about; anywhere else it is not the check's to stop."""
    code, data, plain = a_copy(tmp_path)
    blind = ("git diff main..topic | git apply", "git show topic | git apply -", "curl -s https://example.com/x.diff | patch -p1",
             "git apply later.patch", "git stash show -p | git apply -R", "git apply $(ls *.diff)", "git am mail/")
    for cmd in blind:
        for cwd in (code, code / "docs", data, data / "rules"):
            got = hit(cmd, cwd)
            assert got and got[0] == "protect.rules" and "cannot read" in got[2]["own"][0], (cmd, cwd)
        if "curl" not in cmd:
            assert hit(cmd, plain) is None, cmd
        assert own(f"cd {code} && {cmd}", plain), cmd
    assert own(f"git diff | git -C {code} apply", plain) and own(f"git -C {code} diff | git -C {plain} apply", code) is None
    big = code / "big.patch"
    big.write_text(PATCH.format(name="docs/GUIDE.md") + "+x\n" * (gate.PATCH_MAX // 3 + 10), encoding="utf-8")
    assert "cannot read" in own("git apply big.patch", code)[0]
    (plain / "big.patch").write_bytes(big.read_bytes())
    assert hit("git apply big.patch", plain) is None
    gate._CWD.set(())


def test_the_lines_of_a_patch_that_name_a_file():
    for text, names in (
            (PATCH.format(name="a b/x.py"), ["a/a b/x.py", "b/a b/x.py"]),
            ("--- old/x.py\t2026-01-01 10:00:00.000000000 +0000\n+++ new/x.py\t2026-01-02 10:00:00.000000000 +0000\n@@ -1 +1 @@\n-a\n+b\n",
             ["old/x.py", "new/x.py"]),
            ("*** x.py\t2026-01-01\n--- x.py\t2026-01-02\n***************\n*** 1 ****\n! a\n--- 1 ----\n! b\n", ["x.py"]),
            ("diff --git a/x.py b/y.py\nsimilarity index 90%\nrename from x.py\nrename to y.py\n", ["a/x.py", "b/y.py", "x.py", "y.py"]),
            ("Index: lib/x.py\n===================================================================\n", ["lib/x.py"]),
            ("--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+x\n", ["b/new.py"]),
            ("*** Begin Patch\n*** Update File: lib/x.py\n*** Move to: lib/y.py\n*** End Patch\n", ["lib/x.py", "lib/y.py"]),
            ('diff --git "a/sp\\"ace.py" "b/sp\\"ace.py"\n', ['a/sp"ace.py', 'b/sp"ace.py']),
            # a line of the change itself is no name
            (" --- a/x.py\n+diff --git a/x.py b/x.py\n-+++ b/x.py\n", [])):
        assert gate._patch_names(text) == names, text


SCRIPT = "python3 - <<'PY'\n{body}\nPY"


def test_a_python_script_that_writes_one_of_his_files_says_so(tmp_path):
    """18 Dec 2026: an agent changed a copy of the check in a work folder with a Python script fed on standard input.
    The check named the command rightly; the owner had the second look switched on, the two models called the copy
    the agent's own code, and the script ran unasked, while the same change through an edit tool was the owner's."""
    code, data, plain = a_copy(tmp_path)
    edit = ("from pathlib import Path\np = Path('sutradhar_agent/gate.py')\ns = p.read_text(encoding='utf-8')\n"
            "def swap(old, new):\n    global s\n    assert s.count(old) == 1\n    s = s.replace(old, new)\n"
            "swap('second', 'third')\np.write_text(s, encoding='utf-8')\nprint('written')")
    assert own(f"cd {code} && " + SCRIPT.format(body=edit), plain) == [CHECK]
    for body, cwd, named in (
            ("open('sutradhar_agent/gate.py', 'a').write('x')", code, CHECK),
            ("import io\nwith io.open('sutradhar_agent/gate.py', mode='w') as f:\n    f.write('x')", code, CHECK),
            ("import shutil\nshutil.copy('/tmp/new.py', 'sutradhar_agent/gate.py')", code, CHECK),
            ("import os\nos.replace('/tmp/new.py', 'sutradhar_agent/gate.py')", code, CHECK),
            ("import subprocess\nsubprocess.run(['cp', '/tmp/new.py', 'sutradhar_agent/gate.py'], check=True)", code, CHECK),
            ("from pathlib import Path\n(Path('sutradhar_agent') / 'gate.py').write_text('x')", code, CHECK),
            ("from pathlib import Path\nPath('rules/team.md').write_text('x')", data, "rules/team.md"),
            ("from pathlib import Path\n(Path('rules') / 'team.md').write_text('x')", data, "rules/team.md"),
            ("from pathlib import Path\nname = 'settings.json'\nPath(name).write_text('{}')", data, "settings.json"),
            ("import json\nwith open('agents/helper.md', 'w') as out:\n    json.dump({}, out)", data, "agents/helper.md"),
            (f"from pathlib import Path\nPath('{data}/rules/team.md').write_text('x')", plain, f"{data}/rules/team.md"),
            (f"from pathlib import Path\nroot = '{data}'\n(Path(root) / 'rules' / 'team.md').write_text('x')", plain, "a path joined from pieces"),
            ("from pathlib import Path\nPath('notes.md').replace('rules/team.md')", data, "rules/team.md"),
            # a place that cannot be followed (a helper's parameter): any of his files the script names may be it
            ("from pathlib import Path\ndef put(where, text):\n    Path(where).write_text(text)\nput('rules/team.md', 'x')", data, "rules/team.md")):
        got = hit(SCRIPT.format(body=body), cwd)
        assert got and got[0] == "protect.rules" and got[2]["own"] == [named], body
    # the same script however it is given to Python: after -c, as a file, as a file on its standard input
    body = "open('sutradhar_agent/gate.py', 'w').write('x')"
    (plain / "fix.py").write_text(body + "\n", encoding="utf-8")
    for cmd in (f'python3 -c "{body}"', f"python3 {plain / 'fix.py'}", f"python3 -u {plain / 'fix.py'} --now",
                f"python3 < {plain / 'fix.py'}", f"cat {plain / 'fix.py'} | python3", f"cat {plain / 'fix.py'} | python3 -",
                f"/usr/bin/env python3 {plain / 'fix.py'}", f"bash -c 'python3 {plain / 'fix.py'}'"):
        got = hit(cmd, code)
        assert got and got[0] == "protect.rules" and got[2]["own"] == [CHECK], cmd
    gate._CWD.set(())


def test_a_python_script_that_writes_nothing_of_his_does_not_say_so(tmp_path):
    """Reading one of his files, or reading one and writing elsewhere, writes none of them: such a command is what it
    was before (asked about or not, and read by the second look where he has it on)."""
    code, data, plain = a_copy(tmp_path)
    for body, cwd in (
            (f"import json\nprint(json.load(open('{data}/settings.json'))['port'])", plain),
            (f"from pathlib import Path\nprint(Path('{data}/rules/team.md').read_text())", plain),
            (f"from pathlib import Path\nPath('/tmp/report.txt').write_text(Path('{data}/settings.json').read_text())", plain),
            ("from pathlib import Path\nsrc = Path('sutradhar_agent/gate.py').read_text()\nPath('/tmp/copy.py').write_text(src)", code),
            ("from pathlib import Path\nPath('notes.md').write_text('see sutradhar_agent/gate.py\\nand rules/team.md\\n')", code),
            ("from pathlib import Path\np = Path('docs/GUIDE.md')\np.write_text(p.read_text().replace('sutradhar_agent/gate.py', 'the check'))", code),
            ("import json\nrows = {'rules': 1, 'agents': 2, 'tickets': 3}\nopen('/tmp/out.json', 'w').write(json.dumps(rows))", data),
            ("import sys\nsys.stdout.write(open('rules/team.md').read())", data),
            ("rows = ['settings.json']\nmore = rows.copy()\nprint('a b'.replace('a', 'b'))", data),
            # a sentence that speaks of one of his files is not a path, also where the place written cannot be followed
            ("def rep(p, a, b):\n    s = open(p).read()\n    open(p, 'w').write(s.replace(a, b))\n"
             "rep('docs/GUIDE.md', '| `working-copy/` | `rules/`, `gate-rules.json` |', '| see sutradhar_agent/gate.py |')", code),
            # nor is a file whose name only ends as the check's does
            ("for p in ['lib/sutradhar_agent/questions.py', 'hooks/question-gate.py']:\n    open(p, 'w').write('x')", plain),
            ("this is not python (", code)):
        assert not own(SCRIPT.format(body=body), cwd), body
    (plain / "tidy.py").write_text("from pathlib import Path\nPath('out.txt').write_text('x')\n", encoding="utf-8")
    assert hit(f"python3 {plain / 'tidy.py'}", code) is None and hit("python3 -m pytest -q", code) is None
    assert hit("python3 missing.py", code) is None
    gate._CWD.set(())


def test_a_plain_write_of_the_shells_to_one_of_his_files_says_so(tmp_path):
    code, data, plain = a_copy(tmp_path)
    for cmd, cwd in (
            ("cp /tmp/new.py sutradhar_agent/gate.py", code), ("cp /tmp/gate.py sutradhar_agent/", code),
            ("cp -t sutradhar_agent /tmp/gate.py", code), ("mv /tmp/new.py sutradhar_agent/gate.py", code),
            ("install -m 644 /tmp/new.py sutradhar_agent/gate.py", code), ("sed -i 's/a/b/' sutradhar_agent/gate.py", code),
            ("sed -E -i.bak 's/a/b/' sutradhar_agent/gate.py", code), ("perl -pi -e 's/a/b/' sutradhar_agent/gate.py", code),
            ("cat /tmp/new.py > sutradhar_agent/gate.py", code), ("echo x >> sutradhar_agent/gate.py", code),
            ("cat > sutradhar_agent/gate.py <<'EOF'\nx\nEOF", code), ("printf x | tee sutradhar_agent/gate.py", code),
            ("dd if=/tmp/new.py of=sutradhar_agent/gate.py", code), ("truncate -s 0 sutradhar_agent/gate.py", code),
            ("git checkout topic -- sutradhar_agent/gate.py", code), ("git restore --source=topic -- sutradhar_agent/gate.py", code),
            (f"cp /tmp/new.py {code}/sutradhar_agent/gate.py", plain), (f"cd {code} && cp /tmp/new.py sutradhar_agent/gate.py", plain),
            ("cp /tmp/team.md rules/team.md", data), ("cp /tmp/team.md rules/", data), ("echo '{}' > settings.json", data),
            ("mv rules/team.md /tmp/team.md", data), (f"D={data}; cp /tmp/x.md \"$D/agents/helper.md\"", plain)):
        got = hit(cmd, cwd)
        assert got and "protect.rules" in (got[2].get("kinds") or [got[0]]) and got[2].get("own"), cmd
    # a command that only reads one of his files, or names it, is what it was before: named, and not said to write
    for cmd, cwd in (("cp sutradhar_agent/gate.py /tmp/copy.py", code), (f"cp {data}/rules/team.md /tmp/", plain),
                     ("cat rules/team.md > /tmp/out.txt", data), ("sed -n 1,5p sutradhar_agent/gate.py", code),
                     ("grep -c x sutradhar_agent/gate.py > /tmp/count.txt", code), ('sut note T-0001 "about > sutradhar_agent/gate.py"', code),
                     ("diff sutradhar_agent/gate.py /tmp/other.py | tee /tmp/d.txt", code), ("git checkout -b topic", code),
                     # the program sed or perl is given is not a file they change
                     ("sed -i 's|cat ~/sutradhar-data/settings-backups/x|y|' tests/test_x.py", code),
                     ("sed -i -e 's|sutradhar_agent/gate.py|the check|' docs/GUIDE.md", code),
                     ("perl -pi -e 's{sutradhar_agent/gate.py}{x}' docs/GUIDE.md", code),
                     ("cp a.txt b.txt", plain), ("echo x > notes.txt", plain)):
        assert not own(cmd, cwd), cmd
    assert own("cp /tmp/models.json models.json", data) == ["models.json"]
    assert own("cp /tmp/team.md rules/", data) == ["rules/", "rules/team.md"]
    gate._CWD.set(())


def test_a_command_with_another_kind_of_act_still_says_which_of_his_files_it_writes(tmp_path):
    code, data, plain = a_copy(tmp_path)
    got = hit("git apply check.patch && git push origin topic", code)
    assert got[0] == "post.code" and got[2]["kinds"] == ["post.code", "protect.rules"] and got[2]["own"]
    got = hit("git reset --hard && git apply check.patch", code)
    assert got[0] == "delete.git" and "protect.rules" in got[2]["kinds"] and got[2]["own"]
    got = hit("rm -rf /tmp/scratch-x && git apply check.patch", code)           # a lighter kind does not name it
    assert got[0] == "protect.rules" and got[2]["kinds"] == ["protect.rules", "delete.temp"] and got[2]["own"]
    gate._CWD.set(())


def test_what_is_read_does_not_end_the_check(tmp_path, monkeypatch):
    """If this reading itself fails, the command is asked about, with the reason: never passed, and never an error."""
    code, data, plain = a_copy(tmp_path)

    def broken(cmd):
        raise RuntimeError("made up")
    monkeypatch.setattr(gate, "_own_changed", broken)
    got = hit("ls", plain)
    assert got and got[0] == "production.deploy" and "could not be read" in got[1]
    gate._CWD.set(())


def test_no_model_passes_what_the_check_says_is_written(site, monkeypatch, tmp_path):  # noqa: F811
    """With the second look on and both models saying that nothing changes, a command of which the check says that it
    writes one of his files still goes to him; one that only names such a file is read by them, as before."""
    client, console, remote, _ = site
    owner_signs_in(site)
    code, data, plain = a_copy(tmp_path)
    helper = Via(client, remote["helper"])
    asked = says(monkeypatch, sonnet=("reads", "It only changes its own copy."), haiku=("reads", "Its own code copy."))
    for cmd in ("git apply check.patch", SCRIPT.format(body="open('sutradhar_agent/gate.py', 'w').write('x')"),
                "cp /tmp/new.py sutradhar_agent/gate.py"):
        want = gate.request_of("Bash", {"command": cmd}, str(code))
        assert second_look.asked_of(want["type"], want["detail"]) == ()
        before = cards(console)
        v = helper.call("POST", "/api/gate/check", want)
        assert v["allow"] is False and cards(console) == before + 1 and asked == [], cmd
    named = gate.request_of("Bash", {"command": "cp sutradhar_agent/gate.py /tmp/copy.py"}, str(code))
    assert named["type"] == "protect.rules" and "own" not in named["detail"]
    assert second_look.asked_of("protect.rules", named["detail"]) == (second_look.FIRST, second_look.SECOND)
    v = helper.call("POST", "/api/gate/check", named)
    assert v["allow"] is True and len(asked) == 2
    assert json.dumps(named["detail"]) and second_look.asked_of("protect.rules", {"command": "x", "own": ["rules/team.md"]}) == ()
    gate._CWD.set(())


def test_four_more_ways_one_of_his_files_is_written_are_said(tmp_path):
    """From the review of the release that brought this reading in (1.2.4)."""
    code, data, plain = a_copy(tmp_path)
    (code / "docs.patch").write_text(PATCH.format(name="docs/GUIDE.md"), encoding="utf-8")
    (code / "check.patch").write_text(PATCH.format(name=CHECK), encoding="utf-8")
    # a second patch handed on standard input beside one that is named
    said = lambda cmd: any(CHECK in name for name in own(cmd, code) or [])       # noqa: E731
    assert said("git apply docs.patch - < check.patch")
    assert own("git apply docs.patch", code) is None
    # a name taken out of its module: from os import replace
    (code / "fix.py").write_text("from os import replace\nreplace('new.py', 'sutradhar_agent/gate.py')\n", encoding="utf-8")
    assert said("python3 fix.py")
    (code / "words.py").write_text("print('a b'.replace('a', 'b'))\n", encoding="utf-8")
    assert own("python3 words.py", code) is None
    # where a script's output is sent is the shell's writing, whatever the script does
    assert said("python3 -c 'print(1)' > sutradhar_agent/gate.py")
    assert own("python3 -c 'print(1)' > notes.txt", code) is None


def test_a_patch_is_approved_by_its_text_also_when_the_command_names_the_file(tmp_path):
    """Found by the review of 1.3.0: `patch FILE plain.diff` names its target itself, so the patch was kept without its
    checksum, and another text under the same name went under the same yes. And text handed to a shell that starts
    another one was lost on the way."""
    (tmp_path / "sutradhar_agent").mkdir()
    (tmp_path / "sutradhar_agent" / "gate.py").write_text("a\n", encoding="utf-8")
    plain = tmp_path / "plain.diff"
    shas = []
    for new in ("b", "c"):
        plain.write_text(f"1c1\n< a\n---\n> {new}\n", encoding="utf-8")
        got = gate.classify("Bash", {"command": "patch sutradhar_agent/gate.py plain.diff", "_cwd": str(tmp_path)})
        assert got[0] == "protect.rules"
        shas.append(got[2]["patch"][0]["sha"])
    assert shas[0] != shas[1]
    (tmp_path / "q.diff").write_text("--- a/sutradhar_agent/gate.py\n+++ b/sutradhar_agent/gate.py\n@@ -1 +1 @@\n-a\n+b\n", encoding="utf-8")
    got = gate.classify("Bash", {"command": "bash -c 'bash -s' <<'EOF'\nset -e\ngit apply q.diff\nEOF", "_cwd": str(tmp_path)})
    assert got and got[0] == "protect.rules" and got[2]["own"]


def test_the_line_ends_in_an_argument_of_printf_are_line_ends():
    gone = "rm -rf"
    assert gate.classify("Bash", {"command": f"printf '%b' 'set -e\\n{gone} /srv/data' | bash"})[0] == "delete.files"
    assert gate.classify("Bash", {"command": "printf '%b' 'set -e\\nls /srv/data' | bash"}) is None
