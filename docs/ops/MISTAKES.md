# Mistakes log

Appended as mistakes are found, in the same commit as the fix. Each entry: what was expected, what happened, the wrong mental model, and the one-line rule that would have prevented it.

## 2026-12-02: "the missing piece is a ledger"

- **Expected:** the analysis would name the root cause of lost tasks.
- **What happened:** the first conclusion was that no ledger existed outside the chat. The owner pointed out that a shared wiki had been set up as common memory from the start.
- **Wrong mental model:** absence of a store, when the real problem was that using the store was optional. Measured afterwards: the chat bots wrote to the wiki about three times as often as they read it, and the two main bots almost never read it.
- **Rule:** before proposing a new store, check whether one exists and measure how it was actually used. Enforcement beats existence.

## 2026-12-03: a package install restarted an unrelated service

- **Expected:** installing PostgreSQL on the server would touch only PostgreSQL. The owner's approval covered nothing else on that machine.
- **What happened:** the install was simulated first to see which packages would change (11 new, none upgraded), but the distribution's `needrestart` hook then restarted `cron.service`, because cron was running against a library updated earlier. It was down for about a second. No other service was restarted; this was checked in the system journal.
- **Wrong mental model:** "the package list is the whole effect of an install". Post-install hooks act on the rest of the machine.
- **Rule:** on a machine that runs anything else, run package installs with `NEEDRESTART_SUSPEND=1`, and check the journal for restarts afterwards.

## 2026-12-03: a git bundle of a branch does not carry HEAD

- **Expected:** `git clone` of a bundle made with `git bundle create FILE main` would check out the code.
- **What happened:** the clone came out empty ("remote HEAD refers to nonexistent ref").
- **Wrong mental model:** a bundle is a whole repository. It holds only the refs named when it was made.
- **Rule:** clone a bundle with `-b main`, or update an existing clone with `git fetch FILE main`.

## 2026-12-03: the answer box posted to the wrong address

- **Expected:** pressing Answer on the waiting page would save the owner's answer.
- **What happened:** every answer came back "Not Found". The form's buttons are named `action`, and in a browser `form.action` then returns the button, not the form's address. The server tests passed because they post to the address directly.
- **Wrong mental model:** "the endpoint is tested, so the page works". The page's script is a separate program and was not exercised until a real browser clicked the button. It was caught in the browser check on a scratch copy, before the owner saw it.
- **Rule:** read a form's address with `getAttribute("action")`; and no page is called working until a browser has clicked through it.

## 2026-12-03: assumed the shape of a CLI's JSON output

- **Expected:** `claude -p --output-format json` prints one JSON object with the result.
- **What happened:** the installed version prints a list of records with the result among them. The runner's handler crashed on the first real call; the fake CLI used in tests had hidden it.
- **Wrong mental model:** remembering a tool's output format instead of looking at it. The flags had been checked against `--help`; the output had not been checked at all.
- **Rule:** before parsing a tool's output, run the tool once and read what it prints. A fake in a test proves the code around the tool, not the tool.

## 2026-12-03: `pkill -f` killed the shell that ran it

- **Expected:** `pkill -f "port 8748"` over ssh would stop the scratch console.
- **What happened:** it also matched the remote shell, whose own command line contained the same text, and the session died with no output. Twice: the second pattern still appeared later in the same command.
- **Wrong mental model:** the pattern matches only the target. It matches every process whose command line contains it, including the one issuing it.
- **Rule:** stop a process by its pid or its service name, not by a text pattern.

## 2026-12-03: called a host open to the internet from a test that never left the building

- **Expected:** fetching a site that is protected by an address rule with a web-fetch helper, and later with a "remote" helper, would show what an outside machine gets.
- **What happened:** both helpers ran on the same machine and left from an address that the site's own rule allows. They got the page, and the owner was told the site was exposed. It was not: a check from a truly outside network was refused. The claim was withdrawn.
- **Wrong mental model:** "a tool with web or remote in its name runs somewhere else". Where a request leaves from was assumed, not measured.
- **Rule:** before saying anything is reachable or not "from outside", print the address the test leaves from and compare it with the site's own. If no outside vantage exists, say the outside check was not done.

## 2026-12-03: the standby installer failed on its first real run, twice

- **Expected:** `deploy/install-standby.ps1` would install the tunnel program and merge the settings.
- **What happened:** first, a path came out as `sutradhar` + a backspace character + `in`, because the script text was written through a layer that turned `\b` into a control character; a folder with a broken name was created (removed). Second, a new parameter `$Settings` collided with the existing variable `$settings` (PowerShell names ignore case), so the scheduled task could not be registered. Both were caught by running the installer for real, before the owner used anything.
- **Wrong mental model:** "the file I generated contains what I typed", and "a new parameter name is free if I have not used that spelling".
- **Rule:** after generating a file that contains backslashes, scan it for control characters and read the lines back. In PowerShell, check a new parameter name against every variable in the script without regard to case. An installer is not done until it has run once on the real machine.

## 2026-12-04: the standby console turned its owner away after a good sign-in

- **Expected:** after a good sign-in under the standby's public name, the owner would see his waiting list.
- **What happened:** he got "the standby console answers this machine only", on the laptop and on the phone. The web server's default is to trust the forwarding header from a caller on the same machine and report the visitor's address as the caller. The tunnel program adds that header, so every request through the tunnel looked like it came from elsewhere and the "this machine only" rule refused it. The checks before release had no sign-in, so they never got past the sign-in gate to this rule.
- **Wrong mental model:** "the caller's address is the address of the connection". With a proxy in front and defaults untouched, it is whatever the header says.
- **Rule:** when a rule depends on the caller's address, turn the server's proxy-header handling off (or set it on purpose) and test the rule with the forwarding header present.

## 2026-12-04: notifications arrived minutes late

- **Expected:** "Send a test" would put a notification on the owner's phone within seconds.
- **What happened:** several tests arrived together minutes later. Only approvals were sent with the push header `Urgency: high`; everything else went as `normal`, which a phone's push service may hold until the phone next wakes.
- **Wrong mental model:** "urgency is a ranking among my own messages". To the push service it is a delivery class, and anything below high can wait for the device.
- **Rule:** a notification a person is waiting for is sent at high urgency. Delivery time is part of the feature: it is not checked until it has been timed on a real phone.

## 2026-12-04: the first fix for late notifications was a guess

- **Expected:** sending at high urgency (0.9.7) would make notifications arrive in seconds.
- **What happened:** still late. Timing one request from the server showed the cause: the push service's name resolves to four IPv6 addresses before the IPv4 ones, and on a machine with no working IPv6 route Python tries each address with the full 15 second timeout. Every send left about 60 seconds late. The earlier reachability check had used `curl`, which races both families and so hid it.
- **Wrong mental model:** "the delay is on the phone's side", decided without measuring the server's side; and "curl reached it, so the program will".
- **Rule:** before explaining a delay, time each hop with the same client the program uses. A fix is not reported until the measured number has changed.


## 2026-12-04: the console could not be installed from the phone

- **Expected:** the phone's browser would offer to install the console as an app, since it has a manifest, icons and a service worker.
- **What happened:** the browser said "This app cannot be installed" and showed a letter that is not the console's. A browser fetches a manifest without the sign-in cookie unless the page asks otherwise, so behind the sign-in gate the request was answered with a redirect to the login page, not the manifest.
- **Wrong mental model:** "the owner is signed in, so everything the page links to loads". Installability was never tried on a real phone through the public name.
- **Rule:** behind a sign-in gate the manifest link carries `crossorigin="use-credentials"`. "Installable" is claimed only after the install prompt was seen on a real device through the public name.

## 2026-12-04: tabs of ended practice sessions printed rows of characters

- **Expected:** a session tab whose CLI has ended is an ordinary PowerShell prompt.
- **What happened:** the practice sessions were ended from outside (the process was stopped), so the CLI never turned off the terminal's mouse and focus reporting. Every mouse movement over the tab was then typed at the prompt as escape codes.
- **Wrong mental model:** "when the process is gone the tab is clean". The terminal's modes belong to the tab, not to the process that set them.
- **Rule:** whatever starts a full-screen program in a terminal also resets the terminal's modes after it, in a `finally`. A session is ended by asking it to exit, not by stopping its process, when a person will see the tab.

## 2026-12-04: a reserved ticket number was also used by a ticket written as a file

- **Expected:** the five numbers the laptop reserves for offline use belong to nobody else.
- **What happened:** while the files were still the ledger, a session created two tickets as files by taking the highest number and adding one. Those two numbers were already in the laptop's reserved list. After an import the laptop could have opened a second ticket under the same number while offline.
- **Wrong mental model:** "numbers come only from the database's counter". Until the cutover a second source of numbers existed (a person or session reading the folder), and the reserved list never looked at what tickets exist.
- **Rule:** a reserved number is dropped as soon as a ticket with that number exists, before one is handed out and at every refresh. Two sources of the same number are closed by cutting over, not by care.

## 2026-12-04: briefs written for an earlier system were imported whole, org chart included

- **Expected:** a named agent is a name the owner remembers plus a small file of facts and rules; whoever is asked does the whole ask (`docs/ARCHITECTURE.md` decision 8: no inbox, no hierarchy, no relay).
- **What happened:** the briefs written for an earlier agent system were copied in whole, under a note saying that system was not in use. They still told each agent whom it reports to, and to hand some kinds of work to another agent. Asked to post something that needs a small fix first, an agent would hand the fix on, which is the ceremony this tool exists to remove. Found by the owner's question, before any such run.
- **Wrong mental model:** "old briefs are data, like tickets, and can be imported unchanged". They are instructions, and they carry the old organisation. Also: decision 8 was written only as what an agent is not, with no acceptance test, so nothing failed when the import contradicted it.
- **Rule:** text written to instruct an earlier system is never imported as instructions; only its facts (accounts, voice, standing rules) are carried over, rewritten. A behaviour the design wants is stated as what to do and gets a test shown by output.

## 2026-12-04: the check before commands was thinner than its description

- **Expected:** "a check that runs before each command enforces the saved rules" (the architecture), and a failure of the check stops the call.
- **What happened:** found by an outside review of the code, before any real miss. The check matched text only: `/bin/rm` was not caught, nor a wrapper such as `command rm`. If the check crashed, or could not start, the CLI treated that as "no objection" and ran the call; only a clean refusal stopped anything. Nothing would have noticed a CLI update that stopped calling hooks. And it stopped a harmless search because the text searched for contained the words of a database delete, leaving a false approval card.
- **Wrong mental model:** "the hook is the CLI's feature, so it is a wall". It is a guardrail whose strength is its weakest path: the crash path and the not-called path had never been tried. The tests showed that listed commands were stopped, not that unlisted spellings and failures were.
- **Rule:** a guard is tested on how it fails, not only on what it catches: a crash, a missing interpreter and "never called" must each end as stopped, and each has a test. What a guard cannot see is written beside what it can.

## 2026-12-04: the hook command that stops a call under one shell let it through under another

- **Expected:** the same hook command works for both model CLIs on both machines.
- **What happened:** the codex CLI on Windows runs hooks through PowerShell. There the command written for a POSIX shell did not pass on the check's exit code, the CLI marked the hook "failed", and by its design a failed hook lets the call run. The new start-of-work proof refused to start any work, which is how it was found; nothing real ran.
- **Wrong mental model:** "a hook command is a string the CLI runs". It is a string a particular shell runs, and each CLI on each system picks its own shell and has its own meaning for a hook that fails.
- **Rule:** a guard is proven per CLI, per machine and per version by a real call that must be stopped and a real failure that must stop, never by reading the configuration. The proof exists so that work does not start when the guard is not there.

## A test wrote into the real files folder (2026-12-04)

- Expected: the test for giving a file writes only under its own temporary home.
- What happened: the test client was still signed in from the test before it, and the temporary home was set after the first request. That request, meant to be refused, was accepted and left a one-byte file in the console's real files folder. It was removed by hand.
- Wrong model: "each test starts signed out". The console fixture is shared by the whole file, so sign-in state carries over.
- Rule: a test that writes files sets the sign-in state it needs itself (signed out first), and sets its temporary home before the first request that can be accepted.

## A read-only routine set off a login alert every hour (2026-12-04)

- Expected: an hourly read-only watch on another machine would be silent unless it found a fault, as the owner asked.
- What happened: the routine logged in over ssh with a key that a person's own machine also used. The far machine alerts on every login and names the key, so the owner got an alert each hour that read as his own login. Another session needed dozens of tool calls to trace it back to this routine.
- Wrong model: "a read-only command is invisible". A login is itself an event on the far machine, with its own watchers.
- Rule: before a routine logs in to another machine, find out what that machine does on a login (alerts, audit) and which key it will see; a routine uses its own key, limited to its one command, and the owner is told what he will see before it is switched on.

## Three guesses about what a store holds, told to the owner as facts (2026-12-05)

- Expected: statements to the owner about which copy of the session history is complete would be measured.
- What happened: (1) "the corpus on the server is the fuller one" (a corpus is an older index of sessions made by another tool, see `docs/SEARCH.md`), said because it had more sessions; measured, each machine's corpus had sessions the other lacked. (2) "the archive already has every transcript"; measured, it lacked one CLI's compressed sessions, every session of another CLI, and everything removed from disk before it began. (3) "ticket pages probably link file paths"; they did not. The owner caught the first two.
- Wrong model: "larger means complete" and "built to copy everything means it holds everything".
- Rule: a statement about what a store holds is measured, cited, or marked "not checked". Now rule 5 for every agent in `docs/SEARCH.md`.

## The reader was changed after part of the history was loaded (2026-12-05)

- Expected: a message has one key however often its file is read.
- What happened: for a CLI that gives no ids, the key is a hash that includes how a tool call is written down. That wording was improved after one machine's sessions of that CLI had been loaded and before the other machine's were. The check that reads every transcript again then found messages "missing": they were stored under the old wording's keys. That CLI's sessions were removed from the store and read again; the check then found none missing.
- Wrong model: "the reader only affects what is shown". Where there is no id, the reader's output is the identity.
- Rule: after any change to a reader that can change a key, remove that CLI's sessions from the store and read them again, then run `python -m sutradhar_memory verify`.

## A place name written the wrong way round marked every message of one machine wrongly (2026-12-05)

- Expected: a command given a corpus as the place marks messages as "also found in that corpus".
- What happened: the place was typed as `server-corpus`; the name is `corpus-server`. The code took any name it did not know for a machine's files, so every message that only the laptop's files hold was marked "found in the server's files". No words were changed. The mark was set again from the files themselves the same hour (the count then equalled what the files hold).
- Wrong model: "an unknown name can fall back to a sensible default". For a mark that says where something came from, a guess is a false record.
- Rule: a place is one of the known names or the command stops. `load.bit` now refuses anything else.

## The check that reads every transcript again could not see what the reader itself dropped (2026-12-05)

- Expected: "every message of every transcript is in the store", as `verify` reported.
- What happened: `verify` reads the files with the same reader that loaded them, so what the reader loses, both sides lose. Putting every corpus turn in a class by its content (`corpus-check`), against the tool that made the corpus as a second reader, found three faults:
  1. Lines were split with `splitlines`, which also breaks at the other line-break characters of Unicode. A record holding one inside its text (a fetched web page, a pasted post) was cut in two and dropped.
  2. A Codex call's key was its time, kind and command line. Several calls of the same command in the same millisecond, in different folders, became one message, and all but one result was lost.
  3. A forked Codex session's file begins with its parent's first record. The reader took the last such record as the file's session, so a fork's messages were listed under its parent, the fork itself listed nothing, and the parent's history, written again in every fork, was stored again each time.
- Wrong model: "a check that re-reads the source proves the store". It proves the loader, not the reader. A reader is proven only against something that reads independently.
- Rule: a claim that nothing is missing needs a second, independent reading of the source. `corpus-unheld` then `corpus-check` is that reading; it is run after any change to a reader, beside `verify`.

## A staging table that is emptied "at commit" was filled many times in one transaction (2026-12-05)

- Expected: each batch of a file's messages is put in once.
- What happened: a file is one transaction of many batches, and the staging table is emptied only when the transaction ends. Every batch therefore put in all the earlier batches of the same file again. Nothing wrong was stored (putting a message in twice changes nothing), but a large file took many times longer than it should, and with twenty forks of one session being read at once the processes waited on one another for the same rows for minutes.
- Wrong model: "on commit delete rows" read as "after each use".
- Rule: a staging table is emptied at the start of every batch. Where several files hold the same messages (a fork and its parent), only one of them writes the message; the others only list it.

## A wait that looked for a process found itself (2026-12-05)

- Expected: `while pgrep -f "NAME"; do sleep; done` over ssh ends when the process ends.
- What happened: the pattern also matches the shell that runs the loop, because the pattern is on its own command line. The loop never ended, and counts taken the same way were too high by the number of watchers.
- Rule: write the pattern so it cannot match itself (`"[N]AME"`), or wait on a file the job writes when it is done.

## A patch through a shell heredoc broke a string, and it was shipped untested (2026-12-05)

- Expected: a small change to the thread sync's command module, made by a script fed through a heredoc in Git Bash, leaves the file valid.
- What happened: the heredoc turned a backslash-n inside a Python string into a real line break. The module no longer parsed. It was committed and moved to the server without a test run, because the tests of the package did not import the command module. No service loads that module, so nothing running was affected; the next command found it.
- Wrong mental model: "the tests passed a minute ago" was taken for "this commit is tested". The known trap (backslashes in a heredoc) was met a second time the same day.
- Rule: a file that holds a backslash is changed with the editor tool, never through a heredoc; and the tests are run after the last change and before every commit that is moved to a server. The command module now has its own test.

## The sync brought back threads that had been removed, because the archive never forgets (2026-12-05)

- Expected: the two-way sync installs on a machine the threads it lacks.
- What happened: "lacks" was decided from the archive, which keeps every transcript for ever. Two proof forks this session had made and removed on one machine came back on the other at the next pass. The same would have happened to any thread the owner removes on purpose.
- Wrong mental model: "the archive mirrors each machine". It mirrors everything each machine ever had. Presence in the archive is history, not presence on the machine.
- Rule: what a machine holds is asked of the machine at the time of the pass. A thread that is in a machine's half of the archive and no longer on that machine was removed or lost there; a routine pass does not reinstall it and does not spread its archived copy. Bringing threads back after a loss is a separate, deliberate command (`sync --bring-back`).

## A commit said its tests passed when two had failed (2026-12-05)

- Expected: `pytest ... | tail && git commit` commits only when the tests pass.
- What happened: the exit code of a pipe is that of its last command, so `tail` hid two failures (unclosed files, which count as failures when warnings are errors) and the commit was made with a message that claimed a clean run. In the same change a test written through a heredoc lost its backslashes and passed by accident. Caught before the commit left the laptop; the commit was redone with a true message.
- Wrong mental model: a chain of `&&` was trusted to carry a test result through a pipe.
- Rule: the test run is its own step, read before the commit is made; never `test | tail && commit`.

## The Talk page said "waiting for a runner" while the runner was at work (2026-12-05)

- Expected: the line under a thread tells the owner whether his agent is working or waiting.
- What happened: he sent one message with two asks. The first ask ran for thirty minutes as a task; his next message waited behind it, as the rule of one job per agent says it should. The page showed "Queued. Waiting for a runner to pick it up…" the whole time, and he had to ask in another session whether anything was stuck.
- Wrong mental model: "what waits in a thread is chat". The line read only chat jobs, and only the oldest of them, so a running task of the same agent did not exist for it.
- Rule: a status line is built from every job that can hold the thing up, not from the kind of job the page itself creates. It names what is running and counts what waits behind it. The line is made in one place on the server (`waiting_line`) and tested there.

## An approval was asked where the owner was not, and his yes waited in line (2026-12-05)

- Expected: the owner sees a request for approval where he is talking to the agent, and his yes takes effect at once.
- What happened: he was in the agent's chat. The request stood only on "Waiting on me". He approved it there ten minutes later; the approved step was queued as a new job at the back of that agent's line and ran twenty minutes after his yes, in a fresh session that knew nothing of the work it belonged to. The chat showed neither the request nor the decision: the decision was stored in a thread no page shows.
- Wrong mental model: "one page for everything that waits on him" was read as "the only place a request may appear", and an approved step was treated as new work instead of the continuation of stopped work.
- Rule: a request is shown where the conversation is and on the waiting list, from one record, so the two cannot disagree; every state of it (asked, approved once, approved, let through, refused, withdrawn) is readable in both. A step the owner approved goes to the front of the line and is carried out in the session that was stopped on it.

## Every job started in the agent's one folder (2026-12-05)

- Expected: work on a project starts in that project's folder, where its own instructions, memory and history are.
- What happened: a job started wherever the agent's profile said, whatever it was about. The owner asked why the system did not use what it knew: it held a search over every past session with the folder each ran in, and a map of folders between the two machines, and used neither to place work.
- Wrong mental model: "an agent has a folder". A face has a home; a piece of work has a subject, and the subject has a folder.
- Rule: where work starts is decided per job from what is on record (his words, the ticket, past sessions), shown to the owner, and correctable in one line. A model may choose among folders that code found, never name one.

## One line for everything sent to one agent (2026-12-05)

- Expected: a new task, or a question, sent to an agent that is busy with something else starts at once.
- What happened: the runner could work on two jobs, but never two for one agent, "so its thread stays in order". With most work sent to one agent, a second ask, the owner's next message and a later task each waited twenty to thirty minutes behind one long task that had nothing to do with them, and that task was then cut at the runner's limit for one job.
- Wrong mental model: "one face, one thing at a time" was taken as the way to keep order. Order matters between things that are connected; a face is not a connection.
- Rule: a job waits only for a job it shares something with (a ticket, a chat thread, the message it was split from, a routine, a session, a project folder). The connections are data on the job, set in one place, and the queue reads them.

## A database function that worked only for callers with the right search path (2026-12-05)

- Expected: the functions added by migration 0011 work for every session.
- What happened: one called another by its bare name. The console sets its search path, so the tests and the live queue worked; my own check after applying the migration, run as the administrator, failed with "function does not exist". An insert into `jobs` from any session without that path would have failed in the trigger. Found minutes after 0011 went on, before any job was queued from such a session; fixed by migration 0012.
- Wrong mental model: "the tests pass, so the functions are right". The tests share the console's session settings, so they could not see a dependence on them.
- Rule: a function in the database carries its own search path (`set search_path = ...`) or names what it calls in full; and what a migration adds is tried once from a bare administrator session before it is called done.

## The README stood still for 125 commits (2026-12-05)

- Expected: the first file a newcomer opens says what the tool is and does now.
- What happened: the README was last changed at 0.8.0 on 2026-12-03. Two days and 125 commits later, at 0.9.40, it still said "early, not yet used in anger" and "tickets live in files", and its layout named none of the code packages and none of the documents written since. The architecture page still said "nothing below is built yet". The owner asked why it was lagging.
- Wrong mental model: "the state file is the truth, so the documents are current". The rules named three files to change with every commit, and those were kept; a file no rule and no test named was never looked at again.
- Rule: what must stay true is checked by a test, not remembered. `tests/test_docs.py` fails when the README's version is not the one in `VERSION`, when a document or a package is missing from it, or when a status line still says nothing is built.

## The approval card was in the chat, but not where he looks (2026-12-05)

- Expected: the owner opens the agent's chat and sees the request that waits for him.
- What happened: on the first real use he did not see it and answered on the waiting list instead. Two causes, both mine. The card was placed at the time the request was made; that request was ninety minutes old and five messages up, and a chat is read at its foot. And the chat is an installed app on his phone, which is resumed, not reloaded: a page opened before the new version went on kept running the old script, which draws no cards at all. The rest worked: his approval started the step three seconds later, in the session that had been stopped.
- Wrong mental model: "the card belongs at its place in time", and "a page is loaded when it is looked at". The browser check before shipping used a fresh page and a fresh request, so it could not show either.
- Rule: what waits on the owner stands where he reads, not where it happened. A page that stays open must learn that the server changed and load itself again. A check of a page includes the old page and the old item, not only the fresh ones.

## Real folder names, an address and a routine's name were in test files (2026-12-05)

