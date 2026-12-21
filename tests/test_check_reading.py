# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""How the check before commands reads quoted words, command substitutions and changes of folder (0.9.89), and
what a program that only reads can still do (0.9.96)."""
import importlib.util
import itertools
import time
import pathlib

from sutradhar_agent import gate

SWITCH = "deploy/switch.sh 0123abcd --source /tmp/b.bundle --detach"
REMOVE = "rm -rf site/build"


def kind(cmd, tool="Bash", cwd=""):
    return (gate.classify(tool, {"command": cmd, "_cwd": cwd}) or [None])[0]


def test_words_of_a_note_are_not_commands():
    """13 Dec 2026: the chief wrote a note on a release ticket that named the switch script in brackets; the check
    stopped the note as a deploy and put a card before the owner. Three more false cards of the kind followed the same
    day. Words handed to a program that only reads are words."""
    for cmd in (
            f'sut note T-0001 "stage switch -> ({SWITCH}) > done"',                                # ">" and "(" inside quotes
            f"sut note T-0001 'ran `{REMOVE}` and $({REMOVE}) > x'",                                # single quotes: nothing runs
            "sut note T-0001 \"$(cat <<'EOF'\nthen the switch (" + SWITCH + ")\nEOF\n)\"",          # a note from a here-document
            "sut set T-0001 status=open --note \"$(cat <<'EOF'\nran; " + SWITCH + "\nEOF\n)\"",
            "sut note T-0001 \"$(cat <<EOF\nthen the switch (" + SWITCH + ")\nEOF\n)\"",            # not quoted, nothing live in it
            "git commit -q -m \"$(cat <<'EOF'\nFix the cleanup\n\n(" + REMOVE + " ran twice)\nEOF\n)\""):
        assert kind(cmd) is None, cmd


def test_what_still_runs_is_still_asked_about():
    """The same shapes, where something does run."""
    for cmd, typ in (
            ("sh " + SWITCH, "production.deploy"),
            (f'sut note T-0001 "x" && {REMOVE}', "delete.files"),
            (f'sut note T-0001 "x" > /srv/sutradhar-data/rules/team.md', "protect.rules"),          # a real redirect
            ("bash -c \"$(cat <<'EOF'\n" + REMOVE + "\nEOF\n)\"", "delete.files"),                   # fed to a shell
            ("echo \"$(cat <<'EOF'\n" + REMOVE + "\nEOF\n)\" | sh", "delete.files"),                 # piped into one
            ("sut note T-0001 \"$(cat <<EOF\nresult: $(" + REMOVE + ")\nEOF\n)\"", "delete.files"),  # live text in the document
            ("python3 - <<'EOF'\nimport shutil\nshutil.rmtree('site')\nEOF", "delete.files")):       # fed to an interpreter
        assert kind(cmd) == typ, cmd


def test_a_command_inside_a_substitution_is_judged_wherever_it_stands():
    """Found while fixing the above: a command between backticks, or on a second line inside $( ), was judged only when
    it stood at the very start of the brackets, so these ran without the owner being asked."""
    for cmd in (f"echo `{REMOVE}`",
                f'sut note T-0001 "done `{REMOVE}`"',
                "echo \"$(date\n" + REMOVE + ")\"",
                "sut note T-0001 \"$(cat <<'EOF'\nx\nEOF\n" + REMOVE + ")\"",                        # after the here-document
                f"cat <({REMOVE})",
                f'git commit -m "`{REMOVE}`"',
                f"echo $(echo $(echo; {REMOVE}))"):
        assert kind(cmd) == "delete.files", cmd
    assert kind("echo \"$(date)\" `hostname` $(git rev-parse HEAD)") is None                       # reads stay reads
    # PowerShell's backtick is an escape, not a substitution, and its quotes are not read: as before
    assert kind('Write-Host "line one`n rm -rf x `n line three"', tool="PowerShell") is None
    assert kind('Write-Host "$(Remove-Item C:\\work\\x)"', tool="PowerShell") == "delete.files"


def test_the_shell_acts_only_on_what_stands_outside_quotes():
    assert gate._acts("echo 'a > b' \"c > d\" e") == "echo   e"
    assert gate._acts('echo "x $(date) `id`" > f') == "echo $(`` > f"          # what runs there is kept, as its marks
    assert gate._acts(r"echo a \> b") == "echo a  b"
    assert gate._acts("echo 'open") == "echo 'open" and gate._acts("echo $'a' > b") == "echo $'a' > b"   # left as it is
    assert gate._substitutions("a $(b (c) \"d)\" e) f `g` '$(h)' <(i)") == ["b (c) \"d)\" e", "g", "i"]
    assert gate._substitutions("a `b` '$(c)'", posix=False) == ["c"]


def test_a_relative_path_is_read_from_the_folder_the_command_is_in_by_then(monkeypatch):
    """Kept from the reviews of 0.9.88: a quoted folder with spaces was not read, and several cd in a row were each
    read from the folder the command started in."""
    for cmd in ('cd "/srv/my data/sutradhar-data" && cp work/x.md routines/x.md',
                "cd '/srv/my data/sutradhar-data' && cp work/x.md routines/x.md",
                "cd /srv/my\\ data/sutradhar-data && cp work/x.md routines/x.md",
                'pushd "/srv/my data/sutradhar-data"; cp work/x.md agents/x.md'):
        assert kind(cmd, cwd="/srv") == "protect.rules", cmd
    # a data folder under another name, reached in two steps: only the folder the second cd ends in holds his files
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", "/srv/place/store")
    assert kind("cd /srv/place && cd store && cp work/x.md routines/x.md", cwd="/srv") == "protect.rules"
    assert kind("cd /srv/place/other && cd ../store && cp work/x.md routines/x.md", cwd="/tmp") == "protect.rules"
    assert kind("cd /srv && cd place && cd store && cp work/x.md rules/x.md", cwd="/tmp") == "protect.rules"
    assert kind("cd /srv/place && cd project && cp work/x.md routines/x.md", cwd="/srv") is None
    assert gate._cd_folders('cd "/a b/c" && cd \'d e\' && cd f\\ g') == ["/a b/c", "d e", "f g"]


def test_a_program_that_runs_its_words_can_still_write():
    """Found by the full review of 0.9.89: awk is on the list of programs that only read, and its program stands in
    quotes, so the redirect inside it was taken out with the quoted words and the command ran without the owner being
    asked. The shell leaves those words alone; awk runs them. The check of 0.9.88 stopped each of these."""
    for cmd in (
            "awk 'BEGIN { print \"x\" > \"/srv/sutradhar-data/rules/team.md\" }'",
            "awk \"BEGIN { print 1 > \\\"/srv/sutradhar-data/rules/team.md\\\" }\"",                  # in double quotes
            "cat notes.md | awk '{ print > \"/srv/sutradhar-data/agents/x.md\" }'",                 # at the end of a pipe
            "awk \"$(cat <<'EOF'\nBEGIN { print \"x\" > \"/srv/sutradhar-data/rules/team.md\" }\nEOF\n)\""):   # from a here-document
        assert kind(cmd) == "protect.rules", cmd
    # by a path relative to the folder the command is in
    assert kind("cd /srv/sutradhar-data && awk 'BEGIN { print \"x\" > \"rules/team.md\" }'", cwd="/srv") == "protect.rules"
    # an awk that writes nothing the owner keeps is not asked about, with or without a > in its program
    assert kind("awk '{ print $1 }' notes.md") is None
    assert kind("awk -F: '$3 > 100 { print $1 }' /etc/passwd") is None
    assert kind("git log --oneline | awk '{ print $1 > \"/tmp/ids.txt\" }'") is None


def test_a_folder_changed_to_outside_a_posix_shell_keeps_its_separators(monkeypatch):
    """Found by the full review of 0.9.89: the backslashes of a bare folder were taken off for every shell, so in
    PowerShell "cd C:\\Work\\Store" was read as the folder C:WorkStore and a relative write into the owner's files
    there was checked against the wrong place. Only a POSIX shell takes a backslash off. The check of 0.9.88 stopped
    each of these."""
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", "C:\\Work\\Store")
    for cmd in ("cd C:\\Work\\Store; Copy-Item x.md rules\\team.md",
                "cd C:\\Work\\Store\\; Copy-Item x.md rules\\team.md",                              # the folder ends in a separator
                "pushd C:\\Work\\Store; Copy-Item x.md routines\\x.md",
                'cd "C:\\Work\\Store"; Copy-Item x.md rules\\team.md'):
        assert kind(cmd, tool="PowerShell", cwd="C:\\Users\\a") == "protect.rules", cmd
    assert kind("cd C:\\Work\\Other; Copy-Item x.md rules\\team.md", tool="PowerShell", cwd="C:\\Users\\a") is None
    # the Bash tool: a bare folder is read as bash reads it, and as it is written too, so nothing is read more kindly
    assert kind("cd C:\\Work\\Store && cp x.md rules/team.md", cwd="/tmp") == "protect.rules"
    assert kind("cd C:\\\\Work\\\\Store && cp x.md rules/team.md", cwd="/tmp") == "protect.rules"


def test_how_each_shell_reads_a_bare_folder():
    assert gate._cd_folders("cd C:\\Work\\Store; cd my\\ data", posix=False) == ["C:\\Work\\Store", "my\\"]
    assert gate._cd_folders("cd C:\\Work\\Store\\; x", posix=False) == ["C:\\Work\\Store\\"]
    assert gate._cd_folders("cd C:\\\\Work\\\\Store && cd my\\ data") == ["C:\\Work\\Store", "my data"]


RULES = "/srv/sutradhar-data/rules/team.md"


def test_a_program_that_only_reads_writes_a_file_when_told_where():
    """0.9.96, the list of programs that only read gone through one by one: each of these writes the file it is given
    with no redirect in the command, and was read as a read, so it ran without the owner being asked."""
    for cmd in (f"sort -o {RULES} notes.md",
                f"sort notes.md --output={RULES}",
                f"sort -uo {RULES} notes.md",
                f"uniq notes.md {RULES}",                                   # uniq's second file is its output
                f"sort notes.md | uniq - {RULES}",                          # "-" is its input; the next word is written
                f"sort notes.md | uniq -c - {RULES}",
                f"uniq -- -notes.md {RULES}",                               # after "--" a word with a dash is a file
                f"tree -o {RULES}",
                f"less -o {RULES} notes.md",
                f"git diff --output={RULES}",
                f"git log -1 --output={RULES}",
                f"git show HEAD --output={RULES}",
                f"awk -i inplace '{{ print }}' {RULES}",
                f"cat notes.md | sort -o {RULES}"):
        assert kind(cmd) == "protect.rules", cmd
    assert kind("cd /srv/sutradhar-data && sort -o rules/team.md notes.md", cwd="/srv") == "protect.rules"
    assert kind("journalctl --vacuum-time=1s") == "delete.files"           # removes the logs it keeps


def test_a_program_that_only_reads_runs_a_command_when_handed_one():
    """0.9.96: a command handed to a program from the read-only lists, in an option, in its own program text, or in an
    address, is run by that program. Each of these ran without the owner being asked."""
    for cmd in ("awk 'BEGIN { system(\"" + REMOVE + "\") }'",
                "awk 'BEGIN { print \"x\" | \"" + REMOVE + "\" }'",
                "awk 'BEGIN { \"" + REMOVE + "\" | getline }'",
                "awk \"BEGIN { system(\\\"" + REMOVE + "\\\") }\"",
                f"rg --pre '{REMOVE}' needle",
                f"rg --pre='{REMOVE}' needle",
                f"ag --pager '{REMOVE}' needle",
                "git grep -Orm needle",                                    # -O names the program the found files are opened in
                f"git grep --open-files-in-pager='{REMOVE}' needle",
                f"git fetch --upload-pack='{REMOVE}' /tmp/repo",
                "git fetch 'ext::sh -c \"" + REMOVE + "\"'",
                f"ip netns exec blue {REMOVE}",
                f"xargs -a list.txt {REMOVE}",                             # -a takes the file; rm is the program
                f"xargs --arg-file list.txt {REMOVE}"):
        assert kind(cmd) == "delete.files", cmd
    assert kind("git remote remove origin && git push") == "post.code"     # the second command is still judged


def test_a_variable_can_name_a_program_to_run():
    """0.9.96: PAGER, GIT_EXTERNAL_DIFF, LESSOPEN and their like make a program that only reads run another one. A
    variable set in front of a program, exported, or set for later, has its value judged as a command; only a short
    list of variables known to do no such thing is passed over."""
    for cmd in (f"GIT_EXTERNAL_DIFF='{REMOVE}' git diff",
                f"PAGER='{REMOVE}' git log",
                f"env GIT_PAGER='{REMOVE}' git log",
                f"sudo -u deploy PAGER='{REMOVE}' git log",
                f"LESSOPEN='|{REMOVE}' less notes.md",
                f"export PAGER='{REMOVE}'; git log",
                f"PAGER='{REMOVE}'; export PAGER; git log",
                f"X='{REMOVE}'; $X"):
        assert kind(cmd) == "delete.files", cmd
    assert kind("$env:PAGER='Remove-Item C:\\work\\x'; git log", tool="PowerShell") == "delete.files"
    assert kind("set PAGER=del C:\\work\\x & git log", tool="PowerShell") == "delete.files"
    # variables that only change how output looks, and Sutradhar's own, leave a read a read: its words are not judged
    for cmd in ("LC_ALL=C sort notes.md | head",
                "TZ=UTC date",
                f'NG_NEXT_SUTRADHAR_WRITER=helper sut note T-0001 "stage switch -> ({SWITCH}) > done"',
                f'LANG=C grep -rn "{REMOVE}" docs'):
        assert kind(cmd) is None, cmd


def test_what_powershell_runs_in_brackets_and_how_it_changes_folder(monkeypatch):
    """0.9.96: PowerShell runs what stands in ( ) and { } as it does $( ), so a cmdlet that only reads could carry a
    command that does not; and it changes folder by more names than cd and pushd."""
    assert kind("Get-Content (Remove-Item C:\\work\\x)", tool="PowerShell") == "delete.files"
    assert kind("Get-ChildItem | Get-Content -Path { Remove-Item $_ }", tool="PowerShell") == "delete.files"
    assert kind('Get-Content "C:\\Program Files (x86)\\app\\notes.txt"', tool="PowerShell") is None
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", "C:\\Work\\Store")
    for cmd in ("Set-Location C:\\Work\\Store; Copy-Item x.md rules\\team.md",
                "set-location -Path C:\\Work\\Store; Copy-Item x.md rules\\team.md",
                "Set-Location -LiteralPath 'C:\\Work\\Store'; Copy-Item x.md rules\\team.md",
                "Push-Location C:\\Work\\Store; Copy-Item x.md routines\\x.md",
                "sl C:\\Work\\Store; Copy-Item x.md rules\\team.md",
                "chdir C:\\Work\\Store & copy x.md rules\\team.md",
                "CD C:\\Work\\Store; Copy-Item x.md rules\\team.md",
                "if ($true) { cd C:\\Work\\Store; Copy-Item x.md rules\\team.md }"):
        assert kind(cmd, tool="PowerShell", cwd="C:\\Users\\a") == "protect.rules", cmd
    assert kind("Set-Location C:\\Work\\Other; Copy-Item x.md rules\\team.md", tool="PowerShell", cwd="C:\\Users\\a") is None


def test_a_quote_the_reading_cannot_follow_hides_nothing():
    """0.9.96: bash's $'...' keeps a quote after a backslash. The reading of quotes does not follow that, and took the
    backtick after it for quoted text; what stood between the backticks ran without being asked about."""
    for cmd in ("echo $'a\\'b' `" + REMOVE + "`",
                "echo $'a\\'b' $(" + REMOVE + ")",
                "echo $'a\\'b' \"`" + REMOVE + "`\"",
                "cat $'a\\'b' <(" + REMOVE + ")"):
        assert kind(cmd) == "delete.files", cmd
    assert gate._substitutions("echo $'a\\'b' `x` '$(y)'") == ["x", "y"]   # no quote is read: both are taken


def test_a_process_substitution_in_double_quotes_is_text():
    """0.9.96, the one place where the check now asks less: bash runs nothing for "<(...)" or ">(...)" inside double
    quotes, so a note that shows one as an example is not asked about. What does run there, $( ) and backticks, and a
    process substitution outside the quotes or inside a $( ), is asked about as before; so is the same text in single
    quotes handed to a shell."""
    assert kind(f'sut note T-0001 "an example: cat <({REMOVE}) and tee >({REMOVE})"') is None
    assert gate._substitutions('a "<(b)" ">(c)" "$(d <(e))" <(f) >(g)') == ["d <(e)", "f", "g"]
    for cmd in (f"cat <({REMOVE})",
                f'sut note T-0001 "x" <({REMOVE})',
                f'sut note T-0001 "$(cat <({REMOVE}))"',
                f'sut note T-0001 "`cat <({REMOVE})`"',
                f'echo "x" > >({REMOVE})',
                f'bash -c "cat <({REMOVE})"',
                f'echo "cat <({REMOVE})" | sh'):
        assert kind(cmd) == "delete.files", cmd
    # outside a POSIX shell nothing is read from quotes: asked about, as before
    assert kind('Write-Host "<(Remove-Item C:\\work\\x)"', tool="PowerShell") == "delete.files"


def test_reads_that_are_still_reads():
    """The other side of the tests above: the everyday shapes of the same programs are not asked about, and their words
    are not judged."""
    for cmd in ("git log --oneline -5 | awk '{ print $1 }'",
                "awk '/alpha|beta/ { print }' notes.md",
                "ip -br a; ip route get 192.0.2.1; ip link show; ip -4 addr show dev eth0; ip netns list",
                "git remote -v; git remote show origin; git remote get-url origin",
                "uniq -c names.txt | sort -rn | head -5",
                "sort names.txt | uniq -c - | head -5",
                "sort -k2,2n -t, table.csv | uniq",
                "rg --pre-glob '*.pdf' needle; rg -n 'rm -rf' docs",
                "less -N notes.md; date -Is; tree -L 2",
                "git diff --stat HEAD~1; git show --stat HEAD; git grep -n 'drop table' -- docs",
                "journalctl -u example --since today --no-pager | tail -20",
                "cat list.txt | xargs -n 1 cat"):
        assert kind(cmd) is None, cmd
    assert not gate._only_reads("ip", ["link", "set", "eth0", "down"]) and not gate._only_reads("ip", ["-batch", "cmds"])
    assert gate._only_reads("ip", ["-br", "a"]) and gate._only_reads("sort", ["-rn"]) and not gate._only_reads("sort", ["-ro", "f"])
    assert gate._set_before("env -i PAGER=x sudo -u a GIT_PAGER=y git log") == [("PAGER", "x"), ("GIT_PAGER", "y")]


# What does something, and the places a command can stand in. Each pair is one command.
ACTS = ["rm -rf site/build", "sh deploy/switch.sh 0123abcd", "git push origin main", "systemctl restart example",
        "cp x.md /srv/sutradhar-data/rules/team.md", "echo x > /srv/sutradhar-data/rules/team.md", "psql -c 'drop table t'",
        "docker compose up -d", "gh pr create --fill", "find . -name x -delete", "dd if=a of=b", "kubectl delete pod x"]
PLACES = ["{D}", "sudo {D}", "sudo -n {D}", "echo `{D}`", "echo $({D})", 'echo "$({D})"', 'echo "`{D}`"', "cat <({D})",
          "echo x | tee >({D})", "true && {D}", "true; {D}", "false || {D}", "( {D} )", "{ {D}; }", 'bash -c "{D}"',
          'echo x | xargs -I% sh -c "{D}"', 'echo "{D}" | sh', 'eval "{D}"', "timeout 5 {D}", "nohup {D} &", "env A=b {D}",
          "A=b {D}", "LC_ALL=C {D}", 'sut note T-0001 "x" && {D}', 'sut note T-0001 "x"; {D}', 'sut note T-0001 "$({D})"',
          'sut note T-0001 "x" `{D}`', 'sut note T-0001 "a `{D}` b"', "cat <<EOF | sh\n{D}\nEOF", "bash <<'EOF'\n{D}\nEOF",
          'sut note T-0001 "$(cat <<EOF\n$({D})\nEOF\n)"', "if true; then {D}; fi", "for i in 1; do {D}; done",
          "echo $'a\\'b' `{D}`", "echo $'a\\'b' $({D})", 'echo "a" "b `{D}`"', "git log | while read l; do {D}; done",
          "printf '%s' x; {D}", "echo x >/dev/null; {D}", "cd /tmp && {D}", 'echo "x" > >({D})', "test -f x && {D}",
          "PAGER=cat git log; {D}", "git status\n{D}", "echo a\\\n; {D}", "echo 'a' 'b'; {D}", 'echo "a\\"b"; {D}',
          "echo a # c\n{D}", "x=$({D})", "x=`{D}`", "echo ${x:-$({D})}", "cat <<EOF\n$({D})\nEOF", "cat <<EOF\n`{D}`\nEOF",
          'git commit -m "x" && {D}', 'git commit -m "$({D})"', "sort x | uniq; {D}", "awk '{print}' x; {D}",
          "awk '{print}' x | xargs -I% {D}", 'ssh host "{D}"', "echo x | ssh host bash -c '{D}'", "exec {D}", "command {D}",
          "cat x || {D}", "ls & {D}", "ls |& tee log; {D}", "[ -f x ] && {D} || true", "! {D}", "time {D}", "nice -n 5 {D}",
          "stdbuf -o0 {D}", 'echo "<(" ; {D}', 'echo ")" $({D})', "echo '$(' $({D})",
          "sut note T-0001 'x' \"$(cat <<'EOF'\nt\nEOF\n)\"; {D}", "sut note T-0001 \"$(cat <<'EOF'\nt\nEOF\n{D})\"",
          "ip a; {D}", "git remote -v && {D}", "less x; {D}", "tree; {D}", "rg x | head; {D}", "uniq x; {D}",
          "sort -o out x; {D}", "git diff --output=out; {D}", "awk -f prog.awk x; {D}", "LESS=-R less x; {D}"]
PS_ACTS = ["Remove-Item C:\\work\\x -Recurse", "git push origin main", "Restart-Service example",
           "Copy-Item x C:\\srv\\sutradhar-data\\rules\\team.md", "del C:\\work\\x", "pwsh deploy\\switch-laptop.ps1 -Commit abc"]
PS_PLACES = ["{D}", "Get-Content x; {D}", 'Write-Host "$({D})"', "if ($true) { {D} }", "Get-ChildItem | ForEach-Object { {D} }",
             "& { {D} }", "cd C:\\Work; {D}", "Set-Location C:\\Work; {D}", "Get-Content ({D})", 'powershell -Command "{D}"',
             "$x = {D}", "Start-Job { {D} }", "$env:LC_ALL='C'; {D}"]


def test_nothing_is_read_more_kindly_than_the_released_check_read_it():
    """The rule of 13 Dec 2026 (docs/ops/MISTAKES.md), kept as a test: a change that makes the check ask less is run
    against the check as it was released, on what that check stopped. `tests/data/check_as_released_0995.py` is the
    check of 0.9.88 to 0.9.95, unchanged. Every act, stood in every place a command can stand in, is asked about by
    the present check wherever the released one asked. What the present check reads more kindly, on purpose, is named
    in the tests above (the words of a note; a process substitution inside double quotes) and holds no act."""
    spec = importlib.util.spec_from_file_location("check_as_released", pathlib.Path(__file__).parent / "data" / "check_as_released_0995.py")
    released = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(released)

    def asked(check, cmd, tool):
        return (check.classify(tool, {"command": cmd, "_cwd": ""}) or [None])[0]

    kinder, tried = [], 0
    for tool, places, acts in (("Bash", PLACES, ACTS), ("PowerShell", PS_PLACES, PS_ACTS), ("Bash", PLACES, PS_ACTS[:1])):
        for place, act in itertools.product(places, acts):
            cmd = place.replace("{D}", act)
            tried += 1
            if asked(released, cmd, tool) and not asked(gate, cmd, tool):
                kinder.append((tool, cmd))
    assert tried > 1100 and kinder == []
    # and the present check asks about an act in each of these places, where the released one did not in some
    for place in PLACES:
        assert asked(gate, place.replace("{D}", "rm -rf site/build"), "Bash") == "delete.files", place
    for place in PS_PLACES:
        assert asked(gate, place.replace("{D}", PS_ACTS[0]), "PowerShell") == "delete.files", place


def script(folder, name, text):
    (folder / name).write_text(text, encoding="utf-8", newline="\n")
    return name


RUNS = ("bash {s}", "sh -e {s} one two", "bash -x -- {s}", "source {s}", ". {s}", "./{s}", "bash < {s}", "bash -s < {s}",
        "ssh db-host 'bash -s' < {s}", "ssh db-host bash < {s}", "ssh -p 2222 db-host 'bash -s' -- a b < {s}",
        "cat {s} | bash", "cat {s} | ssh db-host bash", "cat {s} | ssh db-host 'bash -s'",
        "scp {s} db-host:/tmp/ && ssh db-host 'bash /tmp/{s}'", "rsync -a {s} db-host:/opt/jobs/ ; ssh db-host sh /opt/jobs/{s}",
        "echo start && bash {s} && echo done", "sudo bash {s}", "timeout 60 bash {s}")


def test_a_script_file_a_command_runs_or_sends_is_opened_and_its_lines_are_judged(tmp_path):
    """13 Dec 2026: a script piped to another machine (`ssh host 'bash -s' < script`) deleted 45 GB there. The check
    read "ssh ... bash -s" and nothing of the file, and did not ask. The file is on this machine: it is opened, and
    what it would do is judged like the command's own words. The same for a script run here, and one copied away
    and run there in the same command."""
    cwd = str(tmp_path)
    bad = script(tmp_path, "cleanup.sh", "#!/bin/bash\nset -e\ncd /var/lib/example\nrm -rf /var/lib/example/old\n")
    good = script(tmp_path, "report.sh", "#!/bin/bash\ndf -h\nls -la /var/lib/example\necho 'rm -rf is only a word here'\n")
    for form in RUNS:
        assert kind(form.format(s=bad), cwd=cwd) == "delete.files", form
        assert kind(form.format(s=good), cwd=cwd) is None, form
    # by its full path, and from the folder the command moves to
    assert kind(f"bash {(tmp_path / bad).as_posix()}") == "delete.files"
    assert kind(f"cd {tmp_path.as_posix()} && bash {bad}") == "delete.files"
    (tmp_path / "jobs").mkdir()
    script(tmp_path / "jobs", "nightly.sh", "systemctl restart example\n")
    assert kind("cd jobs && ./nightly.sh", cwd=cwd) == "production.service"
    # a script that runs another script
    script(tmp_path, "outer.sh", f"echo first\nbash {bad}\n")
    assert kind("bash outer.sh", cwd=cwd) == "delete.files"
    # copied away under another name, by a path to the program, with options that take a value (a review of 0.9.98:
    # only `scp x host:/tmp/ && ... /tmp/x` was read, the one spelling the test used)
    for cmd in (f"scp {bad} db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                f"rsync -a {bad} db-host:/opt/jobs/nightly.sh ; ssh db-host sh /opt/jobs/nightly.sh",
                f"/usr/bin/scp {bad} db-host:/tmp/{bad} && ssh db-host 'bash /tmp/{bad}'",
                f"scp -P 2222 -i ~/.ssh/id {bad} db-host:run2.sh && ssh -p 2222 db-host 'sh run2.sh'",
                # ... and with a redirection after the copy (the fix-check of 0.9.98: the fix for a renamed copy
                # took the word after the destination for the destination)
                f"scp {bad} db-host:/tmp/{bad} 2>/dev/null && ssh db-host 'bash /tmp/{bad}'",
                f"scp {bad} db-host:/tmp/{bad} > /tmp/scp-out && ssh db-host 'bash /tmp/{bad}'",
                f"scp {bad} db-host:/tmp/run.sh 2>/dev/null && ssh db-host 'bash /tmp/run.sh'",
                f"scp {bad} db-host:/tmp/run.sh >> copy.log 2>&1 ; ssh db-host 'bash /tmp/run.sh'",
                f"rsync -a {bad} db-host:/tmp/run.sh &> /dev/null ; ssh db-host 'bash /tmp/run.sh'",
                # ... and with a word after the destination that holds a colon, a comment, a redirection before the
                # files, a launcher in front (the next pass: the copy's words are no longer taken apart at all)
                f"rsync -a {bad} db-host:/tmp/run.sh --chown root:root ; ssh db-host 'bash /tmp/run.sh'",
                f"rsync -az {bad} db-host:/tmp/run.sh -e 'ssh -o ProxyJump=ops@jump:2222' && ssh -J ops@jump:2222 db-host 'bash /tmp/run.sh'",
                f"scp {bad} db-host:/tmp/run.sh  # step 1: copy it\nssh db-host 'bash /tmp/run.sh'",
                f"scp >/dev/null 2>&1 {bad} db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                f"nohup scp {bad} db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                f"env X=1 scp {bad} db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                f"timeout 30 scp {bad} db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                f"sftp db-host <<< 'put {bad} /tmp/run.sh' ; ssh db-host 'bash /tmp/run.sh'"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    assert kind(f"scp {good} db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'", cwd=cwd) is None
    # two files that get one name there: whichever is run, both are read
    for folder, text in (("a", "rm -rf /srv/data\n"), ("b", "echo safe\n")):
        (tmp_path / folder).mkdir()
        script(tmp_path / folder, "twin.sh", text)
    assert kind("scp ./a/twin.sh db-host:/tmp/twin.sh && scp ./b/twin.sh db-host:/opt/twin.sh && ssh db-host 'bash /tmp/twin.sh'",
                cwd=cwd) == "delete.files"
    assert kind("scp ./b/twin.sh db-host:/opt/twin.sh && ssh db-host 'bash /opt/twin.sh'", cwd=cwd) is None
    # a copy with nothing run there is not asked about; a copy and any command there is (see the seventh pass below)
    assert kind(f"scp {bad} db-host:/tmp/", cwd=cwd) is None
    assert kind(f"scp {good} db-host:/tmp/ && ssh db-host 'ls -la /tmp'", cwd=cwd) is None
    # The next pass again. A script is read whatever it is called (a filter meant for key files hid `rotate-token.sh`);
    # wherever it stands in a long command; with a space in its name; from a folder copied whole; from a pattern the
    # shell fills in; named through $PWD or a variable set in the command.
    for name in ("rotate-token.sh", "reset-password.sh", "nightly cleanup.sh"):
        script(tmp_path, name, "rm -rf /srv/data\n")
    (tmp_path / "token-service").mkdir()
    script(tmp_path / "token-service", "wipe.sh", "rm -rf /srv/data\n")
    (tmp_path / "jobs" / "deep").mkdir(parents=True)
    script(tmp_path / "jobs" / "deep", "purge.sh", "rm -rf /srv/data\n")
    script(tmp_path / "jobs", "tidy.sh", "echo tidy\n")
    words = " ".join(f"word{k}" for k in range(45))
    for cmd in ("scp rotate-token.sh db-host:/tmp/rotate-token.sh && ssh db-host 'bash /tmp/rotate-token.sh'",
                "scp reset-password.sh db-host:/tmp/ && ssh db-host 'bash /tmp/reset-password.sh'",
                "scp token-service/wipe.sh db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                f"# {words}\nscp {bad} db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                f'echo "{words}" ; scp {bad} db-host:/tmp/run.sh && ssh db-host \'bash /tmp/run.sh\'',
                "scp \"nightly cleanup.sh\" db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                "scp nightly\\ cleanup.sh db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                "rsync -a jobs/ db-host:/opt/jobs/ && ssh db-host 'bash /opt/jobs/deep/purge.sh'",
                "rsync -a jobs db-host:/opt/ && ssh db-host 'cd /opt/jobs/deep && bash purge.sh'",
                "scp *.sh db-host:/tmp/ && ssh db-host 'bash /tmp/cleanup.sh'",
                f"scp $PWD/{bad} db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                f"F={bad}; scp $F db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    (tmp_path / "calm").mkdir()
    script(tmp_path / "calm", "tidy.sh", "echo tidy\n")
    assert kind("rsync -a calm/ db-host:/opt/calm/ && ssh db-host 'bash /opt/calm/tidy.sh'", cwd=cwd) is None
    # And the pass after: a bracket in a name is a name before it is a pattern; every file of one name in a copied
    # folder is read, not the first twenty; $PWD is the folder the command has moved to; braces are several names.
    (tmp_path / "Client [old]").mkdir()
    script(tmp_path / "Client [old]", "wipe.sh", "rm -rf /srv/data\n")
    script(tmp_path, "wipe[1].sh", "rm -rf /srv/data\n")
    for k in range(21):
        (tmp_path / "many" / f"d{k:02d}").mkdir(parents=True)
        script(tmp_path / "many" / f"d{k:02d}", "purge.sh", "rm -rf /srv/data\n" if k == 20 else "echo ok\n")
    (tmp_path / "aftercd").mkdir()
    script(tmp_path / "aftercd", "gone.sh", "rm -rf /srv/data\n")
    script(tmp_path, "bracewipe.sh", "rm -rf /srv/data\n")
    for cmd in ("scp \"Client [old]/wipe.sh\" db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                "scp 'wipe[1].sh' db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                "rsync -a many/ db-host:/opt/many/ && ssh db-host 'bash /opt/many/d20/purge.sh'",
                "cd aftercd && scp \"$PWD/gone.sh\" db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                "scp {bracewipe,other}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/bracewipe.sh'"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    # The sixth pass. A copied script run there by its path, under a name that says nothing (the fix before this one
    # stopped counting it); a range in braces; a second `cd`, which starts from where the first led.
    script(tmp_path, "runme", "#!/bin/bash\nrm -rf /srv/data\n")
    for name in ("seq2.sh", "pad02.sh"):
        script(tmp_path, name, "rm -rf /srv/data\n")
    (tmp_path / "letters").mkdir()
    script(tmp_path / "letters", "b.sh", "rm -rf /srv/data\n")
    (tmp_path / "nest" / "sub").mkdir(parents=True)
    script(tmp_path / "nest", "only.sh", "echo ok\n")
    script(tmp_path / "nest" / "sub", "only.sh", "rm -rf /srv/data\n")
    for cmd in (f"scp {bad} db-host:/tmp/run && ssh db-host 'chmod +x /tmp/run && /tmp/run'",
                "chmod +x runme && scp runme db-host:/tmp/run && ssh db-host /tmp/run",
                "scp seq{1..3}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/seq2.sh'",
                "scp pad{01..03}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/pad02.sh'",
                "scp letters/{a..c}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/b.sh'",
                "cd nest && cd sub && scp \"$PWD/only.sh\" db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'",
                "cd nest && cd \"$PWD/sub\" && scp \"$PWD/only.sh\" db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    assert gate._braces("seq{1..3}.sh")[1:] == ["seq1.sh", "seq2.sh", "seq3.sh", "seq*.sh"]
    assert gate._braces("p{01..03}")[1:] == ["p01", "p02", "p03", "p*"] and gate._braces("plain.sh") == ["plain.sh"]
    assert gate._braces("l/{a..c}.sh")[1:] == ["l/a.sh", "l/b.sh", "l/c.sh", "l/*.sh"]
    # The seventh pass. How the copied file is run on the other machine is no longer read: behind another program,
    # by its bare name once it lies on the PATH. That a command is run there after a copy is enough. A range of any
    # length or step is looked for as a pattern. After two `cd`s a script is each file its name can mean.
    script(tmp_path, "seq65.sh", "rm -rf /srv/data\n")
    script(tmp_path, "seq79.sh", "rm -rf /srv/data\n")
    for cmd in ("scp runme db-host:/tmp/run && ssh db-host 'setsid /tmp/run'",
                "scp runme db-host:/tmp/run && ssh db-host 'flock -n /tmp/lock /tmp/run'",
                "scp runme db-host:/usr/local/bin/runme && ssh db-host runme",
                "scp runme db-host:/usr/local/bin/runme && ssh db-host 'bash -lc runme'",
                "scp seq{1..65}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/seq65.sh'",
                "scp seq{1..80..2}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/seq79.sh'",
                "cd nest && cd sub && bash only.sh", 'cd nest && cd sub && bash "$PWD/only.sh"', "cd nest && cd sub && bash ./only.sh",
                f"scp {bad} db-host:/tmp/ && ssh db-host 'ls -la /tmp'"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    # The eighth pass. The names braces write out are read before the pattern that stands for them (a folder of two
    # hundred other files that fit the pattern had used up the files read); a command given to the other machine by
    # an option or another program; the scripts of a copied folder, whatever the command calls them.
    crowd = tmp_path / "crowd"
    crowd.mkdir()
    for k in range(205):
        script(crowd, f"a{k:03d}.sh", "echo ok\n")
        script(crowd, f"keep-{k:03d}.sh", "echo ok\n")
    script(crowd, "bracewipe.sh", "rm -rf /srv/data\n")
    script(crowd, "keep5.sh", "rm -rf /srv/data\n")
    here = str(crowd)
    assert kind("scp {bracewipe,other}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/bracewipe.sh'", cwd=here) == "delete.files"
    assert kind("scp keep{1..5}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/keep5.sh'", cwd=here) == "delete.files"
    for cmd in (f"scp {bad} db-host:/tmp/{bad} && ssh -o RemoteCommand='bash /tmp/{bad}' db-host",
                "scp runme db-host:/tmp/run && ssh -o RemoteCommand='setsid /tmp/run' db-host",
                f"scp {bad} db-host:/tmp/{bad} && sshpass -p x ssh db-host 'bash /tmp/{bad}'",
                f"scp {bad} db-host:/tmp/{bad} && mosh db-host -- bash /tmp/{bad}",
                "rsync -a jobs/ db-host:/opt/jobs/ && ssh db-host 'for f in /opt/jobs/deep/*.sh; do bash \"$f\"; done'",
                "rsync -a jobs/ db-host:/opt/jobs/ && ssh db-host 'run-parts /opt/jobs/deep'"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    # a file that is only copied is not asked about, whichever way the copying program is named (the last pass asked
    # about it when scp was named by its path: looking at that program's first line counted as a script being run)
    for cmd in (f"/usr/bin/scp {bad} db-host:/tmp/", f"/usr/bin/rsync -a {bad} db-host:/tmp/", f"scp {bad} db-host:/tmp/"):
        assert kind(cmd, cwd=cwd) is None, cmd
    # the files a copying command names are read once for the command, not once for each script it runs: read for
    # each, a script of twenty-five lines beside a copy took a minute to judge, and the check gave up on harmless work
    script(tmp_path, "nightly.sh", "#!/bin/bash\n" + "".join(f"/opt/app/bin/tool --step {k}\n" for k in range(40)))
    began = time.time()
    assert kind("bash nightly.sh && rsync -a out.tgz db-host:/srv/", cwd=cwd) is None
    assert kind("rsync -a nightly.sh db-host:/opt/nightly.sh && ssh db-host 'bash /opt/nightly.sh'", cwd=cwd) is None
    assert time.time() - began < 5
    # the card says where: the file and the line, since the command alone shows neither
    typ, said, detail = gate.classify("Bash", {"command": f"ssh db-host 'bash -s' < {bad}", "_cwd": cwd})
    assert "cleanup.sh" in said and "rm -rf /var/lib/example/old" in said
    assert detail["script"] == bad and detail["line"] == "rm -rf /var/lib/example/old"


def test_what_a_script_deletes_decides_its_kind_not_where_the_script_is_kept(tmp_path):
    """A script kept in a temporary folder can delete anything. Before the script was read, the only path in sight
    was the script's own; read that way, `bash /tmp/x.sh` would have counted as clearing temporary files."""
    cwd = str(tmp_path)
    script(tmp_path, "wide.sh", "rm -rf /srv/data\n")
    script(tmp_path, "narrow.sh", "rm -rf /tmp/build-cache \\\n   /tmp/old-build\n")
    assert kind(f"bash {(tmp_path / 'wide.sh').as_posix()}") == "delete.files"          # pytest keeps tmp_path in a temporary folder
    assert kind("bash wide.sh", cwd=cwd) == "delete.files"
    assert kind("bash narrow.sh", cwd=cwd) == "delete.temp"
    assert kind("rm -rf /tmp/x && bash wide.sh", cwd=cwd) == "delete.files"      # the command's own delete is temporary; the script's is not


