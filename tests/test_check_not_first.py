# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""An act whose program is not the first word of its command (18 Dec 2026). The check took the first word of a command
for its program, so a delete, a reboot, a model CLI updated or the switch script was not seen at all behind the head of
a one-line function, a redirection, the name of an arm of `case`, nor when kept by `trap` or `alias`, nor in a
here-string read out to a shell by another program. Each form is asked about as the same act written plainly is."""
import pytest

from sutradhar_agent import gate

HOME = "/home/nishant/projects/site"


def kinds(cmd, cwd=HOME):
    """Every kind of act the check finds in a command, the one it is named by first; None if it is not asked about."""
    hit = gate.classify("Bash", {"command": cmd, "_cwd": cwd})
    return None if not hit else (hit[0], *sorted(k for k in hit[2].get("kinds", []) if k != hit[0]))


# (what it is, the form, the same act written plainly)
HIDDEN = [
    ('function, the word function', 'function clean { rm -rf /srv/data; }; clean', 'rm -rf /srv/data'),
    ('function, the word function and brackets', 'function clean() { rm -rf /srv/data; }; clean', 'rm -rf /srv/data'),
    ('function, name()', 'clean() { rm -rf /srv/data; }; clean', 'rm -rf /srv/data'),
    ('function, name ()', 'clean () { rm -rf /srv/data; }; clean', 'rm -rf /srv/data'),
    ('function, name(){', 'clean(){ rm -rf /srv/data; }; clean', 'rm -rf /srv/data'),
    ('function, never called', 'clean() { rm -rf /srv/data; }', 'rm -rf /srv/data'),
    ('function, with sudo', 'clean() { sudo rm -rf /srv/data; }; clean', 'sudo rm -rf /srv/data'),
    ('function, body in brackets', 'clean() ( rm -rf /srv/data ); clean', 'rm -rf /srv/data'),
    ('function, braces in braces', 'clean() { { rm -rf /srv/data; }; }; clean', 'rm -rf /srv/data'),
    ('function, a temporary folder', 'clean() { rm -rf /tmp/x; }; clean', 'rm -rf /tmp/x'),
    ('function, a name with a dash', 'clean-up() { rm -rf /srv/data; }; clean-up', 'rm -rf /srv/data'),
    ('function after another command', 'set -e; clean() { rm -rf /srv/data; }; clean', 'rm -rf /srv/data'),
    ('function after &&', 'cd /srv && clean() { rm -rf data; } && clean', 'cd /srv && rm -rf data'),
    ('function in a function', 'a() { b() { rm -rf /srv/data; }; b; }; a', 'rm -rf /srv/data'),
    ('function, a redirection first in it', 'clean() { 2>/dev/null rm -rf /srv/data; }; clean', 'rm -rf /srv/data 2>/dev/null'),
    ('function, a reboot', 'stop() { reboot; }; stop', 'reboot'),
    ('function, a shutdown with sudo', 'stop() { sudo shutdown -h now; }; stop', 'sudo shutdown -h now'),
    ('function, a model CLI updated', 'up() { claude update; }; up', 'claude update'),
    ('function, the switch script', 'go() { bash /srv/app/switch.sh; }; go', 'bash /srv/app/switch.sh'),
    ('function, a delete carried for a shell', "clean() { bash -c 'rm -rf /srv/data'; }; clean", "bash -c 'rm -rf /srv/data'"),
    ('function, a delete carried for ssh', "clean() { ssh host 'rm -rf /srv/data'; }; clean", "ssh host 'rm -rf /srv/data'"),
    ('function, in text fed to a shell', "bash <<'EOF'\nset -e\nclean() { rm -rf /srv/data; }; clean\nEOF", "bash <<'EOF'\nset -e\nrm -rf /srv/data\nEOF"),
    ('function, in quotes for ssh', "ssh host 'clean() { rm -rf /srv/data; }; clean'", "ssh host 'rm -rf /srv/data'"),
    ('function, in quotes for a shell', "bash -c 'clean() { rm -rf /srv/data; }; clean'", "bash -c 'rm -rf /srv/data'"),
    ('function, on lines (seen before)', 'clean() {\n  rm -rf /srv/data\n}\nclean', 'rm -rf /srv/data'),
    ('function, a second command (seen before)', 'clean() { cd /srv; rm -rf data; }; clean', 'cd /srv; rm -rf data'),
    ('redirection to a log first', '> /tmp/out.log rm -rf /srv/data', 'rm -rf /srv/data > /tmp/out.log'),
    ('errors thrown away first', '2>/dev/null rm -rf /srv/data', 'rm -rf /srv/data 2>/dev/null'),
    ('two redirections first', '>/dev/null 2>&1 rm -rf /srv/data', 'rm -rf /srv/data >/dev/null 2>&1'),
    ('both streams to a log first', '&> /tmp/l rm -rf /srv/data', 'rm -rf /srv/data &> /tmp/l'),
    ('added to a log first', '>> run.log rm -rf /srv/data', 'rm -rf /srv/data >> run.log'),
    ('input from nowhere first', '< /dev/null rm -rf /srv/data', 'rm -rf /srv/data < /dev/null'),
    ('redirection first, then sudo', '2>/dev/null sudo rm -rf /srv/data', 'sudo rm -rf /srv/data 2>/dev/null'),
    ('a variable, then a redirection', 'X=1 2>/dev/null rm -rf /srv/data', 'X=1 rm -rf /srv/data 2>/dev/null'),
    ('a redirection, then a variable', '2>/dev/null X=1 rm -rf /srv/data', 'X=1 rm -rf /srv/data 2>/dev/null'),
    ('redirection first, after another command', 'ls; 2>/dev/null rm -rf /srv/data', 'ls; rm -rf /srv/data 2>/dev/null'),
    ('redirection first, after cd and &&', 'cd /srv && 2>/dev/null rm -rf data', 'cd /srv && rm -rf data 2>/dev/null'),
    ('redirection first, after then', 'if true; then 2>/dev/null rm -rf /srv/data; fi', 'if true; then rm -rf /srv/data 2>/dev/null; fi'),
    ('redirection first, in braces', '{ 2>/dev/null rm -rf /srv/data; }', '{ rm -rf /srv/data 2>/dev/null; }'),
    ('redirection first, a temporary folder', '2>/dev/null rm -rf /tmp/x', 'rm -rf /tmp/x 2>/dev/null'),
    ('redirection first, a shell with -c', "2>/dev/null bash -c 'rm -rf /srv/data'", "bash -c 'rm -rf /srv/data' 2>/dev/null"),
    ('redirection first, ssh', "2>/dev/null ssh host 'rm -rf /srv/data'", "ssh host 'rm -rf /srv/data' 2>/dev/null"),
    ('redirection first, a reboot', '2>/dev/null reboot', 'reboot 2>/dev/null'),
    ('redirection first, a model CLI updated', '>/dev/null claude update', 'claude update >/dev/null'),
    ('redirection first, the switch script', '> /tmp/s.log bash /srv/app/switch.sh', 'bash /srv/app/switch.sh > /tmp/s.log'),
    ('redirection first, a number joined to a file', '2>err.txt rm -rf /srv/data', 'rm -rf /srv/data 2>err.txt'),
    ('redirection first, in a pipeline', 'ls | 2>/dev/null xargs rm -f', 'ls | xargs rm -f 2>/dev/null'),
    ('a here-string first, then the shell', "<<< 'rm -rf /srv/data' bash", "bash <<< 'rm -rf /srv/data'"),
    ('a here-document first, then the shell', "<<'EOF' bash\nset -e\nrm -rf /srv/data\nEOF", "bash <<'EOF'\nset -e\nrm -rf /srv/data\nEOF"),
    ('a file first, then the shell', "< /dev/stdin 2>/dev/null bash -c 'rm -rf /srv/data'", "bash -c 'rm -rf /srv/data'"),
    ('trap, single quotes', "trap 'rm -rf /srv/data' EXIT; make", 'rm -rf /srv/data; make'),
    ('trap, double quotes', 'trap "rm -rf /srv/data" EXIT', 'rm -rf /srv/data'),
    ('trap after --', "trap -- 'rm -rf /srv/data' EXIT INT", 'rm -rf /srv/data'),
    ('trap, two commands, the delete second', "trap 'echo bye; rm -rf /srv/data' 0", 'echo bye; rm -rf /srv/data'),
    ('trap, a temporary folder', "trap 'rm -rf /tmp/x' EXIT; make", 'rm -rf /tmp/x; make'),
    ('trap, a variable nobody set', 'trap \'rm -rf "$tmp"\' EXIT', 'rm -rf "$tmp"'),
    ('trap, what mktemp made', 'tmp=$(mktemp -d); trap \'rm -rf "$tmp"\' EXIT; make', 'tmp=$(mktemp -d); rm -rf "$tmp"; make'),
    ('trap, with sudo', "trap 'sudo rm -rf /srv/data' EXIT", 'sudo rm -rf /srv/data'),
    ('trap, a reboot', "trap 'reboot' ERR", 'reboot'),
    ('trap, a function that deletes', 'bye() { rm -rf /srv/data; }; trap bye EXIT', 'rm -rf /srv/data'),
    ('trap, not in quotes', 'trap rm\\ -rf\\ /srv/data EXIT', 'rm -rf /srv/data'),
    ('trap, in quotes for ssh', 'ssh host \'trap "rm -rf /srv/data" EXIT; make\'', "ssh host 'rm -rf /srv/data; make'"),
    ('trap, in text fed to a shell', "bash <<'EOF'\nset -e\ntrap 'rm -rf /srv/data' EXIT\nmake\nEOF", "bash <<'EOF'\nset -e\nrm -rf /srv/data\nmake\nEOF"),
    ('trap, a redirection before it', "2>/dev/null trap 'rm -rf /srv/data' EXIT", 'rm -rf /srv/data 2>/dev/null'),
    ('trap, a shell carried in it', 'trap "bash -c \'rm -rf /srv/data\'" EXIT', "bash -c 'rm -rf /srv/data'"),
    ('alias, single quotes, called', "alias c='rm -rf /srv/data'; c", 'rm -rf /srv/data'),
    ('alias, double quotes', 'alias c="rm -rf /srv/data"; c', 'rm -rf /srv/data'),
    ('alias, never called', "alias c='rm -rf /srv/data'", 'rm -rf /srv/data'),
    ('alias, the second of two', "alias l='ls -la' c='rm -rf /srv/data'; c", 'rm -rf /srv/data'),
    ("alias, zsh's -g", "alias -g c='rm -rf /srv/data'", 'rm -rf /srv/data'),
    ('alias, after shopt', "shopt -s expand_aliases; alias c='rm -rf /srv/data'; c", 'rm -rf /srv/data'),
    ('alias, with sudo', "alias c='sudo rm -rf /srv/data'; c", 'sudo rm -rf /srv/data'),
    ('alias, a temporary folder', "alias c='rm -rf /tmp/x'; c", 'rm -rf /tmp/x'),
    ('alias, the program alone', 'alias c=rm; c -rf /srv/data', 'rm -rf /srv/data'),
    ('alias, two commands, the delete second', "alias c='echo bye; rm -rf /srv/data'; c", 'echo bye; rm -rf /srv/data'),
    ('alias, a reboot', "alias r='reboot'; r", 'reboot'),
    ('alias, in quotes for ssh', 'ssh host "alias c=\'rm -rf /srv/data\'; c"', "ssh host 'rm -rf /srv/data'"),
    ('alias, in text fed to a shell', "bash <<'EOF'\nshopt -s expand_aliases\nalias c='rm -rf /srv/data'\nc\nEOF", "bash <<'EOF'\nset -e\nrm -rf /srv/data\nEOF"),
    ('here-string, cat into bash', "cat <<< 'rm -rf /srv/data' | bash", "bash <<< 'rm -rf /srv/data'"),
    ('here-string, double quotes, cat into sh', 'cat <<< "rm -rf /srv/data" | sh', 'sh <<< "rm -rf /srv/data"'),
    ('here-string joined to the sign', "cat <<<'rm -rf /srv/data' | bash", "bash <<< 'rm -rf /srv/data'"),
    ('here-string, a second command in it', "cat <<< 'set -e; rm -rf /srv/data' | bash", "bash <<< 'set -e; rm -rf /srv/data'"),
    ("here-string, cat into ssh's shell", "cat <<< 'rm -rf /srv/data' | ssh host bash", "ssh host bash <<< 'rm -rf /srv/data'"),
    ("here-string, cat into sudo's shell", "cat <<< 'rm -rf /srv/data' | sudo bash", "sudo bash <<< 'rm -rf /srv/data'"),
    ('here-string, through tee', "tee run.sh <<< 'rm -rf /srv/data' | bash", "bash <<< 'rm -rf /srv/data'"),
    ('here-string, through sed', "sed 's/a/a/' <<< 'rm -rf /srv/data' | bash", "bash <<< 'rm -rf /srv/data'"),
    ('here-string, two programs before the shell', "cat <<< 'rm -rf /srv/data' | tee run.log | bash", "bash <<< 'rm -rf /srv/data'"),
    ('here-string, a log after the shell', "cat <<< 'rm -rf /srv/data' | bash > /tmp/o.log", "bash <<< 'rm -rf /srv/data' > /tmp/o.log"),
    ('here-string, a temporary folder', "cat <<< 'rm -rf /tmp/x' | bash", "bash <<< 'rm -rf /tmp/x'"),
    ('case, one arm', 'case "$1" in clean) rm -rf /srv/data ;; esac', 'rm -rf /srv/data'),
    ('case, the second arm', 'case $1 in a) echo a ;; b) rm -rf /srv/data ;; esac', 'echo a; rm -rf /srv/data'),
    ('case, an arm of two names', 'case $1 in a|b) rm -rf /srv/data ;; esac', 'rm -rf /srv/data'),
    ('case, any name', 'case $1 in *) rm -rf /srv/data ;; esac', 'rm -rf /srv/data'),
    ('case, the name in brackets', 'case $1 in (clean) rm -rf /srv/data ;; esac', 'rm -rf /srv/data'),
    ('case, on lines, the arm on one', 'case $1 in\n  clean) rm -rf /srv/data ;;\nesac', 'rm -rf /srv/data'),
    ('case, a reboot', 'case $1 in stop) reboot ;; esac', 'reboot'),
    ('after time (seen before)', 'time rm -rf /srv/data', 'rm -rf /srv/data'),
    ('after ! (seen before)', '! rm -rf /srv/data', 'rm -rf /srv/data'),
    ('after if (seen before)', 'if rm -rf /srv/data; then echo ok; fi', 'rm -rf /srv/data'),
    ('in braces after && (seen before)', 'true && { rm -rf /srv/data; }', 'rm -rf /srv/data'),
    ('after else (seen before)', 'if false; then :; else rm -rf /srv/data; fi', 'rm -rf /srv/data'),
    ('after while', 'while rm -rf /srv/data; do break; done', 'rm -rf /srv/data'),
    ('the name in quotes (seen before)', '"rm" -rf /srv/data', 'rm -rf /srv/data'),
    ('sudo, then a redirection', 'sudo 2>/dev/null rm -rf /srv/data', 'sudo rm -rf /srv/data 2>/dev/null'),
    ('sudo with a user, then a redirection', 'sudo -u app 2>/dev/null rm -rf /srv/data', 'sudo -u app rm -rf /srv/data 2>/dev/null'),
    ('nohup, then a log', 'nohup > /tmp/n.log rm -rf /srv/data &', 'nohup rm -rf /srv/data > /tmp/n.log &'),
    ('time, then a redirection', 'time 2>/dev/null rm -rf /srv/data', 'time rm -rf /srv/data 2>/dev/null'),
    ('env with a variable, then a log', 'env X=1 > /tmp/l rm -rf /srv/data', 'env X=1 rm -rf /srv/data > /tmp/l'),
    ('timeout, then a redirection', 'timeout 5 2>/dev/null rm -rf /srv/data', 'timeout 5 rm -rf /srv/data 2>/dev/null'),
    ('output to the error stream first', '>&2 rm -rf /srv/data', 'rm -rf /srv/data >&2'),
    ('input from another command first', '< <(echo y) rm -ri /srv/data', 'rm -ri /srv/data < <(echo y)'),
    ('a function named time', 'time() { rm -rf /srv/data; }; time', 'rm -rf /srv/data'),
    ('a function named sudo', 'sudo() { rm -rf /srv/data; }; sudo', 'rm -rf /srv/data'),
    ('a function in braces', '{ clean() { rm -rf /srv/data; }; clean; }', '{ rm -rf /srv/data; }'),
    ('a function that sets a trap', "f() { trap 'rm -rf /srv/data' EXIT; }; f", 'rm -rf /srv/data'),
    ('a function with case in it', 'f() { case $1 in a) rm -rf /srv/data ;; esac; }; f a', 'rm -rf /srv/data'),
    ('case after then', 'if true; then case $1 in a) rm -rf /srv/data ;; esac; fi', 'if true; then rm -rf /srv/data; fi'),
    ('case, a redirection first in the arm', 'case $1 in a) 2>/dev/null rm -rf /srv/data ;; esac', 'rm -rf /srv/data 2>/dev/null'),
    ('case on what a command prints, in quotes', 'case "$(uname)" in Linux) rm -rf /srv/data ;; esac', 'rm -rf /srv/data'),
    ('case on what a command prints', 'case $(uname -s) in Linux) rm -rf /srv/data ;; esac', 'rm -rf /srv/data'),
    ('case, a name with a set of letters', 'case $a in [yY]*) rm -rf /srv/data ;; esac', 'rm -rf /srv/data'),
    ("case, the arm's name on its own line", 'case $1 in\n  clean)\n    rm -rf /srv/data\n    ;;\nesac', 'rm -rf /srv/data'),
    ('alias, a redirection before it', "2>/dev/null alias c='rm -rf /srv/data'", 'rm -rf /srv/data 2>/dev/null'),
    ('here-string, a redirection before cat', "2>/dev/null cat <<< 'rm -rf /srv/data' | bash", "bash <<< 'rm -rf /srv/data'"),
    ('here-string, a redirection before the shell', "cat <<< 'rm -rf /srv/data' | 2>/dev/null bash", "bash <<< 'rm -rf /srv/data' 2>/dev/null"),
    ('printed, a redirection before the shell', "echo 'rm -rf /srv/data' | 2>/dev/null bash", "echo 'rm -rf /srv/data' | bash 2>/dev/null"),
    ('here-document, errors thrown away first', "2>/dev/null bash <<'EOF'\nset -e\nrm -rf /srv/data\nEOF", "bash 2>/dev/null <<'EOF'\nset -e\nrm -rf /srv/data\nEOF"),
    ('here-document, a log first', "> /tmp/run.log 2>&1 bash -s <<'EOF'\nset -e\nrm -rf /srv/data\nEOF", "bash -s > /tmp/run.log 2>&1 <<'EOF'\nset -e\nrm -rf /srv/data\nEOF"),
    ('here-document for ssh, errors thrown away first', "2>/dev/null ssh host bash <<'EOF'\nset -e\nrm -rf /srv/data\nEOF", "ssh host bash 2>/dev/null <<'EOF'\nset -e\nrm -rf /srv/data\nEOF"),
    ('here-document first, after another command', "ls; <<'EOF' bash\nset -e\nrm -rf /srv/data\nEOF", "ls; bash <<'EOF'\nset -e\nrm -rf /srv/data\nEOF"),
    ('here-document, a temporary folder, a log first', "> /tmp/run.log bash <<'EOF'\nset -e\nrm -rf /tmp/x\nEOF", "bash > /tmp/run.log <<'EOF'\nset -e\nrm -rf /tmp/x\nEOF"),
    ('a force push behind a function (seen before)', 'p() { git push --force; }; p', 'git push --force'),
]

# (what it is, a command that holds such a form and does nothing the check asks about)
CALM = [
    ('a function that only reads', 'show() { cat notes.txt; }; show'),
    ('a function that lists', 'll() { ls -la "$@"; }; ll /srv'),
    ('a function whose words name a delete', "say() { echo 'rm -rf /srv/data'; }; say"),
    ('a function that greps for a delete', "f() { grep -r 'rm -rf' docs; }; f"),
    ('errors thrown away, a listing', '2>/dev/null ls /srv'),
    ('a log first, a listing', '> /tmp/out.log ls -la /srv'),
    ('errors thrown away, words that name a delete', "2>/dev/null echo 'rm -rf /srv/data'"),
    ('a redirection first, grep for a delete', "2>/dev/null grep -r 'rm -rf' docs"),
    ('an empty file made', '> /tmp/empty.txt'),
    ('an empty file made, then a listing', ': > notes.txt; ls'),
    ('trap taken off', 'trap - EXIT'),
    ('trap that ignores a signal', "trap '' INT TERM"),
    ('trap listed', 'trap -p'),
    ('trap, signals listed', 'trap -l'),
    ('trap that prints', "trap 'echo done' EXIT; make"),
    ('trap that ends a child', "trap 'kill $PID' EXIT; make"),
    ('alias for a listing', "alias ll='ls -la'; ll"),
    ('aliases listed', 'alias'),
    ('aliases listed with -p', 'alias -p'),
    ('alias whose value greps for a delete', 'alias f="grep -r \'rm -rf\' docs"; f'),
    ('here-string only printed', "cat <<< 'rm -rf /srv/data'"),
    ('here-string written to a file', "cat <<< 'rm -rf /srv/data' > note.txt"),
    ('here-string searched', "grep rm <<< 'rm -rf /srv/data'"),
    ('here-string piped to a program that reads', "cat <<< 'rm -rf /srv/data' | wc -l"),
    ('case that only prints', 'case $1 in a) echo a ;; *) echo other ;; esac'),
    ('case whose words name a delete', "case $1 in a) echo 'rm -rf /srv/data' ;; esac"),
    ('a word that ends in a bracket', 'echo done) rm'),
    ('a note that names a function', 'sut note T-0001 "clean() { rm -rf /srv/data; } is the function"'),
    ('a commit message that names a trap', 'git commit -m "trap \'rm -rf x\' EXIT is read now"'),
    ('an error printed to the error stream', '>&2 echo "error: rm -rf failed"'),
    ('all output of the shell to a log', 'exec > /tmp/run.log 2>&1'),
    ('a stream copied', 'exec 3>&1'),
    ('a function that prints how to call', 'usage() { echo "usage: $0 [clean|reboot]"; }; usage'),
    ('a function that logs', 'log() { echo "$@" >&2; }; log hi'),
    ('a function that ends the script', 'die() { echo "$*" >&2; exit 1; }; [ -d x ] || die \'no x\''),
    ('a function that does nothing', 'f() { :; }; f'),
    ('case, an arm named reboot that prints', 'case $1 in reboot) echo "would reboot" ;; esac'),
    ('case on lines, arms named like programs', 'case "$1" in\n  reboot)\n    echo no ;;\n  rm)\n    echo no ;;\nesac'),
    ('case, an arm of two names like programs', 'case $x in rm|rmdir) echo no ;; esac'),
    ('brackets round one program', '(make) && echo ok'),
    ('a folder found by a command, then a program', 'v=$(cd x; pwd) make'),
    ("the build's errors joined to its output", '2>&1 make | tee build.log'),
    ('a here-string for a program that reads', 'cat <<< "$json" | jq .'),
    ('a here-string for Python', "python3 <<< 'print(1)'"),
    ('a here-document, errors thrown away, for cat', "2>/dev/null cat > note.txt <<'EOF'\nset -e\nrm -rf /srv/data\nEOF"),
    ('a list set, then a listing', 'files=(a b c); ls "${files[@]}"'),
]


@pytest.mark.parametrize("what,form,plain", HIDDEN, ids=[h[0] for h in HIDDEN])
def test_an_act_that_is_not_first_in_its_command_is_asked_about_as_the_plain_one_is(what, form, plain):
    assert kinds(plain) is not None, plain
    # (a clearing of a temporary folder may be named as the heavier kind in one of the two: the weighing reads what it
    # cannot place as outside, and that only ever asks for more)
    assert kinds(form) == kinds(plain) or ("a temporary folder" in what and {kinds(form), kinds(plain)} == {
        ("delete.temp",), ("delete.files",)}), form


def test_the_delete_of_a_work_folder_is_a_delete_of_files_in_every_form():
    """Not only "the same as the plain one": the plain one must be the delete it is."""
    for what, form, plain in HIDDEN:
        if "/srv/data" in form and "rm -r" in form:
            assert kinds(form)[0] == "delete.files", form
    assert kinds("clean() { rm -rf /tmp/x; }; clean") == ("delete.temp",)
    assert kinds("stop() { reboot; }; stop") == ("production.service",)
    assert kinds(">/dev/null claude update") == ("tool.account",)
    assert kinds("go() { bash /srv/app/switch.sh; }; go") == ("production.deploy",)


@pytest.mark.parametrize("what,cmd", CALM, ids=[c[0] for c in CALM])
def test_a_form_that_holds_no_act_is_not_asked_about(what, cmd):
    assert kinds(cmd) is None, cmd


def test_the_new_reading_stands_beside_the_old_one_never_in_its_place(monkeypatch):
    """Every piece the check judged before is still judged: with the new readings switched off, what is read is a
    part of what is read with them, and every kind found without them is found with them."""
    cmds = [form for _, form, _ in HIDDEN] + [plain for _, _, plain in HIDDEN] + [cmd for _, cmd in CALM]
    new = {cmd: (gate._texts(cmd), kinds(cmd)) for cmd in cmds}
    monkeypatch.setattr(gate, "_not_first", lambda pipe: [])
    monkeypatch.setattr(gate, "_behind_takes", lambda head: False)
    for cmd in cmds:
        old_texts, old_kinds = gate._texts(cmd), kinds(cmd)
        new_texts, new_kinds = new[cmd]
        assert not [t for t in old_texts if t not in new_texts], cmd
        assert set(old_kinds or ()) <= set(new_kinds or ()), cmd


def test_a_command_is_written_with_its_program_first():
    for one, plain in (
            ("2>/dev/null rm -rf x", "rm -rf x 2>/dev/null"),
            ("> /tmp/out.log 2>&1 sudo -u app rm -rf x", "sudo -u app rm -rf x > /tmp/out.log 2>&1"),
            ("sudo -u app 2>/dev/null rm -rf x", "sudo -u app rm -rf x 2>/dev/null"),
            ("X=1 2>/dev/null rm -rf x", "X=1 rm -rf x 2>/dev/null"),
            ("clean() { rm -rf x", "rm -rf x"),
            ("function clean { rm -rf x", "rm -rf x"),
            ("clean(){ 2>/dev/null rm -rf x", "rm -rf x 2>/dev/null"),
            ("case $1 in clean) rm -rf x", "rm -rf x"),
            ("(clean) rm -rf x", "rm -rf x"),
            ("*) rm -rf x", "rm -rf x"),
            ("then 2>/dev/null rm -rf x", "rm -rf x 2>/dev/null"),
            ("<<< 'rm -rf x' bash", "bash <<< 'rm -rf x'"),
            ("< <(echo y) rm -ri x", "rm -ri x < <(echo y)"),
            # nothing is left to run
            ("> /tmp/empty.txt", ""),
            ("exec > /tmp/run.log 2>&1", ""),
            ("case $1 in", ""),
            ("case $x in rm", ""),
            ("clean)", "")):
        assert gate._front(one) == (plain, True), one
    for one in ("rm -rf x 2>/dev/null", "ls -la", "echo done) rm", "list=(a b) ls", "then rm -rf x", "sudo rm -rf x",
                "python3 -c 'print()'", "pwd)/bin/tool x"):
        assert gate._front(one) == (one, False), one


def test_what_trap_and_alias_keep_and_what_a_here_string_hands_on():
    for pipe, lines in (
            (["trap 'rm -rf x' EXIT"], ["rm -rf x"]),
            (["trap -- 'rm -rf x; echo bye' EXIT INT"], ["rm -rf x; echo bye"]),
            (["trap - EXIT"], []), (["trap '' INT"], []), (["trap -p"], []), (["trap -l"], []), (["trap 2 3"], []),
            (["alias c='rm -rf x' l='ls -la'"], ["rm -rf x", "ls -la"]),
            (["alias -g c='rm -rf x'"], ["rm -rf x"]), (["alias"], []), (["alias -p"], []),
            (["cat <<< 'rm -rf x'", "bash"], ["rm -rf x"]),
            (["cat <<< 'rm -rf x'", "tee run.log", "ssh host bash"], ["rm -rf x"]),
            (["cat <<< 'rm -rf x'", "wc -l"], []),
            (["cat <<< 'rm -rf x'"], []),
            (["2>/dev/null trap 'rm -rf x' EXIT"], ["trap 'rm -rf x' EXIT 2>/dev/null"])):      # (read again from there)
        assert gate._not_first(pipe) == lines, pipe


def test_such_forms_in_a_script_file_are_read_too(tmp_path):
    """A script a command runs is read line by line, the same way: these are the forms scripts are written in."""
    for name, body in (
            ("fn.sh", "#!/bin/bash\nset -e\nclean() { rm -rf /srv/data; }\nclean\n"),
            ("arm.sh", "#!/bin/bash\ncase \"$1\" in\n  clean) rm -rf /srv/data ;;\n  *) echo usage ;;\nesac\n"),
            ("quiet.sh", "#!/bin/bash\nset -e\n2>/dev/null rm -rf /srv/data\n"),
            ("trap.sh", "#!/bin/bash\nset -e\ntrap 'rm -rf /srv/data' EXIT\nmake\n"),
            ("alias.sh", "#!/bin/bash\nshopt -s expand_aliases\nalias c='rm -rf /srv/data'\nc\n")):
        (tmp_path / name).write_text(body, encoding="utf-8")
        for cmd in (f"bash {name}", f"2>/dev/null bash {name}", f"< {name} bash", f"run() {{ bash {name}; }}; run"):
            hit = gate.classify("Bash", {"command": cmd, "_cwd": str(tmp_path)})
            assert hit and hit[0] == "delete.files", (name, cmd)
    (tmp_path / "calm.sh").write_text("#!/bin/bash\nlog() { echo \"$@\" >&2; }\ncase \"$1\" in\n  reboot) log no ;;\nesac\n"
                                      ">&2 echo done\ntrap 'echo bye' EXIT\n", encoding="utf-8")
    assert gate.classify("Bash", {"command": "bash calm.sh", "_cwd": str(tmp_path)}) is None