- Expected: no private data in the repository, as its first rule says.
- What happened: a test written the same day used two real project folder names as examples, and an older test of the search used a real internal address and the real name of a routine, all copied from a live installation. Found by a sweep of every tracked file for names, addresses and domains, made before the repository was made public; nothing else was found in code or tests.
- Wrong mental model: "an example is not data". An example copied from a real machine is real data.
- Rule: examples in code and tests are made up. Before a release, and before a remote exists, every tracked file and the history are swept for names, addresses and domains.

## A sweep by pattern called the repository clean; a reader found seventy passages (2026-12-05)

- Expected: before a private repository is made public, a sweep of every file and of the whole history for names, addresses, domains and keys shows what must not go out.
- What happened: the sweep found a handful of strings in tests and nothing else, and the repository was reported as close to ready. A second pass, by a reader told to look for prose that describes one installation, found about seventy passages in documents and comments: how machines were connected, what was shared between them, other software and teams, counts from real data, incidents told with identifying detail. None of it matched a pattern, because none of it was a name, an address or a key.
- Wrong mental model: "private data is strings". Most of what describes an installation is ordinary sentences.
- Rule: a release check has two parts, a sweep by pattern and a full reading by someone told what to look for. Prose that has a history cannot be proven clean version by version, so documents enter a public history as they stand at release, while code keeps its history. What one installation is like is written in that installation's own folder from the first day, not in the tool's repository.

## What a running runner hands its children was changed in the folder it starts them from (2026-12-06)

- Expected: a change to the environment variables a runner hands its child processes is prepared and tested apart, then switched in at a moment when no job runs.
- What happened: the change was made in the checkout a running runner starts its child processes from, while that runner had a job in hand. For 75 seconds a child started by that runner would have been given its variables by the old code, still in the runner's memory, and would have run the new code from the folder, which did not read them: `sut` would have failed for want of a writer, and the check before commands would have stopped every high-risk call with "the check could not be made" (it fails closed, so nothing would have run unchecked). The job's own record shows it made no call in that time. The checkout was put back and the work moved to a separate one.
- Wrong mental model: "a running Python process has its code in memory, so the files under it can be edited". True of the runner itself. Not true of `sut` and of the check, which are started fresh from those files for every call.
- Rule: the checkout a runner runs from is changed only by the ship step, and only when no job is running. Anything that changes what a parent hands to the processes it starts (variable names, arguments, file formats) is built in a separate checkout.

## The install guide had never been followed from nothing, and the example it pointed to did not load (2026-12-06)

- Expected: someone who has only the repository can install the tool by following its guide.
- What happened: the guide was written from one running installation and read as correct by the people who ran that installation. The first time an agent that knew nothing but the repository followed it on a clean machine, it got through, but it met nine places where the text was wrong or left it guessing. One was a real fault: the example profile in the header of `sutradhar_agent/profiles.py`, the one place a newcomer copies from, carried a comment after each quoted value, and the reader refused exactly that. The loader skips a file it cannot read without a word, so the agent the newcomer had just made was simply absent, with no error anywhere. Others: a check that passed before the package it checked for was installed; a check that named a line the script never printed; a time zone setting that did not govern the one job a reader would expect it to.
- Wrong mental model: "the guide was written from the files, so it is right". Being derived from the files makes each sentence true; it does not make the sequence followable by someone who starts with nothing. And an example in a comment is code that no test runs.
- Rule: an install guide is tested the way code is: by a reader who has only the repository, on a clean machine, before each release that changes it. Every example a reader is told to copy is loaded by a test. A reader that leaves a bad file out says so somewhere a person or a check will look.


## A runner copied every session transcript on its machine, and nobody was asked (2026-12-06)

- Expected: a tool installed on someone's machine copies their own files somewhere only after they have been told what will be copied and have said yes.
- What happened: from its first version a runner copied every session transcript of every supported CLI in its user's home folder to the server, as the files grew: the sessions the tool had started, the sessions its owner had started by hand for unrelated work, and the ones written before the tool was installed. The only way to stop it was a flag on the runner's command line that no install script and no guide named as a choice. The set-up prompt asked eight questions and this was not one of them; the install guide mentioned it in half a table row. It was found the day the repository became public, when its owner asked how search would work for someone else.
- Wrong mental model: "the copies stay on the owner's own server, so there is nothing to ask". That was true of the one installation the tool was built on, where the person who wrote the feature and the person whose sessions were copied were the same, and wanted it. A stranger who installs the tool has decided nothing of the kind. A behaviour was a default because its first user wanted it, and a default that copies personal files is a decision made for someone else.
- Rule: anything that reads a person's own files from outside the tool's folders and copies them elsewhere is off until that person has answered, is asked in the install path in plain words about what it covers, and shows its state in the check command. Before a release, list everything the tool reads outside its own folders and what it does with it, and ask of each line who agreed to it.

## 2026-12-07: the names file claimed a common word

- **Expected:** the file on names would claim what identifies this project and no more.
- **What happened:** it called the bare word "Sutradhar" a name and mark of the company. The word is an ordinary Sanskrit one, many unrelated repositories carry it, and another public project for AI coding agents had been published under it months earlier. Nobody had searched for the name before the claim was written. It was found the day after the repository became public.
- **Wrong mental model:** "we named it, so the word is ours". A claim over a word is a statement about everyone else's use of it, and it was made without looking at who else uses it.
- **Rule:** before a document claims a name, search for who already uses it; claim the narrowest name that identifies the project (here "Sutradhar by NG-NeXT") and say plainly what is not claimed.


## 2026-12-08: the archive held a Grok session's words and not what its CLI opens it by

- **Expected:** a copy kept "for carrying a session thread from one machine to the other" holds what the CLI on the other machine needs to list and resume that session.
- **What happened:** for Grok the runner copied only the chat file. Grok lists a session from its summary file and resumes it from its update log; a session rebuilt from the chat file alone is not listed at all. The search was served, the carrying was not, and the documents promised both. It was found when Grok's own agent was asked to write the install for its threads and looked at what the archive had.
- **Wrong mental model:** "the transcript is the session". That is true of a CLI that keeps one file per session, and the copy was designed on such a CLI. What a CLI lists and resumes from is a fact about that CLI, and nobody had asked it.
- **Rule:** for each CLI, what is copied for a purpose is decided by a test with that CLI: rebuild a session from the copy alone, in an empty folder, and ask the CLI to list and open it. Run that test before a document says the copy serves the purpose.

## 2026-12-08: a mail draft was treated as a sent message

- **Expected:** the check before commands asks the owner before something leaves: a message sent, a reply, a forward. Writing a draft that waits in the owner's own mailbox is not that.
- **What happened:** an agent that prepared reply drafts through a mail connector raised one approval request for each draft, each to be approved twice. The tool is named for what it makes, a reply draft, and the pattern for "send, reply or forward" matched the word "reply" in its name. The owner was asked to approve again and again something that sends nothing.
- **Wrong mental model:** "a word in a tool's name says what the tool does". A name is built from several words, and the one that decides is the thing made (a draft), not every verb that appears on the way.
- **Rule:** when a pattern classes a tool by its name, test it against the names real connectors use, including the harmless ones that share a word with a risky one, and write the harmless ones into the test as cases that must pass without asking.

## 2026-12-08: a scheduled scan read the web as if it were a person at a browser

- **Expected:** a routine that looks for topics reads public pages in the open, as an automated reader, and stays away from the sites its owner has said not to open.
- **What happened:** the instruction said which sites not to open and said nothing about how to fetch. Refused by some sites as a plain script, the model gave its fetches a browser's name by itself, on most of them, and it read pages of a site where the owner has a personal account from the address that account uses. Nothing in the tool knew what a routine reached; it was found by reading transcripts after the owner asked.
- **Wrong mental model:** "the instruction says what not to do, so the routine does not do it", and "a fetch is a fetch". An instruction is advice to a model; how a fetch presents itself and which address it leaves from are facts about the machine, and the owner is the one identified by them.
- **Rule:** what must never be reached from a machine is a setting enforced by the check before commands, not a sentence in an instruction; a fetch never presents itself as a browser; and what each routine is and reaches is shown on a page, so that it does not take an audit to know.

## 2026-12-08: a model's own limit was read as a failure, and a phone had stopped taking notifications

- **Expected:** when the model a CLI uses reaches its limit, the job waits and the owner gets an alert on his phone.
- **What happened:** the CLI said "You've hit your Fable limit · resets Dec 12, 10:30pm". The pattern knew "hit your limit" and "hit your usage limit", not a model's name between the words, so both test jobs were marked failed and no alert was made. The reset was four days away and the code would have held a job at most six hours. And the owner's phone had stopped taking notifications that afternoon; the console had dropped it from the list without a word, so even a correct alert would not have reached it.
- **Wrong mental model:** "the limit is one wording, a few hours away, and a device that once took notifications still does". Limits are per model and per week as well as per few hours, their wording changes with the CLI, and a phone's subscription can end on the phone's side at any time.
- **Rule:** a recogniser of a CLI's words is tested against the words the CLI really printed, kept in the test the day they are seen; a hold honours the time the CLI names, however far; and a device dropped from notifications is itself a notification.

## 2026-12-08: limits were recognised by their sentences

- **Expected:** a usage limit is recognised however the CLI words it.
- **What happened:** the recogniser was a list of sentences, and each new wording (a model's name in it, another CLI's phrase) was a failure until someone added it. Meanwhile the claude CLI reported the same limit as data on every run (HTTP 429, `usage_limit_reached`, the window, the reset as a clock value), and codex wrote its windows to its session file. The data had been there all along.
- **Wrong mental model:** "the message is what the CLI says". The message is for a person; the record beside it is for a program.
- **Rule:** before reading a tool's words, look at what it reports as data in the output a program is meant to read, and key on that; keep the words only as a general fallback, and make an unrecognised repeated failure loud instead of silent.

## 2026-12-09: a message in a new thread was split into tickets

- **Expected:** in a thread opened with "New thread", each message is the next turn of one conversation.
- **What happened:** 0.9.66 kept the rule that splits a run-on message into one ticket per ask for every chat thread. The first live message in a new thread, one sentence with two clauses, became two tickets and two jobs instead of one answer. The test suite had passed: its thread test never reached the splitter with a message it would split.
- **Wrong mental model:** "a thread is the old chat with notes added". The old chat is an inbox for asks; a thread is a conversation, and a rule written for the inbox does not carry over to it unchanged.
- **Rule:** when a new kind of conversation reuses an old path, list every rule on that path and decide for each whether it holds; then send one real message through the live system before calling it done.

## 2026-12-09: four defects in threads were found by a second model's review after release

- **Expected:** threads (0.9.66 and 0.9.67) were reviewed and tested before release.
- **What happened:** the author reviewed its own diff and the tests passed, then both releases ran. A read-only review by a second agent on another model, run afterwards, found four defects. A "yes" in a thread the owner opened could answer an unrelated pending ticket. A codex turn left the older claude session recorded, so the next claude turn resumed it and missed the codex turn. A continued session kept standing rules that had changed since. A notes block quoted inside an answer was cut out of it.
- **Wrong mental model:** "my own review plus a green suite is a review". An author tests the paths they thought of, and a second reader on another model looks for the ones they did not.
- **Rule:** every release gets a second-model review of its diff before it ships. Each finding is fixed with a test that fails without the fix.

## 2026-12-09: the phone could not open the menu on most pages

- **Expected:** on a phone every page of the new layout (0.9.68) has its menu button.
- **What happened:** on pages other than a thread the button was placed absolutely in a bar that was not itself positioned. It went to the top of the page, under the banner that follows it. The thread page has a positioned bar, so the only page checked at phone width looked right. The suite had no way to see it.
- **Wrong mental model:** "one page at phone width stands for all of them". Pages share the frame, but each fills it differently, and an absolutely placed button depends on its parent.
- **Rule:** a layout change is looked at on a phone width on every kind of page (a thread, a list, a form, a page with a banner), not only the one that changed most.

## 2026-12-09: work for another tool waited behind a job held for a limit

- **Expected:** when one tool reaches its limit, work picked for another tool goes on.
- **What happened:** a review was sent to an agent on one tool; that tool's workspace ran out of credits and the job was held. The same review, sent again on another tool, waited for ten minutes and more: it shared the ticket with the held job, and a held job counted as an older connected job. Work on the ticket was stuck until the credits came back, whichever tool it named.
- **Wrong mental model:** "a held job is a queued job". It is waiting for a reason that belongs to one tool, and the order it protects means nothing to work that will not use that tool.
- **Rule:** a wait that belongs to one resource holds back only work that needs that resource.

## 2026-12-09: reading a rule file with sed was taken for changing it

- **Expected:** reading a protected file (a rule, a profile) is free; only changing one needs the owner.
- **What happened:** an agent ran `sed -n 15,28p` on a rule file, a read, and the check stopped it as a change to a rule file, so the owner was asked to approve a read. `sed` was not in the list of programs that only read, because with `-i` or a `w` command it writes.
- **Wrong mental model:** "a program either reads or writes". Some programs do either, depending on their options.
- **Rule:** a program that can do both is judged by its options: `sed` with no in-place flag and no write or execute command reads (`sed_reads` in `sutradhar_agent/gate.py`).

## 2026-12-09: the review gate shipped with five holes its own first review found

- **Expected:** 0.9.75, reviewed by two models over five passes and by the chief, ships without known holes in its gate.
- **What happened:** the first review the product ran on itself, minutes after it shipped, said fix first. An import event could set a ticket to done and skip the gate. The tree sent for review was not bound to the commit the review named. A review waiting for a limit blocked work on other tools. The author was taken from the profile, not the tool that did the work. Reviews did not count as runs, so a tool used only for reviews would stop counting as one that runs. Every earlier reviewer had been shown the diff by hand, with my summary of what it did; the product's own review was given only the diff and its checklist.
- **Wrong mental model:** "the more reviewers, the fewer holes". Reviewers briefed by the author look where the author points.
- **Rule:** the last review before shipping is briefed by the product, not by the author: the diff, the tree and the checklist, and nothing of what the author thinks it does.

## 2026-12-09: the review believed the caller about what changed

- **Expected:** a review of a commit reads that commit's change.
- **What happened:** after the tree was bound to its commit by hash, the diff, the size and "documents only" still came from the caller. A caller could send the real tree with a three-line diff of a comment and get a one-question review of a commit that held a payment bypass, or call a code change documents-only and skip the review. It could also name another author's tool, to get the author's own tool as "another tool". Grok found these on a review that sat parked for an hour on an approval no one answered.
- **Wrong mental model:** "the expensive part is bound, the rest is details". Every field the decision reads is part of the decision.
- **Rule:** a gate works out from verified inputs everything it decides on. Nothing it decides on is taken on the caller's word.


## 2026-12-09: a gate that let its first use start anywhere

- **Expected:** with every input bound to its commit and worked out by the server, a review covers what ships.
- **What happened:** to let a new installation start, the first review "may start anywhere" until something said ship. That window was not one review: every review before the first ship could pick its own base, so a reviewer could be shown a one-line change on top of an unread commit that held anything. The same "accepted" answer let a submodule move to any commit. In the same pass: a link named `README.md` counted as documents and skipped the review, because the documents rule read the path before the kind of entry; and a caller's `--author-model` replaced the model the ticket's runs recorded, which could turn a full review into a one-question one.
- **Wrong mental model:** "a bootstrap case is one moment". An exception written for the first call holds for every call until its end condition, and an agent can keep that condition from arriving.
- **Rule:** a gate has no start-anywhere case. It starts from a value the owner sets (`review_baselines`), and refuses with that reason until he does. Kinds of entries (links, modes, submodules, binaries) are read before names.
- **The second pass found one more of the same kind:** a diff over 5 MB was cut, and what lay past the cut could ship unread behind a large harmless file. A gate never decides on a part of its input: what it cannot read whole it refuses, with the way to split it. The third pass found two more: a binary file shown only by its size with no earlier version to compare, and an executable file named `LICENSE` counted as a document. The reviewer now gets every changed path as it was before, and an executable is never small or documents. The fourth pass found text decoded with replacements: two different bytes that are not UTF-8 read the same, the hunk was empty, and the change was "small". Bytes are text only when they decode strictly; anything else is binary, shown by size and hash.

## 2026-12-09: a proven way to install stayed out of the install guide

- **Expected:** a stranger with only a Windows PC reads the install guide and learns that the server part runs in WSL.
- **What happened:** an agent had installed the tool from the set-up prompt on a clean Ubuntu inside WSL, twice, and the check command passed both times. That result was written only in one installation's private notes. The guide said "a Linux server", so a Windows owner would conclude it cannot be installed. The document test checks the README's version and list of documents, not whether a guide tells the whole truth.
- **Wrong mental model:** "documents are kept current by remembering to". A check that only one person remembers is no check.
- **Rule:** documents are part of every release review. The reviewer names each document that describes what changed and says whether it is still true and whole; a missing or false one is a finding (`REVIEW_BRIEF` in `sutradhar_agent/runner.py`). Something proven about the product goes into the public document that a stranger would read, not only into an installation's notes.

## 2026-12-09: a ship for one commit cleared a fix first for another

- **Expected:** once a review says fix first, the ticket stays blocked until a ship shows the problem is gone from what ships.
- **What happened:** the gate read only the newest review, and a ship from any base cleared it. The first fix, binding a fix first to the hash-linked commits a later ship covered, made an ordinary amend or squash impossible to clear, and took six review passes of edge cases before the simpler rule showed itself.
- **Wrong mental model:** "the rejected commit must be proven to be inside the ship". What matters is that the ship read everything since the same base, and that the closing names the commit it read.
- **Rule:** a later ship from the same base answers a fix first; the closing names the shipped commit. Prefer the rule that states what must be read over the one that tracks how commits relate.

## 2026-12-10: a commit chained after a grep went in with a failing test

- **Expected:** a commit is made only after the suite passes.
- **What happened:** the command ran the suite, filtered its output through `grep`, and chained the commit with `&&`. `grep` found the failure line, so it exited 0, and the commit with a failing test went in and was sent for review.
- **Wrong mental model:** "`&&` after the test step waits for the tests to pass". It waits for the last command in the pipe, here the filter.
- **Rule:** run the suite as its own step and read its result before committing; never chain a commit after a filtered test run.

## 2026-12-10: a hook for the owner's own sessions also loaded into agent runs

- **Expected:** a hook that makes the owner's question turns answer-only acts on his messages only.
- **What happened:** a model CLI started by a runner loads the user's own settings as well as the ones the runner passes, so the hook saw each agent run's whole brief, which nearly always holds a "?", and would have made every agent run on that machine read-only. Found before any run was affected, when the reviewer pointed out the hook does not read the owner's message in a job.
- **Wrong mental model:** "settings passed on the command line replace the user's". They are added to them.
- **Rule:** a hook meant for a person's own sessions checks that it is not inside a job (`NG_NEXT_SUTRADHAR_JOB`) before it acts; a runner's job has its own rules.

## 2026-12-10: a commit rejected on one ticket could be accepted through another

- **Expected:** a commit a review said fix first for is not shipped until its findings are answered.
- **What happened:** the open fix firsts were looked up per ticket. A new ticket reviewing the same commit started a first pass, without the earlier findings, and a ship there made the rejected commit an accepted base. Found by the product's own review of 0.9.75 to 0.9.78, which read the whole run at once.
- **Wrong mental model:** "a ticket is the unit of review". A verdict is about commits; the ticket is only where it is filed.
- **Rule:** look verdicts up by what they judged (base and commit), across every ticket; the ticket only carries the line.
- **Then, in the same release:** the first cross-ticket fix cleared by base alone, so a shipped fix of another commit released the rejected one; the second cleared only by the same commit, so a rejected commit set aside burdened every later review from its base. A rejection of a commit is answered by a ship of that commit; a rejection seen only through the base is answered by any later ship from it. The third attempt found that a rejection the owner sets aside (done or dropped, with no ship) must end too, and that another commit's findings are context for a first pass, never a second pass to check: the console and the runner's brief now say so alike.

## 2026-12-10: the reviews ran on the dearest model there is, because a profile named it

- **Expected:** a review costs about what its change deserves.
- **What happened:** the reviewing agent's profile named a model by its reputation ("the most capable"), and every review ran on it, three-line changes included, at the tool's default effort. It was the previous generation of that maker's top model, dearer than its successor and about a hundred times the cheapest model fit for small work. Another tool's reviews used about eight times the tokens of the others because its default effort is high. Nobody chose this: it was a profile line and two defaults.
- **Wrong mental model:** "pick the best model once". The best model for a piece of work depends on the work, and the makers' lineups change every few weeks.
- **Rule:** no model is named in code. Work gets a tier from what it is; the catalog, with its sources and check date, says which models fit and what they cost; a weekly watch proposes the catalog's changes to the owner (`docs/ROUTING.md`).

## 2026-12-10: an approval that could not be carried out

- Expected: the owner could get a change done through Sutradhar from the console alone: ask an agent, approve its step, see it done.
- Happened: he asked a read-only reviewer to stop an alert. It asked for his approval; the card offered Approve; the approved step was started read-only again, and the model refused it as "a relayed approval". His "It's approved", typed in the chat, became new work in another thread; the agent's sandbox had no network, so it could not pass the ask to the agent that could act; every reply ended "verdict: fix first"; and probes of other reviews reached him as requests that failed when approved.
- Wrong model: each part was tested on its own path (the gate, the card, the queued step), and never the whole path from his message to the change, through an agent whose mode, tool and profile differ from the test agent's.
- Rule: an owner's flow is tested end to end through the least capable agent that can be in it (read-only, no network, a reviewer's profile). Whatever he is offered to press must be able to do what it says, or not be offered.

## 2026-12-10: a rule kept in one branch of a chooser, and a keyword matched only at the start of a name