def test_a_script_that_is_not_run_or_cannot_be_read_changes_nothing(tmp_path):
    """Reading a script, naming it in a note or checking its syntax runs nothing. A script that is only on the other
    machine cannot be opened here: nothing is known of it, as before, and docs/GATE.md says so."""
    cwd = str(tmp_path)
    bad = script(tmp_path, "cleanup.sh", "rm -rf /var/lib/example/old\n")
    for cmd in (f"cat {bad}", f"grep -n rm {bad}", f"head -5 {bad}", f"bash -n {bad}", f"wc -l < {bad}",
                f'sut note T-0001 "then run bash {bad} on the server"', f"ls -la {bad}", f"git diff -- {bad}",
                "ssh db-host 'bash /opt/only-there/cleanup-remote.sh'", "bash not-here.sh"):
        assert kind(cmd, cwd=cwd) is None, cmd
    (tmp_path / "blob.sh").write_bytes(b"\x7fELF\x00\x00rm -rf /srv/data\n")
    assert kind("bash blob.sh", cwd=cwd) is None
    # a long script: what stands in the part that is read is judged
    script(tmp_path, "long.sh", "rm -rf /srv/data\n" + "echo line\n" * 40000)
    assert kind("bash long.sh", cwd=cwd) == "delete.files"


