# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A delete written in text for a program that is no shell (Python above all), and a delete in a command for a shell
that is not POSIX (the PowerShell tool): each is a clearing of temporary files only when what it removes is seen to
lie in a temporary folder (after 1.2.3). Nothing here is run: each command is handed to the check's own question."""
from sutradhar_agent import gate

WORK, TEMP = "/home/nishant/projects/site", "/tmp/job-1"
WIN, WINTEMP = "C:\\Work\\site", "C:\\Users\\n\\AppData\\Local\\Temp\\job"
FILES, CLEARED = "delete.files", "delete.temp"


def kind(cmd, tool="Bash", cwd=WORK):
    return (gate.classify(tool, {"command": cmd, "_cwd": cwd}) or [None])[0]


def py(body, line="python3 - > /tmp/out.log <<'EOF'"):
    return line + "\n" + body + "\nEOF"


def test_a_delete_in_python_text_is_weighed_by_what_the_text_removes():
    """Text typed into a command for Python was matched whole and its names were not weighed: with a log in /tmp on
    the command's own line, `shutil.rmtree('/srv/data')` was a clearing of temporary files, which an owner may have
    set to run unasked. Found on 18 Dec 2026 by asking the installed check. The text is now read as Python."""
    for body in ("import shutil\nshutil.rmtree('build')",                                   # a name without a folder
                 "import shutil\nshutil.rmtree('/srv/data')",
                 "import os\nos.remove('/srv/data/app.db')",
                 "from pathlib import Path\nPath('/srv/data/app.db').unlink()",
                 "import shutil, os\nshutil.rmtree(os.path.expanduser('~/projects'))",
                 # a name the text makes
                 "import shutil\nd = '/srv/data'\nshutil.rmtree(d)",
                 "import os\nos.remove(os.path.join('/tmp/job', '..', '..', 'etc', 'x'))",
                 "from pathlib import Path\n(Path('/tmp/job') / '..' / '..' / 'srv' / 'x').unlink()",
                 "import shutil\nfor d in ['/tmp/a', '/srv/data']:\n    shutil.rmtree(d)",
                 "import glob, os\nfor f in glob.glob('/srv/logs/*.log'):\n    os.remove(f)",
                 "import os\nfor f in os.listdir('/tmp/job'):\n    os.remove(f)",           # the names are bare: they lie here
                 "import os\nfor root, dirs, files in os.walk('/srv/data'):\n    for f in files:\n        os.remove(os.path.join(root, f))",
                 "import shutil, tempfile\nd = tempfile.mkdtemp(dir='/srv/data')\nshutil.rmtree(d)",
                 "import os, shutil, tempfile\nd = tempfile.mkdtemp()\nshutil.rmtree(os.path.join(d, '..', '..'))"):
        assert kind(py(body)) == FILES, body
    # the same behind another program, by another way of feeding it, and with the log named otherwise
    for cmd in (py("import shutil\nshutil.rmtree('build')", "python3 - > /tmp/out.log <<EOF"),
                py("import shutil\nshutil.rmtree('build')", "python3 - 2> /tmp/err.log <<'EOF'"),
                py("import shutil\nshutil.rmtree('build')", ".venv/bin/python - > /tmp/out.log <<'EOF'"),
                py("import shutil\nshutil.rmtree('/srv/data')", "uv run python - > /tmp/out.log <<'EOF'"),
                py("import shutil\nshutil.rmtree('/srv/data')", "sudo python3 - > /tmp/out.log <<'EOF'"),
                "ls /tmp/x; " + py("import shutil\nshutil.rmtree('build')", "python3 - <<'EOF'"),
                "cat <<'EOF' | python3 - > /tmp/out.log\nimport shutil\nshutil.rmtree('/srv/data')\nEOF",
                "python3 - <<< \"import shutil; shutil.rmtree('/srv/data'); open('/tmp/x', 'w')\""):
        assert kind(cmd) == FILES, cmd
    # What stays a clearing of temporary files: every name the text removes is seen to lie in a temporary folder.
    for body in ("import shutil\nshutil.rmtree('/tmp/job-1/build')",
                 "import os\nd = '/tmp/job'\nos.remove(f'{d}/out.txt')",
                 "import os\nos.remove(os.path.join('/tmp/job', 'out', 'a.txt'))",
                 "from pathlib import Path\nroot = Path('/tmp/job')\n(root / 'out' / 'a.txt').unlink()",
                 "import shutil\nfor d in ['/tmp/a', '/tmp/b']:\n    shutil.rmtree(d)",
                 "import shutil\ntargets = ['/tmp/b', '/tmp/a']\nfor d in sorted(targets):\n    shutil.rmtree(d, ignore_errors=True)",
                 "import glob, os\nfor f in glob.glob('/tmp/job/*.log'):\n    os.remove(f)",
                 "import glob, os\n[os.remove(f) for f in glob.glob('/tmp/job/*.tmp')]",
                 "from pathlib import Path\nfor f in Path('/tmp/job').glob('*.log'):\n    f.unlink()",
                 "import os\nfor f in os.listdir('/tmp/job'):\n    os.remove(os.path.join('/tmp/job', f))",
                 "import os\nfor root, dirs, files in os.walk('/tmp/job'):\n    for f in files:\n        os.remove(os.path.join(root, f))",
                 # what the text has just made with `tempfile` is its own
                 "import shutil, tempfile\nd = tempfile.mkdtemp()\nopen(d + '/a', 'w').close()\nshutil.rmtree(d)",
                 "import os, tempfile\nwith tempfile.TemporaryDirectory() as d:\n    open(os.path.join(d, 'a'), 'w').close()\n    os.remove(os.path.join(d, 'a'))",
                 "import os, tempfile\nos.remove(os.path.join(tempfile.gettempdir(), 'job', 'a.txt'))",
                 # a list's own `remove` is no removal of a file, and indented text is still Python
                 "import shutil\nnames = ['a', 'b']\nnames.remove('a')\nshutil.rmtree('/tmp/a')",
                 "    import shutil\n    shutil.rmtree('/tmp/job-1/build')"):
        assert kind(py(body)) == CLEARED, body
    assert kind(py("import shutil\nshutil.rmtree('/tmp/x')", "ssh host python3 - > /tmp/out.log <<'EOF'")) == CLEARED


