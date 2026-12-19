# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A command written in the words of a program that starts another: `kubectl exec pod -- rm -rf x`, `chroot /mnt rm
-rf x`, `su - postgres -c 'rm -rf x'`. Until 18 Dec 2026 the command a program carries was read for a shell's -c,
`docker exec`, `ssh`, `ip netns exec` and `eval` alone; behind any other program a delete, a reboot or a model CLI
signed in was not asked about, because the patterns want such a program at the start of a command.

Nothing here is run: each text is handed to the check to be named."""
import re
import time

import pytest

from sutradhar_agent import gate

GONE = "rm -rf /var/lib/example/old"

# the carried command as bare words after the program: `{c}` stands where it is written
WORDS = [
    "kubectl exec pod -- {c}",
    "kubectl exec -it pod -c app -- {c}",
    "kubectl -n prod exec pod -- {c}",
    "kubectl exec pod {c}",
    "oc exec pod -- {c}",
    "chroot /mnt {c}",
    "sudo chroot /mnt {c}",
    "chroot --userspec=app:app /mnt {c}",
    "nsenter -t 1 -m {c}",
    "nsenter --target 1 --mount --uts -- {c}",
    "unshare -m {c}",
    "unshare --mount --pid --fork {c}",
    "lxc exec box -- {c}",
    "lxc exec box --env A=1 -- {c}",
    "incus exec box -- {c}",
    "lxc-attach -n box -- {c}",
    "pct exec 100 -- {c}",
    "sshpass -p x ssh db-host {c}",
    "sshpass -f /run/pw ssh -p 2222 db-host {c}",
    "mosh db-host -- {c}",
    "runuser -u postgres -- {c}",
    "runuser -u postgres {c}",
    "setsid {c}",
    "flock /run/x.lock {c}",
    "systemd-run --wait {c}",
    "busybox {c}",
    "strace -f {c}",
    "pkexec {c}",
    "gosu app {c}",
    "fakeroot {c}",
    "torsocks {c}",
    "watch -n 5 {c}",
    "wsl {c}",
    "adb shell {c}",
    "plink db-host {c}",
    "docker run --rm -v /srv:/srv ubuntu {c}",
    "docker compose exec web {c}",
    "podman run --rm alpine {c}",
    "pnpm exec {c}",
    "git submodule foreach {c}",
    "a-tool-nobody-listed --flag {c}",          # no list of such programs decides: one nobody thought of is read too
]

# the carried command as one quoted word
QUOTED = [
    "su - postgres -c '{c}'",
    "su -c '{c}' postgres",
    "su postgres --command='{c}'",
    "runuser -l postgres -c '{c}'",
    "sg docker '{c}'",
    "sg docker -c '{c}'",
    "script -qc '{c}' /dev/null",
    "watch '{c}'",
    "flock /run/x.lock -c '{c}'",
    "kubectl exec pod -- sh -c '{c}'",
    "chroot /mnt sh -c '{c}'",
    "nsenter -t 1 -m sh -c '{c}'",
    "lxc exec box -- bash -lc '{c}'",
    "mosh db-host -- sh -c '{c}'",
    "sshpass -p x ssh db-host '{c}'",
    "vagrant ssh -c '{c}'",
    "gcloud compute ssh vm --command='{c}'",
    "tmux new-session -d '{c}'",
    "ansible all -a '{c}'",
    "nix-shell --run '{c}'",
    "ssh -o ProxyCommand='{c}' db-host",
    "find . -name '*.tmp' -exec sh -c '{c}' _ {{}} +",
    "a-tool-nobody-listed --run '{c}'",
]

# (the act as written, the kind it is when it stands alone)
ACTS = [
    (GONE, "delete.files"),
    ("sudo " + GONE, "delete.files"),
    ("/bin/" + GONE, "delete.files"),
    ("rmdir /var/lib/example/old", "delete.files"),
    ("unlink /var/lib/example/key", "delete.files"),
    ("shred -u /var/lib/example/key", "delete.files"),
    ("reboot", "production.service"),
    ("shutdown -h now", "production.service"),
    ("poweroff", "production.service"),
    ("systemctl restart nginx", "production.service"),
    ("claude login", "tool.account"),
    ("codex logout", "tool.account"),
    ("./deploy/switch.sh 0123abcd", "production.deploy"),
    ("git clean -fdx", "delete.git"),
    ("git push origin main", "post.code"),
    ("dropdb app", "delete.data"),
]
# ... and what only a quoted word can hold: more than one command
LINES = [
    ("if true; then " + GONE + "; fi", "delete.files"),
    ("for f in a b; do rm /var/lib/example/$f; done", "delete.files"),
    ("set -e\ncd /var/lib/example\n" + GONE, "delete.files"),
    ("cd /var/lib/example && env KEEP=1 nohup " + GONE, "delete.files"),
]


def kind(cmd, cwd=""):
    return (gate.classify("Bash", {"command": cmd, "_cwd": cwd}) or [None])[0]


def kinds(cmd):
    got = gate.classify("Bash", {"command": cmd, "_cwd": ""})
    return (got[2].get("kinds") or [got[0]]) if got else []


@pytest.mark.parametrize("form", WORDS)
def test_a_command_in_the_bare_words_of_another_program_is_asked_about(form):
    for act, typ in ACTS:
        assert kind(form.format(c=act)) == typ, form.format(c=act)


@pytest.mark.parametrize("form", QUOTED)
def test_a_command_in_one_quoted_word_of_another_program_is_asked_about(form):
    for act, typ in ACTS + LINES:
        assert kind(form.format(c=act)) == typ, form.format(c=act)


def test_a_quoted_word_of_several_words_is_read_also_where_bare_words_are_names():
    """`rsync` and `tar` start a program only through an option; their bare words name files. A quoted word of several
    words among them is read as a command line when a command in it begins as one."""
    for form in ("rsync -a --rsync-path='{c}' site db-host:/srv/", "tar xf site.tar --to-command='{c}'",
                 "a-tool-nobody-listed --hook '{c}'"):
        for act, typ in [(a, t) for a, t in ACTS if " " in a] + LINES:
            assert kind(form.format(c=act)) == typ, form.format(c=act)


def test_it_is_read_through_as_many_programs_as_stand_before_it():
    for cmd in (
            "sshpass -p x ssh db-host 'sudo su - postgres -c \"" + GONE + "\"'",
            "kubectl debug node/n1 -it --image=busybox -- chroot /host nsenter -t 1 -m " + GONE,
            "flock /run/x.lock setsid nohup timeout 60 " + GONE,
            "lxc exec box -- su - app -c 'cd /srv && sudo " + GONE + "'",
            "torsocks sshpass -e ssh db-host docker exec app " + GONE,
            "sudo -u app env HOME=/srv systemd-run --user --wait " + GONE,
            "ssh db-host 'kubectl exec pod -- " + GONE + "'",
            "bash -c 'chroot /mnt " + GONE + "'",
            "echo x | xargs -I{} chroot /mnt " + GONE):
        assert kind(cmd) == "delete.files", cmd


def test_a_script_run_by_its_path_through_such_a_program_is_opened(tmp_path):
    """After `ssh host` a script named by its path is opened where it lies on this machine. The same through a program
    that is known to carry a command."""
    (tmp_path / "cleanup.sh").write_text("#!/bin/sh\nset -e\ncd /var/lib/example\n" + GONE + "\n", encoding="utf-8")
    for cmd in ("flock /run/x.lock ./cleanup.sh", "chroot /mnt ./cleanup.sh", "setsid bash cleanup.sh",
                "kubectl exec pod -- sh ./cleanup.sh", "a-tool-nobody-listed bash cleanup.sh"):
        got = gate.classify("Bash", {"command": cmd, "_cwd": str(tmp_path)})
        assert got and got[0] == "delete.files" and got[2].get("script"), cmd


def test_nothing_that_was_asked_about_is_read_more_kindly():
    """The new reading stands beside the old one. What happens inside a container through `docker exec` keeps its own,
    lighter name, and a restart there is still not one of this machine's services; through any other program the
    heavier name is given."""
    assert kind("docker exec app " + GONE) == "delete.container"
    assert kind("docker exec app systemctl restart nginx") is None
    assert kind("docker exec app reboot") is None
    assert kind("docker exec app chroot /mnt " + GONE) == "delete.container"
    assert kind("docker exec app su -c '" + GONE + "'") == "delete.container"
    assert kind("docker compose exec web " + GONE) == "delete.files"
    assert kind("docker run --rm ubuntu " + GONE) == "delete.files"
    assert kind("kubectl exec pod -- systemctl restart nginx") == "production.service"
    assert kind("ssh db-host rm -rf /tmp/example") == "delete.temp"
    assert kind("kubectl exec pod -- rm -rf /tmp/example") == "delete.files"    # weighed as the heavier kind: which folder it is there is not known
    assert kind("chroot /mnt rm -rf /tmp/example") == "delete.files"       # /mnt is no temporary folder
    # every kind in the command is still carried to the place that decides
    assert kinds("git reset --hard && kubectl exec pod -- " + GONE) == ["delete.git", "delete.files"]
    assert kinds("chroot /mnt sh -c 'rm -rf /srv/old; reboot'") == ["delete.files", "production.service"]


def test_words_that_carry_no_command_are_not_asked_about():
    """The same words where nothing is carried: a verb of the program itself, the name of a file, text, a pattern."""
    for cmd in (
            "git rm --cached notes.txt",
            "npm rm left-pad",
            "pnpm rm left-pad",
            "brew unlink node",
            "git commit -m 'rm the old folder'",
            "hg commit -m 'shutdown handler'",
            "echo " + GONE + " > note.txt",
            "printf 'rm -rf %s\\n' old > cleanup.txt",
            "grep -rn 'rm -rf' docs > found.txt",
            "sed -n '/rm -rf/p' notes.txt > found.txt",
            "sed -i 's/keep/rm old/' notes.txt",
            "man rm",
            "which rm shred reboot",
            "kubectl get pods",
            "kubectl logs pod",
            "kubectl exec pod -- ls /var/lib",
            "chroot /mnt ls /var/lib",
            "su - postgres -c 'psql -l'",
            "lxc exec box -- cat /etc/hostname",
            "mosh db-host -- uptime",
            "sshpass -p x ssh db-host uptime",
            "nsenter -t 1 -m df -h",
            "apt-get install -y zsh",
            "cp deploy/switch.sh /srv/backup/",
            "chmod +x deploy/switch.sh",
            "git add -- deploy/switch.sh",
            "pkill -f shutdown-helper",
            "pkill -f 'rm -rf /var/lib/example'",
            "ufw allow ssh",
            "tmux new-session -d -s claude",
            "ip route del default",
            "git stash push -- rm-notes.txt",
            "mkdir -p build/rm",
            "curl -d 'reboot was planned' https://example.invalid/log",
            "codex exec 'rm the stale cache, then run the tests'",
            "for name in rm shred reboot; do which $name; done > found.txt",
            "[[ $1 == 'rm -rf' ]] && echo refused > note.txt",
            "npm run watch",
            "a-tool-nobody-listed --mode=shutdown-later --name=rm-old",
            "python3 tools/report.py --title 'what rm does' > report.txt",
            # found by asking about 36,891 real commands: a verb of a program held in a variable, a comment, a
            # sentence kept in a variable, a pattern with | in it, a program that only reads
            "VB=/opt/vbox/VBoxManage; \"$VB\" controlvm test-box poweroff; sleep 4",
            "vboxmanage controlvm test-box poweroff",
            "a-tool-nobody-listed list   # rm the old ones later",
            "# after this the host needs a reboot\na-tool-nobody-listed list",
            "MSG='planned REBOOT of the host tonight'; a-tool-nobody-listed say \"$MSG\"",
            "a-tool-nobody-listed print where 'message~\"reboot|shutdown|power loss\"'",
            "last reboot | head -3 > boots.txt"):
        assert kind(cmd) is None, cmd
    assert kind("docker rm old-box") == "delete.container"                  # as before: a container removed
    assert kind("(docker rm -f old-box || true)") == "delete.container"     # in brackets too: the program is docker


def test_a_program_held_in_a_variable_is_the_program(tmp_path):
    """The command's own variable names the program: its verbs are that program's, and so is what it carries."""
    assert kind("ADB=/opt/sdk/platform-tools/adb; \"$ADB\" shell " + GONE) == "delete.files"
    assert kind("K=kubectl; $K exec pod -- " + GONE) == "delete.files"
    assert kind("K=kubectl; $K get pods") is None
    # a script started in a terminal of its own is opened like one started here
    (tmp_path / "cleanup.sh").write_text("#!/bin/sh\nset -e\ncd /var/lib/example\n" + GONE + "\n", encoding="utf-8")
    got = gate.classify("Bash", {"command": "tmux new-session -d -s job \"bash cleanup.sh 2>&1 | tee run.log\"",
                                 "_cwd": str(tmp_path)})
    assert got and got[0] == "delete.files" and got[2].get("script"), got


def test_a_word_that_names_a_delete_after_a_program_nobody_listed_asks():
    """Read too much, never too little: of a program nobody listed it is not known whether it starts another, so a
    word among its words that names a delete or a stop is taken for the program it starts."""
    for cmd, typ in (("a-tool-nobody-listed rm old-entry", "delete.files"),
                     ("gsutil rm gs://bucket/old", "delete.files"),
                     ("make reboot", "production.service"),
                     ("python3 tools/admin.py shutdown", "production.service")):
        assert kind(cmd) == typ, cmd


def test_what_is_left_as_it_was():
    """Limits, each stated in docs/GATE.md, kept here so that a change to one of them is made on purpose."""
    for cmd in ("a-tool-nobody-listed del old-entry",                       # cmd's names for a delete, behind another program
                "aws ssm send-command --parameters 'commands=[\"" + GONE + "\"]'",
                "python3 -c \"import subprocess; subprocess.run(['rm', '-rf', '/var/lib/example/old'])\""):
        assert kind(cmd) is None, cmd


def test_the_names_are_those_the_patterns_want_at_the_start_of_a_command():
    """BEGINS is written by hand from the patterns of SHELL. Each name in it is asked about when it begins a command and
    not when it is a bare word after `echo`; and each plain name a pattern anchors at the start of a command is in it,
    or is named here as left out on purpose."""
    for name in sorted(gate.BEGINS):
        tail = " login" if name in ("claude", "codex", "grok") else " /var/lib/example/old"
        assert kind(name + tail) is not None, name
        assert kind("setsid " + name + tail) is not None, name
    left_out = {"sudo", "del", "erase", "rd", "ri",                         # cmd's and PowerShell's names: see the limits
                "setsid", "nohup", "env", "exec", "time", "systemd-run"}    # what the switch script may be started through
    anchored = set()
    names = re.compile(r"\(((?:[a-z][a-z-]*\|)*[a-z][a-z-]*)\)")
    for _, pat in gate.SHELL:
        for m in re.finditer(r"\(\^\|\[[^\]]+\](?:\\s\*)?(?:\|[^)]*)?\)", pat):
            at = m.end()                    # the groups that stand right after the anchor, up to the first that must be there
            while True:
                opened = re.match(r"\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)", pat[at:])
                if not opened:
                    break
                for group in names.findall(opened.group(0)):
                    anchored |= set(group.split("|"))
                at += opened.end()
                if pat[at:at + 1] not in ("?", "*"):
                    break
                at += 1
    assert {"rm", "shred", "del", "reboot", "claude"} <= anchored           # the scan still finds what it is for
    assert anchored - left_out <= gate.STARTS, sorted(anchored - left_out - gate.STARTS)


def test_many_words_are_read_in_good_time_and_none_is_passed_unread():
    """A long line of words after such a program: each carried command is read once, and a line with more of them than
    are read is asked about with the reason, not passed."""
    long = "flock /run/x.lock rsync -a " + " ".join(f"dir{n}/file{n}.txt" for n in range(400)) + " db-host:/srv/"
    t0 = time.monotonic()
    assert kind(long) is None
    many = "setsid " + " ".join(["sh"] * 60) + " -c true"
    got = gate.classify("Bash", {"command": many, "_cwd": ""})
    assert got and got[0] == "production.deploy" and got[2].get("unseen"), got
    deep = "chroot /a " * 40 + GONE
    assert kind(deep) == "delete.files"
    assert time.monotonic() - t0 < 5


def test_a_machine_stopped_or_removed_by_a_word_of_another_program_is_asked_about():
    """Found on 18 Dec 2026: a bare `reboot` was asked about, and 24 of 33 other ways to take a machine down were not."""
    for cmd in ("systemctl reboot", "sudo systemctl poweroff", "systemctl --no-wall halt", "halt", "sudo init 6", "telinit 0",
                "virsh shutdown db-vm", "virsh -c qemu:///system destroy db-vm", "virsh undefine old-vm", "onevm poweroff 12",
                "onevm terminate --hard 12", "VBoxManage controlvm db poweroff", "qm stop 101", "pct shutdown 101", "lxc stop web",
                "incus restart web", "multipass delete web", "adb -s emulator-5554 reboot", "ssh db-host 'systemctl reboot'",
                "ssh db-host virsh destroy db-vm", "cd /srv && virsh reboot db-vm"):
        assert kind(cmd) == "production.service", cmd
    for cmd in ("systemctl status nginx", "virsh list --all", "onevm show 12", "onevm list", "VBoxManage list vms", "qm list", "pct config 101",
                "lxc list", "multipass info web", "adb devices", "grep -rn 'virsh destroy' docs", "echo halt", "git init", "npm init -y",
                "systemctl list-units | grep reboot", "cat docs/init.md", "journalctl -u halt.target -n 5"):
        assert kind(cmd) is None, cmd