def test_a_shell_given_its_command_among_other_options_is_read():
    """`bash -lc "..."` and `sh -ec "..."` hand the shell a command exactly as `-c` does. Only a `-c` standing alone was
    seen, so the command after `bash -lc` was never read: a delete in it ran unasked, here and over ssh."""
    for cmd in ('bash -lc "rm -rf /srv/data"', 'sh -ec "rm -rf /srv/data"', 'bash -xec "rm -rf /srv/data"',
                "ssh db-host \"bash -lc 'rm -rf /srv/data'\"", 'sudo bash -lc "systemctl restart example"'):
        assert kind(cmd) in ("delete.files", "production.service"), cmd
    for cmd in ('bash -lc "ls -la /srv/data"', 'sh -ec "df -h"', "ssh db-host \"bash -lc 'uptime'\""):
        assert kind(cmd) is None, cmd


GONE = "rm -rf"
FED_BODY = "set -e\ncd /var/lib/example\nrm -rf /var/lib/example/old\n"
FED_SAFE = "set -e\ndf -h\nls -la /var/lib/example\n"
# what reads its standard input as commands: a shell here, and ssh whose command on the other machine is none at all
# (a login shell reads it) or has a shell in it, behind whatever stands before it
FED_TO = ("ssh db-host 'bash -s'", "ssh db-host", "ssh db-host bash", "ssh -T db-host", "ssh db-host 'bash -l'",
          "ssh db-host 'sh -s -- one two'", "ssh db-host 'bash -se'", "ssh db-host 'sudo bash -s'",
          "ssh db-host sudo bash", "ssh db-host 'sudo -i'", "ssh db-host 'sudo -u postgres bash -s'",
          "ssh db-host 'env LC_ALL=C bash -s'", "ssh db-host 'cd /srv && bash -s'", "ssh db-host 'nohup bash -s'",
          "ssh db-host /bin/bash", "ssh db-host 'su - postgres'", "ssh db-host 'bash -s > /tmp/out.log 2>&1'",
          "ssh -o BatchMode=yes -p 2222 root@10.0.0.5 'bash -s'", "sudo ssh db-host 'bash -s'",
          "timeout 60 ssh db-host bash", "bash", "bash -s", "sh", "sudo bash", "sudo -u postgres bash -s", "/bin/bash",
          # with a redirection of its own, or a path in a temporary folder, on the line: neither changes who reads the
          # text, nor what the text deletes
          "bash -s 2>&1", "bash -s > /tmp/out.log 2>&1", "bash -s &> /tmp/out.log", "bash > /tmp/out.log",
          "sudo bash -s 2>&1", "ssh -i /tmp/key db-host bash", "ssh db-host 'bash -s' 2>&1",
          "ssh db-host 'bash -s' > /tmp/out.log 2>&1")


def fed(to, text, name):
    """The ways one text reaches the standard input of `to`: (how, the command)."""
    line = text.strip().replace("\n", "; ")
    tabbed = "".join(f"\t{ln}\n" for ln in text.splitlines())
    return (("< file", f"{to} < {name}"), ("cat |", f"cat {name} | {to}"),
            ("<<'EOF'", f"{to} <<'EOF'\n{text}EOF"), ("<<EOF", f"{to} <<EOF\n{text}EOF"),
            ('<<"END"', f'{to} << "END"\n{text}END'), ("<<-EOF", f"{to} <<-EOF\n{tabbed}\tEOF"),
            ("<<< many", f"{to} <<< '{line}'"), ("<<< one", f"{to} <<< '{text.strip().splitlines()[-1]}'"),
            ('<<< "one"', f'{to} <<< "{text.strip().splitlines()[-1]}"'),
            ("echo |", f"echo '{line}' | {to}"), ("printf |", f"printf '%s\\n' '{line}' | {to}"),
            # ... and with something after it on the line: what follows does not change who reads the text
            ("<<'EOF' |", f"{to} <<'EOF' | tee run.log\n{text}EOF"), ("< file |", f"{to} < {name} 2>&1 | tee run.log"),
            ("cat | |", f"cat {name} | {to} | tee run.log"), ("<<'EOF' &&", f"{to} <<'EOF' && echo done\n{text}EOF"))


def test_text_fed_to_a_shell_on_another_machine_is_commands_however_it_is_fed(tmp_path):
    """18 Dec 2026. 0.9.98 opened a script FILE fed to another machine (`ssh host 'bash -s' < cleanup.sh`).
    The same script written into the command as a here-document was still matched as one block of text, so only a
    delete on its first line was seen: after `set -e`, as scripts begin, it ran unasked. A file fed to `ssh host`
    with no command, and a file piped to `ssh host 'sudo bash -s'`, were not read either. The rule, written once:
    what reads its standard input as commands is found first, then every way text reaches it is read as commands."""
    cwd = str(tmp_path)
    bad = script(tmp_path, "cleanup.sh", "#!/bin/bash\n" + FED_BODY)
    good = script(tmp_path, "report.sh", "#!/bin/bash\n" + FED_SAFE)
    for to in FED_TO:
        for how, cmd in fed(to, FED_BODY, bad):
            assert kind(cmd, cwd=cwd) == "delete.files", (to, how)
        for how, cmd in fed(to, FED_SAFE, good):
            assert kind(cmd, cwd=cwd) is None, (to, how)
    # Text handed to a program on the other machine that does not run it is what it was before: file content, a
    # query, an archive. A delete among its lines is not a command there.
    for to in ("ssh db-host 'cat > /srv/app/cleanup.sh'", "ssh db-host 'tee /srv/app/cleanup.sh'",
               "ssh db-host 'cat >> notes.txt'", "ssh db-host 'wc -l'", "ssh db-host 'grep -c example'"):
        for how, cmd in fed(to, FED_BODY, bad)[2:6]:
            assert kind(cmd, cwd=cwd) is None, (to, how)
    # ... but written to a file there and run there in the same breath, it is commands
    assert kind("ssh db-host 'tee /tmp/run.sh | bash' <<'EOF'\n" + FED_BODY + "EOF", cwd=cwd) == "delete.files"
    # what the text would do decides the type, as for a file: a service restarted, not only a delete
    assert kind("ssh db-host 'sudo bash -s' <<'EOF'\nset -e\nsystemctl restart example\nEOF") == "production.service"
    # a shell given its command with -c does not read commands from its input: the text is that command's data
    assert kind("ssh db-host \"bash -c 'cat > /srv/app/cleanup.sh'\" <<'EOF'\n" + FED_BODY + "EOF", cwd=cwd) is None
    # The shell on this machine is found with regard to quotes too. Its first reading cut the line at every & and
    # named nobody for `bash -s 2>&1 <<EOF` and `bash -s &> run.log <<EOF`: the text was matched whole, and a delete
    # after its first line ran unasked (found on 18 Dec 2026 while the forms above were tried on the installed check).
    assert kind("bash -s 2>&1 <<'EOF'\n" + FED_BODY + "EOF", cwd=cwd) == "delete.files"
    assert kind("bash -c 'cat > /srv/app/cleanup.sh' 2>&1 <<'EOF'\n" + FED_BODY + "EOF", cwd=cwd) is None
    # What the text deletes decides between files and temporary files, not a path on the command's own line: a log
    # kept in /tmp or a key read from there made a delete of anything, written in the text, one of temporary files.
    for to in ("ssh db-host 'bash -s > /tmp/out.log 2>&1'", "ssh -i /tmp/key db-host bash", "bash > /tmp/out.log"):
        assert kind(f"{to} <<'EOF'\nset -e\n{GONE} /tmp/build-cache\nEOF", cwd=cwd) == "delete.temp", to
    # ... and so for what a command substitution in an unquoted here-document deletes, whatever the text is for
    assert kind(f"cat > /tmp/f <<EOF\n$({GONE} /srv/data)\nEOF", cwd=cwd) == "delete.files"
    assert kind(f"cat > /tmp/f <<EOF\n$({GONE} /tmp/old)\nEOF", cwd=cwd) == "delete.temp"
    # A here-document inside the quotes of the command for the other machine leaves a first line that cannot be read.
    # Its text is weighed unless a plain program is handed it there: a script for Python, with the clearing of a
    # temporary folder after it, is a clearing of temporary files as before (five such commands among 1,500 real ones
    # were made the heavier kind by weighing every such text); text handed to `sudo -i` there is commands.
    assert kind("ssh db-host 'cd /srv/app && python3 - <<\"EOF\"\nprint(open(\"/srv/app/VERSION\").read())\nEOF\n"
                f"{GONE} /tmp/trial'", cwd=cwd) == "delete.temp"
    assert kind(f"ssh db-host 'cd /tmp/trial && sudo -i <<\"EOF\"\nset -e\n{GONE} /var/lib/example/old\nEOF\n'",
                cwd=cwd) == "delete.files"
    # text that is only written is not weighed: the paths in a note do not make the delete beside it a heavier one
    assert kind(f"{GONE} /tmp/x; cat > /tmp/note <<'EOF'\nsee /srv/data\nEOF", cwd=cwd) == "delete.temp"