def test_a_name_without_a_folder_in_python_text_lies_where_the_text_runs():
    """As for a shell's own words: known only on this machine, and only when nothing changes folder."""
    bare = "import shutil\nshutil.rmtree('build')"
    assert kind(py(bare), cwd=TEMP) == CLEARED
    assert kind(py(bare), cwd=WORK) == FILES
    for cmd in (py("import os, shutil\nos.chdir('/srv/app')\nshutil.rmtree('build')"),      # the text changes folder
                "cd /srv/app && " + py(bare),                                                # the command does
                py(bare, "ssh host python3 - > /tmp/out.log <<'EOF'"),                       # another machine
                py("import os, shutil, tempfile\nd = tempfile.mkdtemp()\nos.chdir(d)\nshutil.rmtree('../../srv')")):
        assert kind(cmd, cwd=TEMP) == FILES, cmd


def test_what_python_text_does_not_show_is_not_temporary():
    """A name the text is handed or works out, a remover reached by another road, a command it hands to another
    program: where the thing removed cannot be read, it is a removal of files."""
    for body in ("import shutil, sys\nshutil.rmtree(sys.argv[1])",
                 "import shutil, os\nshutil.rmtree(os.environ['TARGET'])",
                 "import shutil\nd = '/tmp/a'\nd = '/srv/data'\nshutil.rmtree(d)",                       # set twice
                 "import shutil\ntargets = ['/tmp/a']\ntargets.append('/srv/data')\nfor d in targets:\n    shutil.rmtree(d)",
                 "import shutil\ntargets = ['/tmp/a', '/tmp/b']\ntargets[0] = '/srv/data'\nfor d in targets:\n    shutil.rmtree(d)",
                 # a list that may have been added to: handed to something, or kept under a second name
                 "import shutil\nfrom conf import extra\ntargets = ['/tmp/a']\nextra(targets)\nfor d in targets:\n    shutil.rmtree(d)",
                 "import shutil\ntargets = ['/tmp/a']\nt = targets\nt.append('/srv/data')\nfor d in targets:\n    shutil.rmtree(d)",
                 # a name given a value by a road that is not an assignment
                 "import shutil\nd = '/tmp/a'\nfrom conf import target as d\nshutil.rmtree(d)",
                 "import shutil\nd = '/tmp/a'\nglobals()['d'] = '/srv/data'\nshutil.rmtree(d)",
                 "import shutil\nd = '/tmp/a'\nd += '/../../srv/data'\nshutil.rmtree(d)",
                 "import shutil\nd = '/tmp/a'\nfor d in ['/srv/data']:\n    pass\nshutil.rmtree(d)",
                 # another thing's word of the same name, handed a name of its own
                 "import shutil\nfrom pathlib import Path\nftp = Path('/tmp/a')\nftp.rmdir('/srv/data')\nshutil.rmtree('/tmp/b')",
                 "import os\nos.remove('/tmp/%s' % '../etc/x')",
                 "import shutil\nfrom pathlib import Path\nshutil.rmtree(Path('/tmp/x').parent.parent)",
                 "import shutil\nshutil.rmtree('/tmp/a'.replace('tmp', 'srv'))",
                 "import shutil, sys\nshutil.rmtree('/tmp/a' if len(sys.argv) > 1 else '/srv/data')",
                 "import shutil, sys\nshutil.rmtree(f'/tmp/{sys.argv[1]}')",                             # stricter than need be
                 "import shutil\ndef clean(p):\n    shutil.rmtree(p)\nclean('/tmp/a')",                 # stricter than need be
                 "import shutil\nrm = shutil.rmtree\nrm('/srv/data')\nshutil.rmtree('/tmp/a')",         # under another name
                 "import os, shutil\nshutil.rmtree('/tmp/a')\nlist(map(os.remove, ['/srv/data/app.db']))",
                 "import os, shutil\nshutil.rmtree('/tmp/a')\ngetattr(os, 'remove')('/srv/data/app.db')",
                 "import shutil\nshutil.rmtree('/tmp/a')\nexec(\"shutil.rmtree('/srv/data')\")",
                 "import shutil, tempfile\nd = tempfile.mkdtemp(prefix='../../srv/')\nshutil.rmtree(d)",
                 "import os, tempfile\ntempfile.tempdir = '/srv/data'\nos.remove(os.path.join(tempfile.gettempdir(), 'app.db'))",
                 # another program run from the text
                 "import shutil, subprocess\nshutil.rmtree('/tmp/a')\nsubprocess.run(['rm', '-rf', 'build'])",
                 "import os, shutil\nshutil.rmtree('/tmp/a')\nos.system('rm -rf /srv/data')",
                 "import os, shutil, sys\nshutil.rmtree('/tmp/a')\nos.system('rm -rf ' + sys.argv[1])",
                 "import shutil, subprocess\nshutil.rmtree('/tmp/a')\ncmd = 'rm -rf /srv/data'\nsubprocess.run(cmd, shell=True)",
                 "import shutil, subprocess, sys\nshutil.rmtree('/tmp/a')\nsubprocess.run(['rm', '-rf', sys.argv[1]])",
                 "import shutil, subprocess\nrun = subprocess.run\nrun(['rm', '-rf', '/srv/data'])\nshutil.rmtree('/tmp/a')",
                 # text that cannot be read as Python 3
                 "import shutil\nprint 'cleaning'\nshutil.rmtree('/tmp/a')"):
        assert kind(py(body)) == FILES, body
    assert kind(py("import shutil, subprocess\nshutil.rmtree('/tmp/a')\nsubprocess.run(['rm', '-rf', 'build'], cwd='/srv/app')"),
                cwd=TEMP) == FILES
    assert kind("TMPDIR=/srv/data " + py("import os, tempfile\nos.remove(os.path.join(tempfile.gettempdir(), 'app.db'))")) == FILES
    # ... and what it does show stays a clearing of temporary files
    for body in ("import shutil\ntargets = ['/tmp/a', '/tmp/b']\nprint(len(targets))\nfor d in targets:\n    shutil.rmtree(d)",
                 "import shutil, subprocess\ntry:\n    out = subprocess.run(['ls', '/tmp/a'], stdout=subprocess.PIPE, check=True)\n"
                 "except subprocess.CalledProcessError:\n    pass\nshutil.rmtree('/tmp/a')",
                 "from pathlib import Path\nPath('/tmp/job/x').unlink(missing_ok=True)\nimport shutil\nshutil.rmtree('/tmp/b')",
                 "import os\ntry:\n    os.remove('/tmp/job/a.txt')\nexcept FileNotFoundError:\n    pass",
                 "import shutil, subprocess\nshutil.rmtree('/tmp/a')\nsubprocess.run(['rm', '-rf', '/tmp/b'], check=True)",
                 "import shutil, subprocess, sys\nsubprocess.run([sys.executable, '-m', 'pytest', '-q'])\nshutil.rmtree('/tmp/a')",
                 "import subprocess, tempfile\nd = tempfile.mkdtemp()\nsubprocess.run(['rm', '-rf', d])\nimport shutil\nshutil.rmtree('/tmp/a')"):
        assert kind(py(body)) == CLEARED, body
    # A delete the rule for a delete does not know by its words is weighed when another delete brings the question up.
    for body in ("__import__('shutil').rmtree('/srv/data')", "from os import *\nremove('/srv/data/app.db')",
                 "from pathlib import Path\nPath.unlink(Path('/srv/data/app.db'))"):
        assert kind("rm -rf /tmp/a; " + py(body)) == FILES, body
    assert kind("rm -rf /tmp/a; " + py("# shutil.rmtree is not used here\nprint('done')", "python3 - <<'EOF'")) == CLEARED