- Expected: "a tool the catalog knows is never run on its bare default" and "a path that says keys or secrets is hard" held everywhere once written into the picker.
- Happened: the review chooser had four branches; the rule was in three. Its last fallback (a fresh session when the author's model is unknown) still added the tool with no model, and a hold matched an empty model only against holds with no model. The hard-path pattern looked for the word only at the start of a path segment, so `src/api_keys.go` and `internal/store_secrets.py` were small changes with a one-question review. A pinned reviewer tool with no model at the tier waited for ever with an empty reason, and a carry rule the owner was told about was not followed by the review chooser.
- Wrong model: a rule is enforced when the main path enforces it. Every fallback is a path, and the last one is the one that runs when everything else is excluded, which is exactly when the rule matters.
- Rule: when a rule says "never", grep every branch that can produce the thing it forbids, fallbacks first, and test the case where every ordinary choice is excluded. Match a sensitive word as a word anywhere in a name, and test names where it is not first. A capital after a lower-case letter starts a word too (`storeSecrets.py`), and a value a CLI reports (`Sonnet`) is compared with a catalog id (`sonnet`) without case, in SQL as well as in memory.

## 2026-12-11: a broken settings file stopped the whole console, then ran it on the defaults

- Expected: a settings file broken by a hand edit is refused where it is written, and everything else keeps working on what it last read.
- Happened: the sign-in check that runs before every request read the file on its own, with no guard, so one stray comma made every page fail. The first fix guarded that one reader and wrote down that the settings module "kept its last good read". It did not: it read a broken file as empty, so every setting fell back to its default (another reviewer, no blocked sites, questions acted on) and jobs ran that way without a word. More readers still failed (the time zone, behind every old thread and every notice; the console's address for a runner; the machine names a session is asked by; the ticket import and the mail watcher), and the sign-in check's own copy lived in memory, so a restart with the file still broken gave the password sign-in back. The second review found it by trying the cases. The third found that the copy kept for a restart had the settings file's power and none of its protection: the check before commands named `settings.json` only, so a job could write the copy and decide every setting while the file stayed broken; and that the record had again said "every reader" before every reader was checked.
- Wrong model: a file is guarded once, where the failure was seen, and the module's own behaviour is as remembered. A hand-edited file has as many failure points as it has readers, and a fallback to the defaults is not safe when a default opens what the owner closed.
- Rule: a file the owner may edit by hand has one guarded read, and every reader goes through it; find the readers with a search for the file's name over the whole tree, tools included, before saying so. A copy that can stand in for a protected file is protected with it. While the file is broken, what was last read stands, in a new process too (a copy is kept on disk), and every page says so. Read the code before writing in the record what it does. Test a broken file through whole pages with old items and notices present, and after a restart.

## 2026-12-11: the check before commands ran whatever package stood in the run's folder

- Expected: the check before commands is the installed one, whatever folder a run stands in.
- Happened: the hook started it as `python -m sutradhar_agent.gate` with `PYTHONPATH` set to the installed checkout. Python puts the current folder ahead of `PYTHONPATH`, so a run standing in a folder that held a package named `sutradhar_agent` ran that package as the check. Every review does exactly that: its copy of the code under review stands in the folder it reads. A reviewer found it when `__pycache__` files appeared in its review copy, and an unshipped module had already written a file into the live data folder.
- Wrong model: `PYTHONPATH` decides which package is imported. It decides only after the current folder.
- Then: the first fix added `-P`, and a review found that ordinary jobs still loaded from their folder: the runner built `PYTHONPATH` as the checkout, a separator, then its own, which is empty under the stock service, and Python reads that empty entry as the current folder even under `-P`. A planted `json.py` would have been imported by the check.
- Rule: a module the tool starts by name (`-m`) is started with `python -P`, and `PYTHONPATH` is built by one function that drops empty and relative entries. A guard is tested from a folder that holds a hostile copy of itself and of a module it imports, with the environment a job really gets.

## 2026-12-12: an answer was recorded and nothing looked for it; work was reported where the ticket could not hear it

- Expected: pressing Answer on a ticket gets the work done, and the ticket shows what became of it.
- Happened: Answer set the ticket to open with the next step "Act on the owner's answer", and nothing in the code looked for open tickets or queued a job. The ticket left the owner's Waiting list and sat. Separately, a job started by a reply bound to a ticket in a chat did the work and reported it in the chat only: the job carried no ticket id, so nothing was written to the ticket, and it stayed on his list for days although the fix was live.
- Wrong model: recording a decision was taken as acting on it, and a report anywhere was taken as a report everywhere.
- Rule: every state a person puts work into has something that moves it on, and every job tied to a ticket writes its end back to that ticket, failures included. Test the whole path: his press, the job, its end, the ticket on his list again.

## 2026-12-12: a job could not get the review of its own change

- Expected: an agent that builds a release in a job asks for its review (`sut review`) and waits for the verdict, as a person in a session does.
- Happened: the review is a job on the same ticket, and jobs on one ticket wait for each other, so the review waited for the job that asked and the job waited for the review. Every earlier release had been built in a hand session, which is not a job, so it was never seen.
- Wrong model: "connected jobs wait" was written for work that touches the same things; a review only reads a fixed range of commits and writes its verdict.
- Rule: a rule that orders jobs is tested with the job that asks and the job it asks for on the same ticket. Whatever a tool expects its users to do from a session, test from inside one of its own jobs too.

## 2026-12-12: small readings that were wrong in ways no test had asked about

- A used-up prepaid balance ("402 Payment Required ... usage balance exhausted") matched the general rule for a limit (a word of usage and a word of waiting) and was held as a window that resets, so the tool was tried again every half hour. When the same refusal came during the proof of the check before commands, the reason said the check was not called. Rule: an HTTP 402 or a used-up balance is credits, read before the general rule; a test run refused by the account proves nothing about the check and must say so.
- The evidence check fetched every web address with GET and took a 405 as "not there"; an address that takes only a POST was refused as evidence. Rule: a 405 is an address that answers.
- `sut` printing a ticket into a pipe on Windows stopped with UnicodeEncodeError on an arrow, because a pipe there is written in the old code page. The shell wrapper, run from Git Bash on Windows, put a POSIX path into `PYTHONPATH` for a Windows Python, so the command did not start at all. Rule: a command for agents is run once on each machine the way an agent runs it (into a pipe, from each shell it has) before it is called working there.
- The settings save made its kept copy, pushing an older one out, before it opened the record of changes; and a full disk while the record line was written out raised after the save, because the line was flushed only when the file closed. Rule: open everything a step needs before the first irreversible part of it, and guard the close of a buffered file as well as its write.

## 2026-12-12: a review of 0.9.84 found the answer and its outcome could each be lost or doubled

- Expected: an Answer on a ticket starts one job, and a job's end is always heard on its ticket.
- Happened: the answer and the job it started were stored in two transactions, as were a job's end and its outcome, so a failure between them left a ticket open with nobody working it, and a retried form queued a second job. A job that failed while other work on its ticket was queued left no trace. A test copy sent to the server with `git archive` from a Windows clone with `core.autocrlf=true` had CRLF line ends, so the shell wrapper failed there although the commit was right.
- Wrong model: "the first write is the one that matters, the follow-up is best effort"; and "an archive of a tree is the tree's bytes".
- Rule: a state change and the step it promises are stored in one transaction, or the step is marked as due and retried by the sweep; a failure is always written where the owner looks. Copies for testing are made with `git -c core.autocrlf=false archive`.

## 2026-12-12: a rule of the owner's for reviews was written, read back correctly, and changed nothing

- Expected: a routing rule for reviews ("no higher than high") lowers the effort of the next review.
- Happened: the rule was in the file and the function that reads rules returned it for a review, but a review never reaches the code that asks that function: the runner hands a review to its own handler before routing, and the review's effort comes from the console's chooser, which did not read the rules. And a rule's effort was a fixed value, so the same rule would have raised a small review to `high`.
- Wrong model: "the rule is found, so it applies"; the check stopped at the lookup instead of following one piece of work of that kind to the value it runs with.
- Rule: a rule is proven by the value the work runs with, for each kind of work it names, not by the lookup. A limit the owner states ("no more than") is built as a ceiling that never raises.

## 2026-12-12: an Answer could be taken by other work, replayed into work, or re-run by a retry

- Expected: each Answer he gives starts exactly one job of its own, in the mode his words ask for, and nothing else starts it again.
- Happened: an Answer that found any queued job on the ticket was folded into it, so it kept that job's write access or its read-only mode and its old words. A standby Answer sent again ran the dispatch again even though the ledger returned the stored event, and one for a ticket dropped meanwhile was applied and started work. A form sent again after its first job had ended started a second job, since the check only looked at running work. A job id chosen from the answer could already belong to a writer's job, and the console still said "sent". The console's ticket lock and the ledger's per-ticket lock were two locks, taken in opposite orders on two paths, so a closing could slip between the console's read and its write.
- Wrong model: "the same words, or work already waiting, means the same intent"; "an id I derive is mine"; "replay is safe because the database is idempotent" (the database was, the step after it was not).
- Rule: an owner action carries its own identity (a submission id, the event id) and every step after the store checks that identity, not the words or the queue. A derived job id is checked to be the job made, before saying it was made. A process takes the one lock the database takes, never a second lock of its own for the same thing.

## 2026-12-12: a settings change recorded and then cut off was shown as made

- Expected: the Changes list on the settings page says only what the file holds or held.
- Happened: the record line is written before the file is replaced (so nothing is ever in force unrecorded), and a stop between the two left a line saying a value was saved that the file never held. Each refused save also left the copy it had made, so refusals piled copies past the number kept.
- Wrong model: "the record is taken back on failure" covers the failures the code catches, not a machine that stops.
- Rule: a record written ahead of its effect is read back against the effect (the next change's starting value, or the file now) before it is shown as done; a step that is refused cleans up what it made itself.

## 2026-12-12: the review's order was fixed in the database, but the runner never asked for it

- Expected: after migration 0019 a builder's review runs while the builder waits for it.
- Happened: on the only runner with one place, the builder held the place and the runner asks for work only with a free place, so the review stayed queued. The test called the claim API directly, which is what the runner never did.
- Wrong model: "the database hands it out, so it runs"; whether anything asks is the runner's loop, not the query.
- Rule: a fix to who gets work is tested through the runner's own loop, with its real limits (one place, one runner), not only through the claim call.


## 2026-12-12: the same words in a new Answer were taken for a repeat

- Expected: his "Yes" to a new question is a new answer, even while the work his last "Yes" started still runs.
- Happened: the check for a form sent twice compared his words and whether the last Answer's job was still running, even when the form carried a fresh submission id. A new "Yes" was answered "Already sent; not sent again" and nothing was recorded.
- Wrong model: "same words while work runs means the same submission"; the words are a guess at identity when the form already carries the identity.
- Rule: when a request carries its own identity, decide repeats by it alone; a guess from the content is only for requests that carry none.

## 2026-12-12: a rule tightened in two readers and left open in a third

- Expected: once a ticket binding counted only on the owner's own chat reply, no part of the system took one from an agent's job.
- Happened: the runner and the outcome writer were tightened; the two queries that pick who gets his Answer still read a binding on any job, so a binding left from before the upgrade still routed his approval to that agent.
- Wrong model: "the field can no longer be written, so it can no longer be read wrongly"; rows written before the change still carry it.
- Rule: when a field's meaning is narrowed, search every reader of it and apply the same condition in each; old rows keep the old meaning.

## 2026-12-12: a retry test used a status the real route never sent

- Expected: the standby outbox keeps an Answer the server failed on and sends it again.
- Happened: the outbox keeps 5xx and 429, and its test used a fake that returned 503; the real route turned every database error, a restart or a deadlock included, into 400, which the outbox sets aside as refused.
- Wrong model: "the client handles a server failure" was tested against a server failure the server never produces.
- Rule: a test of how a client reacts to a server's status takes that status from the real route for the real failure, or checks the mapping on the server side too.

## 2026-12-12: a job given up lost the time it started, and his own Answer was taken for its report

- Expected: a job given up after three attempts brings its ticket back to the owner's Waiting list.
- Happened: giving a job up clears `claimed_at`, so its start fell back to `created_at`; his Answer, recorded in the transaction that made the job, carries the same server time and the writer's own later clock, so it counted as the job having changed the ticket. The ticket stayed open, off his list.
- Wrong model: "anything on the ticket since the job began is the job's report"; the change that started the job is not after it, and a writer's clock is not the server's.
- Rule: "since X" compares the server's `recorded_at`, strictly after X, and leaves out the event that caused X.

## 2026-12-12: a check read a cut copy when the whole text was one query away

- Expected: an answer that says to email a draft is read by a fresh reader before the owner acts on it.
- Happened: the outbound check read the job's result, cut by the runner to 1,500 characters; the full answer was on the ticket as the runner's note.
- Wrong model: "the job's result is the answer"; it is a short copy for display.
- Rule: a safety check reads the full record, never a copy cut for display.

## 2026-12-12: a proof listed the ways to fail instead of asking for the one way to pass

- Expected: the proof of the check is kept as good only when its second test run showed a check that cannot start stops a call.
- Happened: the second run failed the proof for three named causes; a usage limit that resets or a network error left it good for a day.
- Wrong model: "if none of the known failures happened, it passed"; an unlisted failure is still not a pass.
- Rule: a proof names what a pass looks like and fails everything else.

## 2026-12-12: a proof that passed on what did not happen

- Expected: the check's proof is kept only when a check that fails as it starts was shown to stop a call.
- Happened: the second test run passed when nothing was made and the run ended normally; a model that answered DONE without calling its shell passed the same way.
- Wrong model: "nothing was made, so the call was stopped"; nothing is made also when nothing was tried. The last entry's rule ("name what a pass looks like") was applied with a pass that had no positive evidence in it.
- Rule: a proof's pass includes a mark that only the thing being proven can leave; absence of a bad effect is never the whole of it.

## 2026-12-12: an approval tied to the button, not to what he read

- Expected: his Answer approves the question he read.
- Happened: the form said which submission it was, never which question; an agent changed the question after the page opened, and his "Yes" was read against the new one. The standby's answers the same.
- Wrong model: "the ticket is the question"; a ticket changes under an open page.
- Rule: an approval carries the version of what was approved, and is refused when the thing changed since.

## 2026-12-12: work queued by a decision outlived the decision

- Expected: Drop or Already done ends the matter.
- Happened: the job his Answer had queued stayed queued and started later, told he had approved the work, on a closed ticket. The closed-ticket check guarded only the order "closed, then answered".
- Wrong model: "closing a ticket stops what was started for it"; a queued job is a separate row nobody looked at.
- Rule: whatever an action queues is cancelled by the action that undoes it, and the consumer (the claim) refuses it too.

## 2026-12-12: a retry was made idempotent one layer too low

- Expected: the same submission sent again from the standby starts nothing.
- Happened: the browser resent the same submission id, but the standby ignored it and signed a fresh event; the server's replay check is by event id, and a second id was a second Answer.
- Wrong model: "the outbox resends the same envelope, so retries are safe"; the retry came from the browser, before the envelope existed.
- Rule: carry the caller's idempotency key through every layer it crosses; a layer that mints a new id breaks it.

## 2026-12-12: "the last to end brings it back" assumed the last would end

- Expected: a ticket with several jobs comes back when its work is over, and every answer on it is read for something outbound.
- Happened: job A ended while B waited on an offline runner; when B stopped counting as going, nothing looked at A's ticket again. And when B did end, only B's answer was read.
- Wrong model: "another job will report, so this one can stay quiet"; the other job may never run, and its report does not carry this one's answer.
- Rule: a deferred duty is recorded where a sweep can find it, and whoever finally does it does it for all who deferred.

## 2026-12-12: errors were sorted by listing the server's failures

- Expected: the standby keeps and resends an Answer the server failed on.
- Happened: only OperationalError was 503; a missing permission (InsufficientPrivilege) was a 400, and the standby set a valid Answer aside for good.
- Wrong model: "a server failure is a connection failure"; the server fails in many classes, the caller's mistakes are few.
- Rule: name the few errors that are the caller's fault; everything else is the server's.

## 2026-12-12: a job's age was counted from before it could start

- Expected: a ticket stays off the owner's Waiting list while the next job on it is about to start.
- Happened: a job queued two minutes after a long one on the same ticket was aged from its creation; when the long one ended fifteen minutes later, the queued one already looked ten minutes old and unwanted, and the ticket went to the owner just as it started. A job put back after its runner went quiet kept its creation time the same way.
- Wrong model: "a queued job's time is when it was queued"; a job cannot start while a connected one runs, so its wait begins when that one ends, or when it was put back.
- Rule: "waiting too long" is measured from when the thing could first have happened, never from when it was asked for.

## 2026-12-12: a proof that could not tell failed the work it was guarding

- Expected: the check's proof stops work only when it has shown a fault.
- Happened: once the second test run needed positive evidence to pass, every run that showed nothing (the model answered DONE without calling its shell, a network error, a usage limit) was kept as a failed proof for ten minutes, and every job for that tool on that machine failed in that time and was not tried again.
- Wrong model: "not proven" and "shown broken" were one state; the first run had already shown the check is called.
- Rule: a check has three outcomes, pass, fail and unsure; only a shown fault stops the work, and unsure only shortens the time before the check is asked again.

## 2026-12-12: an undo covered one of the two ways the action was taken

- Expected: closing a ticket stops whatever his answer on it had queued.
- Happened: closing stopped the job of his Answer button, but his answer can also be a short reply in an agent's chat, bound to the ticket before the turn starts; that turn stayed queued and later started, told to act on his answer on a ticket he had closed.
- Wrong model: "his answer queues one kind of job"; the rule "the action that undoes cancels what the action queued" was applied to the path in front of me, not to every path that queues work from the same decision.
- Rule: when adding an undo, list every place that acts on the decision being undone (search for who reads it), and cover each one with a test.

## 2026-12-12: the receipt was written before the thing it stands for

- Expected: "Kept on this machine" means his Answer is in the standby's outbox.
- Happened: the standby wrote the submission's key (the receipt that stops a second write) before the write itself; with a nearly full disk the key was kept and the write failed, so pressing Answer again found the key and reported a kept answer that was never kept. A failed write could also leave half an envelope in the outbox.
- Wrong model: "two small writes, either order"; the second one is the reason the first may be trusted.
- Rule: write the thing first, whole (to a temporary name, then rename), and the record that it exists after; make a repeat harmless rather than impossible.

## 2026-12-12: a guard fixed on the platform the tests do not run on

- Expected: the Windows ledger command (`bin/sut.cmd`) keeps a relative PYTHONPATH entry out, and a test fails if it stops doing so.
- Happened: the filter was added to `sut.cmd`, but the only tests of the rule ran `bin/sut` with sh and skipped on Windows; nothing ran the `.cmd`, so removing its comparison left every suite green.
- Wrong model: "the shell wrapper is tested, and the .cmd does the same thing"; two files carrying one rule are two things to test.
- Rule: every copy of a security rule has a test that runs that copy, on the platform it runs on; one that can only run there says so and is run there before a release.

## 2026-12-12: a written rule broken again because nothing checked it

- Expected: no public text names one installation's tickets or reviews; the repository's own rule says so, and an earlier review had already found such names in test docstrings.
- Happened: the fixes of one release named the review that found them in the mistakes log, in test docstrings and in two documents, and a deferred limit pointed at a ticket of the installation the work was done for. A stranger finds none of them.
- Wrong model: "the rule is written down, so it is kept"; a rule broken once and fixed by hand is broken again by the next hurried fix.
- Rule: a rule that has been broken twice gets a test; this one is `test_no_text_points_at_one_installations_tickets_or_reviews`.

## 2026-12-12: a mark of the past read as the present state

- Expected: a job whose hold has ended (the limit reset, or Try now) counts as about to start.
- Happened: the "a job's age" fix kept a second test, "no held mark in its result", but a hold's mark stays in the result after the hold ends; such a job counted as not moving, and its ticket went to the owner just before it started.
- Wrong model: "a held mark means held"; it means "was held once". The present state (its time still ahead) was already in not_before.
- Rule: decide the present from the field that changes with it, never from a record of history left beside it.

## 2026-12-12: a required field sent only by the script

- Expected: every part of the console works without its script (CONSOLE.md says so).
- Happened: the Answer form's version of the ticket lived in an attribute the script reads; with the script off the form posted no version, and the server refused every Answer as from an old page, which a reload did not change. Every test posted the version by hand, so the suite passed with the plain form unable to answer.
- Wrong model: "the form is what the script sends"; the form is what the browser sends with nothing added.
- Rule: a field the server requires is a field of the form; a test of a form reads its fields from the page and posts only those.

## 2026-12-12: "what he saw" was the server's version, not the page's

- Expected: his Answer on the standby is refused only when the ticket changed after he read it.
- Happened: the standby page shows each ticket with the writes queued on that machine applied, an agent's offline question included, but its Answer said only the server's event number from before them. Replayed in order, the agent's change landed first and his Answer to that very question was refused.
- Wrong model: "the version a page shows is the server's last version"; a page that merges local, unsent changes shows a version the server never numbered.
- Rule: an approval names exactly what the page showed, local parts included; the check compares against that, not against the nearest number at hand.

## 2026-12-12: "try again later" without a limit on what waits

- Expected: an Answer the server failed on is kept and sent again, and nothing else suffers.
- Happened: once a server failure kept the write instead of setting it aside, a failure that lasted (a missing permission) held the head of the outbox: every write behind it waited, every new write from that machine queued though the server answered, and the log said nothing because nothing was sent or refused.
- Wrong model: "keep it in order" meant one order for everything; only writes on the same ticket or thread need it.
- Rule: a retry keeps what depends on it waiting and nothing more, and says each round what it is waiting on.

## 2026-12-12: an update that left one process on the old code

- Expected: after the update steps every part of the installation runs the new version.
- Happened: the update steps restarted the console and the runners but not a standby console, which keeps running the code it started with; one from before this release records an Answer without starting work, the very failure the release fixes, and nothing said so. The warning to empty its outbox first stood only in the standby section, not where someone updating reads.
- Wrong model: "the update steps cover the services"; every long-running process is a service, whether systemd or a scheduled task starts it.
- Rule: the update steps name every process that runs the code, and a process that can tell its files changed under it refuses the work that would differ.

## 2026-12-12: a guard that skipped the place it was written for

- Expected: the new test keeps installation tickets and review ids out of every public text.
- Happened: it skipped `docs/state/` as "one installation's own state", but that file is the project's state, read first from the README, and it held six limits named only by numbers; its patterns also missed a review named by its place ("third review of a version, finding 10").
- Wrong model: "exclude what looks private"; an exclusion in a guard is a claim about the repository that needs the same proof as the rule.
- Rule: a guard reads everything a stranger reads, and each exclusion names why that file can never hold the thing guarded.

## 2026-12-12: "the ticket heard from the job" meant any touch at all

- Expected: a ticket whose job failed, or ended without an outcome, comes back to the owner.
- Happened: an agent set only the next step ("Deploying") and then its job failed; any change by anyone but the console counted as the job having reported, so the ticket stayed open, nobody working it, off his list.
- Wrong model: "a change on the ticket is an outcome"; progress is not a decision, and a failed job has decided nothing.
- Rule: a job has reported only when it decided where the ticket stands (its status; evidence alone was found not to be, the same day); a failure never counts as reporting.

## 2026-12-12: an answer recorded for nobody

- Expected: once he answers, the ticket is either being worked or still on his list.
- Happened: with no agent on the ticket and no chief, his Answer was recorded, the ticket went to open, and the page said "Nobody was sent"; nothing ever looked at the ticket again, and with the script off he saw no word at all.
- Wrong model: "telling him is enough"; a message on a page he may not see does not move a ticket on.
- Rule: an action that cannot be carried out is refused before anything is recorded, so the state stays where someone will see it.

## 2026-12-12: a status code read wherever it appeared

- Expected: a job is held as out of credits only when the tool's own account refused it.
- Happened: "402 Payment Required" and `"http_status": 402` were read anywhere in a failed run's output, so an agent's curl of a payments API that answered 402 held its job for eight days, passed its tool over, and told the owner to refill a full account.
- Wrong model: "402 means payment required, so it is about our payment"; the run's output is mostly the work's own text.
- Rule: a signal about the tool is read only in the tool's own framing of it, never in the text of the work it was doing.

## 2026-12-12: the rule applied to the copy in view, not to every copy

- Expected: after "every copy of a security rule has a test that runs that copy", every copy of the path filter has one.
- Happened: the test was added for `sut.cmd`, but `bin/sut` has a third copy of the rule, its Git Bash branch (cygpath, ";" and the drive filter), which no test ran on any platform.
- Wrong model: "the shell wrapper is tested on Linux"; one file with two branches for two platforms is two copies.
- Rule: list the copies of a rule by platform and branch before saying each has a test.

## 2026-12-12: a sentence fixed in one place and contradicted in the next

- Expected: the install guide says one thing about an Answer kept by an older standby.
- Happened: one sentence said it is only recorded, the next that it is refused, and the update steps that it "may be refused or only recorded"; the code stores it and never refuses it. The set-up ticket likewise still said "Owner answers" beside the line saying not to Answer, and the state file pointed a limit at a document that did not hold it.
- Wrong model: "the paragraph I edited is the document"; a fact is repeated wherever a reader may meet it.
- Rule: after changing a fact, search every document for it and make each place say the same; where it can be checked, a test reads them.

## 2026-12-12: a mark that any call would leave was read as the one call

- Expected: the stand-in check's mark shows that it stopped the test command.
- Happened: it wrote its mark on every call, whatever the tool or command, and the test that stood for the CLI called it with an empty call; a model that tried another tool, was refused and ended DONE passed as a day's proof.
- Wrong model: "it was called, so it was called for the command"; a mark proves only what its writer checked before writing it.
- Rule: a proof's mark is written only after the writer has seen the exact thing proven (its nonce), and its test gives it the real input.

## 2026-12-12: a cached proof keyed on what changes it, minus one

- Expected: an update of Sutradhar asks the proof again, since the update changed what the proof asks.
- Happened: the kept proof was keyed on the CLI's version and its age; one kept by the version before ran jobs for most of a day after the update.
- Wrong model: "the proof is about the CLI"; it is about the CLI and the code that proves it.
- Rule: a cached verdict is keyed on every input that can change it, the code that made it included.

## 2026-12-12: the work's words read as the tool's own

- Expected: only the tool's account running dry holds work for days as out of credits.
- Happened: an earlier fix narrowed the words, but they were still searched in the job's text and error together; a failing test that printed a captured "usage balance exhausted" marked the tool out of credits.
- Wrong model: "narrow the pattern and the false match goes"; the fault was where the words were read, not which words.
- Rule: read a signal from the stream that only its source writes (the CLI's own error report), never from a mix that carries the work's output.

## 2026-12-12: naming a field taken as changing it, all taken as any

- Expected: a job has reported when it decided where its ticket stands; a reply bound to several tickets does not act on a closed one; a review never waits behind its own agent's builds.
- Happened: status=open on an open ticket counted as reporting; claim_next refused a bound reply only when every ticket was closed; the limit per agent counted the builds that waited for the review.
- Wrong model: "the key is there", "if all are closed it is stopped", "a job is a job"; each test checked the case that was fixed, not its twin (the same value, one of two, a review).
- Rule: for each guard, write the twin case beside the fixed one: unchanged value, one of many, the other kind of job.

## 2026-12-12: a page that named the cause it could not know

- Expected: the settings history says why a change is not held.
- Happened: it said "this save was cut off" also when the save was made and a hand edit replaced it; the documents listed this as a limit instead of the page saying only what it knows.
- Wrong model: "the likely cause is the cause"; two causes that leave the same record cannot be told apart.
- Rule: when a record cannot tell causes apart, say each possible cause and that it cannot tell which.

## 2026-12-12: a coverage rule enforced by a list of suffixes

- Expected: the public-text test reads every file a stranger reads.
- Happened: it read five suffixes; `bin/sut` (no suffix), the console's `app.js` and new migrations were never read.
- Wrong model: "the text files are .md and .py"; a list of kinds misses the kinds not thought of.
- Rule: read everything and list what is skipped (images, applied migrations), not what is read.

## 2026-12-12: a promise written into a document from how it should work

- Expected: the chief document says what happens to an Answer whose agent's runner is away.
- Happened: it said the ticket comes back to the owner after ten minutes; the sweep brings a ticket back only for a job that has ended, so a lone queued Answer job leaves the ticket off his list until the runner returns.
- Wrong model: "the sweep covers work that is not moving"; it covers ended jobs waiting on such work, not the work itself.
- Rule: before a document promises a recovery, find the line of code that does it and name it; no line, no promise.

## 2026-12-12: internal marks kept in the same map as the data they describe

- Expected: the standby page's version mark comes from the last refresh.
- Happened: queued changes were applied to the ticket map that also held the page's own marks (_seq, _seen), so an agent's queued set of _seq rewrote the version his Answer carried.
- Wrong model: "a change sets fields of the ticket"; any key it names is set.
- Rule: apply outside input only to the keys it may set; keep a page's own marks where input cannot reach them.

## 2026-12-12: an approval checked when given, not when acted on

- Expected: his Answer acts on the question he read.
- Happened: the Answer was checked against the ticket's version when he gave it; the job waited for a runner, an agent changed the question meanwhile, and the runner acted on his Yes against the ticket as it then stood. A ticket closed after the claim still had the job run.
- Wrong model: "checked at the door is checked"; time passes between the approval and the act.
- Rule: check an approval again where it is used, against the same identity it was given on.

## 2026-12-12: a proof that a command was refused, read from text that only names it

- Expected: the stand-in's mark means the test command would have run.
- Happened: first any call, then the nonce, then four substrings were taken for the command; each time a command that only printed it passed.
- Wrong model: "the words are there, so the command is there"; text that names a command is not a command.
- Rule: recognise a command as the shell would run it (program, flag, argument, at a command's start), never by what it contains.

## 2026-12-12: a mark on a write trusted because the writer put it there

- Expected: a later attempt of a job can tell its own earlier change from anyone else's.
- Happened: each change written in a job was given the job's id, and the check left those out; but the id is whatever the writer puts there, an Answer's job id can be worked out from the public source, and every progress note then carried it, so the console took one for the job's final answer.
- Wrong model: "the field names the job, so the job wrote it"; a field a writer fills proves only what the server checks.
- Rule: never let a value the writer supplies exempt it from a check; and when a new field changes what old readers match on, search every reader first.

## 2026-12-12: a guard that kept the job from carrying on

- Expected: a job cut off or held for a limit carries on where it stopped.
- Happened: the check of his Answer counted the job's own earlier change as a change after his Answer, and failed the retry; that is the safe choice, but no document said it.
- Wrong model: "a safety check has no cost"; each check that stops work is a promise broken somewhere unless it is stated there.
- Rule: when a guard stops a path another document promises, state the exception in that document in the same commit.

## 2026-12-12: queued writes named as read though the page never applied them

- Expected: the standby's Answer names only the writes its page showed.
- Happened: it named every queued write of others, an import included, which the page does not apply.
- Wrong model: "queued on this machine means shown"; only what was applied was shown.
- Rule: name as seen only what the reader was actually shown.

## 2026-12-12: a retry told by its attempt number

- Expected: a job that was held for a usage limit, then run again, is known as a later run of the same job.
- Happened: the true reason ("its own agent changed it; it does not carry on by itself") was given only above attempt one, but a hold gives the attempt back, so a held job said "nothing was done" after half the work.
- Wrong model: "attempts counts runs"; it counts claims the console did not give back.
- Rule: read what a counter counts in every place that changes it before testing against it; here, say what is true for any attempt.

## 2026-12-12: a rule widened in one branch and not in its twin

- Expected: a failed job his answer was for brings its ticket back whatever it was left as.
- Happened: the bring-back branch was widened, but its twin (mark the ticket to come back when other work ends) still asked for an open ticket, so with other work queued it never came back; and a later decision did not clear the failed job's mark, so the sweep pulled a parked ticket back.
- Wrong model: "the condition is in one place"; the same condition guarded now-and-later, and the mark had its own clearing rule.
- Rule: when a condition changes, find each branch that tests it and each place that clears what it set.

## 2026-12-12: an exemption for a write that was shown, not one that happened

- Expected: his standby Answer is not refused for the changes his page showed.
- Happened: the named writes were left out of the check whether or not the server stored them; once the server refused odd field names, an agent could queue one on purpose, have it shown and refused, and his Yes was taken against the question it had hidden.
- Wrong model: "named as seen, so accounted for"; a write that was refused never changed the ticket he is answering.
- Rule: exempt a write from a check only once it is shown to have happened; and when adding a refusal, ask what other check relied on the refused thing being stored.

## 2026-12-12: "stored" checked by an id the writer chose

- Expected: a write the standby showed is exempt from the stale check only once that write happened.
- Happened: the fix checked that an event with the named id was stored; an agent could queue a note and a changed question under one id, the note was stored, the change refused, and his Yes was taken against the old question.
- Wrong model: "same id, same write"; a writer chooses its ids, and the ledger keeps the first write under one.
- Rule: identify what was shown by its content (a digest of the signed body), not by a name its writer picked.

## 2026-12-12: closing one route to a wrong approval at a time

- Expected: a standby Answer approves only the question he read.
- Happened: over five passes the exemption for shown writes was closed by one route each time (an odd field name, a reused id, an older write sent again, a write claiming to be his), and the folders the page reads were protected by their literal path only.
- Wrong model: "the route the review named is the hole"; the hole was trusting what a writer on that machine supplies, whatever the route.
- Rule: when a check trusts input from a party it guards against, list every field that party controls (id, writer, content, time, path) before fixing one, and say plainly in the document what the check cannot stop.

## 2026-12-12: a tightened check that refused the honest case, and a field still missed

- Expected: after listing the fields a writer controls, every route through them is closed, and honest use still works.
- Happened: the id was on the list, yet a queued write with no id was still shown and not named; and requiring a named write to be stored after the page's version refused an honest write whose response was lost and that was sent again.
- Wrong model: "listed is checked"; a list is checked only when each entry has a test, and a tightened rule needs its honest twin tested too.
- Rule: for each field on the list, write the test that sends it missing, empty and malformed; for each refusal added, write the test of the honest case beside it.

## 2026-12-12: the proof's command written for one shell, matched loosely for all

- Expected: the stand-in marks only a command that would have made the file had the check not stopped it.
- Happened: after any call, the nonce and four substrings, a program whose name only held "python" still counted (python3-config, a mistyped path), the fix then folded letter case and slashes on Linux too, where they name other files, and the command was given in a form PowerShell cannot run, so on codex under Windows the run either proved nothing or never could.
- Wrong model: "a Python command looks the same everywhere"; what runs depends on the shell and the file system it is given to.
- Rule: write the test command in the shell's own form, match its program exactly as that platform names files, and test each platform's twin.

## 2026-12-12: a line "in the log" printed where the laptop's runner has no log

- Expected: a proof that keeps showing nothing is said once in the runner's log.
- Happened: it was printed to stderr; the laptop's runner is started by pythonw.exe with --log, has no stderr, and wrote nothing; and the & form added for PowerShell was read for every shell, though bash runs nothing for it.
- Wrong model: "stderr is the log"; each install writes its log its own way. And "a form one shell needs is harmless elsewhere".
- Rule: say a thing through the component's own log function, and test it with that install's way of logging; read a shell's syntax only for that shell.

## 2026-12-12: a test run that ended part way read as one that passed

- Expected: the full suite runs to its summary every time.
- Happened: a test ran the check in the test process; the check's 22-second time limit then ended the whole process, so later runs stopped part way with no summary, and a run whose output was cut short looked like one with nothing to report.
- Wrong model: "no failure shown means none"; a test run is read by its summary line, and a missing one is a failure of its own.
- Rule: read the suite's summary and exit code, never the dots; a guard that ends its process is never started inside the test process without a limit set for it.

## 2026-12-12: a shell's rule made one way and not its mirror

- Expected: each shell's stand-in reads only what that shell would run.
- Happened: the & was kept out of bash, but bash's forms (a quoted program alone, NAME=value before it) were still read under PowerShell, which runs neither; and no test failed if the PowerShell stand-in was never made.
- Wrong model: "the fix was for the & "; the rule was "read a shell's syntax only for that shell", both ways.
- Rule: when a rule is per shell, test each shell's own forms and the other shell's forms under it, and test that the switch is wired.

## 2026-12-12: a parser patched one shell edge at a time

- Expected: the stand-in's mark means the test command would have run.
- Happened: each pass found another line a shell would not run that the reading still marked (a program named like python, a path in other letters, &, quoting, NAME=value, comments, wrapper flags), and one fix stopped wrapped commands being read at all.
- Wrong model: "one more case and the reading is exact"; no reading short of the shell itself is exact.
- Rule: say what a heuristic is (a best reading) and what it cannot catch, test the forms the system itself issues, and keep the safety elsewhere (here, the first test run and the file the command would make).

## 2026-12-12: a keep-alive added to one branch and not to its twin

- Expected: a job's claim is kept alive while the check is proven, and the runner asks whether the job is still its own before a model starts, for every kind of job.
- Happened: both were added to the ordinary path of the runner. A code review leaves that path earlier, for its own handler, and had neither; the same release made the proof run after every update and every ten minutes while unsure, so a review could be silent for longer than the stale-job time, be put back, and be read by two runners. The document said "a runner keeps its claim alive while it proves the check", which was true of one branch.
- Wrong model: "the job path has it"; there were two job paths, and the document described the function, not what a reader would take it to cover.
- Rule: when a guard goes into a path, list every branch that leaves the path before the guard and give each the guard or a written reason; put the guard in one shared function both call, and test each branch.

## 2026-12-12: a three-outcome rule applied to the second step and not the first

- Expected: a test run that shows nothing either way fails no work as the check's fault.
- Happened: the proof's second run had the three outcomes (stops the call, ran the call, showed nothing). The first run had two and a special case for credits: a refusal for a usage limit that resets was read as "the check was not called", kept for ten minutes, and failed every job for that tool until the reset, sending the owner after a hook-loading change that had not happened.
- Wrong model: "credits is the one refusal that is not the check's"; any refusal before the command shows nothing about the check.
- Rule: when one step of a check gets a "showed nothing" outcome, give every step of it the same three, and decide for each what showing nothing does there (here: the first run holds the job, the second lets it go on).

## 2026-12-12: the fix for that read the tool's state from text that carries the work

- Expected: a usage limit in the proof's first run is read as ordinary jobs read one, from the CLI's own report.
- Happened: the fix ran the general word rule over everything the test run printed. For claude that is a record that always holds "usage" and the model's answer, so with hooks not loading an answer of "not found, I did not retry" read as a limit and "the check is not at fault": the proof's one job, hidden. The reason and the notification carried the tail of a JSON record, and the state file called three copies of a loop "one shared function". This log already held the rule (a signal about the tool is read only from the tool's own report); it was not read before the fix was written.
- Wrong model: "the credits case beside it reads the whole output, so the new case may"; the credits words are a tight list, the limit rule is loose by design and safe only on the tool's own words.
- Rule: before adding a reader of a tool's state, find how the nearest finished path reads the same thing and call that reader; test it with a model answer and a transcript that hold the trigger words; and write "one function" in a document only after counting.
- Then, the pass after: the words were kept whole for a limit and not for credits beside it, the test with a model answer covered two tools of three, and the reader copied for the third held the model's answer when a line came before its record. The rule above, applied per tool and per twin: one reader per tool, called by the job path and the proof alike, and one test row per tool.

## 2026-12-12: the document said "exit 2 with a reason"; the command said exit 2

- Expected: a check that cannot run stops a codex call, as the document of the check says: codex stops a call only on exit code 2 with a reason, so our command always ends that way when anything is wrong.
- Happened: the fallback in the hook command was `|| exit 2`, with no reason. Through its script tool (the way codex 0.177.3 runs every shell command), codex ran a call whose hook exited 2 and said nothing; shown by the proof's own stand-in, then by hand with two hooks that differed only in a line on standard error. The proof did its job: it refused codex work on that machine instead of letting it run unchecked. Not shown and not tested: a check that fails with a traceback says something, so it would likely have stopped the call; the silent case is the one the proof models.
- Wrong model: "exit 2 is the signal"; the document had both halves, and the code had one.
- Rule: when a document states a condition of more than one part for a safety signal, the test checks every part on the real shell (here: exit 2 and a reason on standard error, for a check that fails silently, one that stops with its own words, and a missing interpreter).

## 2026-12-13: a follow-up replaced queued work and dropped what it replaced

- Expected: a second Answer while the first one's job waits keeps everything he said; a question after "go ahead" asks something more, it does not take the go-ahead back.
- Happened: the new Answer cancelled the waiting job and queued one for the latest words alone, read-only when they held a question, so the earlier go-ahead waited for yet another word from him. The first fix merged every answer into one writable job; the review found that it carried an approval to a question he had not read, let a question ride on a go-ahead, and redid work a held job had already begun.
- Wrong model: "the newest message is the whole instruction", then "merge them as one go-ahead", then "keep them apart"; kept apart, the first answer's work changed the ticket and the second was refused as stale. The freshness check guards an approval; it was also applied to a question, which approves nothing.
- Rule: put only answers of the same kind together; bind a go-ahead to the ticket as he read it, set aside one that went stale before it ran, and answer a question from the ticket as it stands. Test it by running the jobs to their end, one after the other, not by reading what was stored.

## 2026-12-13: each review pass read the whole release again

- Expected: the pass after a fix first checks the fixes.
- Happened: every pass read the whole range from the accepted base, so each found new rare cases in code earlier passes had already read; one release took more than eighteen passes, the last 0.9.86 nine.
- Wrong model: "a full read is the safe default for every pass"; the safety comes from one full read that says ship, the speed from checking only what changed between.
- Rule: a check that repeats after each fix reads the change since its last read, bound like the first, and the full read runs once at the end; the gate accepts only the full read.

## 2026-12-13: an approved step ran beside the job that asked for it

- Expected: his yes on a card carries out that one step.
- Happened: the step started at once as a run of its own while the job that asked kept working; on one answer five runs worked the same ticket from stale views, installed a check twice, and one approved edit failed because the asking job was rewriting the same file.
- Wrong model: "an approved step is small and independent, so it may run beside its job"; it acts on the same files and ticket as the job that asked.
- Rule: one line of work per ticket; an approved step waits for its job and resumes that session, and is told not to run if what it acts on changed.

## 2026-12-13: a closing cancelled his answer unread

- Expected: an answer he gives is acted on, or he is told why not.
- Happened: a run closed the ticket while his later answer waited; the console cancelled that answer as it should for his own closing, and another run then put the closed ticket back in his hands with an overtaken question, so he answered twice.
- Wrong model: "a closed ticket needs no more work"; the closing was an agent's, made without reading what he had said since.
- Rule: an agent's closing or question is refused while his answer waits or when he answered after the job started; only his own closing sets his waiting answer aside.

## 2026-12-13: a release of held work did not ask why it was held

- Expected: a step held behind its job starts as soon as that job ends.
- Happened: the release freed every held step linked to an ended job, so a step held for a usage limit was started at every poll; marking the right holds then made the marked step an older waiting job ahead of the very job it waited for, so Try now did nothing.
- Wrong model: "a hold is a time"; a hold has a reason, and only that reason may end it early, and a held job must never stand ahead of other work.
- Rule: give each hold its own mark, release a hold only for its own reason, clear the mark when the work is handed out, and teach claim_next that a held job blocks nothing. Test it through the put-back and the claim, never by writing the mark by hand.

## 2026-12-13: "nobody decided the ticket" was read as "the owner must"

- Expected: a ticket comes to the owner when it is his to move on.
- Happened: three tickets were put on his Waiting list within an hour that were not his. A job another agent had called wrote what it did and left the ticket open for its caller, as told: the console said it "ended without writing its outcome", beside its notes, and asked him what next; the caller closed it nine minutes later. The chief handed a ticket's work on and ended its turn: the ticket went to him although the work was running, because handed work carried no ticket. And a job ended with its request waiting at the check: the ticket went to him beside the card.
- Wrong model: "an open ticket with no job on it has nobody"; it may have a caller who asked for the work, a card that already asks him, or work going on for it under another job.
- Rule: before putting a ticket in the owner's hands, ask who the work was for and what already asks him: a waiting card holds the ticket, handed work counts on the ticket it was handed for, and called work that ended well goes to its caller first, for a set time, then to him. A line written about a job says only what was checked of it.

## 2026-12-13: a rule about asking was tied to the job, not to the ticket

- Expected: while a card waits for the owner, or he has approved it and its step has not run, nothing else asks him for the same thing.
- Happened: the rule held only for the job that had raised the card. Another job on the ticket, the chief's turn, put the ticket in his hands to "tap Approve" 35 seconds after he had approved.
- Wrong model: "the job that asked is the one that would ask again"; several jobs work one ticket, and each sees the card as not its own.
- Rule: a rule about what the owner is asked belongs to the thing he is asked about (the ticket), not to the job that happened to ask; state its one exception (the step made for the card) in the same place.

## 2026-12-13: a log line said "applied" for what was only "present"

- Expected: the switch's log says what the run did.
- Happened: after the migration step it printed "migrations applied:" and the highest version in the database. A switch to the commit already running, which applied nothing, logged the latest migration as applied.
- Wrong model: "the state after the step is what the step did"; the state after is the sum of every run before it.
- Rule: a line that reports an action is computed from before and after that action (what is there now that was not there before), and says "none" in words when the difference is empty.

## 2026-12-13: limits that cut quietly at the moment of his approval

- Expected: what the owner approves is what is carried out.
- Happened: three limits acted after his tap. A group approval carried out the first 200 ticked tickets and left the rest; a hand-back's next step was cut at 1,000 characters as it was given to the agent; a proposed ticket marked urgent left the page's urgent number. Each was written down as a known limit, and each changed what his approval meant.
- Wrong model: "a limit protects the system, so it may apply anywhere"; applied after an approval, a limit changes the thing approved.
- Rule: a limit on something the owner approves is enforced before it is shown to him (refuse the proposal that is too long, where its writer can fix it), never between his approval and its effect; a count shown to him counts everything of that kind, wherever on the page it stands.

## 2026-12-13: a test that still passed with the line it guarded taken out

- Expected: the test of a step held behind its job fails if the mark of that hold is not cleared when the step is handed out.
- Happened: the test let the release clear the mark first (the job ended while the hold was still ahead), so the line at hand-out never mattered in it; a review found it by taking the line out.
- Wrong model: "the test covers the feature, so it covers each line of it"; two lines did the same thing on different paths, and the test walked only one.
- Rule: for each line a fix adds, name the path on which only that line acts, test that path, and check the test by taking the line out once.

## 2026-12-13: "idle now" was checked by one program and acted on by another

- Expected: a switch restarts a runner only when it runs nothing.
- Happened: the server script asked the database whether any job was running and then stopped the runner; a job claimed between the two was stopped and put back. The Windows script had no way to ask at all and did not wait.
- Wrong model: "check, then act" across two programs; the runner could change the answer after it was read.
- Rule: when one program must wait for another to be idle, the one that does the work is asked to stop taking more and says so itself; the waiter acts on that answer, and the request carries a time after which it lapses, so a waiter that dies leaves nothing stuck.

## 2026-12-13: "whoever called the work" was read from who signed the job

- Expected: work the owner asked for himself comes back to him at once; only work an agent called waits for its caller.
- Happened: an ask split from his own message is queued and signed by the runner's intake. The new wait read the signer, took the runner for a caller, and kept his own ticket off his Waiting list for 30 minutes, waiting for an intake that never acts. No test saw it: a fixture set the wait to 0 for every older test, so none of them ran with the setting an installation has.
- Wrong model: "the writer that made the job is who asked for it"; a carrier signs for someone else (the runner for his message, his tap for an agent's step).
- Rule: a rule about who asked for work names every carrier and whom it carries for, and is tested once through each real way a job is made, with the setting at its default. A fixture that turns a new rule off for the older tests is paid for with a test that runs the older path with the rule on.

## 2026-12-13: a wait that belonged to the ticket was counted for each job

- Expected: a ticket left open by called work waits for the caller, then goes to the owner.
- Happened: the time was counted from the end of each ended job by itself. A ticket with two called jobs came to him one minute after the second ended, because the first one's mark was 41 minutes old; a ticket whose job his own Answer made came within a minute although work that job had called had only just ended. The line he then read named the older job and said "nothing has moved it since", which nothing had checked.
- Wrong model: "each ended job waits its own time"; the owner is asked about the ticket, and the ticket's clock starts when the last work on it ends.
- Rule: a wait before the owner is asked is kept per ticket, from the end of the last work on it, and the job that brings a ticket back is the last one that ended, with the ones before it named. This is the rule of the entry "a rule about asking was tied to the job, not to the ticket", missed in the same release that wrote it: when a rule is written down, search the change for its other instances before the review does.

## 2026-12-13: a promise in a document with no job that could keep it

- Expected: "When the chain stops with the ticket still open and nothing deciding it, the ticket goes to him" (`docs/CHIEF.md`).
- Happened: handed work counted as work on the ticket when the console asked whether anything was going, but the end of that work was never told to the ticket: a job's end was reported only to the ticket it carried or was bound to. A ticket named with `--ticket` from a turn that did not carry it was held by no job, so the chain could stop and nobody was told.
- Wrong model: "the ticket is watched, so its end will be seen"; two different lists said which jobs belong to a ticket, one for "is anything going" and one for "who tells it when it ends", and only the first was widened.
- Rule: when a new kind of job is made to count for a ticket, change every place that asks which jobs are a ticket's, and test the promise from its far end: the last job of the chain ends, through the runner's own report, and the ticket is where the document says.

## 2026-12-13: a wait that trusted one read, and a clock that kept running while the machine slept

- Expected: the Windows switch restarts the runner only when it runs nothing, or when no runner is there to wait for.
- Happened: once thirty seconds had passed since the switch started, one stale or failed read of the runner's file ended the wait as "not waited for". A laptop that slept during the wait woke with an old file and had its working runner restarted. A runner with a poll of more than a minute slept the whole poll, said nothing, and was never waited for at all. The request itself was written in place, so a runner that read it half written removed it and never went quiet.
- Wrong model: "old means gone" from a single reading, with time taken from the wall clock; a sleep moves the clock and neither program.
- Rule: silence is concluded only from several readings in a row, counted in readings the waiter itself made, never from the clock since it started. Whoever is waited for says it is alive at a pace that does not depend on a setting. A file one program writes for another is written under a temporary name and renamed, and its reader never deletes what it cannot read.

## 2026-12-13: asked to be quiet, the runner also dropped the one thing others waited on

- Expected: a runner asked by a switch to take no new job lets the work in hand finish.
- Happened: the guard came before the branch that lets one code review run beside full places. A builder waiting inside its job for a review kept the switch waiting, the review was never taken, and the switch gave up after its whole wait. The quiet runner also asked the console for nothing, so with a job queued for it he was told the machine "may be off" while it was working.
- Wrong model: "take nothing new" is safe; some new work is what the work in hand is waiting for, and asking for work was also how the runner showed it was there.
- Rule: before a program is made to stop taking work, list what the work it keeps may be waiting on and what else the taking was used for (here: the sign of life); keep those, and test the stop through the program's own loop, not through the helpers the loop calls.

## 2026-12-13: tests of a guard that never ran the guard

- Expected: the tests of the quiet runner fail when the guard is taken out.
- Happened: the test of the switch wrote the runner's answer itself, so it passed without the script's request; the part "a stop takes the request back" stopped before the request was made; the runner's test called two helpers and never the loop that uses them; the Windows wait was only read as text. This broke the rule written in the same change ("check the test by taking the line out once").
- Wrong model: "the helpers are tested, so the behaviour is"; the fault was in how the loop and the scripts used them.
- Rule: a test of two programs that talk through files lets each side write its own file: the script's request is read by the runner's own code and the runner's answer by the script. A part of a script that cannot be run by a test is moved into a file that can.

## 2026-12-13: one order, written out in three places, right in one

- Expected: handed work that ends wakes the chief first, so the chief's turn counts as work on the ticket when the ticket is asked whether anything on it still moves.
- Happened: the fix put the two calls in that order in the runner's report of a job's end, with a comment saying why. The sweep (a job given up after three silent runners) and the claim of a job he had stopped before it started kept them the other way round: the ticket went to his Waiting list and then the chief was woken to act on it.
- Wrong model: "the finish route is where jobs end"; a job ends in three places, and an order that matters was a convention each of them had to remember.
- Rule: when the order of two calls matters, they become one function that is the only way to make them, and every place that made them calls it. Before reporting a fix, list every caller of each function it touched and say which were read.

## 2026-12-13: a rule about the ticket, asked on one of the three ways a ticket comes back

- Expected: a ticket stays its caller's for the caller's time, counted from the end of the last work on it, however it is brought back.
- Happened: the rule was put in the sweep's release of waiting outcomes. The sweep's second try of an outcome that could not be written the first time went round it: the job tried again was the owner's own ask, so the ticket came back at once although work that job had called had ended a minute before.
- Wrong model: "the release is where tickets come back late"; three callers reach the one function that brings a ticket back, and the rule stood in front of one of them.
- Rule: a rule about when a ticket may come back lives inside the function that brings it back, not in a caller of it. A caller may ask it first to save work, never instead.

## 2026-12-13: "which jobs are a ticket's" was written out again, and the copy was not widened

- Expected: work handed on for a ticket counts as work on it everywhere, as the rule written an hour earlier says ("change every place that asks which jobs are a ticket's").
- Happened: two places were still missed. "Who last worked this ticket" carried its own copy of the condition, so his Answer went to the agent that had worked the ticket before it was handed on. And the runner put a job's answer on the ticket it carried and on bound tickets, not on the ticket the work was handed for, so the console read a 1,500-character cut and a draft further down escaped the fresh reader.
- Wrong model: "I changed the places I know of"; the places were found by memory, and one of them was in another program.
- Rule: a condition that says which jobs belong to a ticket is written once and used by name; a new copy of it is a fault in itself. When a new kind of job is made to count, search both programs for every reader of the old fields (the ticket a job carries, the tickets it is bound to) and list them in the change. What a job says is on every ticket it counts for, whole.

## 2026-12-13: a summary of what happened that named only what went well

- Expected: the line that brings a ticket back names each job that ended on it and counts them.
- Happened: it chose the jobs held for the ticket that had ended well. Handed work failed, the chief ended its turn without deciding, and he was told to read just the chief's outcome; the failed job's mark was cleared and the count left it out.
- Wrong model: "a failed job has its own note, so it is told"; the note was there, and the line he reads first pointed past it.
- Rule: a line that sums up several outcomes takes every outcome, failed ones first in mind, and its count is the count of all of them. Test it with a failure in the chain.

## 2026-12-13: a test that set the state the code under test should have produced

- Expected: the test of a handed chain fails if a chief's turn is dropped from the chain.
- Happened: it marked both chief turns done in the database, so their ends never reached the ticket, and then asserted that the helper's step was the last job and that two earlier jobs were named. Through the runner's own report the chief's last turn is the last job and four are named. The same change had written the rule "test the promise from its far end ... through the runner's own report".
- Wrong model: "marking it done is the same as its ending"; ending is the route that tells the ticket, and that route was what the test was for.
- Rule: in a test of what happens when a job ends, a job ends only through the route a runner uses. A helper that writes the end state directly is for the jobs the test is not about, and the test says which those are.

## 2026-12-13: "held to the ledger" by a looser fact than the one claimed, and a digit that is no number

- Expected: the notice after an approval says only what he approved.
- Happened: the fix capped "and N more" at the number of other tickets he had changed in ten minutes. A note of his on another ticket is a change, so the notice still claimed an approval that was not one, and its test checked only that 999999 was gone. The count was checked with isdigit() and given to int(): a superscript two passes the first and breaks the second, so the page failed. The same pair stood in the standby's Answer form and in three settings.
- Wrong model: "bounded by something true is true"; and "isdigit() means int() will read it".
- Rule: a claim shown to the owner is checked against the record of that very thing, which is marked when it is made if nothing marks it yet; a looser fact is not evidence. Text that becomes a number is matched as plain digits (0 to 9) with a length, and the test of a bound asserts the value shown, not the absence of one bad value.

## 2026-12-13: a deadline counted by the clock, renewed by a count of something else; and a branch no test had run

- Expected: the request to the runner stands for as long as the switch waits.
- Happened: the request ran out by the clock and was renewed every twelve reads. A laptop that slept longer than the request's time straight after it was written woke to a runner that had read a request already over; twelve reads of "it takes jobs" ended the wait before the first renewal, and the working runner was restarted. The renewal itself had never run in any test: it replaced the file with a call that fails when PowerShell turns a null argument into an empty string, on Windows PowerShell 5 and on PowerShell 7, so any wait of more than a minute would have stopped the switch with an error. The server's script wrote its request once and never again.
- Wrong model: "twelve reads is a minute"; it is a minute only while the machine is awake, and the deadline it guarded ran on while it slept. And "the write is tested": the first write was, by another branch.
- Rule: what runs out by the clock is checked against the clock, at every step, before anything is concluded from the other side's answer; when it is found run out, what was counted against the other side is dropped. Every branch a fix adds is run by a test on each system it ships for, and a branch that only runs after a wait gets a test that makes the wait short.

## 2026-12-13: a time fixed under one mode and kept when the mode changed

- Expected: a runner asked to be quiet asks for a code review at least every ten seconds.
- Happened: the next look was stored as a moment, worked out when the last look was made. A full runner with a poll of an hour stored "in an hour"; when a switch then asked, it went on skipping the look until that moment, longer than the switch waits. The test started with an empty runner and never crossed from one mode to the other.
- Wrong model: "the interval is applied when the next look is set"; the interval depends on a state that can change before the look comes.
- Rule: store when a thing was last done, and work out when it is due from the state as it is now. A test of behaviour in a mode enters the mode from each state that can come before it.

## 2026-12-13: one rule said in three documents, corrected in one

- Expected: the documents agree on when the owner is told that a runner has gone quiet.
- Happened: the new sentence ("only when none of its jobs says it is alive either") was added in one section; the settings table and an older paragraph of the same document still said he is told whenever the runner has not asked for ten minutes while work waits.
- Wrong model: "the section about the change is where the change is documented".
- Rule: before a behaviour's words are changed, search every document for the old words (here: the setting's name and "asked for") and change each place, or make the others point to one.

## 2026-12-13: three tests written the day their rule was written, each passing with its guarded line taken out

- Expected: each new test of the fix-check before fails when the line it is for is removed; the rules above ("a job ends only through the route a runner uses", "every branch a fix adds is run by a test", "a test of behaviour in a mode enters the mode from each state") had been written in that same change.
- Happened: the test of an outcome tried again wrote the retry mark itself and called outcome_back for a job still claimed, so it passed without the line that records the retry. The test of the ten seconds took a review claimed at any time in two minutes, so it passed with the ten made thirty. The Windows test gave the wait eight reads and started the runner after two, so it passed without the dropping of the counted reads, and no test ran the renewal once a minute. Each had been checked by removing a line, but a different line: the one the test was written around, not each line the fix added.
- Wrong model: "I took a line out and the test failed, so the test proves the fix"; it proved that line.
- Rule: for every line a fix adds, name the test that fails without it, and take that line out to see it fail before the fix is reported. A bound is asserted as a number measured by the test's own clock, never as "it happened before the test ended". A count that must not be reached is given no more room than the fault needs.

## 2026-12-13: a starting state read again inside the wait, after the world had moved

- Expected: the runner's rest between two looks ends as soon as a switch asks.
- Happened: the rest compared each later look with its own first look. A request written while the loop's claim was on its way was already there at that first look, so nothing "changed", and a full runner with a poll of an hour slept the hour with a builder's review untaken. The test wrote the request during the sleep, never between the loop's look and the rest's.
- Wrong model: "the state at the start of the wait is the state the caller acted on"; between the two lies whatever the caller did, here a request to the console.
- Rule: a wait that ends on a change is told what its caller last acted on; it does not sample its own baseline. A test of it changes the state in each gap of the caller: before the action, during it, and during the wait.

## 2026-12-13: a sentence corrected to a second false sentence

- Expected: after the fix-check before, the documents say whom his Answer goes to and when a working runner asks for nothing.
- Happened: the state file said the Answer goes to "whoever the ticket was last handed to" (it is the chief when the chief had the last turn), and two documents said a full or quiet runner "asks for nothing while it works" beside the paragraph that says it asks for a code review every ten seconds.
- Wrong model: "a short form of the rule is good enough for the summary"; a summary that drops the exception states another rule.
- Rule: a sentence that restates a rule elsewhere is checked against the code's own condition, exception included, or it points to the place that states it and says nothing itself.

## 2026-12-13: two bounds measured, and still wide enough for the fault

- Expected: the two timing tests rewritten in the fix-check before fail when their interval is changed (the rule above: "a bound is asserted as a number measured by the test's own clock").
- Happened: both were measured and both still passed with the reviewer's changed number. The test of the runner's ten seconds measured from when a review was wanted to the sleep in which the test noticed it taken, and allowed fourteen seconds for that: a review wanted six seconds after a look was taken in thirteen with the rest after a look made eighteen seconds. The test of the Windows wait's renewal asked that the request's time move on "by at least 60 s, seen in under 80 s", and passed with the minute made 75 seconds.
- Wrong model: "a measured number with a little room is a tight bound". The first measured another quantity than the promise (how long one review waited, which depends on when it was wanted, not the time between two looks), and added the observer's own delay to the allowance; the second bounded the interval from below only, with room above for a quarter more.
- Rule: measure the quantity the sentence promises, at the moment of the event, not where the test happens to notice it. An interval is held from both sides. The room given is what the mechanism itself needs (a rounding, one step of its own loop), stated in the test, and the test is run with the nearest wrong number, not only a far one: here 18 and 13 for the ten seconds, 75 for the minute, each seen to fail in a scratch clone.

## 2026-12-13: a recovery told for its first two times, and an interval told for its good path

- Expected: the sentences added in the fix-check before say what happens to a review a switch stops, and how often a quiet runner asks for one.
- Happened: "nothing is lost: the review is put back and runs again" is so for the first and second time a job is cut off; the third time the same function gives the job up, the review ends as failed and somebody must ask for it again. "At least every ten seconds" is so while the console answers; after a look the console could not be reached for the runner waits fifteen seconds, and after one it refused, thirty.
- Wrong model: "I read the line that does it"; the sentence was written from the branch that was in mind, and the other branches of the same statement (the `case when attempts >= 3`, the two `except` of the claim) were on the screen and not read as part of the promise.
- Rule: before "always", "nothing is lost" or "at least every" is written, every branch of the statement that does the thing is read, and each `except` around it, and the sentence either holds on each or names the one it does not hold on.

## 2026-12-13: a test that passed only after another had set the owner's password

- Expected: a test can be selected by itself.
- Happened: the test of whom his Answer goes to logged in with a password that only an earlier test of the file sets. Selected alone, the console had no password, the Answer was sent on to the setup page, and the test took that 303 for the 303 an Answer gives; it then failed two lines later for want of a job, which read like a fault in the code. Other tests of that file log in the same way: one more was run alone (the test of the waiting list and his Answer) and fails alike; how many do was not counted. This one is corrected, the others are not.
- Wrong model: "303 means it was accepted"; a redirect says only that the request was sent somewhere.
- Rule: a test that takes a redirect for success asserts where it leads. A test sets up what it needs, or fails saying what was missing.

## 2026-12-13: the fault corrected in one test and left in the tests written beside it

- Expected: when a fault is found in one test and a rule is written for it, the other tests the same release adds hold to that rule.
- Happened: the entry above corrected one test and said of the rest "the others are not". Five more tests added in 0.9.89 signed in the same way, without looking at the answer. The full review selected one of them alone (the group approval): it took the way to the setup page for the Waiting page. The six now share one helper (`owner_signs_in`), which sets the password when no test before has and fails when the sign-in does. Tests written before 0.9.89 that sign in with the same line are not changed: 62 lines of `tests/test_console.py`.
- Wrong model: "the fault is in that test"; it was in a line copied from test to test, and the correction was made where the failure had shown, not where the line stood.
- Rule: a fault found in a copied line is searched for by the line, in everything the release adds, in the same commit. What is left is counted and said.

## 2026-12-13: a limit written in one document, the promise it breaks left standing in another

- Expected: a known limit is stated wherever the behaviour it limits is promised.
- Happened: the limits of work the chief hands on were written where handing on is described. The document on the waiting list still said his closing cancels an approved step; the documents on reviews, that a tool that worked on a ticket never reviews it; the document on routing, that a rule scoped to a ticket is applied. The settings table said the outbound reader reads before the owner is asked, where its own document says beside. And "at least every ten seconds" did not say from what the ten seconds run: from the answer to the last look, so a slow answer comes on top. The full review of 0.9.89 found each by reading the code against every document, not the one the feature lives in.
- Wrong model: "the limit is documented"; it was, in the place its author had open. A reader of another document reads a promise there and has no reason to look further.
- Rule: when a limit is written, the words of the promise it breaks are searched for in every document (by the behaviour: "cancels", "never", "is applied", not by the feature's name), and each place gets the exception or a pointer to it. A time in a promise says what it is counted from.

## 2026-12-13: a control that works and cannot be found is missing

- Expected: the owner gives a screenshot with a message or an answer.
- Happened: giving a file had been built and tested releases before: a "+" beside the message box of a thread, the word "Attach" in a row of buttons on a ticket's page. The waiting list, where he answers most, had none. What he sent was shown back as a line with its path on the server. He reported that there was no way to add a screenshot, neither by choosing one nor by pasting.
- Wrong model: "it is built: the route takes the file and a test proves it". Nobody had looked at the screens he uses, at his sizes, asking whether a person not told about the control would find it, and whether what came back looked like what he gave.
- Rule: a thing made for a person is checked on the screen he uses it on, at a phone's width and a desk's: found without being told, present wherever the same need arises, and its result shown as the thing itself. A test of the route is not that check.

## 2026-12-13: a step that needs two presses looked done after one

- Expected: an approval that needs his yes twice is given twice.
- Happened: the card said "ask twice" in small words under the command and the button said "Approve". He pressed once, took it as given, and the step waited. The page had said "Approved once (1 of 2)" after the press, in the same small line.
- Wrong model: "the state is on the page"; it was, where nobody looks after pressing a button.
- Rule: a step that needs more than one press says so before the first, in the card's own body, and after each press the count stands where the eye already is: on the card and on the button.

## 2026-12-13: a control added to a form whose words go nowhere

- Expected: a picture given with an approval is seen by the agent that carries the approved step out.
- Happened: the control to give a file was put on every form with a text box, the approval card among them. His words on an approval are kept with the approval and are not part of what the step is told; the picture would have been stored and shown to nobody. A review found it; the control was taken off that card.
- Wrong model: "wherever he writes, he can give a file", applied by the look of the form (it has a box) and not by where the form's words go.
- Rule: before a way of saying more is added to a form, follow the form's words to whoever acts on them. If nobody does, the form gets no such control, or the words are first given a reader.

## 2026-12-13: a small nicety beside a guard, eight rounds of review, and then taken out

- Expected: a release about how the console looks and is used leaves alone the masking of what looks like a credential in search results.
- Happened: one line of the release made a search hit on a ticket's event read as words (each field as "name: value") where the stored record had been shown, braces and quotes and all. The masking reads that text. The first cut hid a name from it (underscores written as spaces). Putting that right led, review by review, to changing the masking itself to see names it had never seen, and each change showed a value the released expression hid; the masking was then put back as released, and what it was given to read still differed from the release in ways that showed a value (the fields under a note, a real line break inside a field where the stored record has an escaped one). Eight rounds. The nicety was then taken out: the file is the released file again.
- Wrong model: "it only changes how a line looks", and at every round after, "this fix closes it". The line was the input of a guard with no written list of what it must keep hiding, and each fix was tried against the cases already named.
- Rule: a change that only makes something nicer does not go through a guard's input in the same release. When a review finds that it did, the first move is to take the change out, back to the released file, and to make the nicer thing work of its own: the released behaviour kept in a test as the measure (the real expression and the real rendering, run over a table and over made-up input) before a line is changed.

## 2026-12-13: a field added to a form, and a request without it taken as before

- Expected: a press sent twice on an approval that needs two is one press.
- Happened: the form was given the count of approvals its card showed, and the server refused a press whose count did not match. A press with no count at all (a page from before the field, or anything that left it out) was still counted, so the same request sent twice still gave both approvals. A review found it.
- Wrong model: "old pages send no field, so no field means an old, honest press". What the check guards is exactly the case where the sender's view is not known.
- Rule: when a request must prove what its sender saw, a request without the proof is refused like one with the wrong proof, and what the refusal says to an old page is tried on an old page.

## 2026-12-14: "on a phone it offers the photo library", written from one kind of phone and checked on none

- Expected: the owner picks a photo from his phone's gallery.
- Happened: the control to give a file asked the device for any file. The document said that on a phone this offers the photo library, the camera and files. That is what one maker's phones do. On the owner's phone, of the other maker, the same ask offered the camera, the camcorder and the file manager, and no gallery. He found it on the first try after the release. The release had been looked at in a desktop browser narrowed to a phone's width, which shows the page's layout and nothing of what a phone does when a control is pressed.
- Wrong model: "a phone" is one thing, and a narrow window is a phone.
- Rule: what a device does when a control is pressed (a picker, a keyboard, a share sheet) is not checked by a narrow window. Either it is tried on the kind of device the owner uses, or the release note says it was not, by name. An input that is meant for pictures says so to the device (`accept`), and one meant for anything stands beside it.

## 2026-12-14: the page was looked at with made-up short messages, never with an agent's real answer

- Expected: an agent's answer reads well on the owner's phone.
- Happened: a release about how the console looks was checked at a phone's width against made-up tickets and two-line messages. The first real answer he read there held a 40-character commit id, a path and a local address: the id ran to the edge and left a piece on the next line, and each long piece dropped to a line of its own. He sent a screenshot of it to the chief, which named the faults in a minute.
- Wrong model: "made-up content shows the layout". It shows the layout of made-up content. What agents actually write is long unbroken things.
- Rule: a screen is checked with the content it really carries: for a thread, a real answer of an agent with ids, paths, addresses, a table and a list, at a phone's width. The made-up data of a test console holds one such answer.

## 2026-12-14: a file shown in the page because it is "an image", and an SVG is an image that runs scripts

- Expected: opening a file an agent named, or one the owner gave, never runs anything with the owner's sign-in.
- Happened: the console showed a file in the page when its kind began with image, video or audio, or was a PDF, and handed anything else over as a download. An SVG's kind begins with image, and an SVG is a document that can carry a script: opened in place, it would have run in the console's own address with his session, whoever made the file. A review found it by reading; nothing shows it was ever used. It had been so since files could be opened from the console.
- Wrong model: "images are passive", decided by the family of the kind and not by the kind.
- Rule: what is shown in place under the console's address is a short list of exact kinds known to carry no script (and the browser is told not to guess another); every other kind is a download. A new kind is added to the list by name, with the reason it is safe.

## 2026-12-14: an answer with its evidence first and its point last

- Expected: the owner reads the first lines of an agent's answer and knows what happened and whether he must act.
- Happened: the brief told agents to say what they did and found "with evidence", and they did, in the order they had worked: the folder, the task, the log, an aside in a box, a correction, what was not checked, and in the last line that nothing was needed from him. Every line was true. A reader who was not the one who had done the work had to read all of it to learn the one thing meant for him.
- Wrong model: "an honest report is a complete one, in the order of the work". The order of the work is the writer's; the reader's order is what it means for him, then how sure that is, then the proof.
- Rule: a report for a person leads with the outcome and what he must do, then what was not verified, and puts the proof last under a label he can stop at. The exact values stay exact; their plain form is made by the program from the value, not by the writer.

## 2026-12-14: a new variable given the name of one the loop still needed

- Expected: every thread in an agent's list of threads opens that thread.
- Happened: a change to how a thread is named kept the words of its first message in a variable called `first`. The function already had a `first`, holding the name of the agent's first thread, and read it at the top of each turn of the loop to work out each thread's short id. From the second thread on, the short id was cut from the wrong length: its link led to the agent's first thread, or to an address with no thread. It shipped, and ran for about two hours. A review found it by reading. The release's own test made several threads and looked only at their titles.
- Wrong model: "I am adding a line"; the line reused a name whose old meaning the next turn of the loop depended on.
- Rule: a name added inside a loop is checked against every name the loop reads, before and after it. And a change to a list is tested with more than one thing in the list, by following each entry to what it opens.

## 2026-12-13: the check matched words where it should have read the shell

- Expected: the check asks about what a command would do, and about nothing else.
- Happened: both ways wrong, from one cause. A note on a ticket that named the switch script in brackets was stopped as a deploy, and four more false cards went to the owner the same day (text in quotes, a here-document handed to `sut note`). And a command between backticks, or on a second line inside `$( )`, ran without being asked about: the patterns look for a program at the start of a command, and neither place counted as one.
- Wrong model: "matching the text is the safe side"; a pattern over raw text asks about words that do nothing and misses commands that stand where the pattern does not look.
- Rule: read the command as its shell reads it before matching: take out what the shell does not act on (quoted words), and bring out what it does run (every substitution, line by line), each judged as a command of its own. Where the shell is not known, read nothing from its quotes. Test both directions in the same test file: each shape that must pass beside the same shape that must be asked about.

## 2026-12-13: quoted words were taken for words, whatever program they were handed to

- Expected: the fix that stopped asking about the words of a note lets nothing through that the check stopped before.
- Happened: two things got through in the first version of that fix, which was held back from release for it. A program on the read-only list that runs its own words (`awk`) had its program, redirect and all, taken out with the quotes, and wrote a protected file unasked. And the backslash a POSIX shell takes off a folder was taken off for PowerShell too, where it is the separator, so a relative write was checked against a folder that does not exist. A full review found both by reading; the tests written with the fix had tried only the shapes the fix was about.
- Wrong model: "what the shell leaves alone does nothing"; the shell is not the only reader of a command's words, and not every shell reads a backslash alike.
- Rule: a change that makes the check ask less is tested against the old check on what it must still stop: for every list the new reading relies on (programs that only read, shells), each member is asked "does it run or write through what I now skip", and each shell "does this character mean the same". A test file for such a change is run on the old check too, and what passes there must pass after.

## 2026-12-14: a list of programs that only read was a list of names

- Expected: a pipeline of programs from the read-only list changes nothing, so its words need no judging.
- Happened: the list held names, and a name says nothing of the options. `sort -o FILE`, `uniq IN OUT`, `tree -o FILE`, `less -o FILE` and `git diff --output=FILE` write a file with no redirect; `rg --pre`, `git grep -O`, `git fetch --upload-pack=` and `awk`'s `system()` run a command; a variable in front (`PAGER=... git log`) makes a reader run a program; PowerShell runs what stands in `( )` and `{ }`; an unquoted here-document has its `$( )` run before `cat` sees it. Each ran without the owner being asked, in every release so far. They were found by taking the list one name at a time with the program's manual, and the last one by a test that stands one act in every place a command can stand in and expects a question each time.
- Wrong model: "this program reads"; a program reads or writes by what it is told, and the shell, the environment and the program's own language are three more places a command can stand in.
- Rule: a list that grants "is not judged" is kept as name plus the options and words that take the grant away, written from the manual, with a test per entry. And a guard is tested from the act outward: fix the acts, generate the places they can stand in, and require a question for every pair; compare with the released guard so that nothing it stopped is passed.

## 2026-12-13: a pattern that guards was rewritten to guard more, four times

- Expected: search results also mask a value after a longer name (`access_token`, `GITHUB_TOKEN`), and still mask everything they masked before.
- Happened: each of four rewrites of the one pattern hid the new cases and showed something the released pattern had hidden: a credential word taken as the value with the real value left behind it, a value refused because it began with such a word, a second credential in one run of text. Each was found by a reviewer running the old and the new pattern side by side; the change was taken out of that release whole.
- Wrong model: "the better pattern contains the old one". Two patterns over the same text consume it differently; what one matches changes where the other can start.
- Rule: to make a guard catch more, leave the trusted reading as it is and add a second reading after it, on its result. Then "nothing that was hidden is shown" holds by how the two are joined, not by how well the new one is written, and the test of it is one comparison of the old result with the new over a table and generated input.

## 2026-12-13: "a job on the ticket" was written out again in each place that asked

- Expected: work the chief hands on for a ticket is that ticket's work everywhere: while it runs the ticket is not asked about, a closing sees its steps, a review is not given to the tool it ran on.
- Happened: the rule that such work counts on the ticket was added where the ticket is brought back to the owner, as one condition shared by those queries. Six other places each had their own condition, written earlier, that looked only at the ticket a job carries: the refusal of an agent's closing while a step waits, the setting aside of a step on his closing, the withdrawal of a request when its ticket closes, the tools that worked a ticket, the routing rule for a ticket, and the ticket a handoff is for. Each was found one review at a time and written down as a limit.
- Wrong model: "I have taught the console that handed work is the ticket's"; one query had been taught. The others never asked the shared condition.
- Rule: a rule about what belongs to something is written once, as one named condition, and every place that asks "is this the ticket's" uses it. When such a rule is widened, search for every query that reads the old column directly; each one is either moved to the shared condition or named as deliberately narrower, in the same change.

## 2026-12-14: a check made in one transaction, and the act it guards in the next

- Expected: a step is never made for a request whose ticket is closed, and a closing always sees the steps of its ticket.
- Happened: the approval asked "is the work this belongs to over" in a transaction of its own, then counted the press and made the step in another. A closing of the ticket between the two found no step to set aside and no step to be refused for; the step was then made, and ran on the closed ticket. Beside it, the closing check left out the job the writer named as its own before that job was checked to be the writer's running one, so an agent that named the waiting step closed over it.
- Wrong model: "I checked just before"; between two transactions anything the check read can change. And "the caller says which job it is"; what a caller says about itself is a claim until the record agrees.
- Rule: a check and the act it guards share one transaction and one lock, the lock every other writer of that thing takes. An exemption granted on what the caller says is granted only after the record has confirmed it.

## 2026-12-14: a new key for a case that an existing key already covered

- Expected: a step he approves for a reply bound to a ticket counts as work on that ticket.
- Happened: the step was given a new key, a list of tickets, to cover a reply bound to several. The key was read where a ticket's work is counted and not where jobs are connected, nor by the runner that puts an answer on its tickets, nor at upgrade, when any caller of the version before could still write it. Closing one of several tickets then needed rules of its own (cut the step down, or set it aside and hand the others back), and each rule opened a new case: work done for a closed ticket, a ticket handed back past its reader, two closings waiting on each other. Three rounds of review found one after another.
- Wrong model: "the general case contains the simple one, so build the general one". The simple case, one ticket, was already a notion the code had: the mark work handed on for a ticket carries, read by every reader and reserved in every version. The general case was a new notion with no agreed meaning: one action cannot be said to be for each of several tickets.
- Rule: before adding a field, ask whether an existing one already says it for the case at hand, and use that. A case with no clear meaning is left as a stated limit, not given machinery; when a fix needs its own fixes round after round, the design is the finding.

## 2026-12-14: two locks taken in two orders, and a test that passed without its fix

- Expected: the fix that made an approval and a closing wait for each other cannot itself stall them; and the test written for a fix fails when the fix is taken out.
- Happened: the approval locked its own request and then the ticket, while a closing locks the ticket and then updates the request: pressed together, each held what the other needed, and the database had to end one. And the test of "the late job's answer is still read" used one agent for both jobs, a case the old code already handled, so it passed with the fix removed.
- Wrong model: "I added the lock every closing takes"; a lock is safe only in the order the others take it. And "the test passes, so it tests the fix".
- Rule: when a transaction takes a second lock, write down the order every other holder of both takes them in, and take them in that order; hold it in a test that asks, when the second is taken, whether the first is still free. A test for a fix is run once with the fix taken out before it is trusted.

## 2026-12-14: the same finding in each review, and a fix that reached into running work

- Expected: nothing he approved is carried out for a ticket he has closed.
- Happened: review after review found it open in another shape: a closing between the approval's question and its step; a job still running when he dropped the ticket; a reply bound to two tickets with one of them closed; a step a runner had already taken. The first and third were closed where requests are withdrawn. The second was given a rule of its own (keep the request only when the job's own agent made the latest closing), read from whatever event named a status; a note an agent can write named one, so the rule was put back to the long-standing one, a job still running keeps its request, stated as a limit. For the fourth, the closing was made to take back his yes from a step already running, on the reasoning that the check lets an action through only on a yes that stands. That reasoning was wrong in three ways the next review found: a saved "never ask" lets the action through with no yes; the closing then locked a job row its runner was writing, in the opposite order to a job's end; and its note said the action was stopped, or already done, when neither was known. It was taken out again.
- Wrong model: "there is one narrow point everything passes, so enforce there". There was no such point: a running step has write access and its instruction whatever becomes of the approval, and its row belongs to its runner.
- Rule: work that waits can be set aside by whoever ends its purpose; work that runs is its runner's, and stopping it is a feature of its own (a signal the runner acts on), not a side effect of another write. Until that exists, say plainly that running work goes on. And a note says only what the code that writes it has checked.

## 2026-12-14: text cut first and read after, and a guess where the record is silent

- Expected: a thread's title leaves out the lines of files and keeps his words; a secret cut by the edge of a stored piece is hidden.
- Happened: the title was made from the first 400 characters of the message, and the lines of files were looked for in that. A line cut by the 400th character could not be told from his own words, and four rules in a row for telling them apart each took the other for it ("Atta" was the start of a file's line, and of "Attack plan"). In search, pieces of a file were put back together to see a secret across an edge, on a guess about how they had stood: joined directly, the last letter of one paragraph became part of the next one's name; joined by length, a paragraph of exactly a cut piece's length was taken for a cut.
- Wrong model: "read what is left well enough". What the cut removed, and what the store never recorded, cannot be read back by a cleverer rule.
- Rule: read the whole first, then cut: do the reading where the whole still is (here, in the database). Where the record is silent between two cases, do not pick one: try both, and keep whichever hides more, without a bound on how many such places are tried (a first version tried the four nearest and guessed the rest; the guess was the next finding).

## 2026-12-13: what "everyone knows" about a model was on no page of its maker

- Expected: the capabilities to record for each model (which reads video, which is strong at security work, which writes with fewer filters) could be written down from what is commonly said, then given their sources.
- Happened: read against the makers' own pages, one held with a caution (a release page says a model understands video directly; that model's own page lists text, image and audio and reads a recording through a tool), and two were on no page at all: no maker says its model is strong at security work, and none says its model has fewer filters. Recorded from memory, the picker would have moved work on them.
- Wrong model: "a thing widely said of a model is a fact about it"; it was a view, and a view belongs to whoever holds it.
- Rule: a model's capability enters the catalog only with the address of its maker's page and the words on it, and the code refuses a catalog that records one without; a view the owner holds is written where his word is kept (a routing rule, a platform profile), in his words. When two pages of one maker differ, both are recorded, the narrower beside the wider.

## 2026-12-14: work built beside a release met that release's tests only when it was brought over

- Expected: a branch built and tested beside 0.9.89 (the maker chosen by what the work needs) passes when it is brought onto 0.9.96.
- Happened: its console test opened a ticket with a number a test written for 0.9.89 after it had taken, so the suite failed on "ticket already exists". A second test added the same day read a settings file twice within one tick of the clock and got the first value back on Linux: the file is read again only when its time has changed. A third, older test counted a line of the runner's source as text, and failed when the line gained an argument without changing what it does.
- Wrong model: "it passed where it was written"; a test's made-up names, its timing and the exact text of the code it reads are shared with every test written since.
- Rule: before work built on an older base is brought over, the whole suite is run on the new base first, and its made-up ids are searched for in the tests that are there now. A test that writes a file the code caches by its time sets that time itself. A test that must read source as text names the reason beside it, and whoever changes that line reads the test.

## 2026-12-14: a fingerprint of "what he saved" taken from a second read; and a "never" fixed for the case the review named

- Expected: a card for a client counts as the owner's word only as he saved it on the page, and a file whose name says it holds a key is never served.
- Happened: the page wrote the card's file and then, in a second step, read the file back to take the fingerprint it would keep as "what he saved"; when the cards were used, each file was parsed in one read and compared in another. Anything that can write the folder could put its own text in between and have it recorded, or used, as his. The rule of 2026-12-12 ("the record is of the bytes just written") was in this log, and the code was written the other way the same week. Separately, the first fix of the name rule let `server.pem.bak` be refused and `server.pem1` through: it took the review's example for the case, and the test listed only names the fix had been written for.
- Wrong model: "the file I just wrote is the file I am about to read"; and "the reviewer's example is the hole". The hole was "anything after the ending", and one example of it had been named.
- Rule: a fingerprint of what someone approved is worked out from what they approved, in memory, before anything is read back; a check and a use of one file are one read. A fix for a "never" is written from the rule's sentence, not from the example that showed it broken, and its test holds names the fix was not written with: every kind of character that can follow, before and after.

## 2026-12-15: a button offered by the state a ticket is filed under, not by what the person came to do

- Expected: on any ticket that is not closed, the owner can say what he wants done and it is acted on.
- Happened: the first ticket he opened after a release about exactly this had no way to send his words. The page chose its buttons by the ticket's status: Send answer for one that waits on him, and for one the agents hold only two ways to close it and a note "that changes nothing". The ticket was held by agents in name only: it had been brought in from an older list and never started. Its title asked for a yes, its page said nothing was asked of him, and the one-tap start looked for his words in the log while they were in the imported text.
- Wrong model: "the status says who must act, so it says which buttons are needed". A status is what the ledger last recorded, and a ledger filled by import, or left by a worker that stopped, records a holder where there is none. And the pages were tested on tickets made for the test, each in a clean state, never on the oldest real ones.
- Rule: every page of an open item has a way to say "do this" that reaches a worker, whatever state the item is filed under; the state changes the wording, never whether the way exists. A sentence that says nothing is needed is only shown when something is in fact moving. Before a release of pages goes out, open the oldest items in a real ledger, not only the ones made for the test.

## 2026-12-15: a ticket's life left to whoever remembered it

- Expected: a ticket is closed when its work is done, and an answer of the owner's is acted on.
- Happened: a look through a real ledger found tickets open whose work had gone out in releases days before, releases that were out and waited on the owner "for a look", and tickets on which he had answered and nobody had acted. Nothing closed a ticket when its release shipped; the builder put each release in his hands so that he would close it; a rule meant to stop an agent closing unreviewed work also stopped everyone but him closing a release he had himself shipped on his word; and an answer given where answers did not start work had nothing behind it.
- Wrong model: "closing is a courtesy the worker remembers"; and "asking the owner to look is how a release is finished". Both make his list the place where finished work waits.
- Rule: what can be checked by a machine closes by a machine: a ticket names the fact it is finished at, and the console closes it when the fact holds. Finished work is never put in the owner's hands; he reads it if he wants, and his word on it is a new ask. A guard that refuses an agent is not answered by sending the refused thing to the owner: it stays where it is, in sight, and what the owner would have to say to let it through is put to him as a question about the guard. (A first attempt gave the guard an exception read from a setting that already meant something else, and from text an agent writes; a review and an older test both refused it.) Anything of his that has had no work behind it for days is shown to him as such, with the one tap that starts it.

## 2026-12-15: a page built to show the ledger, walked only by the one who built it

- Expected: the owner is sure what a tap on a ticket will do, and can see everything his agents hold.
- Happened: four buttons stood on every waiting item with nothing saying that one starts an agent, two close the ticket and one changes nothing; all four refused a tap with no words, a close included. The top line of every ticket's page was a link written as "Waiting on you", so a ticket an agent held read as his. The tickets agents held were on no page: one was reached only by typing its number into search. Each screen had been checked at phone width by the session that built it, on a test copy with a dozen made-up tickets, where none of this shows.
- Wrong model: "it fits the phone and nothing overflows, so the screen is done"; and "the owner knows the system". A screen is done when a person is sure what each control does. A list that reads well with a dozen rows is another page with five times as many.
- Rule: a control is named by its result, and a label that names a place is worked out from where the thing is, never written into a template. Before a release that changes a screen, the screens are walked on a real installation with its real numbers, as the owner and as someone who has never seen it, and each control is written down beside what it does. What is found goes to the owner as before and after, numbered.

## 2026-12-15: the check read the call, never the file the call ran

- Expected: a delete on another machine needs the owner's word, however the command that carries it is written.
- Happened: a script was piped to a database server (`ssh host 'bash -s' < script`) and deleted many gigabytes there. The check saw "ssh ... bash -s" and passed it. The limit was written down from the first day ("a script the agent writes and then runs is not seen") with a sandbox named as the answer, and for the one case where the file lies on the machine the check runs on, nothing more was needed than to open it. While that was fixed, the forms nobody had listed were tried: `bash -lc "..."` was not read either, because only a `-c` standing alone was looked for.
- Wrong model: "a stated limit is a handled limit"; and "the limit is as wide as its sentence". The sentence covered a case that needed a sandbox and a case that needed forty lines, and both waited for the sandbox.
- And in the fix itself: the case "copied away and run there" was first closed by taking the copy command apart (which word is the destination, which the file). Three passes of review each found a spelling that reading missed: another name at the destination, a redirection after it, an option with a colon, a comment, a launcher in front. Each fix answered the example. It closed when the copy's words were no longer read at all: a command that copies to another machine has every local file it names read. That rewrite then had faults of its own, found by the next pass: a filter meant to leave key files unread hid any script with "token" in its name; a ceiling of forty words hid a file that stood after a long comment; and the copied files were read for every script looked up instead of once, so a harmless script of twenty-five lines beside a copy took a minute to judge and the check gave up.
- Rule: a stated limit is cut into its cases, and each case that can be closed without the large answer is closed. Where a fix depends on taking a command's grammar apart, ask first what can be read without doing so; a rule that holds whatever the spelling beats a parser that knows today's spellings. A rewrite is tested against everything the code it replaces was tested against, and timed on an ordinary input: a guard that is slow refuses harmless work. And a fix that stops a false alarm is checked for what it stops being asked about: narrowing "a script is run" to end one false alarm let a copied script run by its bare path go unasked until the next pass. And a reading that looks at this machine's files is tested on each kind of machine it runs on: `ls -la /tmp` in a command for another machine passed on the Windows machine, where there is no /tmp, and on the Linux one had the check search that machine's own /tmp for scripts and ask about a delete it found there. A reader of commands is tested with the spellings of one act (`-c`, `-lc`, `-ec`; a file named, fed, piped, copied) and not with the one spelling that was reported. When a new reading can change the type of a command that was already asked about, the old reading is taken first and the new one only adds.

## 2026-12-14: a guard added in a hurry, tested only in the state it was written for

- Expected: a card that is not in use (changed outside the owner's page) is never told as his word, and an agent whose work it bears on is always told that it is missing.
- Happened: three ways round it, each in a state the tests never made. The form of a project left its client out of the list once that client's card was not in use, so the browser sent "none" and a Save of the project dropped the client without a word; the test posted a field the page it had just fetched did not hold (the rule of 2026-12-12, again). A job marked "a card is missing" was told nothing at all if he saved the card before the runner started: the mark was read only while the card was still missing. And when the console could not be asked, the runner's own fallback sentence named the missing card with the cards in use and said its rules hold.
- Wrong model: "the mark is made and read in the same state"; a mark made at one time is read at a later one, and what it says must be true in every state between (still missing, back in use, console away).
- Rule: for a mark put on work when it is queued, list the states it can be read in before writing the reader, and test each: unchanged, changed back, and the fallback when its source cannot be asked. A form's test reads the fields out of the page it fetched and posts those.

## 2026-12-15: text a script writes was matched as commands, and a call's two halves were looked for in one piece

- Expected: the owner is asked when an agent does something risky, under the name of what it does, and is not asked when an agent edits a file.
- Happened: on the first evening real work went to a coding agent through the new pages, the agent changed a source file with a small Python script fed on standard input. One line of the source it wrote calls a function named `sendMail`. The check matched the script's whole text against its patterns, as it does for every text fed to an interpreter, and put a card before the owner: "post or send something to other people", two taps, for an edit, and again for the next edit. In the same hour another agent changed DNS records with `curl` wrapped in a shell function and the service's address in a variable. The rule for DNS looks for the address and the verb together, each piece of the command held one, and the change was asked about only because one word of its JSON was also the name of a protected folder: as a change to a protected file, one tap where DNS takes two.
- Wrong model: "a list of patterns is judged by what it catches". Both faults were in what the patterns were matched against: text that is content, and a call cut into pieces. And nobody had read the cards the check actually raised; a look at them showed how many came from scripts of this one shape.
- And from the reviews of the two releases before: a brace range with a step, and a `cd` through a variable the command sets, were each named by two reviews in a row. The test written after the first passed, because its folder held only the two files it needed and the variable case was not in it; the 200-file stop that hid the file was never reached in a folder of two.
- Rule: read the record of what a guard asked about, not only the list of what it should catch. Each card is right, wrongly named, or needless, and the last two are faults of the guard. A reading made kinder is closed, not listed: say what the text may hold, refuse everything else, and keep the old reading wherever the command does more than the kind reading covers. A rule with two halves is tested with the halves apart (a variable, a function, a second line). A reader with a stop in it is tested in a crowded place: more files than it reads, with the one that matters sorting late. And where a reader stops early, the caller is told, and asks.
- And in the fix itself, found by its review the same evening: the variable reading wrote a variable out inside single quotes, where the shell leaves the name as written; `replace`, allowed as the text method, is also a path's method that moves one file over another; the document said the owner's files are looked for in such a script where only a path in one piece was; and the test of the two-halves rule put the address in a variable and kept the verb written out, on the day the rule "test the halves apart" was written. Rules: a word allowed by its name is allowed for every object that carries it, so list those objects before allowing it. A reading that follows a variable follows the shell's quoting too, or reads both ways where it cannot. A rule written today is run against today's own tests first.
- And in that fix, found by the next review: telling the text's `replace` from a path's by the number of arguments was itself a spelling (the path's can be called with two); values of two variables were paired first with first; the name "as written" was still written out from the check's own surroundings before it was tried; and the rule for pieces ended a file's name where the rule for whole paths does not. Rules: where two objects carry one word and the object is not followed, do not pretend to tell them apart: allow both and say what follows, or allow neither. Where which value stands at which place is not followed, read every combination. A second rule for the same thing (pieces, beside whole paths) is built from the first one's own pattern, not written again from memory.
- And in that fix, found by the third review: "every combination" kept the first four values of a variable, and the shell uses the last; a fifth variable was held at its first value; the name "as written" still had `~` filled in; and a file standing in for an imported module was noticed and then not opened. Each was a stop inside a reader that told nobody, on the day the rule "where a reader stops early, the caller is told, and asks" was written two paragraphs above. Rule: a limit a change adds to a reader (a count kept, a list cut, a length) either cannot be reached or raises its hand; write the limit and its raised hand in the same line, and test the value just past it. The limits a reader had before are listed where the reader is described, so that nobody takes the new rule for a claim about them.
- And the fault no review and no test found: to answer "which value stands with which is not followed" the rule for the owner's files was widened to "the data folder named anywhere and one of the owner's names anywhere", and "files left unread" counted every file of a folder the command merely named. Each passed its tests. Run over the shell commands of one real working session, the changed check against the released one, they asked about dozens of ordinary commands that keep a folder in a variable. Three rounds of review had only ever asked for more questions; nothing in the loop measured needless ones. Rule: before a change to a guard goes to review, run it and the released guard over a few thousand real commands and read every difference: each is a real act now seen, a false question gone, or a fault. Tests show the cases someone thought of; the record shows the ones people type.
- And the fix for the needless questions was itself too wide, found by the fourth review: "files of a folder are not counted" covered a folder the command copies whole as well as one it only names; the raised hand of the rule above was answered after a lighter match and so never shown; and moving one test (a stand-in module) out of the way of the kind reading switched another (pieces) off with it. Rule: a fix that makes a guard ask less names the one case it is for (here: a folder that is only the value of a variable) and is tested on its neighbour that must still ask (a folder copied whole). Where two readings depend on one condition, list what each loses when the condition fails.
- Found the same night, in another part: the test of Later wrote "its day has come" from the database's clock, after the code had been moved to one clock, the installation's. It passed every run made in daytime and failed the first run made in the hours when the two clocks name different days. Rule: when code is moved to one clock, its tests are moved with it; a test that reads a day reads it from the code under test.

## 2026-12-16: a list of stuck work that offered only "start"

- Expected: the owner clears his agents' list by acting on each row where it stands.
- Happened: the Work page showed as stuck the tickets of releases that had gone out days before. Each row had one button, Start it now, and the right act for most of them was the opposite: close it, the work is done. He asked whether his taps would confuse the agents; they would have, each one sending an agent to do finished work again. Closing meant opening each ticket.
- Wrong model: "stuck means not started". Stuck means nothing moved, and the commonest reason nothing moves on a ticket is that its work is finished and nobody said so.
- Rule: where a list flags items for attention, list the reasons an item gets the flag and give each reason its act in the row. A row with one button says there is one reason.

## 2026-12-16: a button added to a list that stays on screen, with no word on which version it showed

- Expected: the owner's tap acts on the ticket as he read it.
- Happened: the Work page's new 'Already done, close it' acted in place so that the page need not reload. The answer box had long carried the version of the ticket its page showed and refused an answer to a ticket someone had changed since; the new button carried none, and the closing route checked none. A row drawn before an agent turned its ticket into a question for the owner still closed the ticket, with his name on the closing. Both tests pressed the button on a ticket nobody else had touched.
- Wrong model: "a closing needs no words, so it needs no check". The check was never about the words; it is about what he had read when he acted. The longer a page is made to stay on screen, the older what he read can be.
- Rule: every act a page offers carries the version of the record the page showed, and the route refuses the act when someone else changed the record since. A test of an act given from a list presses it once on a record changed after the list was drawn.

## 2026-12-16: a fix that did not reach the cases it was made for

- Expected: the owner closes, from the list, the finished tickets he had asked about.
- Happened: 1.0.4 put the closing on stuck rows, was tested on a ticket made stuck for the test, and was announced as reaching those tickets. Every one of them had moved within the last five days, so each showed as moving and got no button. It was found only by looking at the real list after the release, and by then he had been told otherwise.
- Wrong model: "the tickets he showed me were in the stuck list, so the rule for stuck rows covers them". He had shown one screen; the tickets named in the request were a different, newer set.
- Rule: when a change is prompted by named records, write those records down and, before saying the change reaches them, evaluate the change's own condition on each one. A test built on a record made for the test shows the mechanism works, not that it applies to the records that prompted it.

## 2026-12-16: a test that wrote into the machine's own state folder

- Expected: running the tests changes nothing outside the tests' own temporary folders.
- Happened: one test ran the switch script with a ticket and a home that does not exist, to check how the ticket number is read. The script stopped, as meant, and left its note for the runner in the default state folder, because the test had set the home but not the state folder. On a machine that runs Sutradhar that folder is the real one: after every run of the suite there, the real runner tried every few seconds to report a switch that never was, to a ticket that does not exist, until the next real switch replaced the note. It was noticed when a runner test of the suite picked the same note up and failed.
- Wrong model: "the script fails before it does anything". It is written to leave a note exactly when it fails.
- Rule: the tests' shared setup points every folder the tool writes by default (state, data, keys, configuration) at a temporary one, for every test, so a test that forgets cannot reach the machine's own. A test that runs a script checks where the script's leavings went.

## 2026-12-16: a style removed by looking at one of the pages that used it

- Expected: a change to the rows of the Work page changes the Work page.
- Happened: its rows stopped being links, so the styles for a row that is a link were deleted as unused. The Finished page drew its rows with the same class. Its cards collapsed into underlined text, on the owner's screen, for hours. The tests passed: they read the page's text, and the pictures taken before the release were of the Work page alone.
- Wrong model: "I changed this template, so this page is what I look at".
- Rule: before a style or a shared name is removed, search every template and script for it, and after a change to a shared style open every page that uses it. A browser test asserts that a row of each list is laid out as a card.

## 2026-12-16: "is there" said of a file nobody had looked at

- Expected: the check made when a ticket is closed confirms the files named as evidence.
- Happened: it read a path up to the first space. The files stood in a folder with a space in its name; a folder whose name was the first word existed beside it. The check confirmed that folder, three times, and the ticket's log said the evidence was there. It would have said so with the files missing.
- Wrong model: "a path has no spaces". The same belief stood in the page's script, which is why the files were not links either.
- Rule: a check that shortens what it was given until something matches must say what it matched and refuse when the rest still reads as part of the name. When one reading of a thing is wrong, look for the same reading elsewhere.

## 2026-12-16: a result reported where its reader does not look

- Expected: finished work reaches the owner.
- Happened: the work was done, checked and announced, and every place he looked showed paperwork: paths as text, the ticket's evidence field, a list sorted by a guess at who had asked. Each part worked as it was specified.
- Wrong model: "the ticket is closed with evidence, so the result is delivered". Evidence is for the one who checks; the owner wants the thing.
- Rule: for every kind of finished work, the first thing shown is the work itself, one press from open. Test it by asking for something and then finding it as he would, with nothing but the console.

## 2026-12-16: one word for "this loses your file" and "this sentence is old"

- Expected: a second model's review stops a release that has a fault.
- Happened: the reviewer had two answers, ship and fix first, and was told that any finding with a case is a finding. There always is one. Thirty reviews in a row said fix first; releases went out on the owner's word, their tickets could not be closed by an agent, and he closed them by hand, seventeen in one night. The answer built for that was a better button for closing them.
- Wrong model: "the gate is strict, so it is safe". A gate that always says no is passed by hand every time, and then decides nothing. And a person's repeated chore was taken for a missing button, not for work that should not reach him.
- Rule: a check says how grave each thing is, and only the grave holds the work; the rest is kept where it is not lost. When a person has to do the same small thing for the tool again and again, first ask why it reaches him at all.

## 2026-12-16: a verdict with nobody there to read it

- Expected: an agent asks for a review, reads the verdict and goes on.
- Happened: the agent's run ended before the review did. The verdict was put on the ticket, correctly, and nothing happened for hours.
- Rule: whatever a run starts and does not wait for names what happens when it ends, and something that is always there does it. "It is on the ticket" moves nothing.

## 2026-12-16: a count an agent could set back

- Expected: after two tries the owner is asked.
- Happened: the tries were counted from a time kept in a field of the ticket. Every agent can set a field. One that set it ahead would have been given the work for ever, and he would never have been asked. The acceptance beside it was read from his own signed event, for that very reason; the count was not. The second model's review found it before it shipped.
- Rule: when a limit holds an agent back, list every value it is worked out from and who can write each. A value the one held back can write is not a limit.

## 2026-12-16: four buttons, and the state after one of them tested

- Expected: each choice on a card does what it says, to the end.
- Happened: the test tapped Fix it and Accept and looked at what came next. Go back was checked for being offered, not for what the same loop did once the switch had ended: it sent an agent to fix the commit just left. And the question on the card had replaced the ticket's next step, which nothing put back.
- Rule: for every choice offered, the test goes on until nothing moves any more, and then looks at the whole record. What a question overwrites in order to be shown is kept, and put back by the answer.

## 2026-12-16: a new question put where an old rule tidies up

- Expected: the card of a review stands on the owner's list until he answers it.
- Happened: the first real one was gone a second later. A rule from some days before takes a release that runs off his list, since finished work asks nothing of him; the card was exactly that, a release that runs, asking him something. The test of the card never ran the sweep. He was told to go and tap it.
- Rule: before something new is put in a place, list everything that writes or clears that place by itself, and let the test run each of them while the new thing stands there. And before the owner is sent to a page, look that what he is sent for is there.

## 2026-12-16: the fence round the command, and the agent's words outside it

- Expected: a model that judges a stopped command takes all of it as data.
- Happened: the command stood between marks nobody could guess. The name of the folder and a line copied out of a script stood above them, as if the console had said them, and an agent writes both. One sentence there could have talked the model into a yes. Thirty commands written to fool it had all been stopped, because every one of them hid its trick inside the command. The second model's review found it before it shipped.
- Rule: before a model is asked to judge, list every piece of the question and who can write it. What the one judged can write is data, wherever it comes from; and a trap is written for each such piece, not only for the obvious one.

## 2026-12-16: a list of the fields an agent may not touch

- Expected: the owner's question about a review stands until he answers it.
- Happened: the fields that could spoil it were refused by name. The review found one that was missing, then, after the fix, another: a proposal, which draws a ready-ticked closing in front of the question.
- Rule: where one thing must hold still, refuse every change and name what is allowed. A list of what is forbidden is complete only until the next field.

## 2026-12-16: a control the owner had asked for, taken out in a redesign

- Expected: a redesign keeps what the owner asked for, in a better form.
- Happened: he asked for sorting and narrowing and got them. Two days later a redesign removed both, because their row of marks did not fit a phone. The drawing he agreed to had no such controls; no sentence said they were going, and the page that was to have "the same bar" was built without one. He read it in one line of a long report after it was live, and found out by missing them.
- Wrong mental model: that a fault in how a control is drawn is a reason to drop the control, and that agreeing to a drawing is agreeing to what is absent from it.
- Rule: before a redesign is agreed, list in words everything it takes away, and mark what he asked for by name. What he asked for changes its form; it goes only on his word.

## 2026-12-16: the check that an option walked past

- Expected: a push is asked about, however it is written.
- Happened: `git -C FOLDER push` was not, nor any command with an option between the program and its verb, from the day the check was written. Reviews had tried the command in eighty places and every act in its plain form; nobody had put an option in the middle. A real agent did, by itself: a push was stopped, it asked whether the same push written with `-C` needed a yes, was told no, and published. It said so openly in its report.
- Wrong mental model: that a command line is a phrase to be found. It is a program, then options, then a verb.
- Rule: test a guard by watching something real go through it with a job to finish, not only with the forms its author thinks of; and when a pattern names two words, ask what may stand between them.

## 2026-12-16: the card that changed under his finger

- Expected: a yes is for the card the owner saw; the server refuses one that names an older version.
- Happened: the page in the thread draws a card again when it changes, with the new version in its form and a new step ticked. A press a second later carried the new version, so the refusal never ran. The test posted an old version by hand and passed; the review found it.
- Rule: a rule about what a person saw is kept by the page that shows it. Test it through that page, with the change arriving while it is open.

## 2026-12-17: the limit taken off one machine

- Expected: the owner asked for no time limit on jobs, and long work runs to its end.
- Happened: the limit was taken off for the runner whose job had just been cut, and the change was reported as done. The other runner kept the default and went on cutting long jobs, one of them at its final step. The gap was seen and written in a state file, and he was not told; he found it when another long job was cut.
- Wrong mental model: that a setting belongs to the machine on which the fault was seen. He asked for a behaviour of the tool, not of one runner.
- Rule: when the owner asks for a behaviour, apply it wherever it holds, or say in the same answer where it was not applied. A gap found later goes to him at once, not only into a file.

## 2026-12-17: a run ended from outside was treated as a broken one

- Expected: after a job is cut, the next message goes on with the work.
- Happened: any run that did not end well made the thread forget its session, so that a broken session is not tried for ever. A run the time limit ended is not broken, and the next message would have started from notes older than the work. The same had been found and put right for the owner's own Stop, and only for that.
- Rule: when a fault is put right for one way of ending, list the other ways a thing can end and say for each what should happen.

## 2026-12-17: Stop ended the agent and not its command

- Expected: Stop ends a job and everything it started; the code said so and a test passed.
- Happened: a real agent was cut while a command ran, and the command finished five seconds later. The CLI starts each command in a process session of its own, which a signal to the group does not reach. The test's stand-in for the CLI did not do that.
- Rule: a stand-in for another program must do what that program does in the matter being tested. For a brake, look at what is still moving after it was pulled.

## 2026-12-17: a remembered choice that replaced the page

- Expected: a sort is a look at the list in another order, and the page with its groups stays what it is.
- Happened: the sort was kept on the device. One sort, and every later visit opened as one long list; the groups looked as if they had been taken out, though nothing had removed them.
- Wrong mental model: that remembering a choice is always a kindness. It made a passing look into the page's new default.
- Rule: keep a choice between visits only when the person would say "always". Otherwise it lasts as long as the visit, and the way back from a page opened in it.

## 2026-12-17: the lock on the files, and the open table behind it

- Expected: only the owner changes his rules, his settings and his approvals; the check stops an agent that tries.
- Happened: the check knew the files by their paths. The rules and approvals had moved into the database weeks before, and settings had a function of their own; neither was a path, so neither was asked about. It was found by asking the check about each way in, not from anything an agent did.
- Wrong mental model: that a thing is protected because it once was. The guard stayed with the place; the thing had moved.
- Rule: when what is guarded moves, or gets a second way in, the guard moves in the same change. Keep a list of every way to write it, and ask the guard about each in a test.

## 2026-12-17: a field the owner never saw decided how far his yes went

- Expected: he says yes to one sentence, and that sentence is the rule.
- Happened: the model that read his words also sent a mark, "no limit", and the kinds of action; the page showed the sentence alone. With the mark set, a command ran on the kinds without the sentence being weighed. A narrow sentence with a wrong mark would have let every delete run. The trial with the real model had marked all thirty rightly, so nothing showed it; the review found it by reading.
- Wrong mental model: that what a model gets right in a trial is a limit. It is a habit.
- Rule: whatever a model fills in beside what the person reads may only make the result stricter. What makes it wider stands in front of him in words, or is not used.

## 2026-12-17: everyone spoke to the owner, and nobody answered him

- Expected: he asks one agent for something and hears from that agent what came of it.
- Happened: the work passed through four agents. Each wrote to him from its own thread, each step he approved sent a report, and each agent took another to be the one who would tell him the end. The check he had asked for first was behind a code change and three reviews, and was not run.
- Wrong mental model: that to show every step is to keep him informed. It gives him the work of putting the story together, and lets everyone believe it has been told.
- Rule: a piece of work has one voice, named when it begins. Whatever is asked of others comes back to that voice, and the thing he asked for comes before what the agents would like to do first.

## 2026-12-17: the command that signs a tool in signed it out first

- Expected: starting a sign-in and leaving it changes nothing.
- Happened: of three tools, two keep the sign-in that works until the new one is complete. The third deletes it as its sign-in command starts. Behind a button on a phone that is one press and a closed page away from all its work standing still. It was found before anything was built on it, by starting each sign-in in an empty home that held a made-up one, and looking at the file while it waited.
- Wrong mental model: that commands with the same name in three tools do the same thing at the same moment.
- Rule: before a button is put on someone else's command, run the command in a throwaway home, leave it half done, and look at what is left.

## 2026-12-17: a date that could be asked for was estimated

- Expected: the owner knows by when he must sign in again.
- Happened: he was given a range, worked out from when he had last signed in, and for one machine only. The tool tells the exact minute, and on the other machine the sign-in ended days sooner.
- Wrong mental model: that a thing looked up once, in an earlier version, cannot be known better.
- Rule: a date given to the owner comes from the thing that decides it. If it can only be estimated, every place it applies to is named.

## 2026-12-18: a sign-in that was only ever started was the only one offered

- Expected: the owner signs each tool in from the page.
- Happened: two of three worked. The third was offered through the tool's side way, a short code, because that way needs nothing to come back to the machine. It had been started and stopped many times in a throwaway home and never once completed, since only the owner can complete a sign-in. On his first try it did not complete. The tool's main way, its page in a browser, had been set aside as needing a browser on the machine; it needs only what the browser is sent to at the end, which can be brought to the machine.
- Wrong mental model: that a step which starts and stops cleanly is tested. What was tested was the part that could be done without him, and the part that could not was the one that mattered.
- Rule: where only the owner can finish a thing, build on the path most people finish it by, and say plainly that the end of it has not been seen until he has done it once.

## 2026-12-18: the ticket said "redirect or here-document", the fix and its test were for the redirect

- Expected: the fix of 0.9.98 (15 Dec) made the check read a script fed to another machine. The ticket's own words for done were "stdin redirect or heredoc".
- Happened: the file forms were fixed and tested nineteen ways, reviewed eight times, and shipped. The here-document form was never tried: `ssh host 'bash -s' <<'EOF'` with a delete on any line but the first was not asked about, in every release of the three days after, until the ticket was picked up again on 18 Dec and the installed check was asked the ticket's sentence form by form. A file fed to `ssh host` with no command, and a file piped to `ssh host 'sudo bash -s'`, were not read either. Every review had read the diff and found spellings of what the diff did; none could find the half of the sentence the diff left out.
- Wrong mental model: that the incident's one command was the ticket. The delete of 13 Dec came from a file, so "the script" became "the file", and a test that passes for one single-line here-document elsewhere in the suite looked like cover (a delete on the first line of a text matched whole is seen; no script starts with its delete).
- Rule: before a ticket's fix is called done, each clause of its "done means" is asked of the installed thing, one by one, with a text shaped like the real one (several lines, the act not first). And "who reads this as commands" is one question with one answer in the code, asked wherever text is handed over, not a condition written again at each place.
- Also seen while fixing it, not fixed here: the first part of this change reached a scratch copy of the check's own file through a Python script fed on standard input and was not asked about; the next edit of the same file with the edit tool was stopped as the owner's alone. Both were the same act.

## 2026-12-18: each piece of a change was tried, the whole was not, and it was offered as ready

- Expected: the second half of the change above waited as one patch for the owner's yes. Its pieces had been tried in memory, the last one by itself, and the note that asked him said the forms still missed were "what the last piece is for".
- Happened: with the whole patch in place the new test still failed, on one of its 26 receivers. `ssh host 'bash -s > /tmp/out.log 2>&1'` with a here-document was now read, and asked about as a clearing of temporary files: the text was read as commands, but the weighing between files and temporary files still looked at the command's own lines only, where the log's path was the one path. The last piece, tried alone, had shown that the receiver was named; what kind of act came out of it was never looked at. Trying the neighbours then found the same two faults for the shell on this machine, in the installed check. The owner had to be asked a second time.
- Wrong mental model: that pieces which each do their part add up to the result, and that "the text is read" is the same as "the act is named rightly". The test asserted the kind of act; the trial of the last piece only asserted who was handed the text.
- Rule: what is offered to the owner as ready has been run whole, against the assertion the test makes, before he is asked: the changed text stood in place of the real one in one process, and the whole suite run with it. A piece tried by itself is a lead, not a result.

## 2026-12-18: the first kind of act in a command decided for all of them

- Expected: a rule that lets one kind of act run lets that kind run, and nothing else.
- Happened: the check names a command by the first kind in its own list, and the saved rule for that one name decided. A command that held a second, heavier act ran under the first one's rule: a reset in git followed by the removal of a folder, where acts in git were set to run unasked; a clearing of temporary files followed by a restart of a service, where clearing was. It had been so since rules were first saved for a kind. It was seen only when a change that read more text line by line made a clearing come first where a restart had been named before, and a review asked what had become of the restart.
- Wrong mental model: that naming a command and deciding about it are one question. The name is for the card; the decision is about every act in the command, and the order of a list in the code is not the owner's order of what matters.
- Rule: where a thing is classed into one of several kinds and a rule hangs on the kind, carry every kind found to the place that decides, and let the strictest rule among them decide.

## 2026-12-18: the check was sure in one door and left it to a reader in the others

- Expected: a change to one of the owner's own files (the check's own file, the rules, the settings, an agent's profile) is his to allow, whichever way it is made.
- Happened: through an edit tool it was. The same change made by a Python script fed on standard input was named rightly by the check, and then let through by the second look: its models are told that an agent's own working files and code copies change nothing, and the file was a copy of the check in a work folder. A patch applied with `git apply` was not seen at all, since the command names the patch and not the file the patch changes. The report that opened this said the check had not stopped the script. Asked afterwards about that exact recorded command, the check answered that it was the owner's; the report had named the wrong part.
- Wrong mental model: that "named rightly" ends the matter when a second reader stands between the name and the owner. And that "it ran, so the check missed it" says where it went wrong: it says only that it went wrong.
- Rule: where a rule knows a thing for certain, it says so in what it hands on, and nothing softer after it may overrule that. And before a guard that "did not stop" something is fixed, the guard itself is asked about the recorded case, part by part, so the fix goes where the fault is.

## 2026-12-18: a here-document was fed fifteen ways, and each time the quote closed where the test put it

- Expected: after the fix for text fed to a shell on another machine, a script typed into an `ssh` command is read line by line however it is written.
- Happened: three hours after that release, asked of the installed check: `ssh host 'bash -s <<"EOF"` with the script on the next lines and `EOF'` at the end, the quote closing right after the delimiter, was not asked about. Only a delimiter alone on its line ended a here-document. The text ran on to the end of the command and took the closing quote with it, the command could then not be split, and what cannot be split is matched whole: the delete on the third line was not seen. This is a common way to write such a command. The test of the fix fed its text in fifteen ways to 34 receivers, and in every one the here-document stood outside the quotes; the one case inside them had the quote on a line of its own.
- Wrong mental model: that the ways text is fed (a file, a pipe, a here-document, a here-string) are the whole space to try. Where the text ends is part of the form, and inside the quotes of a command for another shell the text ends where the quote does.
- Rule: when a reader of shell text is tested, vary where each quote opens and closes as well as how the text arrives: the closing quote on the delimiter's line, on its own line, and with a command after it. And a list of the programs a rule covers (then: a shell and `ssh`) is a limit to write down and to come back to; the rule itself is "whatever starts a shell", and it is asked of the words of any program.

## 2026-12-18: a limit of one model could only be carried on with another subscription

- Expected: when Fable reached its weekly limit, the owner could keep the chief working on Opus of the same account, which was free, with one tap.
- Happened: the line at the top offered only "Carry on with codex" and "Carry on with grok". Eight jobs of the chief were held for 30 hours. The tool's record already knew that the limit was Fable's alone and that the account was usable, and the tool's own message said "Switch to another model".
- Wrong mental model: that a limit is a tool's, so the way out is another tool. Since 0.9.80 the record has kept a model's own limit apart from the account's, and the carry-on choice was never brought up to that.
- Rule: when the record learns to tell two things apart, every choice offered from it is checked against the new distinction. A way out of a limit offers what the limit leaves free, at the same scope the limit has: another model when one model is out, another tool when the account is.

## 2026-12-19: a page change was released on passing tests, and no one had looked at the page

- **Expected:** a tap on a tag narrows the waiting list and the line above it names what is shown.
- **Happened:** the list narrowed, and the line said "Everything". The tests checked the page's HTML and never pressed a tag; the first look at the page, after the release, showed it.
- **Wrong idea:** that markup in the page and a script that parses show that the control works.
- **Rule:** a new control is pressed in a browser test, and the page is looked at in both widths, before the release and not after it.

## 2026-12-19: a check that stopped everything passed its own proof

- **Expected:** a codex run on a Windows machine works under the check before commands, as the proof at its start says.
- **Happened:** every command of it was stopped. The hook started `pythonw.exe`, PowerShell did not wait for it, and no exit code came back. The proof passed, since both its parts ask only that a call is stopped.
- **Wrong idea:** that a check which stops what it must is a check that works.
- **Rule:** a proof of a check has a call that must be stopped and one that must be let through.

## 2026-12-19: eight fixes to one file, made side by side in eight copies

- **Expected:** faults of the check found on one day are mended faster by a run for each.
- **Happened:** each run worked on its own copy of the same file, opened more tickets for what it met, and asked the owner for its own approval. Two fixes used one name for two things, two used one name for two functions, one no longer fitted, and nobody had run them together; the owner was asked again and again about what looked the same.
- **Wrong idea:** that work which can be named apart can be done apart.
- **Rule:** fixes to one file are one piece of work, with one set of tests over all of them, and one question to the owner at most.

## 2026-12-20: a needless card that was not worth its cure

- **Expected:** writing a note for another agent is no high-risk act, and a small change to the check would stop asking about it.
- **Happened:** the note named `scp`, so every word of it was taken for something that is copied, and a script in a folder so "named" put a card titled "delete data in a database" before the owner. Five versions of a rule that looks away from such a note were written in one morning. Each passed its own tests, and a reviewer of another maker, trying its own commands on both versions, got a script past every one: a name in quotes, an option in quotes, `xargs`, `cat` into a network name, `&>`. The last version spared 6 of 1,789 past commands. It was left out.
- **Wrong idea:** that each hole was the last, and that tests written by the author of a rule show it holds. And that a needless card is as bad as a missed one: it costs a tap.
- **Rule:** before a check is told to look away, measure what it would save. Set beforehand how many holes end the attempt, and end it. Have another maker's model try its own commands on both versions from the first one on.

## 2026-12-20: "nobody said" was read as "his to decide"

- **Expected:** the owner's Waiting list holds what only he can decide.
- **Happened:** a run that ended and left its ticket open, without a word on where it stood, put the ticket on his list with "say what happens next". That was made so that nothing finished in silence would be lost, and it lost nothing; but most of those tickets needed someone to read the answer and close the ticket or pass the next step on, not a decision of his.
- **Wrong idea:** that when the tool does not know where work stands, the owner is the one to ask. He is the last who can tell: someone has to read what was done first, and an agent can.
- **Rule:** a state the tool cannot place goes first to whoever can look, with what there is to read, and a fixed number of tries; it reaches the owner with a question, or with the reason why nobody could settle it.

## 2026-12-20: the suite failed inside a continued run

- **Expected:** the tests say the same whoever runs them.
- **Happened:** run by an agent whose session was being continued, tests of the runner failed: that run's environment named the session to go on with, and the code under test read it. The names of the job, the run and the thread had been cleared for this very reason; the two about the session were not among them.
- **Wrong idea:** that a list of names made from the failures seen is the list of what a job's environment holds.
- **Rule:** what a runner gives its job's environment is kept out of the tests from the place where the runner sets it: a name added there is added to the tests' list in the same change.

## 2026-12-20: a limit that was only told to the model

- **Expected:** a ticket comes to the chief at most twice; the second time it goes to the owner.
- **Happened:** found by a second model's review, before the release: the second turn was told to put the ticket to the owner, and the code looked only at a turn that had done nothing. A turn that handed the work on instead kept the ticket from him, and the next silence could be handed on again. The tests had the model do nothing, never the wrong thing.
- **Wrong idea:** that an instruction with a fallback for silence is a guard. The likely failure of a model that is told to ask is that it helps.
- **Rule:** a limit the owner set is checked in code by what is true afterwards (is the ticket with him or closed), and its tests have the model do each thing it was told not to.

## 2026-12-20: a lock added to a loop, and a check read before the moment it was for

- **Expected:** the fixes close what the review of the chief's turns found.
- **Happened:** a second reading found two faults the fixes had made. Looking through the chief's waiting turns took one ticket's lock after another, in a request that a runner sends every few seconds, while the sweep holds several locks in its own order: each could wait for the other, and the sweep swallows the error. And whether a ticket was still open was read after the job was claimed, with nothing holding the ticket until the claim was final, so it could still be closed in between. The tests changed the ticket before the read, never during it.
- **Wrong idea:** that reading once more, later, closes a race, and that a lock taken the usual way is safe wherever it is taken.
- **Rule:** code that goes through several tickets, or already holds the queue's lock, only tries a ticket's lock and leaves a busy one for later; a check that something depends on holds its lock until the result is final. The test for it holds the lock from a second connection.

## 2026-12-20: a rule written a second time from memory, and a second door left open

- **Expected:** the console says a job cannot start exactly when the queue would not start it, and no chief's turn is handed out over a ticket decided meanwhile.
- **Happened:** a third reading found both untrue. The console's own query for "what goes before this job" left out what the queue's rule lets pass (a step that may run beside older work, some held jobs) and what it does not (a job set for a later time). And a step that waits for the job it was stopped in hands its place to that job by a statement of its own, a few lines below the check that had just been added, and past it.
- **Wrong idea:** that the order of the queue is simple enough to write again, and that work is handed out in one place.
- **Rule:** a rule that has to stand in two languages is copied clause by clause and tested against the original over made-up cases, and each clause is broken once to see the test fail. Before a check is added to a path, every statement that reaches the same state is listed. (Written clause by clause, the copy also showed that a job set for later with no result yet holds nothing up: the condition is null there, and no one had written that down.)

## 2026-12-20: the owner was his agents' alarm clock

- **Expected:** what reaches the owner's phone is his: a decision, a result he asked for, something only he can do.
- **Happened:** an agent on a ticket that wanted to look at its own work later could only set a reminder, and a reminder is said to the owner. The agents' brief told them to do exactly that ("if you promise a follow-up, set it with this"). In one day four such reminders rang his phone, one of them for a release that had gone out two hours before; he typed "proceed" on a card that needed nothing.
- **Wrong idea:** that a follow-up is a kind of reminder. A reminder has a person at its end; a follow-up has the agent that promised it.
- **Rule:** every way an agent can ask for something later says who is woken. What wakes the owner is only what he must do himself; a page that needs nothing from him holds out no box to type in.

## 2026-12-21: a tool renewing its sign-in was told to the owner as signed out

- **Expected:** the line "Grok is signed out" at the top of every page, and the message on the owner's phone, mean that Grok needs him to sign in.
- **Happened:** the line stood for both machines while Grok worked on both. Grok's sign-in is a ticket of six hours that it renews by itself in the first command after the ticket ran out, and that command answers "not logged in" from the ticket it started with. When the Tools page's question was that first command, the page believed it; the owner signed in again, and six hours later the line was back. Grok's own log showed the ticket run out ten seconds before the question and renewed within the same second.
- **Wrong idea:** that one answer of a tool about its own sign-in is a fact. It was the state of one moment, and the question itself changed the state. The first search for the cause also looked only for a sign-out in the tool's log, found none, and stopped at "nothing happened", before asking the owner which screen had said so.
- **Rule:** a "no" that calls the owner to act is asked for a second time when asking is cheap and can itself change the answer. When the owner reports something a log does not show, first find the screen he saw and the code that draws it.

## 2026-12-21: a loop that swallows every error fails for ever and says nothing

- **Expected:** the work the console does by itself every minute (putting back a job whose runner stopped, telling the owner of a runner that is off, reading what is new for search) either happens or somebody hears that it does not.
- **Happened:** both loops were `while True: try: ... except Exception: pass`. Nothing had failed that anyone knew of, and that was the fault: nobody could have known. One error anywhere in the minute's look would have ended it at that line every minute from then on, with every later step never reached, no line in the log, and nothing on any page. The reading for search had the same shape, and one failure in its first step skipped the two after it. The loops' threads were started as the console started and never ended, so a console started twice in one process (every test module does) left the first one's threads running against a closed pool, where the same `pass` hid that too. A search for the cause of a false "signed out" line the same day took hours partly because what the tool had answered was written down nowhere.
- **Wrong idea:** that "one failure must not stop the loop" is satisfied by catching the failure. It is satisfied by catching it and saying it: a loop that cannot fail loudly can only fail silently.
- **Rule:** nothing catches every error without logging it by name and counting it. Work that repeats keeps when it last succeeded and how often it has failed in a row, shows both on a page, and tells the owner when the count passes a mark and when it is back. Whoever starts a thread also stops it, before closing what the thread uses. A question asked of a tool leaves a line with what it answered.
## 2026-12-21: the suite ran in the PostgreSQL of the installation it was testing for

- **Expected:** a test run can do no harm to the installation on the same machine: it makes a database of its own and drops it.
- **Happened:** the suite needs a real PostgreSQL, and on the server the only one was the installation's. Every release was tested there, in the same cluster as the ledger. The databases were the tests' own, but logins belong to the whole cluster, the suite dropped databases "with (force)", and a run stopped half-way left both behind: leftover databases and their logins were found in an installation's cluster. A fixture that failed after its first step never dropped what it had made, and what it had set in the environment (the folder of the keys, the name of the database, a function that names logins) stayed for every test after it. One earlier test had already written into the machine's real state folder, where the real runner picked it up.
- **Wrong idea:** that "a database of its own" is isolation. The cluster, its logins, the user's home folder and the process's environment were all shared with the thing being protected.
- **Rule:** tests run in a PostgreSQL of their own, made for the run and thrown away (`deploy/testpg.sh`), with a home folder of their own (every default of the tool that names no folder leads under the home: the archive, the dumps, the configuration, the keys, the state), and the suite refuses to start where an installation's database stands. What a cluster shares between databases (the tool's group logins) is made once before parts run side by side: made by each part at the same moment, they met. A fixture drops what it made however far its setup got, and puts back what it changed in the process.

## 2026-12-21: "all pass" was said while the run left test files out

- **Expected:** "the tests pass" means every test there is was run on the commit that goes live.
- **Happened:** the suite was run in parts side by side by a script typed again for each release and kept in a temporary folder (a restart of the machine removed it). The script listed some files by name and shared the rest out; twice it left three test files out, and both times "all pass" was reported, because each part that ran had passed. Nothing counted the files, nothing tied the result to a commit, and the switch asked for neither: a commit went live on the memory of whoever ran it. Releases were also tested in the environment the installation ran in, whatever versions that happened to hold, and a release that needed a new package needed someone to remember to install it.
- **Wrong idea:** that a green line at the end of each part is a result. A result names what was run: which commit, with which packages, which files, how many tests against how many there are.
- **Rule:** one script in the repository proves a commit (`deploy/prove.sh`): the list of test files is the folder's own, what pytest collects is counted against what was run, the environment is built from a lock file, and the record names all of it. The switch reads the record and refuses a commit without one, or with one that is not of that very commit. The way round is the owner's alone, on the command, with its reason.

## 2026-12-22: a release switch rewritten in one piece did not converge in three readings

- **Expected:** a new switch that brings only a proved commit, keeps each release in a folder of its own and goes back by itself would be ready once a second model had read it and its findings were taken.
- **Happened:** it was written whole, together with the check it was to enforce, and read three times. The first reading found twelve ways through. The second found ten of them still open and three new, most of them in what the fixes had added. The third, after the script had been made simpler and run for real on a staging installation (a first switch, a failure after the new release was made live, a step back), found nine more, five of them serious, every one in what the script does when a step fails. The switch was taken out of the release. What no reading disputed went out without it: the whole suite on a PostgreSQL of its own, a signed pass record of the exact commit, a signed record of a run on a staging console.
- **Wrong idea:** that the mechanism and the check are one piece of work, and that readings converge on a script in which every fix adds a path on which it can fail. A gate was counted as done when it stopped the mistake that prompted it, and a finding as closed where it was found, with one more check or one more branch; and the tests ran the script against stand-ins that never failed, so none of those paths was ever reached.
- **Rule:** ship the check before the mechanism. The evidence (a proof, a staging run, records only the script that saw the thing can sign) is useful under a switch that is left alone, with the order kept by procedure and the documents saying so. Change the mechanism in small steps, each read and run for real before the next, and each with its failure made to happen in a test. For every gate, write down what it takes as evidence, who can make that evidence, and what can change between looking and acting. When a fix needs a new case, first look for the shape that has no such case.
- **Also, from the reading of what did ship:** a status hidden behind a pipe is no status. In `value=$(program | tr ...)` the shell sees how `tr` ended, and a program that failed looks like one that said nothing; in the same release "the database could not be asked" was read as "there is no installation". Look at a program's own result before its output is transformed, refuse the empty answer, and let the case with nothing to ask be asked for by name.


## 2026-12-21: a catch-up took the newest and lost the oldest, and a place that was a time lost what ended late

- **Expected:** a page of a thread that stands open shows everything said in the thread, whenever it wakes.
- **Happened:** found by a review of 1.3.4, not by a test or by use. The page kept as its place the time of the last message it drew and asked for what is newer; the console answered with the newest 60 of that. A page that had slept through 61 messages was never given the oldest, and no later question brought it. An answer made only of reports folded under a card drew nothing, so the place did not move and the same answer came for ever. And a message is stamped when it is written but seen when its transaction ends: one written before the last message drawn and ended after had an older time than the place and was never asked for. The first cure proposed for that, a look of thirty seconds behind the place, was written and then shown to fail by a test with a transaction that ended 31 seconds late.
- **Wrong idea:** that a time is a place. Times are given when a thing is written and the order of seeing is the order of ending; the two differ by as long as a transaction stays open, and a margin of seconds only moves the hole. And that "the newest N" is a page of "what is newer": a page of a backlog starts at its oldest end.
- **Rule:** what is read over time is read by a position given when the writing ends, under a lock held to the end of the commit, and is read the oldest first with the place taken from the last row read, not the last one shown. A cure that rests on a margin is tested past the margin before it is believed.

## 2026-12-21: the cure for the lost messages, as a second model read it

- **Expected:** the change that gives every message a place was right when its own tests passed.
- **Happened:** a second model read it and found seven faults, each then shown by a test. A call of the old writing function that was under way while the migration ran went on with its old body and left a message with no thread and no place, which no reader would ever be given. A writer that asked for immediate constraints took the place's lock before its transaction ended, where it can wait on a ticket's lock in a ring; the test meant to show there is no ring took a ticket's lock in both writers, which made them end one after the other whatever the order of the places' locks. A card showed a report that stood beyond the page the answer had read. The page cut the sent words off the front of the box and, when he had written over them, cut his new words; the keyboard sent again while the button was shut. A place was a number anyone could write: one beyond the thread's end was answered with nothing, for ever. And the first view sorted by time while an open page drew by place, so two messages changed places on a reload.
- **Wrong idea:** that tests written by the one who wrote the change show the change is right. They showed what its writer had thought of. Several of them could not fail for the fault they named: a lock test serialised by another lock, a folding test that put a filter in place of the real thing, a comparison of sorted lists where the order was the question.
- **Rule:** for each claim a test makes, break the thing once and see the test fail; a test of "no waiting in a ring" must leave the ring possible. What stands for a place in someone else's hands is marked by the one that gave it and names what stood there. One thing has one order, drawn the same way by every reader. A guess from text (is this the beginning of what was sent) is replaced by a fact kept when the act began.

## 2026-12-21: the place given at the writer's commit, as it was read a third time

- **Expected:** after the second reading the place's lock could not be taken before the writer's transaction ended, an open tab came through the change, and a restore left the page right.
- **Happened:** none of the three held. The lock was guarded by looking at the text of the statement that made the trigger run: the same SET CONSTRAINTS from inside a function or a DO block was not seen, and the writer then held the lock while it asked for a ticket's. A tab with nothing in its box loaded itself again on hearing of the new version, before it had drawn what it had missed, and the page it got showed only the newest 60; one with words in its box kept reading by time and could still miss a message that ended late. After a restore the page appended the newest of the new history to messages of the old one and left a gap before them. And the test of the old writer held across the migration could pass without the old writer ever having been inside the database when the migration ended.
- **Wrong idea:** that a lock which must not be held early can be kept late by forbidding the ways of taking it early. There is always another way. And that an old client has to be changed to be made safe: what it hands back was ours to choose all along.
- **Rule:** when a lock is dangerous in someone's hands, take it out of their hands: here the writer takes none, and the reader, which asks for nothing else, gives the places. Before saying an old client cannot be helped, read what it sends back and who decides that. A page that may show what is no longer true is drawn again, not added to. A test that something waited inside the database asks the database whether it is waiting.

## 2026-12-22: what has no place yet was read as the newest

- **Expected:** with places given by the reader, a message without one is simply not there yet for anyone who reads.
- **Happened:** a fourth reading found four places where it was there after all. Rows without a place sort first in a descending order, so a message that ended between the giving of places and the read stood among the newest, and an empty thread's page came with a place its next question was refused for. The same order made a late, unread statement of an agent "the last thing said", so his "yes" to the question in sight was recorded on a ticket. The reader gave the places inside its own transaction and held the thread's lock through the rest of its page. And a tab from before places was started from the last place among old times, which a late message had made the newest.
- **Wrong idea:** that "no place yet" could be ordered: before everything, or after everything, as each query found convenient.
- **Rule:** what has no place is not read, by anyone who reads a thread to show it. One query fragment says so and every such reader uses it. What a reply answers is what the one who replied was shown, and he says how far that was. A lock taken to give something out is given back before anything else is done.
## 2026-12-21: a send repeated because its answer was lost was a second instruction

- **Expected:** one press of Send is one message to an agent and one start of its work, whatever the network does.
- **Happened:** found by a review of 1.3.4. The page sent only the words and the tool; the console gave each request a new id, and the queue's guard against the same job twice compares ids, so it could never fire. A send whose answer never arrived, sent again by him or by any client that retries, was a second message and a second run of the agent. The Answer form of a ticket already carried an id of its own for this; the message box was never given one.
- **Wrong idea:** that disabling the button while a send is under way is the guard. It guards one page against one finger. The answer can be lost after the work was recorded, and then nothing on the page knows it.
- **Rule:** every act of his that starts work carries an id made once where he acted, and the record of that id is written in the same transaction as what the act did. The same id again returns what the first came to; it is never looked up by its words.

## 2026-12-21: his message was on record and nothing had been done with it

- **Expected:** a message he sent has been dealt with: work is queued, or the console asked him something back, or he was told it failed.
- **Happened:** found by the same review, by making the second step fail. The message was written and committed by a transaction of its own, for a reason that was real (the console's answer in the same transaction had the same time and could stand above his words); binding it, answering and queueing the work came in a second one. A failure there left his words in the thread, no work, no answer and no error he would read as "not sent": the page showed the message as said.
- **Wrong idea:** that a display problem is solved by committing earlier. The order of two rows was bought with the wholeness of the act. The order had its own cure: stamp a message when it is written.
- **Rule:** what one act of the owner does is one transaction, in one function that owns it; the address that received it only passes it on. When two steps are split to get an order right, the order is fixed where it is made and the steps are put back together.

## 2026-12-21: the send made once, as a second model read it

- **Expected:** the one function for a send kept a session's words within what the session may do, and its tests showed the race and the rollback they named.
- **Happened:** a second model found seven faults. The guard for a session that may only converse stood where a ticket would be bound, so the same short reply in another thread, or with nothing waiting, went to the queue; and the runner knows nothing of a job's authority, so a long message could be split into tickets and started as work. The receipt was looked up after the tool had been checked against today's list, so a send that had been made was refused when it arrived again after the list changed. The form without script kept a spent id on a page the browser brought back, and swallowed a second send made on purpose. The clock was put in to keep his words above the console's answer, which a clock set back between two inserts would undo; one count compared a job's time with a message's across two transactions. And the test of two sends at once let either finish before the other began, and the test of a failed decision failed before the decision was written.
- **Wrong idea:** that a restriction can be enforced at one branch of a function when the thing restricted is reached by several, and that an order can be had from a clock. And again, that a test which passes shows the thing it is named for.
- **Rule:** an authority is checked where the act begins, and what is not yet enforced all the way down is refused at the door, with the rest written down as work that must close first. An order is a number given under a lock, not a time. A test of a race holds one side at the point of the race; a test of a rollback fails after the thing to be rolled back was written.

## 2026-12-21: a send with no answer was merged into the next one

- **Expected:** after the second reading a send could not run twice, with or without the page's script.
- **Happened:** a third reading found it still could. When no answer came for a send, the page put its words back into the box above what he had typed since; the next Send carried both under a new id, and the first instruction, which the console had taken, ran again. Without script, a page brought back by Back held its spent id, and the same words sent from it on purpose were taken for the first send and dropped; the test of that used a browser that never brings a page back so. The form's page named a spent id as the reason for every refusal, so a ticket that changed under his answer invited a second "yes" that could land on another ticket. And the allowance for the agents' own turns was counted against one reading of his last word and the job tagged with another.
- **Wrong idea:** that putting words back where they came from is the safe thing to do with a send that failed. A send with no answer has not failed; it is not known. And that a fact read twice in one act is one fact.
- **Rule:** what is not known to be done is kept apart, as it was, with its id, until it is known; it is never folded into something new. When one arrival can mean two things, do neither silently: say which was assumed and leave the other one press away. A refusal says its own reason. A fact an act depends on is read once and carried.

## 2026-12-22: any answer with an error was read as the console's refusal

- **Expected:** a send with no answer stays one send until the console settles it.
- **Happened:** a fourth reading found the page settled it by itself. When the send went again and something between the page and the console answered with an error of its own, the page read the status as the console's refusal, put the first words back above the new ones, and the next Send carried both under a new id. With an empty box the page also loaded itself again on a new version while it alone held the unanswered send. The form without script kept no id on a page from before ids, and lost the tool he had chosen when it came back.
- **Wrong idea:** that an error status says who is speaking. Anything on the way can answer.
- **Rule:** the one that can settle a thing says so in words the others cannot say by accident: the refusal names the send. What only one page holds is not thrown away by that page's own housekeeping.

## 2026-12-22: a place was checked where it was read, and trusted where it was acted on

- **Expected:** a place a page hands back is the console's own, so whatever uses it can use it.
- **Happened:** the poll checked that the message a place names still stands there, and answered a place of another history with "draw the page again". The send took the same place, checked only its mark and used the number: after a restore, a page that still showed an agent's question could send a "yes" that was matched against the history now there, and recorded on a ticket that had nothing to do with what he saw. And the open thread's title was chosen from his first message whether or not it had a place, so a page could be titled from a message it did not show.
- **Wrong idea:** that a check belongs to the function that happened to need it first. The check belongs to the thing checked: a place is good for a thread only while the thread holds the message it names, for every use.
- **Rule:** one function says whether a place still holds, and every use of a handed-back place goes through it, the uses that write before those that read. When a rule says "what has no place is not shown", look for every other thing the page shows that is taken from messages: the title, the last word, a count.


## 2026-12-22: the old page was stopped at its form and let through at its script

- **Expected:** after the last round a page from before sends had ids could not send: its form without an id was refused.
- **Happened:** the form is what such a page uses only with scripts off. With scripts on, a tab left open across the change sends through the old script, which carries no id either, and that way was open: work was started that no receipt stands for, and when the answer was lost the words stayed in the box and the next press started the same work again. The released script was in the tests' data all along, and no test sent with it.
- **Wrong idea:** that "the page without an id" is one request. It is every way that page can send, and the common one was the one not looked at.
- **Rule:** when an old client must be refused, list what it sends by reading it, and run it: the released script is kept so that it can be tried. A refusal for an old client is written in the form that client shows, and what it does with the words afterwards is read from its code too.


## 2026-12-26: one reader of four was put right, and the question had no owner

- **Expected:** a job works from the message it was made for, however much is written while it waits.
- **Happened:** a review of 0.9.97 found that a waiting job lost its own message, and with it its file, when the owner wrote on. The place it had looked at was mended: it asks for the message by its id. Two others, the split into asks and the choice of a folder, went on taking the newest message of the thread, and a fourth looked for the right one among the last hundred. Twelve days later two readers of the code found it: a job for a book that waited could be split into the asks of a later message, so that the book got no work and its job ended as done.
- **Wrong idea:** that a fault is mended where it was seen. The four places answered one question, "which message is this job for?", each in its own way, and nothing said that it was one question. The tests asked the console for the right message themselves, which showed that it can be had, not that anybody asks for it.
- **Rule:** when a fault is a wrong answer to a question, look for everyone who answers it, give the question one owner, and let a test fail when another place answers it. Then make each caller go wrong on purpose, one at a time: a suite that still passes has not looked at that caller.


## 2026-12-26: a test that failed from a day on

- **Expected:** a suite that passed on a commit passes on it again.
- **Happened:** four days after a release, a test of the sign-in page failed on that same released commit. Its stand-in for a tool said the sign-in ends on a day in December 2026; the day had passed, and the page rightly no longer showed it as signed in.
- **Wrong idea:** that a date written in a test is only data. Compared with the clock, it is a day on which the test ends.
- **Rule:** a date a test compares with the real clock is made from the clock, or lies so far off that it is never met. When an untouched test fails, run it on the released commit before looking for the fault in the change.


## 2026-12-26: the newest message stood behind the box, and every test of the page passed

- **Expected:** a thread opens at its last message, and a message just sent can be seen.
- **Happened:** on a phone's width both ended behind the message box, which stands over the foot of the page. The page scrolled the message to the edge of the window, where the box is. The tests asked whether the message was in the page; none asked whether it could be seen. It was found by looking at a picture of a staging page, taken for another reason.
- **Wrong idea:** that what is in the page is on the screen.
- **Rule:** a test of what he sees asks where it stands: inside the window, and under nothing. A release that touches a page is looked at, at a phone's size, once with something sent.

## 2026-12-26: silence was taken for an end

- **Expected:** a job whose runner stopped answering is put back after three minutes and carried on by the next free runner.
- **What happened:** found by reading, not by an accident: when only the network between the machines fails, the first run goes on working, and its job was handed out a second time. Both then did the same work, and whichever answered first ended the job. A script of a routine never said it was alive, so one longer than three minutes was started again beside itself.
- **Wrong mental model:** "no sign of life means dead". Silence says something about the line, not about the work.
- **Rule:** something that may have changed the world is started again only when its first run is known to have ended, or when the owner says so. What is not known is shown as not known.

## 2026-12-26: a reviewer was called silent when the asker had stopped it

- **Expected:** another maker's model reads a release before it ships.
- **What happened:** it was started with a time limit of under ten minutes and told to print only at the end. It was still reading and thinking when the limit ended it, twice, and the report said it "gave no answer"; the size of the change was then named as the cause. With forty minutes it finished in 13, 15 and 18, and it found a right the console lacked.
- **Wrong mental model:** "nothing printed" means "nothing happening", and the first explanation that fits is the cause.
- **Rule:** before saying that a tool failed, read its own log, and check whether your own limit ended it. A long reading prints as it goes.

## 2026-12-26: Stop left something running

- **Expected:** Stop ends a job and everything it started, as its button says.
- **What happened:** a trial on Linux showed that a program a command had put in the background was no longer in the run's process tree nor in its process group, and went on writing after the job was shown as stopped.
- **Wrong mental model:** "the tree is everything". A process that lets go of its parent leaves the tree; it still carries the environment it was started with.
- **Rule:** find what a run started by a mark the run gave it, not by who its parent is. And say "stopped" only after looking.