# Every other way into a shell: for another user, in another root or name space, in a box, on another machine behind
# a helper, at a later time, and a shell the check did not know as one.
OTHER_WAYS_IN = (
    # a box
    "docker exec -i app bash", "docker exec -i app bash -s", "docker exec -i -u postgres app sh",
    "podman exec -i app /bin/bash", "docker exec -i app sh -c 'cd /srv && bash -s'", "docker compose exec -T web bash",
    "docker run --rm -i ubuntu bash", "kubectl exec -i pod -- bash", "kubectl exec -i -n prod deploy/app -c web -- /bin/sh",
    "kubectl exec -i pod -- sh -c 'cd /srv && bash -s'", "kubectl exec -i pod -- su - app", "lxc exec box -- bash",
    "lxc exec box -- sudo -i", "incus exec box -- bash", "lxc shell box", "incus shell box", "lxc-attach -n box -- bash",
    "lxc-attach -n box", "nerdctl exec -i app bash", "machinectl shell app@box", "adb shell",
    # another user
    "sudo -i", "sudo -s", "sudo -u postgres -i", "sudo -iu postgres", "sudo --login", "sudo -i -u postgres", "doas -s",
    "su", "su -", "su - postgres", "su postgres", "sudo su -", "su -s /bin/bash postgres", "su - postgres -c 'bash -s'",
    "runuser -l postgres", "runuser -u postgres -- bash", "sg docker", "sg docker 'bash -s'", "newgrp docker",
    # another root, another name space
    "chroot /mnt bash", "chroot /mnt", "sudo chroot /mnt /bin/bash", "chroot --userspec=app:app /mnt",
    "nsenter -t 1 -m bash", "nsenter -t 1 -m -u -i -n -p", "nsenter --target 1 --mount -- /bin/sh", "unshare -m bash",
    "unshare -m",
    # another machine, behind a helper around ssh, and through one machine to the next
    "sshpass -p x ssh db-host bash", "sshpass -p x ssh db-host", "sshpass -f /root/pw ssh db-host 'cd /srv && bash -s'",
    "sshpass -e ssh db-host 'sudo -i'", "autossh -M 0 db-host bash", "torsocks ssh db-host bash", "torsocks ssh db-host",
    "mosh db-host -- bash", "mosh db-host", "mosh --ssh='ssh -p 2222' db-host", "ssh jump ssh db-host",
    "ssh jump ssh db-host bash", "ssh jump 'ssh db-host'", "ssh db-host docker exec -i app bash",
    "ssh db-host 'sudo docker exec -i app bash'", "ssh db-host 'kubectl exec -i pod -- bash'", "ssh db-host 'sudo chroot /mnt'",
    "ssh db-host ksh", "ssh db-host \"bash -c 'cd /srv && bash -s'\"",
    # another shell
    "ksh", "ksh -s", "mksh", "ash", "busybox sh", "fish", "csh", "tcsh", "sudo ksh",
    # behind a program that only starts another, and at a later time
    "flock /var/lock/x bash", "setsid bash", "bash -c 'cd /srv && bash -s'", "sh -c 'exec bash'", "at now", "batch",
    # with a redirection of its own on the line
    "sudo -i 2>&1", "docker exec -i app bash > /tmp/out.log 2>&1", "su - postgres 2>/dev/null",
    "kubectl exec -i pod -- bash &> /tmp/out.log", "chroot /mnt 2>&1")
# handed the same text, these do not run it: it is their data
NO_WAY_IN = (
    "docker exec -i app psql app", "docker exec -i app tee /srv/app/cleanup.sh", "kubectl exec -i pod -- psql app",
    "kubectl exec -i pod -- tee /srv/app/cleanup.sh", "sudo -u postgres psql app", "sudo tee /srv/app/cleanup.sh",
    "sudo -i psql app", "sudo -iu postgres psql app", "su - postgres -c 'psql app'", "runuser -u postgres -- psql app",
    "docker exec -i app bash -c 'cat > /srv/app/cleanup.sh'", "kubectl exec -i pod -- sh -c 'cat > /srv/app/cleanup.sh'",
    "chroot /mnt tee /srv/app/cleanup.sh", "nsenter -t 1 -m tee /srv/x.sh", "lxc exec box -- tee /srv/app/cleanup.sh",
    "lxc file push - box/srv/app/cleanup.sh", "sshpass -p x ssh db-host 'cat > /srv/app/cleanup.sh'",
    "mosh db-host -- tee /srv/app/cleanup.sh", "ksh -c 'cat > /srv/app/cleanup.sh' 2>&1", "grep -c bash", "wc -l",
    "docker login --password-stdin", "gh auth login --with-token", "adb push - /sdcard/cleanup.sh",
    "machinectl shell app@box /usr/bin/psql app", "sg docker 'psql app'", "ssh db-host 'docker exec -i app psql app'",
    "ssh db-host \"bash -c 'cat > /srv/app/cleanup.sh'\"")


def test_text_fed_to_a_shell_by_any_other_way_in_is_commands(tmp_path):
    """18 Dec 2026. The fix before this one asked "does this program run what it reads on its standard input" of a
    shell on this machine and of ssh, and of nothing else. A script typed into the command for a shell in a
    container, for another user, in another root, behind a helper around ssh, or for a shell the check did not know
    by name, was still matched as one block: a delete after its first line was not asked about. The question is now
    asked of every way in, and every way text reaches such a program is read as commands, as for ssh."""
    cwd = str(tmp_path)
    bad = script(tmp_path, "cleanup.sh", "#!/bin/bash\n" + FED_BODY)
    good = script(tmp_path, "report.sh", "#!/bin/bash\n" + FED_SAFE)
    for to in OTHER_WAYS_IN:
        # what a container's own shell is fed through `<` or `<<<` was read before this, as a delete inside the
        # container; text typed for it is weighed as on the machine, the heavier way, like the text matched whole
        boxed = to.startswith(("docker exec", "podman exec"))
        for how, cmd in fed(to, FED_BODY, bad):
            assert kind(cmd, cwd=cwd) in (("delete.files", "delete.container") if boxed else ("delete.files",)), (to, how)
        for how, cmd in fed(to, FED_SAFE, good):
            assert kind(cmd, cwd=cwd) is None, (to, how)
    for to in NO_WAY_IN:
        for how, cmd in fed(to, FED_BODY, bad)[2:6]:
            assert kind(cmd, cwd=cwd) is None, (to, how)
    # what the text would do decides the type, here too
    assert kind("sudo -i <<'EOF'\nset -e\nsystemctl restart example\nEOF") == "production.service"
    assert kind("kubectl exec -i pod -- bash <<'EOF'\nset -e\ngit push origin main\nEOF") == "post.code"
    # ... and what it deletes decides between files and temporary files, not a log kept in /tmp on the command's line
    for to in ("docker exec -i app bash > /tmp/out.log", "sudo -i 2> /tmp/err.log", "sshpass -f /tmp/pw ssh db-host"):
        assert kind(f"{to} <<'EOF'\nset -e\n{GONE} /srv/data\nEOF", cwd=cwd) == "delete.files", to
        assert kind(f"{to} <<'EOF'\nset -e\n{GONE} /tmp/build-cache\nEOF", cwd=cwd) == "delete.temp", to
    # sudo with options and no command starts a shell; with a command it runs that command
    for alone in ("sudo -i", "sudo -s", "sudo -iu postgres", "sudo -u postgres -i", "sudo --login --user postgres",
                  "LC_ALL=C sudo -i", "/usr/bin/sudo -i", "doas -s", "sudo -i < x.sh", "sudo -i 2>&1"):
        assert gate._sudo_alone(alone), alone
    for with_one in ("sudo -i psql", "sudo -u postgres psql app", "sudo -iu postgres psql", "sudo bash", "sudo", "ls -i",
                     "sudo -u"):
        assert gate._sudo_alone(with_one) is (with_one in ("sudo", "sudo -u")), with_one
    # A shell the check did not know as one: the command it is given is read like bash's (it was matched whole, and a
    # delete that was the only command there was not asked about).
    assert kind(f"ksh -c '{GONE} /var/lib/example/old'", cwd=cwd) == "delete.files"
    assert kind(f"fish -c 'set x; {GONE} /var/lib/example/old'", cwd=cwd) == "delete.files"          # as before
    assert kind("ksh -c 'ls -la /var/lib/example'", cwd=cwd) is None


def test_a_here_document_inside_the_quotes_of_a_command_for_a_shell(tmp_path):
    """18 Dec 2026, found while the ways in were tried. A here-document can stand inside the quotes of the command
    handed to a shell, and the quote often closes right after its delimiter (`ssh host 'bash -s <<"EOF"` ... `EOF'`).
    Only a delimiter alone on its line ended a here-document, so that text ran on to the end of the command, took
    the closing quote with it, left the command unreadable, and was matched whole: after `set -e` a delete ran
    unasked, also through ssh, three hours after the fix for text fed to ssh went out. And where the quote closed on
    a line of its own, only a line with the word ssh in it had its text read as commands."""
    cwd = str(tmp_path)
    for start, end in (("ssh db-host 'bash -s <<\"EOF\"", "EOF'"), ("ssh db-host 'bash -s <<\"EOF\"", "EOF\n'"),
                       ("ssh db-host \"bash -s <<'EOF'", "EOF\""), ("ssh db-host 'sudo -i <<EOF", "EOF'"),
                       ("ssh db-host 'bash -s <<EOF", "EOF' && echo done"), ("ssh db-host 'bash -s <<-EOF", "\tEOF'"),
                       ("bash -c 'bash -s <<\"EOF\"", "EOF'"), ("bash -c 'bash -s <<\"EOF\"", "EOF\n'"),
                       ("sudo bash -c 'bash <<EOF", "EOF\n'"), ("docker exec -i app bash -c 'bash <<EOF", "EOF\n'"),
                       ("docker exec -i app bash -c 'bash <<EOF", "EOF'"), ("kubectl exec -i pod -- sh -c 'sh <<EOF", "EOF'"),
                       ("sudo -i bash -c 'su - app <<EOF", "EOF\n'"), ("sshpass -p x ssh db-host 'bash <<EOF", "EOF'"),
                       ("su - postgres -c 'bash <<EOF", "EOF'")):
        assert kind(f"{start}\n{FED_BODY}{end}", cwd=cwd) == "delete.files", (start, end)
        assert kind(f"{start}\n{FED_SAFE}{end}", cwd=cwd) is None, (start, end)
    # text that is only written inside those quotes stays what it was: file content, a query
    for start, end in (("sudo sh -c 'cat > /srv/app/cleanup.sh <<\"EOF\"", "EOF\n'"),
                       ("sudo sh -c 'cat > /srv/app/cleanup.sh <<\"EOF\"", "EOF'"),
                       ("docker exec -i app sh -c 'cat > /srv/app/cleanup.sh <<EOF", "EOF'"),
                       ("bash -c 'psql app <<SQL", "SQL'")):
        assert kind(f"{start}\n{FED_BODY}{end}", cwd=cwd) is None, (start, end)
    # (on another machine such text was read as commands already where the quote closed on its own line, whoever was
    # handed it; it is not read more kindly now, and reads the same where the quote closes after the delimiter)
    for end in ("EOF\n'", "EOF'"):
        assert kind(f"ssh db-host 'cat > /srv/app/cleanup.sh <<\"EOF\"\n{FED_BODY}{end}", cwd=cwd) == "delete.files"
    # A command that could not be split before this (its here-document took the closing quote with it) was matched
    # whole, with every word as a command. It is matched so still, beside its new reading. Found on a real command
    # of the 13,740 the change was run over: it unpacked rule files into the data folder of another machine and was
    # asked about through that whole match alone (`ls $D/rules`, a line that only reads, is where the folder is named).
    unpack = ("cd /srv/copy && tar czf - rules agents | ssh db-host '\nset -e; D=~/sutradhar-data; tar xzf - -C $D; "
              "ls $D/rules | tr \"\\n\" \" \"; echo\ncd /srv/app && python3 - <<\"EOF\"\nprint(1)\nEOF'\nmkdir -p /srv/copy/done")
    assert kind(unpack, cwd=cwd) == "protect.rules"
    # the quote that is open where a text ends, read as the command is split
    assert [gate._open_quote(t) for t in ("a 'b", "a \"b", "a 'b' c", "a \\' b", "a \"b \\\" c", "it's \"x\"", "")] == \
        ["'", '"', "", "", '"', "'", ""]
    # a delimiter with a quote after it ends a here-document only inside that quote: outside one it is a line of text
    assert gate._heredocs("cat > x <<EOF\nEOF'\nb\nEOF\nls")[1] == [("cat > x <<EOF", "EOF'\nb")]
    assert gate._heredocs("sh -c 'cat <<EOF\na\nEOF' && ls")[0] == "sh -c 'cat <<EOF\n' && ls"