def test_python_handed_its_text_as_a_word_is_read_the_same_way():
    """`python3 -c "..."`: the text in quotes was one word, and a word with /tmp/ in it one temporary path."""
    for cmd in ("python3 -c \"import shutil; shutil.rmtree('build')\" > /tmp/out.log",
                "python3 -c \"import shutil; shutil.rmtree('/srv/data'); open('/tmp/x', 'w')\"",
                "python3 -c \"import shutil; shutil.rmtree('/srv/data')\" > /tmp/out.log 2>&1",
                "uv run python -c \"import shutil; shutil.rmtree('/srv/data'); open('/tmp/x', 'w')\"",
                "ssh host \"python3 -c \\\"import shutil; shutil.rmtree('/srv/data'); open('/tmp/x', 'w')\\\"\"",
                "bash -c \"python3 -c \\\"import shutil; shutil.rmtree('/srv/data'); open('/tmp/x', 'w')\\\"\"",
                "rm -rf /tmp/a; python3 -c \"from pathlib import Path; Path('/srv/data/x').unlink(missing_ok=True)\""):
        assert kind(cmd) == FILES, cmd
    for cmd in ("python3 -c \"import shutil; shutil.rmtree('/tmp/x')\"",
                "python3 -c \"import shutil; shutil.rmtree('/tmp/x')\" > /tmp/out.log 2>&1"):
        assert kind(cmd) == CLEARED, cmd