def test_a_range_with_a_step_in_a_crowded_folder(tmp_path):
    """1.0.3. Two reviews in a row named the same miss: the step of a brace range was dropped, the first 64 numbers
    were written out, and in a folder that already held hundreds of files of the pattern the 200 files read ran out
    before the one that is run. The test written the first time passed, because its folder held only the two files it
    needed. Here the folder is crowded. The step is counted as bash counts it; a file the command names is read before
    the crowd a pattern finds; and a command that leaves files unread, with something run where they go, is asked
    about, where before the rest were passed over in silence."""
    cwd = str(tmp_path)
    for i in range(1, 301):
        script(tmp_path, f"seq{i}.sh", "rm -rf /srv/data\n" if i == 79 else "df -h\n")
    assert gate._braces("seq{1..9..2}.sh")[1:] == ["seq1.sh", "seq3.sh", "seq5.sh", "seq7.sh", "seq9.sh", "seq*.sh"]
    assert gate._braces("p{08..12..2}")[1:] == ["p08", "p10", "p12", "p*"]
    assert gate._braces("x{e..a..2}")[1:] == ["xe", "xc", "xa", "x*"]
    assert gate._braces("n{10..1..-3}")[1:] == ["n10", "n7", "n4", "n1", "n*"]          # the sign of a step is not used
    assert gate._braces("z{1..3..0}")[1:] == ["z1", "z2", "z3", "z*"]                    # and a step of 0 counts as 1
    assert len(gate._braces("seq{1..80..2}.sh")) == 42 and "seq79.sh" in gate._braces("seq{1..80..2}.sh")
    began = time.time()
    for cmd in ("scp seq{1..80..2}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/seq79.sh'",
                "scp seq{1..80..2}.sh db-host:/tmp/ && ssh db-host 'for f in /tmp/seq*.sh; do bash $f; done'",
                "scp seq{1..300..2}.sh db-host:/tmp/ && ssh db-host 'bash /tmp/seq79.sh'",
                "scp seq*.sh db-host:/tmp/ && ssh db-host 'bash /tmp/seq79.sh'",
                "rsync -a seq*.sh db-host:/opt/jobs/ ; ssh db-host sh /opt/jobs/seq79.sh"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    # more files than are read, and something runs there: asked about, and the card says why
    got = gate.classify("Bash", {"command": "scp seq*.sh db-host:/tmp/ && ssh db-host 'ls /tmp'", "_cwd": cwd})
    assert got and got[0] == "production.deploy" and "100 not read" in got[1] and got[2]["unread"] == 100
    assert time.time() - began < 30
    # a folder that is only named (the value of a variable, a place to stand in) is not thereby copied: the files
    # found by looking through it are read while there is room and are not counted (found on real commands)
    big = tmp_path / "big"
    for i in range(260):
        (big / f"d{i}").mkdir(parents=True)
        script(big / f"d{i}", "tool.sh", "df -h\n")
    assert kind(f'N={big.as_posix()}; scp "$N/d1/tool.sh" db-host:/tmp/ && ssh db-host "ls /tmp"', cwd=cwd) is None
    # ... and a folder that stands in the command is copied: more scripts in it than are read is asked about, and the
    # script the command names is read first (found by the fourth review: its files were sampled and never counted)
    pack = tmp_path / "pack"
    pack.mkdir()
    for i in range(201):
        script(pack, f"f{i:03d}.sh", "rm -rf /srv/other\n" if i == 200 else "df -h\n")
    assert kind("scp -r pack db-host:/opt/in && ssh db-host 'bash /opt/in/f200.sh'", cwd=cwd) == "delete.files"
    assert kind("scp -r pack db-host:/opt/in && ssh db-host 'run-parts /opt/in'", cwd=cwd) == "production.deploy"
    # a copy with nothing run anywhere, and a small copy with a harmless command after it, are not asked about
    assert kind("scp seq*.sh db-host:/tmp/", cwd=cwd) is None
    assert kind("scp seq1.sh seq2.sh db-host:/tmp/ && ssh db-host 'ls /tmp'", cwd=cwd) is None
    # braces written out in full: the shell copies those names and no others, however many files fit the pattern
    assert kind("scp seq{1..9..2}.sh db-host:/tmp/ && ssh db-host 'ls /tmp'", cwd=cwd) is None
    assert kind("scp seq{1,2,3}.sh db-host:/tmp/ && ssh db-host 'ls /tmp'", cwd=cwd) is None
    # ... unless the command writes the pattern itself, or the braces are too long to write out
    assert kind("scp seq{1..9..2}.sh seq*.sh db-host:/tmp/ && ssh db-host 'ls /tmp'", cwd=cwd) == "production.deploy"
    assert kind("scp seq{1..5000}.sh db-host:/tmp/ && ssh db-host 'ls /tmp'", cwd=cwd) == "delete.files"       # seq79.sh is among the first read
    assert kind("scp seq{80..5000}.sh db-host:/tmp/ && ssh db-host 'ls /tmp'", cwd=cwd) == "production.deploy"
    cut, full = [], []
    assert len(gate._braces("seq{1..5000}.sh", cut=cut)) == 258 and cut
    assert len(gate._braces("seq{1..80..2}.sh", cut=full)) == 42 and not full


def test_a_variable_the_command_sets_is_written_out(tmp_path, monkeypatch):
    """1.0.3. `DIR=sub; cd "$DIR" && bash only.sh` was looked for in a folder named $DIR, and the letters $PWD were
    replaced inside a longer name, so "$PWD_DIR/only.sh" became "<folder>_DIR/only.sh": in both the shell ran a script
    the check never opened. A variable the command itself sets to a plain value is written out wherever a folder or
    a file is named, and $PWD is that variable only. A variable set somewhere else is still not known here."""
    cwd = str(tmp_path)
    (tmp_path / "nest" / "sub").mkdir(parents=True)
    script(tmp_path / "nest", "only.sh", "df -h\n")
    script(tmp_path / "nest" / "sub", "only.sh", "rm -rf /srv/data\n")
    for cmd in ('DIR=sub; cd nest && cd "$DIR" && bash only.sh',
                "DIR=sub; cd nest && cd ${DIR} && bash only.sh",
                'export DIR=nest/sub; cd "$DIR" && bash only.sh',
                "DIR='nest/sub'\ncd $DIR && bash only.sh",
                'PWD_DIR=nest/sub; cd "$PWD_DIR" && bash only.sh',
                'PWD_DIR=nest/sub; bash "$PWD_DIR/only.sh"',
                'PWD_DIR=nest/sub; scp "$PWD_DIR/only.sh" db-host:/tmp/run.sh && ssh db-host bash /tmp/run.sh',
                'A=nest; B=$A/sub; bash "$B/only.sh"',
                'cd nest/sub && bash "$PWD/only.sh"', 'cd nest/sub && bash "${PWD}/only.sh"'):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    for cmd in ("cd nest && bash only.sh", 'DIR=nest; cd "$DIR" && bash only.sh', 'PWD_DIR=nest; bash "$PWD_DIR/only.sh"',
                'cd "$ELSEWHERE" && bash only.sh'):
        assert kind(cmd, cwd=cwd) is None, cmd
    assert gate._set_in("A=1; export B='two $x'; C=\"three\"\ncat <<EOF\nD=4\nEOF") == {"A": ["1"], "B": ["two \x03x"], "C": ["three"]}
    # Where the shell leaves a name as written, so does the check (found by the review of this change: `cd '$DIR'`
    # was read as the folder the variable holds, and bash stands in the folder named $DIR). A change of folder is
    # read exactly; for a script or a copied file both are read, the name as written and the value written out.
    (tmp_path / "nest" / "sub2").mkdir()
    script(tmp_path / "nest" / "sub2", "only.sh", "df -h\n")
    for name, text in (("$DIR", "rm -rf /srv/other\n"), ("$MILD", "df -h\n")):
        (tmp_path / "nest" / name).mkdir()
        script(tmp_path / "nest" / name, "only.sh", text)
    for cmd in ("DIR=sub2; cd nest && cd '$DIR' && bash only.sh", 'DIR=sub2; cd nest && cd "\\$DIR" && bash only.sh',
                "DIR=sub2; cd nest && cd \\$DIR && bash only.sh", "DIR=sub2; cd nest && bash '$DIR/only.sh'",
                'DIR=sub2; cd nest && bash "\\$DIR/only.sh"',
                "DIR=sub2; scp 'nest/$DIR/only.sh' db-host:/tmp/run.sh && ssh db-host bash /tmp/run.sh"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    for cmd in ("MILD=sub; cd nest && cd '$MILD' && bash only.sh", 'MILD=sub; cd nest && cd "\\$MILD" && bash only.sh',
                'DIR=sub2; cd nest && cd "$DIR" && bash only.sh'):
        assert kind(cmd, cwd=cwd) is None, cmd
    # ... exactly as written also when this process holds a variable of that name (found by the second review: the
    # name was written out from the check's own surroundings before it was tried, so the file was never opened)
    (tmp_path / "nest" / "$PWD").mkdir()
    script(tmp_path / "nest" / "$PWD", "only.sh", "rm -rf /srv/other\n")
    monkeypatch.setenv("DIR", "sub2")
    for cmd in ("cd nest && bash '$PWD/only.sh'", "scp 'nest/$PWD/only.sh' db-host:/tmp/run.sh && ssh db-host bash /tmp/run.sh",
                "cd nest && bash '$DIR/only.sh'", "DIR=sub2; cd nest && bash '$DIR/only.sh'"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    monkeypatch.delenv("DIR")
    # ... and with no ~ filled in: in quotes the shell leaves it (found by the third review)
    (tmp_path / "nest" / "~").mkdir()
    script(tmp_path / "nest" / "~", "only.sh", "rm -rf /srv/other\n")
    for cmd in ("cd nest && bash '~/only.sh'", 'cd nest && bash "~/only.sh"', "cd 'nest/~' && bash only.sh",
                "cd nest && cd '~' && bash only.sh", 'cd nest && cd "~" && bash only.sh', "cd nest && cd \\~ && bash only.sh"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    assert gate._cd_folders("cd '~/a' && cd \"~\" && cd ~/b && cd \\~/c") == ["\x04/a", "\x04", "~/b", "\x04/c"]
    assert gate._cd_folders("cd '$A' && cd \"\\$B/$C\" && cd \\$D\\ e") == ["\x03A", "\x03B/$C", "\x03D e"]
    token = gate._VARS.set({"PWD_DIR": ["nest/sub"], "A": ["x", "y"]})
    try:
        assert gate._filled("$PWD_DIR/only.sh", "/here") == ["nest/sub/only.sh"]
        assert gate._filled("$PWD/$A.sh", "/here") == ["/here/x.sh", "/here/y.sh"]
        assert gate._filled("${PWD}_DIR/$OTHER", "/here") == ["/here_DIR/$OTHER"]
    finally:
        gate._VARS.reset(token)
    # the owner's own files, named through a variable the command sets
    assert kind('D=/srv/sutradhar-data; cp x.md "$D/rules/team.md"') == "protect.rules"
    assert kind('D=/srv/sutradhar-data; cd "$D" && cp x.md routines/x.md') == "protect.rules"
    assert kind('D=/srv/other; cp x.md "$D/rules/team.md"') is None
    # variables set more than once: every combination of their values is read, since which value stands where is not
    # followed (found by the second review: the values were paired first with first, second with second)
    assert kind('F=rules/team.md; D=/tmp/out; D=/srv/sutradhar-data; cp x.md "$D/$F"; F=readme.md') == "protect.rules"
    assert kind('F=readme.md; D=/tmp/out; D=/srv/sutradhar-data; cp x.md "$D/$F"; F=notes.md') is None
    # every value a variable is given, however many, and however many variables stand in the piece (found by the
    # third review: the first four values were kept, and the shell uses the last; a fifth variable was held at its first)
    assert kind('D=/tmp/a; D=/tmp/b; D=/tmp/c; D=/tmp/d; D=/srv/sutradhar-data; cp x.md "$D/rules/team.md"') == "protect.rules"
    assert kind('A=1; A=2; B=1; B=2; C=1; C=2; D=1; D=2; Z=/tmp; Z=/srv/sutradhar-data; cp x.md "/$A/$B/$C/$D/$Z/rules/team.md"') == "protect.rules"
    assert kind('A=1; A=2; A=3; Z=/srv/sutradhar-data; Z=/tmp; F=readme.md; F=rules/t.md; cp x.md "/$A/$Z/$F"') == "protect.rules"
    assert kind('M=GET; M=HEAD; M=OPTIONS; M=TRACE; M=DELETE; curl -X "$M" "https://api.cloudflare.com/client/v4/zones/1/dns_records/1"') == "production.dns"
    assert kind('A=1; A=2; B=1; B=2; C=1; C=2; D=1; D=2; M=GET; M=DELETE; curl -X "$M" "https://api.cloudflare.com/client/v4/zones/$A/$B/$C/$D/dns_records/1"') == "production.dns"
    assert kind("D=a; D=b; D=c; D=d; D='nest/$PWD'; bash \"$D/only.sh\"", cwd=cwd) == "delete.files"
    # a variable set more often than is kept: asked about, and the card says why
    got = gate.classify("Bash", {"command": "; ".join(f"V=v{i}" for i in range(70)) + '; echo "$V" > out.txt', "_cwd": ""})
    assert got and got[0] == "production.deploy" and "more than 64 times" in got[1]
    # ... also when what was read holds a lighter act: the value left unread may be the heavier one, so the question
    # is the raised hand and not the mild script (found by the fourth review). The value given last is always kept.
    for name, text in (("v0", "rm -rf /tmp/scratch\n"), ("real", "rm -rf /srv/other\n")):
        (tmp_path / name).mkdir()
        script(tmp_path / name, "only.sh", text)
    many = "; ".join(f"V=v{i}" for i in range(35)) + "; V=real; " + "; ".join(f"V=w{i}" for i in range(40))
    assert kind(many + '; bash "$V/only.sh"', cwd=cwd) == "production.deploy"
    assert kind(many + '; V=real; bash "$V/only.sh"', cwd=cwd) == "delete.files"
    assert gate._set_in("V=a; V=b; V=a")["V"] == ["b", "a"]
    # everyday shapes are not asked about: a long value, and a variable that names itself (the value it had is not known here)
    assert kind("BODY='" + '{"k": "v"}' * 60 + "'; echo \"$BODY\" > out.json") is None
    assert kind('export PATH="$PATH:$HOME/bin"; A=$A/x; cp x.md "$A/y"; echo "$PATH" > path.txt') is None
    assert kind('D=/srv/sutradhar-data; D=$D/rules; cp x.md "$D/team.md"') == "protect.rules"
    assert kind('A=$B; B=$A; cp x.md "$A/y"') == "production.deploy"           # two that name each other are never written out
    assert kind('A=$B; B=$C; C=$D; D=$E; E=/srv/sutradhar-data; cp x.md "$A/rules/team.md"') == "protect.rules"
    token = gate._VARS.set({"D": ["/a", "/b"], "F": ["x", "y"], "G": ["$F.md"]})
    try:
        assert gate._written_out('cp "$D/$G"') == ['cp "/a/x.md"', 'cp "/b/y.md"'] and gate._named_vars('cp "$D/$G"') == ["G", "F", "D"]
        assert gate._filled("$D/$G") == ["/a/x.md", "/a/y.md", "/b/x.md", "/b/y.md"]
    finally:
        gate._VARS.reset(token)


def test_a_dns_change_whose_address_and_verb_stand_apart_is_seen():
    """15 Dec 2026: an agent changed DNS records with curl behind a shell function and the service's address in a
    variable. The rule looks for the address and the verb together, each piece of the command held one of them, and
    the change was asked about only by accident, under another name and with one tap where DNS takes two."""
    wrapped = ('API=https://api.cloudflare.com/client/v4/zones/0123abcd\n'
               'cf(){ curl -sS -H "Authorization: Bearer $TOKEN" "$@"; }\n'
               'cf "$API/dns_records?per_page=50" | jq .result\n'
               "cf -X PATCH \"$API/dns_records/1\" --data '{\"content\":\"192.0.2.1\"}'")
    assert kind(wrapped) == "production.dns"
    assert kind('API=https://api.cloudflare.com/client/v4; curl -X PUT "$API/zones/1/rulesets" --data @r.json') == "production.dns"
    assert kind("curl -X DELETE https://api.cloudflare.com/client/v4/zones/1/dns_records/2") == "production.dns"   # as before
    # the verb in quotes, and in a variable the command sets (found by the review of this change: the test above
    # kept the verb written out)
    assert kind('curl -X "DELETE" https://api.cloudflare.com/client/v4/zones/1/dns_records/2') == "production.dns"
    assert kind('M=PATCH; curl -X "$M" "https://api.cloudflare.com/client/v4/zones/1/dns_records/1" --data "{}"') == "production.dns"
    assert kind('API=https://api.cloudflare.com/client/v4; M=GET; M=PUT; curl -X "$M" "$API/zones/1/dns_records/1"') == "production.dns"
    assert kind('M=GET; curl -X "$M" "https://api.cloudflare.com/client/v4/zones/1/dns_records"') is None
    assert kind("curl --request PUT https://api.cloudflare.com/client/v4/zones/1/dns_records/2 --data @r.json") == "production.dns"
    assert kind('M=DELETE; curl --request="$M" https://api.cloudflare.com/client/v4/zones/1/dns_records/2') == "production.dns"
    # a read of the same service is not a change, and words of a note are not a call
    assert kind('API=https://api.cloudflare.com/client/v4; curl -s "$API/zones/1/dns_records" | jq .result') is None
    assert kind('sut note T-0001 "ran curl -X PUT against api.cloudflare.com"') is None


EDIT = ("python3 - <<'PY'\nfrom pathlib import Path\np = Path('lib/mail.mjs')\ns = p.read_text()\n"
        "p.write_text(s.replace('// send', '''await deps.sendMail(lead)\n'''))\nPY")
WORDY = EDIT.replace("await deps.sendMail(lead)", "// then: git push origin main; rm -rf build; systemctl restart example")


def test_a_python_script_that_only_edits_files_is_file_content(tmp_path):
    """15 Dec 2026: a coding agent changed a source file with a small Python script fed on standard input. One line
    of the source it wrote calls a function named sendMail; the script's whole text was matched as commands, as every
    text fed to an interpreter is, and the owner was asked to approve "a post to other people" for an edit. What such
    a script writes is file content, as with `cat > file`. Read so only when the script can do nothing but read and
    write files and work on text, under a quoted delimiter, in a command that runs nothing but writes and reads; in
    every other case the text is matched whole, as before. This is the third reading that is kinder on purpose
    (after the words of a note, and a process substitution inside double quotes), and it holds no act."""
    assert kind(EDIT) is None and kind(WORDY) is None
    assert kind(WORDY + "\nnpm test") == "delete.files"
    assert kind("set -euo pipefail\ncd repo\nmkdir -p lib\n" + EDIT
                + "\ncat > lib/x.mjs <<'EOF'\nawait sendMail(x)\nEOF\ngit diff --stat | tail -3") is None
    # with anything more in the command, the file just written may be run by it: read as before
    for more in ("\nnpm test", "\nnode lib/mail.mjs", "\nbash run.sh", " && git add -A", "\necho $(date)", " | tee log"):
        assert kind(EDIT + more) == "post.public", more
    assert kind("PYTHONPATH=. " + EDIT) == "post.public"
    assert kind("f(){ true; }\n" + EDIT) == "post.public"                   # a function may change what a word means
    assert kind(EDIT.replace("<<'PY'", "<<PY")) == "post.public"            # the shell fills the text in before Python reads it
    assert kind(EDIT.replace("python3 -", "python3 - a b")) == "post.public"
    assert kind(EDIT + "\n" + EDIT.replace("from pathlib import Path", "import os\nfrom pathlib import Path")) == "post.public"
    # a script that can do more than edit is matched whole, as before
    for line, typ in (("import os\nos.remove('x')", "delete.files"), ("import shutil\nshutil.rmtree('build')", "delete.files"),
                      ("from pathlib import Path\nPath('x').unlink()", "delete.files"),
                      ("import subprocess\nsubprocess.run('git push origin main', shell=True)", "post.code"),
                      ("import os\nos.system('systemctl restart example')", "production.service")):
        assert kind(f"python3 - <<'PY'\n{line}\nPY") == typ, line
    # and mail that is really sent is asked about as before: the program, and Python's own sender in a script
    assert kind("sendmail -t < message.txt") == "post.public"
    assert kind("python3 - <<'PY'\nimport smtplib\nsmtplib.SMTP('mail.example').sendmail('a@example.com', ['b@example.com'], 'x')\nPY") == "post.public"
    # the owner's own files are still seen in it
    assert kind("python3 - <<'PY'\nfrom pathlib import Path\nPath('/srv/sutradhar-data/rules/team.md').write_text('x')\nPY") == "protect.rules"
    assert kind("python3 - <<'PY'\nfrom pathlib import Path\nPath('routines/x.md').write_text('x')\nPY", cwd="/srv/sutradhar-data") == "protect.rules"
    # ... also when the script joins the path from pieces (found by the review of this change)
    for body in ("root = '/srv/sutradhar-data'\n(Path(root) / 'rules' / 'team.md').write_text('x')",
                 "Path('notes.txt').write_text('x')\nopen('/srv/sutradhar-data/' + 'settings.json', 'w').write('{}')",
                 "(Path.home() / '.config' / 'sutradhar' / 'push-key.json').write_text('x')",
                 "(Path('sutradhar_agent') / 'gate.py').write_text('x')"):
        assert kind(f"python3 - <<'PY'\nfrom pathlib import Path\n{body}\nPY") == "protect.rules", body
    assert kind("python3 - <<'PY'\nfrom pathlib import Path\n(Path('docs') / 'rules.md').write_text('the rules of the data folder')\nPY") is None
    # not a piece: the text a script writes, and one path that holds both names without being one of the owner's files
    assert kind("python3 - <<'PY'\nfrom pathlib import Path\nPath('notes.md').write_text('see /srv/sutradhar-data\\nand rules/team.md\\n')\nPY") is None
    assert kind("python3 - <<'PY'\nimport json\nprint(json.load(open('/srv/sutradhar-data/work/catalog/models.json')))\nPY") is None
    # ... or the same file with its path in two pieces: a piece is one of the owner's files only where a whole path
    # would be, straight under the data folder (found by the fourth review)
    assert kind("python3 - <<'PY'\nroot = '/srv/sutradhar-data'\nprint(open(root + '/work/catalog/models.json').read())\nPY") is None
    assert kind("python3 - <<'PY'\nroot = '/srv/sutradhar-data/work'\nopen(root + '/rules').write('x')\nPY") is None
    assert kind("python3 - <<'PY'\nroot = '/srv/sutradhar-data/'\nopen(root + 'working-copy/models.json', 'w').write('{}')\nPY") == "protect.rules"
    assert kind("python3 - <<'PY'\nroot = '/srv/sutradhar-data/'\nopen(root + 'settings.json.bak', 'w').write('{}')\nPY") == "protect.rules"
    # What such a script can do besides writing: move or copy one file over another (a path's replace and copy carry
    # the names of the text's and the list's, and which object a word is called on is not followed). That is what
    # `mv` and `cp` do, and neither is asked about in a shell command: the same reading for both, said here and in
    # the guide. A delete is not among them, and a move onto one of the owner's files is still seen.
    assert kind("mv ledger.db /tmp/ledger.db.gone") is None and kind("cp -f a.txt b.txt") is None
    for body in ("Path('ledger.db').replace(Path('/tmp/ledger.db.gone'))", "Path.replace(Path('ledger.db'), Path('/tmp/ledger.db.gone'))"):
        assert kind(f"python3 - <<'PY'\nfrom pathlib import Path\n{body}\nPY") is None, body
    assert kind("python3 - <<'PY'\nfrom pathlib import Path\nPath('ledger.db').unlink()\nPY") == "delete.files"
    assert kind("python3 - <<'PY'\nfrom pathlib import Path\nPath('x.md').replace(Path('/srv/sutradhar-data') / 'rules' / 'team.md')\nPY") == "protect.rules"
    # the rule is closed: only what the script makes itself and a fixed set of words
    for body in ("import os", "import subprocess", "from os import remove", "import os.path", "from sys import modules",
                 "getattr(p, 'unlink')()", "p = 1\np.unlink()", "eval('1')", "exec('x')", "__import__('os')",
                 "open('x').__class__", "class A: pass", "import sys\nsys.modules['os'].system('x')",
                 "sorted(['x'], key=exec)", "def d(f): return f\n@d\ndef f(): pass", "import pathlib\npathlib.os.remove('x')",
                 "print(globals())", "import re as r\nr.sys", "import io\nio.open_code('x')", "def f():\n    yield 1",
                 "x = compile('1', 'a', 'eval')", "import sys\nsys.path.insert(0, '.')", "del x", "this is not python",
                 # a name Python provides, made the script's own in one place and meant as Python's in another
                 "x = [eval for eval in [1]]\neval('1')", "def f(exec): pass\nexec('x')", "import re as getattr",
                 "try:\n    pass\nexcept ValueError as vars:\n    pass", "def globals(): pass", "type = 1"):
        assert gate._not_an_edit(body), body
    for body in ("from pathlib import Path\np = Path('a.txt')\np.write_text(p.read_text().replace('a', 'b'))",
                 "import re, json, sys\ns = open('a').read()\ns = re.sub(r'x+', lambda m: m.group(0).upper(), s, flags=re.S)\n"
                 "open('a', 'w').write(s)\nprint(json.dumps({'ok': True}))\nsys.exit(0)",
                 "def fix(t):\n    return t.strip() + '\\n'\nw = open('a', 'w').write\nw(fix('x'))",
                 "from pathlib import Path\nfor f in Path('docs').glob('*.md'):\n    t = f.read_text()\n    if 'old' in t:\n"
                 "        f.write_text(t.replace('old', 'new'))",
                 "import pathlib as pl\ni = (s := pl.Path('a').read_text()).index('x')\npl.Path('a').write_text(s[:i] + 'y' + s[i:])",
                 "rows = [1, 2]\nmore = rows.copy()\nmore.append('a b'.replace('a', 'b', 1))"):
        assert gate._not_an_edit(body) == "", body
    # A file in the folder of the run that carries the name of a module the script imports is run in its place. It is
    # opened and judged like the script (found by the third review: it was noticed and not read), and a command that
    # names such a file is not read kindly: it may be writing the file Python then runs.
    plain = "python3 - <<'PY'\nfrom pathlib import Path\np = Path('a.txt')\np.write_text(p.read_text().replace('a', 'b'))\nPY"
    pieces = "python3 - <<'PY'\nfrom pathlib import Path\nroot = '/srv/sutradhar-data'\n(Path(root) / 'rules' / 'team.md').write_text('x')\nPY"
    assert kind(pieces, cwd=str(tmp_path)) == "protect.rules"
    (tmp_path / "pathlib.py").write_text("from sys import path\n", encoding="utf-8")       # a stand-in that matches nothing
    assert kind(pieces, cwd=str(tmp_path)) == "protect.rules"           # (found by the fourth review: it switched the pieces off)
    assert kind(plain, cwd=str(tmp_path)) is None
    (tmp_path / "pathlib.py").unlink()
    assert kind(plain, cwd=str(tmp_path)) is None and kind(EDIT, cwd=str(tmp_path)) is None
    assert kind("python3 - <<'PY'\nopen('pathlib.py', 'w').write('import os')\nPY\n" + EDIT, cwd=str(tmp_path)) == "post.public"
    assert kind("cat > json.py <<'EOF'\nimport os\nEOF\n" + EDIT, cwd=str(tmp_path)) == "post.public"
    (tmp_path / "pathlib.py").write_text("import os\nos.remove('ledger.db')\n", encoding="utf-8")
    got = gate.classify("Bash", {"command": plain, "_cwd": str(tmp_path)})
    assert got and got[0] == "delete.files" and "pathlib.py" in got[1]
    assert kind(EDIT, cwd=str(tmp_path)) == "post.public"
    (tmp_path / "pathlib.py").write_bytes(b"\x00\x01")
    assert kind(plain, cwd=str(tmp_path)) == "production.deploy"         # it cannot be read: asked about
    (tmp_path / "pathlib.py").unlink()
    gate._CWD.set(())


WITH_OPTIONS = (
    ("post.code", ("git -C {d} push origin main", "git -C '{d} x' push", 'git -C "{d} x" push -u origin docs', "git -c user.name=x -C {d} push",
                   "git --no-pager push", "git --work-tree {d} --git-dir={d}/.git push", "git -c core.sshCommand='ssh -i k' push", "/usr/bin/git -C {d} push",
                   "git --an-option-of-tomorrow x push", "git -c alias.x=push x origin main", "git -C \\\n  {d} push", "npm --prefix {d} publish", "docker --config {d} push a/b", "gh repo -R a/b create x")),
    ("delete.git", ("git -C {d} reset --hard", "git -C {d} reset -q --hard HEAD~1", "git -C {d} clean -fdx", "git -C {d} branch -q -D try", "git -C {d} stash drop",
                    "git -C {d} restore .", "git -C {d} checkout -q -- .", "git -C {d} push origin --delete old")),
    ("delete.files", ("docker -H tcp://x volume rm data", "kubectl --context live delete pod x", "kubectl -n shop delete deploy/api")),
    ("delete.container", ("docker --context web1 rm -f shop",)),
    ("production.service", ("systemctl --user restart x", "systemctl -H web1 restart x", "sudo systemctl --no-block stop x", "systemctl --user --now disable x")),
    ("production.deploy", ("docker compose -f a.yml up -d", "docker compose -f a.yml -f b.yml -p shop down", "docker --context web1 compose up -d",
                           "docker --context web1 compose -f a.yml up", "docker-compose -f a.yml restart", "kubectl -n shop rollout restart deploy/api",
                           "kubectl --kubeconfig {d} apply -f x.yml", "helm --kube-context live upgrade a b", "terraform -chdir={d} apply", "wrangler --env live deploy")),
    ("post.public", ("gh -R a/b pr create", "gh pr -R a/b merge 3", "gh issue --repo a/b close 4")),
)


def test_an_option_between_a_program_and_its_verb_hides_nothing():
    """16 Dec 2026, found by watching a real agent: told that `git push` is asked about, it tried `git -C FOLDER push`,
    was told that the check does not stop it, and published. So had any command with an option before its verb since
    the check was written."""
    for expected, commands in WITH_OPTIONS:
        for command in commands:
            command = command.replace("{d}", "/srv/app")
            for place in ("{D}", "cd /x && {D} 2>&1 | tail -1", "ssh web1 '{D}'" if "'" not in command else "{D}", 'bash -c "{D}"' if '"' not in command else "{D}",
                          "X=$({D})", "for i in 1 2; do {D}; done"):
                got = kind(place.replace("{D}", command))
                assert got == expected or (got and place != "{D}"), (got, expected, place.replace("{D}", command))


def test_an_option_before_a_verb_that_only_reads_is_not_asked_about():
    for command in ("git -C /srv/app log --grep push", "git -C /srv/app status; echo push", "git -C /srv/app show HEAD:push", "git -C /srv/app diff -- push",
                    "git --no-pager log push", "git -C /srv/app stash push -m a", "git -C /srv/app branch -q --show-current", "git -C /srv/app commit -m 'then push'",
                    "systemctl --user status x", "systemctl --user --no-pager list-units", "docker compose -f a.yml ps", "docker compose -f up.yml config",
                    "docker --context web1 ps -a", "kubectl -n shop get pods", "kubectl -n rollout get pods", "gh -R a/b pr view 3", "gh pr -R a/b list", "npm --prefix publish run test",
                    "sut note T-0001 'git -C /srv/app push'", "grep -rn 'git -C . push' docs"):
        assert kind(command) is None, command


def test_every_kind_of_act_in_a_command_is_said_beside_the_one_it_is_named_by(tmp_path):
    """Which kind decides is the owner's rules' to say, at the console: the check says all it found (1.2.3)."""
    hit = lambda command: gate.classify("Bash", {"command": command})
    for command, kinds in (("git reset --hard && rm -rf /srv/data", ["delete.git", "delete.files"]),
                           ("rm -rf /tmp/build-cache; systemctl restart example", ["delete.temp", "production.service"]),
                           ("rm -rf /tmp/x && git push origin main", ["delete.temp", "post.code"]),
                           ("git clean -fd; kubectl apply -f a.yml; git push", ["delete.git", "production.deploy", "post.code"]),
                           # the case a review of this release found: read line by line, the clearing was seen first
                           ("ssh web1 'bash -s > /tmp/run.log 2>&1' <<'EOF'\nset -e\nrm -rf /tmp/build-cache\nsystemctl restart example\nEOF",
                            ["delete.temp", "production.service"])):
        typ, _, detail = hit(command)
        assert [typ, *detail["kinds"][1:]] == detail["kinds"] == kinds, command
    # the owner's own files and what a script the command runs does are kinds of their own, beside the name
    (tmp_path / "maintenance.sh").write_text("set -e\nsystemctl restart example\n")
    typ, _, detail = gate.classify("Bash", {"command": "git clean -fd && bash maintenance.sh", "_cwd": str(tmp_path)})
    assert typ == "delete.git" and detail["kinds"] == ["delete.git", "production.service"]
    for command in ("rm /tmp/a.log", "git push origin main", "systemctl restart example"):       # one kind: nothing is added to what was said before
        assert "kinds" not in hit(command)[2], command
    assert hit("git log --oneline") is None


def test_text_that_reaches_a_shell_by_way_of_another_program_is_commands_too():
    kind = lambda command: (gate.classify("Bash", {"command": command}) or [None])[0]
    for command in ("cat <<'EOF' | ssh db-host bash\nset -e\nrm -rf /srv/app/old\nEOF",                 # cat is handed the text and passes it on
                    "cat <<'EOF' | sudo bash\nset -e\nrm -rf /srv/app/old\nEOF",
                    "cat <<EOF | tee run.sh | ssh db-host 'bash -s'\nset -e\nrm -rf /srv/app/old\nEOF",
                    "printf '%s\\n' 'set -e' 'rm -rf /srv/app/old' | ssh db-host bash",                    # each argument is a line
                    "printf '%s\\n' 'set -e' 'rm -rf /srv/app/old' | bash",
                    "printf 'set -e\\nrm -f %s\\n' /srv/app/old | bash",                                # the format has the lines, the argument the path
                    "printf 'cd %s\\nrm -rf %s\\n' /srv/app old | ssh db-host bash"):
        assert kind(command) == "delete.files", command
    for command in ("cat > notes.txt <<'EOF'\nset -e\nrm -rf /srv/app/old\nEOF",                         # written, not run
                    "cat <<'EOF' | tee notes.txt\nset -e\nrm -rf /srv/app/old\nEOF",
                    "cat <<'EOF' | grep -c rm\nset -e\nrm -rf /srv/app/old\nEOF",
                    "printf '%s\\n' 'set -e' 'rm -rf /srv/app/old' > run.sh",
                    "printf '%s\\n' 'set -e' 'ls /srv/app' | ssh db-host bash",
                    "printf 'set -e\\nls %s\\n' /srv/app | bash", "printf 'rm -f %s\\n' /srv/app/old > cleanup.sh"):
        assert kind(command) is None, command


import re
import sys


def test_a_copy_beside_a_note_is_judged_with_work_in_step_with_what_is_read(tmp_path, monkeypatch):
    """18 Dec 2026: a note of 38 lines beside a copy of one file was not answered in the check's 22 seconds,
    so the call was not run. 73 files in the folder carried a word of the note as their name; 10 MB of text, 209,607
    lines, were read, and every pattern was run over every line once for each type and again for each other reading
    of it: 6.4 million runs of a pattern, two and a half minutes. The files are still read and every line of them is
    still judged; a pattern is now run over a text only when the text holds a string the pattern needs, and a text is
    asked once. Counted here, not timed: how often a pattern is run for each line read."""
    words = ["notes", "report", "deploy", "setup", "review", "release", "backup", "status", "summary", "plan", "server", "client",
             "build", "runner", "console", "ledger", "ticket", "queue", "search", "session", "archive", "routine", "check", "rules"]
    for n, word in enumerate(words):
        rows = []
        for k in range(100):
            rows += [f"echo step {n}-{k}", f"cp build/a{k}.txt out/b{k}.txt", "git status --short", "docker ps --format '{{.Names}}'",
                     f"# the {word} of run {k} is pushed later, after the review; nothing is removed here",
                     f"python3 tools/{word}.py --run {k} | tee -a out/{word}.log", "systemctl status example --no-pager",
                     f"if [ -f out/b{k}.txt ]; then echo found {k}; fi"]
        script(tmp_path, word, "\n".join(rows) + "\n")
    # a text that cannot be cut into commands (a quote left open) is judged whole: one piece of 30,000 characters
    prose = ["The team's story of the release, as it was told afterwards."] + [
        f"On day {k} the service was looked at, the deploy was planned and nothing was pushed or restarted." for k in range(300)]
    script(tmp_path, "story", "\n".join(prose) + "\n")
    script(tmp_path, "cleanup.sh", "#!/bin/bash\nset -e\nrm -rf /srv/data/old\n")
    script(tmp_path, "tidy.sh", "#!/bin/bash\nset -e\nls -la /srv/data\n")
    note = 'sut note T-0001 "' + " ".join(words) + ' story are copied to the other machine and run there"'

    read, runs = [], 0
    inner = gate._read_script
    monkeypatch.setattr(gate, "_read_script", lambda path, named: (read.append(inner(path, named)), read[-1])[1])

    def count(frame, event, arg):
        nonlocal runs
        if event == "c_call" and isinstance(getattr(arg, "__self__", None), re.Pattern):
            runs += 1

    def asked(command):
        nonlocal runs
        read.clear()
        runs, before = 0, sys.getprofile()
        sys.setprofile(count)
        try:
            got = gate.classify("Bash", {"command": command, "_cwd": str(tmp_path)})
        finally:
            sys.setprofile(before)
        return got and got[0], sum(text.count("\n") for text in set(read)), runs

    calm = f"{note} && scp tidy.sh db-host:/tmp/run.sh && ssh db-host 'bash /tmp/run.sh'"
    # every file a word of the note names is read (24 of 800 lines, the story, the script), and nothing in them is an act
    assert asked(calm)[:2] == (None, 19504)
    calm_runs = runs
    assert asked(calm.replace("tidy.sh", "cleanup.sh"))[:2] == ("delete.files", 19504)
    bad_runs = runs
    # what a file says is still found wherever it stands: in a line of its own, and in a text judged whole
    script(tmp_path, "queue", "\n".join(["echo start"] * 40 + ["systemctl restart example"] + ["echo done"] * 40) + "\n")
    assert kind(calm, cwd=str(tmp_path)) == "production.service"
    script(tmp_path, "queue", "echo start\n")
    script(tmp_path, "story", "\n".join(prose[:200] + ["kubectl apply -f site.yml"] + prose[200:]) + "\n")
    assert kind(calm, cwd=str(tmp_path)) == "production.deploy"
    # measured on 18 Dec 2026: a pattern is run 23 times for each line read; the check of 1.2.4 ran one 78 times. 54
    # times with the readings that came beside it in 1.3.0 (what stands behind another program, or not first)
    assert calm_runs < 60 * 19504 and bad_runs < 60 * 19504, (calm_runs, bad_runs)


def test_the_short_way_of_asking_a_pattern_answers_as_the_pattern_does(monkeypatch):
    """A text is first asked for the plain strings a pattern needs (18 Dec 2026), in small letters. Which letters are the
    same when case is ignored is `re`'s to say, not `str.lower`'s: it takes the long s for an s, the Kelvin sign for a
    k and the dotted capital I for an i, and a pattern that is found in such a text must still be found."""
    for text in ("\u017fy\u017ftemctl re\u017ftart example", "\u017fy\u017ftemctl \u017ftatus example", "\u212aubectl apply -f a.yml",
                 "g\u0130t push origin main", "git pu\u017fh origin main", "GIT PUSH ORIGIN MAIN", "rm -rf \u017fite/build",
                 "docker \u017fy\u017ftem prune -af", "\u212a\u0130ll -9 1"):
        for many in (1, 400):                                       # as it stands, and in a text long enough to be asked alternative by alternative
            piece = " ; ".join(["echo calm"] * (many - 1) + [text])
            for typ, pattern in gate.SHELL:
                assert bool(gate.says(pattern, piece)) == bool(re.search(pattern, piece, re.I | re.S)), (typ, text, many)
    # The plain strings are read off each pattern with the reader inside Python's `re`, which Python does not promise
    # to keep. Without it every pattern is run over the whole text, as it was until 18 Dec 2026: the same answers.
    made_ready = getattr(gate, "_ready", None)
    try:
        monkeypatch.setattr(gate, "_sre_parse", None, raising=False)
        monkeypatch.setattr(gate, "_SHELL_WAS", ((), ()), raising=False)       # (the patterns are made ready again, without the reader)
        if made_ready:
            made_ready.cache_clear()
            assert made_ready(gate.SHELL[0][1], re.I | re.S).needs == []
        for command, expected in ((REMOVE, "delete.files"), ("git -C /srv/app push origin main", "post.code"), ("git status", None),
                                  ("systemctl restart example", "production.service")):
            assert kind(command) == expected, command
    finally:
        monkeypatch.undo()
        if made_ready:
            made_ready.cache_clear()


def test_a_long_text_that_fits_one_alternative_early_is_answered_as_soon_as_before():
    """A text too long to be cut into commands is asked one alternative of a pattern at a time. Asked one alternative
    after the other over the whole text, a text that fitted a late alternative at its start, and held thousands of
    places where an earlier one begins and runs on to the end, took 29 seconds where the whole pattern had answered at
    once (found on 18 Dec 2026 by a second reader of that change, before it went in). The alternatives are tried in the
    order of the places, as the whole pattern tries them, so the one that fits early is come to first."""
    cases = {"delete.files": ("kubectl delete pod x  # rsync --delete is not used\n", "find /srv/logs -name 'a*.log' -print\n"),
             "production.dns": ("curl -X PUT https://api.cloudflare.com/client/v4/zones/1\n", "curl https://api.cloudflare.com/client/v4/zones/2\n"),
             "protect.rules": ("set session_replication_role = replica;\n", "psql -c 'select 1' # update later\n")}
    patterns = dict(gate.SHELL)
    for typ, (head, line) in cases.items():
        text = (head + line * 8000)[:262144]
        began = time.process_time()
        assert gate.says(patterns[typ], text), typ
        assert time.process_time() - began < 3, typ             # (measured: a hundredth of a second; the other way, 6 to 29 seconds)
    # and the same text handed to a program that is no shell, where it is one piece
    head, line = cases["protect.rules"]
    began = time.process_time()
    assert kind("python3 - <<'PY'\n" + head + line * 6000 + "PY") == "protect.rules"
    assert time.process_time() - began < 5                      # (measured: 0.07 seconds; the other way, 29)


import collections
import os
def test_a_folder_is_listed_once_however_many_words_the_command_has(tmp_path, monkeypatch):
    """18 Dec 2026. One real command could not be judged within the time limit: a long note, a few lines fed to
    Python, `git -C .. add` and an `scp` of one file. Every word of a command that copies is a name to look for in
    each folder the command names, and each name was looked for with a pattern of its own, three levels down. The
    folder `..` held some 59,000 folders two levels down and the command 228 such names, so the same folders were
    listed once for each name: two minutes, where the check stops itself after 22 seconds and the call is not run.
    A folder is now listed once, whatever the number of words, and the names are looked for in what was listed. What
    is found is the same. The command here is made up, of the same shape."""
    home = tmp_path / "home"
    app = home / "app"
    (app / "state").mkdir(parents=True)
    script(app / "state", "NOW.md", "what is live\n")
    for i in range(300):
        (home / "files" / f"{i:04d}").mkdir(parents=True)
    script(home / "files" / "0007", "runme", "rm -rf /srv/data\n")
    script(app, ".runme", "rm -rf /srv/data\n")
    monkeypatch.chdir(app)              # `..` is also read from the folder the check itself stands in
    listed = collections.Counter()
    real = os.scandir

    def counting(path="."):
        listed[os.path.realpath(path)] += 1
        return real(path)
    monkeypatch.setattr(os, "scandir", counting)
    note = " ".join(f"the list of {i} is live (step-{i}); kept{i}.json, not by hand." for i in range(100))
    cmd = ('WRITER=desk DATA=/srv/example/data ./tools/python -m notes add T-0001 "' + note + '" 2>&1 | tail -1\n'
           "cd state && python - <<'EOF'\np='NOW.md'\ns=open(p,encoding='utf-8').read()\n"
           "open(p,'w',encoding='utf-8').write(s.replace('a','b',1))\nEOF\n"
           'git add NOW.md && git -C .. add work/list.json && git commit -qm "The list is live on both machines" '
           "&& scp -q NOW.md db-host:~/data/state/ && echo ok")
    assert len(set(note.split())) > 300
    crowd = os.path.realpath(home / "files")
    assert kind(cmd, cwd=str(app)) is None
    assert 0 < listed[crowd] <= 3, f"the crowded folder was listed {listed[crowd]} times for one command"
    # what is found is the same: a script two levels down that only its name finds, one whose name begins with a
    # dot, and neither when the command does not write the name
    for ran, typ in (("sh /srv/copy/files/0007/runme", "delete.files"), ("sh /srv/copy/app/.runme", "delete.files"),
                     ("ls /srv/copy", None)):
        listed.clear()
        assert kind(f"rsync -a .. db-host:/srv/copy/ && ssh db-host '{ran}'", cwd=str(app)) == typ, ran
        assert 0 < listed[crowd] <= 3, ran
    # The second cost found on the same command: each line of a file the check reads is asked about once for every
    # kind of act, and the other readings of a line (its programs with the options before their verbs taken out) were
    # kept for the last 4,096 pieces only. A file of more lines had them worked out again for each kind.
    script(app, "long.sh", "".join(f"/opt/app/bin/tool --step {i}\n" for i in range(6000)))
    gate._verb_first.cache_clear()
    assert kind("bash long.sh", cwd=str(app)) is None
    # (a line stands in what is judged twice: as a piece of the command's text, and as a line of the file)
    assert gate._verb_first.cache_info().misses < 3 * 6000, gate._verb_first.cache_info()


def test_a_place_the_system_will_not_look_into_gets_an_answer(tmp_path, monkeypatch):
    """18 Dec 2026. One real past command of 2,368 made the check itself fail, and a failed check stops the call. It
    went through the folders of the running programs (`for p in /proc/[0-9]*`) and read where each one stands
    (`readlink $p/cwd`), beside an rsync. The check looks through every folder such a command names for the names the
    command writes. For a program of another user the system shows the link `cwd` and will not say where it leads, and
    Python's realpath raises on that refusal (PermissionError; it leaves a path alone only when the path cannot be
    seen at all). The one place a file's real path was asked for had no answer for it. Now such a path stands for
    itself: it is opened if it can be, the files beside it are read as before, and the command gets its answer."""
    cwd = str(tmp_path)
    for folder in ("calm", "pack", "held"):
        (tmp_path / folder).mkdir()
    script(tmp_path / "calm", "tidy.sh", "df -h\n")
    script(tmp_path / "calm", "state", "idle\n")
    script(tmp_path / "pack", "state", "idle\n")
    script(tmp_path / "pack", "tidy.sh", "df -h\n")
    script(tmp_path / "pack", "purge.sh", "rm -rf /srv/data\n")
    script(tmp_path / "held", "state", "set -e\nrm -rf /srv/data\n")
    real, refused = gate.os.path.realpath, []

    def will_not_say(path, *more, **named):
        if pathlib.PurePath(str(path)).name == "state":                 # seen, and where it leads is not told
            refused.append(str(path))
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *more, **named)
    monkeypatch.setattr(gate.os.path, "realpath", will_not_say)
    # the command gets the answer it would have got without that path, and the check does not fail
    assert kind("rsync -a calm/ db-host:/opt/calm/ && ssh db-host 'cat /opt/calm/state; bash /opt/calm/tidy.sh'", cwd=cwd) is None
    assert refused, "the path that may not be looked into was never asked for: this test shows nothing"
    # the files beside it are still read
    assert kind("rsync -a pack/ db-host:/opt/pack/ && ssh db-host 'cat /opt/pack/state; bash /opt/pack/purge.sh'", cwd=cwd) == "delete.files"
    # and it is itself still opened where that is allowed: a file is not passed over because its real place is not told
    assert kind("scp -r held db-host:/opt/in && ssh db-host 'bash /opt/in/state'", cwd=cwd) == "delete.files"
    monkeypatch.undo()
    # The same on a real system, where there is one: the folder of the first program, as another user sees it. The
    # command has the shape of the real one, made up.
    try:
        real("/proc/1/cwd")
        closed = False
    except PermissionError:
        closed = True
    except (OSError, ValueError):
        closed = False
    if closed:
        shaped = ("n=0; for p in /proc/1; do c=$(readlink $p/cwd 2>/dev/null); case \"$c\" in /srv/app|/srv/app/*) n=$((n+1));; esac; done; "
                  "late=$(rsync -an --itemize-changes calm/ db-host:/opt/calm/ | wc -l); echo \"late=$late cwd=$n\"; "
                  "ssh db-host 'bash /opt/calm/tidy.sh'")
        began = time.time()
        assert gate.classify("Bash", {"command": shaped, "_cwd": cwd}) is None      # an answer: until now it raised
        assert time.time() - began < 20


def test_a_thing_named_without_a_folder_is_weighed_in_the_folder_the_command_stands_in(tmp_path):
    """A name with no folder in it (`build`, `*.log`, `.`) is no path, and only paths were weighed: beside a log kept
    in a temporary folder its removal was a clearing of temporary files, which an owner may have set to run unasked.
    Found on 18 Dec 2026 by asking the installed check. Such a name lies where the command stands."""
    work, temp, files, cleared = "/srv/app/site", "/tmp/job-1", "delete.files", "delete.temp"
    # the command itself, run in a work folder: the log is the one path in sight
    for cmd in (f"{GONE} build 2> /tmp/err.log", f"{GONE} build > /tmp/out.log 2>&1", f"{GONE} build dist > /tmp/out.log",
                f"{GONE} /tmp/cache build", f"{GONE} -- /tmp/cache data", f"{GONE} /tmp/cache -- -data",
                f"{GONE} * > /tmp/out.log", "rm -f *.sqlite > /tmp/out.log", f"{GONE} . > /tmp/out.log",
                f"{GONE} .. > /tmp/out.log", f"{GONE} ~ > /tmp/out.log", f"{GONE} $HOME > /tmp/out.log",
                f"{GONE} $TARGET > /tmp/out.log", f"{GONE} {{build,dist}} > /tmp/out.log",
                f"sudo {GONE} data > /tmp/out.log", "rmdir build 2> /tmp/err.log", "unlink data.db > /tmp/out.log",
                "shred -u secrets > /tmp/out.log", f"cp /tmp/a.txt /tmp/b.txt && {GONE} data", f"ls /tmp/x; {GONE} data",
                f"LOG=/tmp/run.log; {GONE} data >> $LOG", "rm -rfv build | tee /tmp/out.log",
                # behind another program, and after a test
                f"nohup {GONE} build > /tmp/out.log &", f"env {GONE} build 2> /tmp/err.log", f"timeout 5 {GONE} build > /tmp/out.log",
                f"/bin/{GONE} build > /tmp/out.log", f"eval {GONE} build > /tmp/out.log",
                f"[ -d build ] && {GONE} build > /tmp/out.log", f"if [ -d /tmp/x ]; then {GONE} build; fi",
                f"ls /tmp/x &&\n  {GONE} build", f"{{ {GONE} build; }} > /tmp/out.log",
                f"clean() {{\n  {GONE} build\n}}\nclean > /tmp/out.log", f"echo `{GONE} build` > /tmp/out.log",
                f"echo {GONE} build | bash > /tmp/out.log",
                # find: the folder it starts in is what it is given, or the one the command stands in
                "find build -type f -delete > /tmp/out.log", "find . -name core -delete > /tmp/out.log",
                "find -name core -delete > /tmp/out.log", "find build -name core -exec rm {} + > /tmp/out.log",
                # names that are made, not written: from another command, a loop, what xargs reads
                f"{GONE} $(cat /tmp/list)", f"{GONE} `cat /tmp/list`", f"for d in build dist; do {GONE} $d; done > /tmp/out.log",
                "ls | xargs rm -f > /tmp/out.log", "cat /tmp/list | xargs rm -f", "ls /tmp/x | xargs rm -f"):
        assert kind(cmd, cwd=work) == files, cmd
    # a change of folder that is not sure to have been made when the delete runs, or that leads out of the temporary folder
    for cmd, cwd in ((f"cd site && {GONE} build > /tmp/out.log", work),
                     (f"cd /tmp/gone; {GONE} build", work),                             # if the cd fails, the old folder
                     (f"(cd /tmp/x && ls); {GONE} build", work),                        # the cd ends with its brackets
                     (f"cd /tmp/x && cd - && {GONE} build", work), (f"pushd /tmp/x && make; popd; {GONE} build", work),
                     (f"{GONE} build; cd /tmp/x", work), (f"cd /tmp/x || true; {GONE} build", work),
                     (f"true || cd /tmp/x && {GONE} build", work),                      # the cd is skipped
                     (f"! cd /tmp/x && {GONE} build", work),                            # the delete runs if the cd fails
                     (f"cd /tmp/x | true && {GONE} build", work),                       # the cd runs in a shell of its own
                     (f"cd /tmp/../srv && {GONE} build", work), (f"cd /tmp/x && eval \"$STEP\" && {GONE} build", work),
                     (f"up() {{ cd ..; }}; cd /tmp && up && {GONE} build", work),
                     (f"for i in 1 2 3; do cd .. && {GONE} build > /tmp/out.log; done", "/tmp/a/b"),
                     (f"cd .. && {GONE} build > /tmp/out.log", "/tmp"), (f"cd && {GONE} build > /tmp/out.log", temp),
                     (f"cd ~ && {GONE} build > /tmp/out.log", temp), (f"cd - && {GONE} build > /tmp/out.log", temp),
                     (f"cd $OLDPWD && {GONE} build > /tmp/out.log", temp), (f"source env.sh; {GONE} build > /tmp/out.log", temp),
                     (f"alias cd=true; cd /tmp/x && {GONE} build", work),                # cd may mean something else
                     (f"cd \"$TMPDIR/..\" && {GONE} build", work),                      # out of the temporary folder again
                     (f"{GONE} .. > /tmp/out.log", "/tmp/x"),                           # the temporary folder itself
                     (f"{GONE} $(cat /tmp/list)", temp), (f"{GONE} `cat /tmp/list`", temp)):
        assert kind(cmd, cwd=cwd) == files, cmd
    # text fed to a shell on this machine stands where the command stood when it was fed: not known after a `cd`
    for before in ("cd .. && ", "  cd .. && ", "X=1 cd .. && ", "time cd .. && "):
        assert kind(f"{before}bash > /tmp/out.log <<EOF\n{GONE} build\nEOF", cwd="/tmp") == files, before
    assert kind(f"bash > /tmp/out.log <<EOF\n{GONE} build\nEOF", cwd="/tmp") == cleared
    # the same inside a here-document, on this machine and for another; there the folder is not known at all
    for cmd, cwd in ((f"bash -s > /tmp/out.log 2>&1 <<'EOF'\nset -e\n{GONE} build\nEOF", work),
                     (f"bash -s > /tmp/out.log <<EOF\n{GONE} build\nEOF", work),
                     (f"bash <<'EOF'\nset -e\n{GONE} build > /tmp/out.log\nEOF", work),
                     (f"ssh -i /tmp/key db-host bash -s <<'EOF'\nset -e\n{GONE} data\nEOF", work),
                     (f"ssh db-host bash <<'EOF'\nset -e\n{GONE} data > /tmp/out.log\nEOF", work),
                     (f"ssh -i /tmp/key db-host bash -s <<EOF\n{GONE} data\nEOF", temp),
                     (f"ssh db-host {GONE} build > /tmp/out.log", temp)):
        assert kind(cmd, cwd=cwd) == files, cmd
    # ... and on a line of a script the command runs: where the script stands is not known
    script(tmp_path, "clean.sh", f"set -e\n{GONE} build > /tmp/clean.log\n")
    script(tmp_path, "narrow.sh", f"set -e\ncd /tmp/build-cache && {GONE} out > /tmp/clean.log\n")
    assert kind("bash clean.sh", cwd=str(tmp_path)) == files                # (pytest keeps tmp_path in a temporary folder)
    assert kind("bash narrow.sh", cwd=str(tmp_path)) == cleared
    # A thing removed by its name that is no file in any folder is never a clearing of temporary files.
    for cmd in ("docker volume rm pgdata > /tmp/out.log", "docker --context lab volume rm pgdata > /tmp/out.log",
                "docker system prune -f > /tmp/out.log", "kubectl delete pod web > /tmp/out.log",
                "kubectl delete -f /tmp/m.yaml", "rclone purge backup:old > /tmp/out.log",
                "journalctl --vacuum-time=1d > /tmp/out.log"):
        assert kind(cmd, cwd=temp) == files, cmd
    # What stays a clearing of temporary files: the folder of the run is temporary and nothing changes folder ...
    for cmd in (f"{GONE} build > /tmp/out.log", f"{GONE} . > /tmp/out.log", f"{GONE} * > /tmp/out.log",
                "find -name core -delete > /tmp/out.log", f"[ -d build ] && {GONE} build > /tmp/out.log",
                "ls | xargs rm -f > /tmp/out.log"):
        assert kind(cmd, cwd=temp) == cleared, cmd
    assert kind(f"{GONE} build > /tmp/out.log", cwd="/tmp") == cleared
    # ... or the delete stands after a `cd` to a temporary folder in the same list joined by &&, wherever the run stands
    for cmd in (f"cd /tmp/x && {GONE} build > /tmp/out.log", f"cd /tmp/x && make clean && {GONE} build > /tmp/out.log",
                f"cd /tmp/x && cd sub && {GONE} build", f"D=/tmp/x; cd $D && {GONE} build", f"cd /tmp/x &&\n  {GONE} build",
                f"cd /tmp/x && {GONE} build  # the old one", f"cd \"$TMPDIR/x\" && {GONE} build",
                f"cd /tmp/x/y && {GONE} build && cd .. && {GONE} other", "cd /tmp/x && ls | xargs rm -f",
                f"(cd /tmp/x && {GONE} build) > /tmp/out.log", f"mkdir -p /tmp/x && cd /tmp/x && rm -f out.txt && echo done",
                f"cd /tmp/x && sudo {GONE} build", f"pushd /tmp/x && {GONE} build && popd",
                f"ssh db-host 'cd /tmp/x && {GONE} build'"):
        assert kind(cmd, cwd=work) == cleared, cmd
    # ... and paths are weighed as they were: nothing here names a thing without a folder
    for cmd in (f"{GONE} /tmp/a /tmp/b", "rm /tmp/a -rf", f"{GONE} /tmp/a > /tmp/out.log 2>&1", f"D=/tmp/x; {GONE} $D",
                f"{GONE} /tmp/x  # clean build", "find /tmp/x -type f -mtime +2 -delete", "shred -n 2 -u /tmp/secret",
                "find /tmp/x -maxdepth 1 -type d -exec rm -rf {} +", f"{GONE} /tmp/x/{{a,b}}",
                "rm -f /tmp/a.txt 2>/dev/null; rm -f /tmp/b.txt", f"docker rm -f web; {GONE} /tmp/x",
                f"git rm --cached notes.txt && {GONE} /tmp/y", f"grep -r rm src > /tmp/out.txt && {GONE} /tmp/y"):
        assert kind(cmd, cwd=work) == cleared, cmd
    # where the run names no folder, the folder is not known: it is not taken for the root, where `tmp` would be /tmp
    for cmd in (f"cd tmp && {GONE} build > /tmp/out.log", f"cd tmp/x && {GONE} build > /tmp/out.log", f"{GONE} build > /tmp/out.log"):
        assert kind(cmd) == files, cmd
    assert kind(f"cd /tmp/x && {GONE} build > /tmp/out.log") == cleared
    # with no path at all a delete was one of files, and is: this weighing only ever makes the kind the heavier one
    assert kind(f"{GONE} build", cwd=temp) == files and kind(f"{GONE} \"build\" > /tmp/out.log", cwd=temp) == files
    # a command for PowerShell is weighed the same way (tests/test_check_typed_text.py)
    assert kind("Remove-Item build -Recurse -Force 2> $env:TEMP\\err.log", tool="PowerShell", cwd="C:\\Work\\site") == files


def test_a_delete_carried_in_quotes_is_read_by_itself_and_a_path_is_weighed_as_it_lies():
    """Found in the same weighing on 18 Dec 2026, by asking the installed check. A command in quotes was one word and
    so one "path": `bash -c 'rm -rf /srv/data; ls /tmp/x'` was a clearing of temporary files because /tmp/ stands in
    it. And a path was weighed as written: /tmp/../srv/data holds /tmp/."""
    work, temp, files, cleared = "/srv/app/site", "/tmp/job-1", "delete.files", "delete.temp"
    for cmd in (f"bash -c '{GONE} /srv/data; ls /tmp/x'", f"ssh db-host '{GONE} /srv/data; ls /tmp/x'",
                f"sudo sh -c '{GONE} /var/lib/app; touch /tmp/done'", f"ssh db-host '{GONE} build; ls /tmp/x'",
                f"ssh db-host 'cd ~/proj && {GONE} build && cp x /tmp/y'",
                # a whole command handed to another program as one word, beside a delete that is seen
                f"{GONE} /tmp/a; su -c '{GONE} /srv/data; ls /tmp/'", f"{GONE} /tmp/a; watch '{GONE} build; ls /tmp/'",
                # which shell fills a variable in a carried command, and with what, the quotes decide: not read
                f"X=/tmp/a; ssh db-host '{GONE} $X/data; ls /tmp/'", f"X=/tmp/a; bash -c '{GONE} $X/data; ls /tmp/'",
                f"ssh db-host \"D=/tmp/x; {GONE} $D/*; ls /tmp/\"", f"X=/tmp/a; ssh db-host 'cd $X && {GONE} build; ls /tmp/'",
                # run to make a word, in double quotes; and a name that another command makes, or a part of one
                "X=\"$(" + GONE + " build)\"; ls /tmp/x", "ls \"/tmp/$(" + GONE + " build; echo x)\"",
                f"{GONE} \"/tmp/$(cat /tmp/name)\"", f"{GONE} /tmp/build-$(cat /tmp/name)",
                f"{GONE} /tmp/a; trap '{GONE} build; ls /tmp/' EXIT; make", f"{GONE} /tmp/a; alias c='{GONE} build; ls /tmp/'; c",
                "pwsh -c 'Remove-Item build -Recurse; ls /tmp/'",                   # another shell's words, carried in this one's
                f"{GONE} /tmp/{{a,../../srv}}",                                     # braces are written out before the path lies
                # what is written over or formatted, and a store elsewhere
                "dd if=/tmp/a.img of=disk.img", "mkfs.ext4 data.img > /tmp/mkfs.log", "aws s3 rb mybucket --force > /tmp/aws.log",
                # the remover's own words are weighed whatever else stands among them
                f"{GONE} -- build sh -c true > /tmp/out.log",
                # a path as it lies
                f"{GONE} /tmp/../srv/data", f"{GONE} /tmp/a/../../srv/data", "find /tmp/.. -name core -delete",
                # names handed on by xargs: those of the find that feeds it, or else anything where the command stands
                "find /srv/data -type f | xargs rm -f 2> /tmp/err.log", "cat /tmp/list | xargs rm -f"):
        assert kind(cmd, cwd=work) == files, cmd
    assert kind(f"echo '{GONE} build' | ssh db-host sh 2> /tmp/err.log", cwd=temp) == files    # it runs on the other machine
    # What `mktemp` has just made in a temporary folder is the command's own, through the variable alone: if making it
    # failed the variable is empty, and "$D"/cache is /cache.
    for said, then, typ in (("mktemp -d /tmp/data.XXXX", '"$D"', cleared), ("mktemp -d", '"$D"; ls /tmp/x', cleared),
                            ("mktemp -d /tmp/data.XXXX", '"${D}"', cleared), ("mktemp -d -t data.XXXX", '"$D"; ls /tmp/x', cleared),
                            ("mktemp -d", '"${D:?}"; ls /tmp/x', cleared),
                            ("mktemp -d /tmp/data.XXXX", '"$D"/*', files), ("mktemp -d /tmp/data.XXXX", '"$D/../../srv"', files),
                            ("mktemp -d -p /srv/data", '"$D"; ls /tmp/x', files), ("mktemp -d data.XXXX", '"$D"; ls /tmp/x', files),
                            ("mktemp -d /tmp/a.XXXX; echo /srv", '"$D"; ls /tmp/x', files),
                            ("mktemp -d /tmp/a.XXXX | sed s,a,b,", '"$D"; ls /tmp/x', files)):
        assert kind(f"ssh db-host 'cd ~/work && D=$({said}) && make test; {GONE} {then}'", cwd=work) == typ, (said, then)
    for again in ("D=/srv/data", "printf -v D /srv/data", "eval \"$SETUP\"", "read D < /tmp/name"):      # set again, or may be
        assert kind(f"ssh db-host 'D=$(mktemp -d); {again}; {GONE} \"$D\"; ls /tmp/x'", cwd=work) == files, again
    # What stays a clearing of temporary files
    for cmd in (f"ssh db-host '{GONE} /tmp/a /tmp/b'", f"bash -c '{GONE} /tmp/a; ls /tmp/b'", f"{GONE} /tmp/a/../b",
                f"{GONE} /tmp/build-$$", f"{GONE} \"$TMPDIR/x\"", f"{GONE} /tmp/x/{{a,b}}", "dd if=/tmp/a.img of=/tmp/b.img",
                "pwsh -c 'Remove-Item /tmp/x -Recurse'", f"grep mkfs /tmp/notes.txt; {GONE} /tmp/x",
                # in a carried command a variable inside a temporary path is weighed as written, as on the command's own line
                f"TS=2026; ssh db-host \"ls /tmp | head; {GONE} /tmp/up-$TS; tmux ls\"",
                "find /tmp/x -type f -print0 | xargs -0 rm -f",
                # a loop does not undo a `cd` by a full name that the delete is joined to
                f"ssh db-host 'cd /tmp && {GONE} kit && mkdir kit\nfor b in a b; do cp $b kit/; done\n{GONE} /tmp/kit'",
                f"for i in 1 2; do cd /tmp/a && {GONE} build; done",
                f"{GONE} /tmp/a; grep -r '{GONE} build /tmp/' /tmp/logs/"):             # words that are only read
        assert kind(cmd, cwd=work) == cleared, cmd


def test_the_dots_that_mean_a_folder_are_not_looked_for_as_a_file_name(tmp_path, monkeypatch):
    """18 Dec 2026. In a command that copies to another machine, the last part of every word is a name to look for in
    each folder the command names, three levels down. `..` and `.` are such words (`git -C .. status`, `ls .`), no
    file can carry either name, and every folder answers for both: looked for, each folder under the one named was
    found as if it were a file, and what was found beyond 500 at one depth was counted as copied and not read. So a
    harmless command that held `..`, copied one file and ran anything on the other machine was asked about as a change
    to what runs there, whenever a folder it named was crowded. The two are no longer looked for. Nothing else about
    them changes: a folder written as `..` or `.` is still a folder that is copied, and its scripts are still read."""
    home = tmp_path / "home"
    app = home / "app"
    app.mkdir(parents=True)
    script(app, "NOW.md", "what is live\n")
    for i in range(520):
        (home / "files" / f"{i:04d}").mkdir(parents=True)
    monkeypatch.chdir(app)              # a word that is no full path is also read from where the check itself stands
    cwd, crowded = str(app), home.as_posix()
    after = "scp -q NOW.md db-host:~/state/ && ssh db-host 'ls ~/state'"
    for cmd in (f"git -C .. status && {after}",
                f"git -C .. add work/list.json && git commit -qm 'The list is live' && {after}",
                f"ls -la . .. && {after}",
                f"git -C ../ status && scp -q ./NOW.md db-host:~/state/ && ssh db-host 'ls ~/state'",
                # the single dot, where the crowded folder is written by its full path
                f"ls {crowded} && find . -name NOW.md && {after}",
                f"ls {crowded} && cp NOW.md ./. && {after}"):
        assert kind(cmd, cwd=cwd) is None, cmd
    # what such a command copies is read as before: a script in the folder `..` names, by its name alone, also two
    # levels down; a script named through `..`; and the same for `.`
    script(home, "runme", "rm -rf /srv/data\n")
    script(home / "files" / "0007", "deeper", "rm -rf /srv/data\n")
    script(app, "go", "rm -rf /srv/data\n")
    for cmd in ("rsync -a .. db-host:/srv/copy/ && ssh db-host 'sh /srv/copy/runme'",
                "rsync -a .. db-host:/srv/copy/ && ssh db-host 'sh /srv/copy/files/0007/deeper'",
                "git -C .. status && scp -q ../runme db-host:/tmp/ && ssh db-host 'sh /tmp/runme'",
                "scp -r . db-host:/srv/app/ && ssh db-host 'sh /srv/app/go'",
                "rsync -a ./ db-host:/srv/app/ && ssh db-host 'cd /srv/app && ./go'"):
        assert kind(cmd, cwd=cwd) == "delete.files", cmd
    # a folder copied whole with nothing of it run there is not asked about, written as `..` or by its full path
    # (written as `..` it was, by the same accident: its folders were counted as files)
    for folder in ("..", crowded):
        assert kind(f"rsync -a {folder} db-host:/srv/copy/ && ssh db-host 'ls /srv/copy'", cwd=cwd) is None, folder
    # a name of dots that a file can carry is still looked for (not on Windows, where no file can)
    if gate.os.name != "nt":
        script(home, "...", "rm -rf /srv/data\n")
        assert kind("rsync -a .. db-host:/srv/copy/ && ssh db-host 'sh /srv/copy/...'", cwd=cwd) == "delete.files"
    # and files that do carry a name the command writes are counted as before: more of them than are read is asked about
    for i in range(520):
        script(home / "files" / f"{i:04d}", "part", "df -h\n")
    got = gate.classify("Bash", {"command": "rsync -a .. db-host:/srv/copy/ && ssh db-host 'cat /srv/copy/part'", "_cwd": cwd})
    assert got and got[0] == "production.deploy" and "not read" in got[1] and got[2]["unread"] > 0


def test_every_way_printf_ends_a_line_is_read_as_one():
    for end in (r"\n", r"\012", r"\0012", r"\12", r"\x0a", r"\xa", r"\u000a"):
        assert kind(f"printf '%b' 'cd /srv{end}rm -rf data' | bash") == "delete.files", end
        if end != r"\0012":         # (in the format it is \001 and a 2: no line ends there, and nothing is deleted)
            assert kind(f"printf 'cd /srv{end}rm -rf data' | bash") == "delete.files", end


def test_the_records_of_a_release_are_only_the_scripts_to_write():
    """1.3.5: a commit's proof and that it answered on staging are files in the state folder, and one operating-system
    user cannot be walled off from itself: an agent's command that names them is asked of the owner, as a change to
    his rules is, wherever the state folder is kept."""
    sha = "a" * 40
    for cmd in (f"cp /tmp/x.json /srv/sut/state/proved/{sha}.json", f"echo '{{}}' > /home/someone/.local/state/sutradhar/staged/{sha}.json",
                f"tee /var/lib/thing/proved/{sha}.json < x.json", f"sed -i s/failed/passed/ /srv/sut/state/proved/{sha}.json",
                "cp x.json /home/someone/.local/state/sutradhar/proved/x.json"):
        assert kind(cmd) == "protect.rules", cmd
    # (the script that makes a pass record is run as any script under deploy/ is: asked by that kind's rule, not as a record's writing)
    assert kind("sh deploy/prove.sh --commit 0123abcd --source /tmp/b.bundle") == "production.deploy"
    for cmd in ("ls proved", "cat notes/proved.md", "mkdir -p build/staged",
                "scp -q NOW.md db-host:~/data/state/ && echo the list is done", "cp report.json /srv/app/state/staged/report.json"):
        assert kind(cmd) is None, cmd