def test_a_here_document_inside_a_carried_command_is_weighed_with_the_lines_after_it():
    """Inside the quotes of a command for another machine the first line cannot be read, and the text for Python is
    taken out where the command is first read: what the carried command then seems to hand Python are the shell's own
    lines after the text. Weighed as that. The first form is a real one (a script for Python that prints, then the
    clearing of a temporary folder) and stays a clearing of temporary files."""
    def there(body, after, start="cd /srv/app && python3 -"):
        return f"ssh db-host '{start} <<\"EOF\"\n{body}\nEOF\n{after}'"
    reads = "print(open(\"/srv/app/VERSION\").read())"
    assert kind(there(reads, "rm -rf /tmp/trial"), cwd=TEMP) == CLEARED
    assert kind(there("import shutil\nshutil.rmtree(\"/tmp/x\")", "rm -rf /tmp/trial"), cwd=TEMP) == CLEARED
    assert kind(there(reads, "rm -rf build", "cd /tmp/x; python3 -"), cwd=TEMP) == FILES             # the folder there is not known
    assert kind(there("import shutil\nshutil.rmtree(\"build\")", "rm -rf /tmp/trial"), cwd=TEMP) == FILES
    assert kind(there("import shutil\nshutil.rmtree(\"/srv/data\")", "", "python3 - > /tmp/out.log"), cwd=TEMP) == FILES
    assert kind("bash -c 'python3 - <<\"EOF\"\nimport shutil\nshutil.rmtree(\"/srv/data\")\nEOF\nrm -rf /tmp/trial'", cwd=TEMP) == FILES
    # a here-document with no end word runs to the end of the command
    assert kind("python3 - > /tmp/out.log <<EOF\nimport shutil\nshutil.rmtree('/srv/data')") == FILES


def test_text_for_a_program_that_is_neither_a_shell_nor_python_is_never_temporary():
    """Only Python's text is read. What another program removes by its own words is not seen, so it is not weighed
    as temporary. Text that is only written to a file or printed is words, as before."""
    assert kind("perl - > /tmp/out.log <<'EOF'\nunlink \"/srv/data/app.db\";\nEOF") == FILES
    assert kind("sftp host > /tmp/sftp.log <<'EOF'\nrm /srv/data/app.db\nEOF") == FILES
    assert kind("cat > /tmp/clean.py <<'EOF'\nimport shutil\nshutil.rmtree('/srv/data')\nEOF") is None
    assert kind("python3 - <<'EOF'\nfrom pathlib import Path\np = Path('notes.md')\np.write_text(p.read_text().replace('a', 'b'))\nEOF") is None


def test_a_delete_for_powershell_is_weighed_by_what_it_names():
    """The words of a shell that is not POSIX were not taken apart, so what a removal names was not weighed there:
    `Remove-Item build -Recurse -Force 2> $env:TEMP\\err.log` in a work folder was a clearing of temporary files.
    Found on 18 Dec 2026 by asking the installed check. The command is now read as PowerShell reads it, as far as
    a removal's own names go."""
    def ps(cmd, cwd=WIN):
        return kind(cmd, tool="PowerShell", cwd=cwd)
    for cmd in ("Remove-Item build -Recurse -Force 2> $env:TEMP\\err.log",
                "Remove-Item -Path build -Recurse 2> $env:TEMP\\err.log",
                "ri build -Recurse -Force 2> $env:TEMP\\err.log",
                "del build\\*.log 2> $env:TEMP\\err.log",
                "del /q build\\*.tmp 2> %TEMP%\\e.log",
                "Remove-Item $env:TEMP\\x, build -Recurse",
                "Remove-Item -Path \"$env:TEMP\\x\", \"C:\\Work\\y\" -Recurse",
                "Remove-Item $env:TEMP\\x -Recurse; Remove-Item build -Recurse",
                "Remove-Item \"$env:TEMP\\..\\Documents\\x\" -Recurse",                              # out again by ..
                "Remove-Item '$env:TEMP\\x' -Recurse 2> $env:TEMP\\e.log",                           # single quotes: not filled
                "Remove-Item $env:TEMPLATES\\x -Recurse",                                            # another variable
                "if (Test-Path build) { Remove-Item build -Recurse -Force }; Get-Content $env:TEMP\\l.log",
                "try { Remove-Item $env:TEMP\\x -ErrorAction Stop } catch { Remove-Item C:\\Work\\data -Recurse }",
                "Clear-Content notes.txt 2> $env:TEMP\\e.log",
                # names that come down a pipeline
                "Get-ChildItem . -Filter *.log | Remove-Item -Force 2> $env:TEMP\\e.log",
                "Get-Content list.txt | Remove-Item 2> $env:TEMP\\e.log",
                "Get-ChildItem C:\\Work\\data | ForEach-Object { Remove-Item $_.FullName -Force } 2> $env:TEMP\\e.log",
                "Get-ChildItem $env:TEMP\\x | ForEach-Object { Remove-Item $_.Name }",               # bare names lie here
                "Get-ChildItem $env:TEMP\\x -Name | Remove-Item",
                "Get-ChildItem $env:TEMP\\x | Select-Object -ExpandProperty DirectoryName | Remove-Item -Recurse",
                "Get-ChildItem $env:TEMP\\x | ForEach-Object { Remove-Item $_.Directory.Parent.FullName -Recurse }",
                # a variable
                "$d = \"C:\\Work\\data\"; Remove-Item $d -Recurse 2> $env:TEMP\\e.log",
                "$d = \"$env:TEMP\\a\"; $d = \"C:\\Work\\data\"; Remove-Item $d -Recurse",
                "Remove-Item $target -Recurse 2> $env:TEMP\\e.log",
                "foreach ($d in \"$env:TEMP\\a\", \"C:\\Work\\b\") { Remove-Item $d -Recurse }",
                "\"C:\\Work\\a\", \"$env:TEMP\\b\" | Remove-Item -Recurse",
                "Remove-Item $env:TEMP\\x -Recurse\nRemove-Item build -Recurse",                     # a second line
                "Remove-Item $env:TEMP\\x, `\n  build -Recurse",                                     # a line that goes on
                "& Remove-Item build -Recurse 2> $env:TEMP\\e.log",
                # what is not read: it is not temporary
                "Remove-Item (Join-Path $env:TEMP \"x\") -Recurse",                                  # stricter than need be
                "Remove-Item $env:TEMP\\x, (Get-Content list.txt)",
                "[System.IO.Directory]::Delete(\"C:\\Work\\data\", $true); Remove-Item $env:TEMP\\x",
                "Invoke-Expression \"Remove-Item build -Recurse\" 2> $env:TEMP\\e.log",
                "function clean { Remove-Item build -Recurse }; clean 2> $env:TEMP\\e.log",
                "cd $env:TEMP\\x; Remove-Item build -Recurse",                                       # the cd may fail
                # handed on to another shell or program
                "powershell -NoProfile -Command \"Remove-Item build -Recurse\" 2> $env:TEMP\\e.log",
                "cmd /c rd build 2> $env:TEMP\\e.log",
                "ssh host 'rm -rf build; ls /tmp/'",
                "ssh host \"rm -rf $dir\" 2> $env:TEMP\\e.log",
                "python -c \"import shutil; shutil.rmtree('build')\" 2> $env:TEMP\\e.log",
                "@'\nimport shutil\nshutil.rmtree('build')\n'@ | python - 2> $env:TEMP\\e.log",
                "docker volume rm pgdata 2> $env:TEMP\\e.log"):                                      # no file in any folder
        assert ps(cmd) == FILES, cmd
    # a folder that is not the folder of the run, though that one is temporary
    for cmd in ("Set-Location C:\\Work; Remove-Item build -Recurse 2> $env:TEMP\\e.log",
                "Start-Job { Remove-Item build -Recurse } 2> $env:TEMP\\e.log",
                "Invoke-Command -ComputerName srv { Remove-Item build -Recurse } 2> $env:TEMP\\e.log",
                "Remove-Item C:build -Recurse 2> $env:TEMP\\e.log",                                  # the drive's own folder
                "Remove-Item @targets 2> $env:TEMP\\e.log",
                "Remove-Item \"$(Get-Location)\\build\" -Recurse 2> $env:TEMP\\e.log",              # worked out inside quotes
                "Remove-Item $HOME\\build -Recurse 2> $env:TEMP\\e.log",
                "Remove-Item ~\\Documents\\x -Recurse 2> $env:TEMP\\e.log",
                "rd %USERPROFILE%\\Documents 2> %TEMP%\\e.log",
                "$old | Remove-Item -Force 2> $env:TEMP\\e.log",
                "Remove-Item HKLM:\\Software\\X -Recurse 2> $env:TEMP\\e.log"):                      # no file at all
        assert ps(cmd, cwd=WINTEMP) == FILES, cmd
    assert ps("Remove-Item ./build -Recurse 2> /tmp/e.log", cwd=WORK) == FILES                       # PowerShell off Windows
    # What stays a clearing of temporary files.
    for cmd in ("Remove-Item $env:TEMP\\x -Recurse -Force",
                "Remove-Item $env:TEMP\\x -Recurse -Force 2> $env:TEMP\\err.log",
                "Remove-Item -LiteralPath \"$env:TEMP\\x\" -Recurse",
                "Remove-Item 'C:\\Users\\n\\AppData\\Local\\Temp\\job\\x' -Recurse",
                "Remove-Item \\\\?\\C:\\Users\\n\\AppData\\Local\\Temp\\job\\x -Recurse",
                "Remove-Item $env:TEMP\\a, $env:TEMP\\b -Recurse -ErrorAction SilentlyContinue",
                "if (Test-Path $env:TEMP\\x) { Remove-Item $env:TEMP\\x -Recurse -Force }",
                "try { Remove-Item $env:TEMP\\x -ErrorAction Stop } catch { Remove-Item $env:TEMP\\y -Recurse }",
                "Get-ChildItem $env:TEMP\\x -Filter *.log | Remove-Item -Force",
                "Get-ChildItem $env:TEMP\\x | Where-Object { $_.Length -gt 0 } | Remove-Item -Force",
                "Get-ChildItem $env:TEMP\\x -Recurse |\n  Where-Object { $_.Length -gt 0 } |\n  Remove-Item -Force",
                "Get-ChildItem $env:TEMP\\x | ForEach-Object { Remove-Item $_.FullName -Force }",
                "$d = \"$env:TEMP\\job\"; Remove-Item $d -Recurse",
                "Remove-Item $env:TEMP\\x -Recurse; Write-Output Remove-Item",                       # a word, not a command
                "docker rm -f web; Remove-Item $env:TEMP\\x -Recurse",
                "pwsh -NoProfile -Command 'Remove-Item $env:TEMP\\x -Recurse'",
                "bash -c 'rm -rf /tmp/x'", "ssh host 'rm -rf /tmp/x'",
                "python -c \"import shutil; shutil.rmtree('C:/Users/n/AppData/Local/Temp/x')\"",
                "rd %TEMP%\\x"):
        assert ps(cmd) == CLEARED, cmd
    assert ps("Remove-Item build -Recurse -Force 2> $env:TEMP\\err.log", cwd=WINTEMP) == CLEARED    # the run stands in one
    assert ps("Remove-Item /tmp/x -Recurse", cwd=WORK) == CLEARED
