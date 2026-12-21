# The console's layout

Status: built in 0.9.68; fixes from the screen review in 0.9.69. Code: `sutradhar_console/templates/base.html`, `_side.html`, `_siderow.html`, `_threads.html`, `thread.html`, `sutradhar_console/static/app.css` and `app.js` (the frame), `sutradhar_console/app.py` (`sidebar`, `agent_panel`, `usage_now`, `runner_state`, the route `/talk/{agent}/pin`). Tests: `tests/test_console.py` (`test_the_frame_lists_agents_pinned_first_then_by_activity_and_the_panel_shows_one`, `test_ago_and_initials`).

## Why

Until 0.9.67 the console was four tabs at the foot of the screen (Waiting, Talk, Search, Activity), and an agent was reached through a list. With many agents, each with threads, the owner had to go through the list to see who was working, who was waiting on him, and what each had been asked. The layout now follows the shape owners already know from chat apps: the agents down the side, the conversation in the middle, the agent's own details beside it.

## The frame

- **Sidebar**, on every page:
  - "Waiting on you", with how many tickets and approvals wait on the owner;
  - the agents he pinned, in the order he pinned them;
  - then every other agent, the one spoken with last first; the list moves by itself while a page stands open (1.1.6). A row opens the agent's last active thread; until 1.1.6 it opened its first, however old.
  - Each agent row shows:
    - a dot for its runner: **awake** (it asked for work in the last 30 seconds), **asleep** (in the last three hours: a laptop with its lid shut), or **down**;
    - how many things of its wait on the owner;
    - "working" while one of its jobs runs;
    - otherwise how long ago it was last spoken with.
  - The agents scroll; below them, always in view: Search, Activity, Routines.
  - At the foot, the owner's menu:
    - usage per tool (the fullest window each runner last reported, and when it resets);
    - Tools (each subscription's usage, sign in again, update: `docs/TOOLS.md`), his rules, Settings, notifications, sign out.
  - On a wide screen the sidebar narrows to a rail of avatars, remembered on that device.
  - The standby console on the second machine (`docs/INSTALL.md`) draws the same frame with less in it: "Waiting on you" counts tickets only, there are no agents, approvals, usage or owner's menu, and the other pages are listed as needing the server (or lead to the main console while it is reachable), with Sign out at the foot.
- **Centre**: the page. On an agent's thread:
  - a title pill at the top: the agent and the thread's title;
  - the messages: the owner's on the right in dark, the agent's on the left;
  - what the console itself says (a session started from the notes, a question about which ticket a reply is for) as a grey line in the stream;
  - a link an agent writes as `[label](target)` shows its label: a file on the server opens in the console (a `:line` after the path is kept as the link's title), a web address opens in a new tab, anything else is shown as its label. A numbered list keeps its numbers when its items stand apart;
  - approval requests as cards;
  - the message box pinned at the foot. Enter sends where there is a keyboard, Shift+Enter makes a new line; on a touch screen the send button sends.
- **Panel** of the agent, opened from the title pill:
  - its role;
  - **Threads**: the thread list and this thread's notes. The last active stands first and the list moves by itself: a thread the agent is working in now ("working"), then by the last word said or the last request for the owner's yes, whichever is later; a thread with such a request says how many. A scheduled run is not counted as work in a thread; what it says there is. A thread opened and never written in is listed only while it is the one open (1.1.6);
  - **Activity**: its work, running, waiting and lately ended;
  - **Files**: files named in what it said lately;
  - its machine and whether it is awake;
  - the folder it works in;
  - pin or unpin.
  - The thread list and the title follow a new message without a reload.

An agent's number in the sidebar counts the tickets it put in his hands and its requests for approval; a "Waiting on you" card stays in view at the top of its thread, just below the header bar however far the thread is scrolled (with many items it scrolls within a few lines of its own, never over the thread), each item a link, and a link from it to an approval lands with the approval's heading below the bar and the card, and follows the page as it changes, so the number is explained where he lands; its panel's Activity lists them too (0.9.83).

## Sizes

| Width | Sidebar | Panel |
|---|---|---|
| over 1180 px | beside the page | beside the thread; its button hides or shows it, remembered on that device |
| 901 to 1180 px | beside the page | a sheet over the thread from the right |
| up to 900 px (a phone) | a drawer from the left over a dimmed page, with a close button; every page has the menu button at its top | full screen with a close button; the owner's menu is a sheet from the bottom |

Every part opens without the script too: the menu button and the title pill are links to `#side` and `#panel`, which the stylesheet shows. The script adds the backdrop, Escape to close, and the panel's parts as tabs.

## Get started

A page for a new installation (`/welcome`, `setup_steps` in `sutradhar_console/app.py`): what is still to do, in order, each step with why it matters and a link to where it is done. Needed: naming the server, answering whether the server's transcripts are copied, choosing a tool for Sutradhar's own small jobs, a first agent, a runner taking work. Advised: the chief, the agent that reads what goes out, notifications on a device. Each is judged by the same readers the tool itself uses, so an answer it does not take leaves the step open. It is read from the installation each time; a sidebar row with the number of needed steps left stands under "Waiting on you" while any is open, and a failure reading them never takes a page down. A new installation with no agent file opens on it.

## Settings


The Settings page (from the owner's menu) is in sections: General, Machines, Tools, Permissions, Review, Usage and limits, Notifications, Updates, Background work, Changes. A narrow column of sections stands on the left, under the title, the search box and the machine switch; on a phone the sections are a row of links at the top. The agents' list left the page in 0.9.83 (the sidebar has them).
- Each setting is a row in his words: a plain label and the first sentence of its description (the whole of it on hover). Its value is said against the default: nothing when it is the default, "Changed from 30 minutes" with Reset when it is not, "set for laptop: 3" when a machine has its own value (whether that runner takes it depends on how it was started, which the runner's view says), and on a runner's view, which offers only the settings a runner reads for itself, when the page holds no value for it, that its own machine's settings file decides, else the default, and what the server's own file says, which a runner on the server uses (and that a runner started with --parallel uses that number instead). A value kept for a runner on a setting no runner reads (saved there before 0.9.83) shows on that runner's view, says it changes nothing, and has Reset. A value for a runner on another machine reaches it only if that runner keeps a working copy. The key, the file, where the value comes from and the environment variable are behind Details. No key, path or runner name shows before Details is opened, and a length of time shows in minutes or hours whenever it is a whole number of them (a test reads the drawn page, the values in its boxes included). A setting the page has no section for stands under Other.
- The control fits the setting: a yes or no is a switch (a tap on its name changes nothing); a count is a stepper; a length of time is typed as it is said ("45 minutes", "2 hours", "30 seconds"; a number with no unit is refused, and a setting kept in minutes takes whole minutes, which its refusal says) and kept in the setting's own unit; a choice, an agent from the list, or text.
- Changes are sentences ("You changed “Jobs one agent works on at once” on laptop from 2 to 3. 9 Dec, 11:20", in the reader's own time, or the installation's named zone without the script) with Undo, which puts back the value the page showed and is a change of its own (a record changed since, or an old change that cannot be told apart, is refused; Undo stays on the machine being looked at); a value before that the setting no longer takes is refused with the reason. The last fifteen are listed; older ones stay in `settings-backups/changes.jsonl`. A change the settings file does not hold (now, or when the next change of that setting was made) is marked **Changed since** when the record proves the save was written and the setting was changed outside the page after it (a hand edit of the file); otherwise **Not held**, with both causes it can have: the save was not written, or it was and the setting was changed outside the page (`docs/SETTINGS.md`). A save made on the page brings the row's Reset and the list up to date at once. A length of time saves like any other box, when he leaves the box. A page left with a row typed into and not yet saved asks first, where the browser allows it (a phone's browser may leave without asking). A save refused because the settings file cannot be used says so without its path, on the page and in the row alike.
- Usage and limits: each tool's share of its window, what waits for a limit, what is carried on with another tool. Notifications (moved from Activity): this device on or off, a test, and every device with notifications on, with when its push service last accepted one (a device offline for more than a day may never get it). Updates: the version each machine runs, the console's and each runner's as it says when it asks for work (a runner before 0.9.83 says nothing, and is listed as older), and a plain line when they differ. The machine switch says which entry is the server and which a runner. Notices that offer an action (a limit, a carry-on) always show; when there are more than two notices, the plain warnings fold into one line that opens.
- A change is saved as it is made and says "Saved" in its row; without the script each row has its Save button. A refusal says why in the row.
- The machine switch under the title picks the machine: the server, or one runner, whose own values are then shown and saved (`docs/SETTINGS.md`).
- A search box narrows the rows.
- Background work: what the console does by itself, each piece with when it last ran, or since when it fails and what is not happening meanwhile (the next section).

## Background work: a piece that fails is said

The console does a few things nobody asks it for. Once a minute it looks at work that is not moving (a job whose runner stopped is put back, the owner is told of a runner that is off, of a job that runs long, of a sign-in that ended). Twice a minute it looks at the clock for routines. With search on, it reads every minute what is new in the session history and what was spent in tokens, and every five minutes Sutradhar's own files. Those times are not settings.

- **Each is a task of its own** (`sutradhar_console/background.py`). A task that fails is logged with its name, counted, and tried again at its next turn; the tasks beside it still run. Before, both loops caught every error and said nothing, so one fault in the minute's look would have stopped all of it, every minute, with no line anywhere.
- **The owner is told once** when a task has failed five times in a row (`background_tell_after`; none: never), in the console's own thread and on his phone: which piece, how often, and what is not happening until it works. He is told once more when it works again. If telling fails too (the database may be what is down), it is tried again at the task's next turn.
- **The Settings page shows each task** under Background work: "Last ran 2 minutes ago and took under a second", or "Failing: 7 times in a row, for 6 minutes. It last worked 8 minutes ago. Until it works again, ...". A file search could not read is a note there ("2 files could not be read"), not a failure.
- **An error is said by its kind and its place** in Sutradhar's own code (`KeyError at app.py:402`; a database error with its class), never by its words: an error's words can carry what was being read or written.
- **The threads belong to the console's run.** They start when it starts. When it ends, a stop event wakes every loop, each thread is waited for (ten seconds in all), and then the database pool is closed; a thread still in the middle of a long step is named in the log. The sender of notifications and the routines' clock start no thread by being made. One console process, as before.

**One way of logging.** The console says what happened through Python's `logging`, to standard output, as `LEVEL area: what happened` (`INFO tools: the owner pressed signin for grok on lab`, `WARNING background: sweep failed, 3 in a row (KeyError at app.py:402)`); under systemd the journal adds the time. The areas are the words its lines began with before (`tools:`, `push:`, `routines:`, `cards:`, `files:`, `access:`) and `background:`, `jobs:`, `tickets:`, `reviews:`, `setup:`, `console:`. What a tool answered when a machine asked it about itself is one line each time (`tools: grok on lab: signed in, version 1.0.116, usage not read`): whether it is there, what it said of its sign-in that time, its version, whether its usage was read, a problem it named with any address taken out; never the account or the plan.

## Pins

The pinned agents are kept in `state/pins.json` in the data folder: a list of names, nothing else.

## Limits

- The sidebar's counts and dots follow what happens while a page stands open, as the thread and its panel do.
- A runner's state is known from its requests for work since the console last started. Right after a restart every runner reads as asleep for a few seconds.
- Usage per tool is what runners last reported; the record keeps it over a console restart (migration 0026). A tool no runner has reported reads "not reported".
- Files lists paths named in the agent's last 80 messages, as links; a file on another machine opens once that machine has sent it (0.9.97, the last section) or an agent there has attached it.

## Activity: running jobs, and Stop (0.9.86)

The Activity page lists jobs: every running one, however many came after it, and the 40 newest. A running one says since when, in the reader's own time, and, for a `claude` run on a machine whose owner said its transcripts may go to the server (`copy_transcripts` all), what it is doing now: the name of its last tool call with what it was told the call does, or the file it is at (never a command, an address or a prompt), or its last words. It has a Stop button when its runner is 0.9.86 or later. Stop ends the job and every process it started, the command running at that moment too (until 1.1.4, on Linux, a command `claude` had already started went on to its own end; what a command deliberately set loose still does; for `grok`, the CLI and what it started; a tool process grok's own background leader runs is outside it) at the runner's next sign of life, within half a minute while a model runs; a step that cannot be ended half way (the check's own test, splitting a message) finishes first, and nothing after it starts; a job put back before its runner could end it is not started again. The job ends as failed, "stopped by the owner", and its ticket says he stopped it. A turn of a chat thread he stopped leaves the thread in the session it ran in, a new one too: his next message carries on in it (a `claude` run always names its session; a tool that named none leaves the next turn to start from the notes). A job that has run longer than `long_job_minutes` is told to him once, with a link to its line (what it is doing stays on the console, never in a notification); with `job_timeout_seconds` set to `none` that is how a long job is known (0.9.86). Codex and Grok name their session only when they end, so their runs show no step while running.

## Waiting on you: proposals approved in groups (0.9.88)

An agent asked to sort what waits on the owner proposes one outcome per ticket, with its reason:

```
sut set T-0001 'proposal={"outcome": "drop", "reason": "About a venture that is paused."}'
```

- Outcomes: `done`, `drop`, `merge` (with `merge_into`, a ticket that is not closed), `agent` (with the agent's `next_step`), `answer` (with the `recommendation` he would be saying yes to). `{}` takes a proposal back. The ledger refuses a proposal without a reason or without what its outcome needs.
- The Waiting page shows these tickets under "Proposed for you", one group per outcome, each ticket ticked. He unticks what he wants to keep and approves the group. Each ticket is carried out alone, in his name, with the reason in its log: a merge also notes the ticket it went into; a hand-back opens the ticket with the agent's next step and starts the agent that last worked it (else the chief; work handed on for the ticket counts, `docs/INTAKE.md`, section 5) on it; a recommendation taken is his Answer and starts work as one does.
- A ticket changed after his page showed it is left for him, and the page names it; the others in the group still go.
- One approval carries out every ticked ticket, however many (until 0.9.89 the first 200), each in a transaction of its own. The notice after it names the tickets done (the first 150, then how many more) and each one not done with why; when those are more than the notice holds, it names as many as fit, whole, and says how many more were left as they were. They stay listed under their group. The notice names and counts only tickets whose proposal he approved in the last ten minutes, as the ledger records it (the event that carried the proposal out, marked `payload.approved`), whatever the page's address says: a note of his on another ticket is not an approval, and a count in the address that is not plain digits is left out (0.9.89).
- A proposed ticket marked urgent stands in its group, is marked urgent there, and counts in the page's urgent number (0.9.89).
- A hand-back's next step is given to the agent whole. A proposal whose next step is longer than 4,000 characters is refused when it is made, where the agent can shorten it or put the rest in a note; nothing is cut when he approves (until 0.9.89 it was cut at 1,000).

## Photos and files, the waiting list, a ticket by its number (0.9.90)

The owner said there was no way to give a screenshot, that what waits on him could not be sorted or narrowed, and that a ticket he was told about by its number was hard to reach. The first was built and could not be found: a "+" beside the message box, the word "Attach" on a ticket's page, nothing on the waiting list where he answers; and what he sent was shown as its path on the server. The whole console was then looked at as he uses it, at 390 and 1440 pixels, against made-up tickets.

**Giving a photo or a file.** Two controls, "Photo" and "File" (their signs alone beside a thread's message box), stand where he writes to an agent: the message box of a thread, the answer box of a ticket's page, each row of the waiting list (not on a ticket under "Proposed for you", which is answered on its own page; not on the standby console, which keeps his words until the server is back and takes no files). Tab reaches them and Enter or Space opens the picker. An approval card has none: his words on an approval are kept with it and are not given to the step it lets through, so a picture there would reach nobody. "Photo" asks the device for pictures and video; what a device then offers is its maker's doing (on the owner's Android phone, the gallery; 0.9.90's one control, which asked for any file, got the camera and the file manager there). "File" asks for any file: a phone opens its file manager. They are two because a phone answers the two asks differently: asked for any file, an Android phone offers its camera and its file manager and no gallery, which is what 0.9.90's one control did (0.9.92). On a desk both open the file dialog, the first narrowed to pictures and video. What each kind of phone shows is its own maker's doing and was not tried on a phone before 0.9.92 went out: the owner's own phone is the check. A picture copied elsewhere is pasted with the keyboard; a file is dropped anywhere on the page and goes to the nearest of these boxes (the thread's, the page's one answer box, the one row that stands open and in sight; never a row narrowed out of sight or already answered), and a file dropped where there is none is not opened in place of the page. A picture of a kind the browser draws (PNG, JPEG, GIF, WebP, AVIF, BMP; not a phone's HEIC, which is shown by its name) is shown as the picture while it is sent, with its name and size; after sending, the line `Attached: PATH (size)` in a message or in a ticket's log is drawn as the picture (a file of another kind as its name), and a picture opens large over the page, with a way to open it alone and to download it. The words stored are unchanged: an agent still reads the path. A picture pasted from the clipboard, which every browser names `image.png`, is given a name with the time. A paste that carries words (cells copied from a spreadsheet come with a picture of themselves) is a paste of the words. A file the server did not take (an empty one, a full disk) stays on the form, marked, and the form is not sent until he takes it off (and gives it again, if he still wants it sent). What is pasted or dropped inside a form that takes no files (an approval's words, a search box), or on a card that takes none (an approval, a row not open, a row already answered), goes nowhere: never to another ticket's box. The same holds for a file dropped on the card of what waits at the top of a thread, the sidebar, the panel or the bar. A paste has no place of its own: outside a form it goes to the nearest box, wherever the cursor was left. Giving a file needs the page's script; without it the control is not offered.

Known limit, to be lifted in a later release: a file is on the server from the moment its last piece arrives, before the message that names it is sent. Taking it back off an unsent message (the cross on its thumbnail) takes it off the message only: the copy on the server stays in the folder of given files, named by no message, until it is removed there by hand; taking it back while it is still being sent does not stop the sending. Lifting this needs the page to tell the server that a file was taken back.

**The waiting list** (as it was until 0.9.99; the last section of this document says what it is now). One list, not a section per lane: as the server gives it, what is urgent, then what has a day (the nearest first), then what has waited longest. A row shows the ticket's number and title, what it needs, and small marks (urgent, the day it is due and whether that is near or past, its area, how long ago it was asked); it opens where it stands, with the answer box, and links to the ticket's own page. Above the list: a box that finds by a word or by a ticket's number written any way ("244", "t244", "T-0244"); marks to narrow to all, urgent, approvals, due soon, or one area, each with its count as the page stands now (a ticket answered a moment ago is no longer counted); and a sort (urgent first, newest, oldest, due date, ticket number). The marks and the sort stay in view while the list scrolls. The sort he chose is kept on the device; a mark is not: every visit begins with all of it, so nothing that waits on him is out of sight because of a choice made on an earlier visit. Narrowing and sorting need the page's script; without it the list stands in the server's order and every form works. The find box and the marks narrow the tickets an agent made a proposal for as well ("Proposed for you"): a proposal narrowed out of sight is not approved with its group. A day in a ticket's `asked` or `due` field is read when the field starts with one (`2026-12-03`); a due field in other words is shown as written, whole, and sorts last. After he answers a row it stays where it was, with what became of his answer, until he next finds, narrows or sorts; the heading and the marks count without it at once. A group of proposals says how many of it stand in sight and ticked ("1 of 2"): that many are approved with it.

**A ticket by its number.** On the search page (reached from the sidebar and, on a narrow screen, from the bar at the top of every page but a thread's), a ticket's number alone opens the ticket: `T-0244`, `t244`, `#244` or `244`. In double quotes it is searched for; a number no ticket has is searched for; and with "Session history" or "Sutradhar's files" chosen it is searched for there. A ticket's number written in a message, a log, a need or a search result is a link to it. The "/" key goes to the box that finds.

**Words.**
- An approval says what the agent wants in words ("wants to delete files"), with the rules' own name for the kind beside it, small. One that needs two presses says so before the first and counts after it (1 of 2), on the card and on the button. The words for a kind name what the kind most often is and its other cases; under them stands what he approves: a shell command whole, or for anything else (an action through a connector, a change to one file or to several) the first line of it the check made; and every card leads to a page that holds the whole record of what it asks to do (`docs/GATE.md`). After a press he is brought back to that card, not to the top of the page. Changing how that kind is asked from now on stands behind a box to tick under the buttons: it is taken only with the box ticked, and saved only when the request is settled, so on a request that needs two it is chosen with the last Approve; the card says which (`docs/GATE.md`).
- His own messages and log entries are "You". A ticket's state is said in words (Waiting on you, In hand, Waiting on someone else, Done, Dropped) with the stored word in the title. A time is said as a person would (the hour for today, "Yesterday", the day, the year only when it is another), the whole of it in the title.
- A log entry shows what was said, and below it, smaller, each field the entry changed.
- The page is called "Waiting on you" everywhere (its heading said "Waiting on me" while the sidebar said "you").

**On a phone.** Nothing is wider than the screen (the Settings page was). A field is never smaller than the size below which a phone enlarges the page when it is touched. The bar at the top stays in view, with the menu and the search.

## An agent's answer in a phone's column (0.9.93)

The owner sent the chief a screenshot of one of its own answers on his phone and asked what was wrong with it. Five things, and what each became:

- **A whole commit id ran to the edge and left a piece on the next line.** An id of 40 characters written as code (a commit; a file's checksum of that kind is treated the same) is shown by its first 12 with a dotted line under it; a press copies all of it (where the device does not let the page copy, the press shows it whole to be selected). The whole id is in the title too.
- **A label, its chip and the sentence after it stood on three lines.** A piece of code longer than a short word (a path, an address) dropped whole to a line of its own because it did not fit after the label. It now goes on from where the words before it stop and breaks where the line ends. A short piece (`review_baselines`) is kept whole.
- **The header cut the thread's title, and text scrolled under it cut mid-letter.** On a narrow screen the agent's name is left out of the header (the round sign beside it says whose thread it is) and the title has the room; what scrolls under the header fades out. A thread is named by the first words he said in it, without the lines of files he gave with them ("A file you gave" when he gave only files). A line counts as a file's only whole, as the page writes it: a path, then the size in brackets as the console writes a size ("12.5 KB"). Those lines are taken out of the whole message first, and the title is made from the first 400 characters of what is left, so a file's line is never cut and then mistaken for his words, nor his words for a piece of one. Anything else is his words, also a sentence of his that begins with the same word. Two agents whose names begin alike have the same sign: on a narrow screen their threads are told apart by the title and by the sidebar.
- **The same commit written short and whole in one answer; an address only the machine can open; a setting's internal name.** These are in how an answer is written. Every agent's brief now says that the answer is read on a phone as often as on a PC: a commit as its first 12 characters and once, the whole id only where he must copy it; no address or name that only the machine can use; a setting named as its row on the Settings page names it (`sutradhar_agent/runner.py`, `sessions.py`). A thread already going keeps the brief its session began with; it gets the new one when its session is next begun anew.

## An answer anyone can read; exact values in a plain form (0.9.94)

The owner showed an agent's answer on the screen: correct, and upside down. Three lines of a folder, a scheduled task and a log's path came first; "nothing is needed from you" came last; a box drawn with symbols held two facts nobody needed. He asked for the same answer as a person would say it, and then for both forms at once: the plain one in front, the exact one for whoever wants it, machines included.

**How an answer is written** (every agent's brief, `sutradhar_agent/runner.py` and `sessions.py`):
1. First, in a sentence or two: what happened or what was found, and whether he must do anything.
2. Then what he will see next, and when.
3. Then, each under its own plain label, what was not checked and anything said earlier that was wrong.
4. Last, under "Details, for the record", the evidence, a line each. A reader who stops before the details has lost nothing he has to act on.

A state is said in plain words ("it is set up and has not run yet"), not a tool's. No boxes or rules drawn with symbols.

**One value, two views.** The agent writes an exact value exactly, once, as code, and never a plain name of its own in its place: a name can be wrong, the value cannot, and the record that other agents and the search read stays exact. The console shows the value in a plain form made from the value itself, and a press on it copies the value whole (where the device does not let the page copy, the press shows it whole):

- **A commit** (10 to 40 characters of an id) is asked of the repository the console runs from (`sutradhar_console/commits.py`, `GET /commits?ids=`): the version it carries, its day and time, "running now" for the commit that runs here, and "not in what runs here" for one that is not part of it. Two commits can carry one version, so the version is never shown alone: the day and time tell them apart, and one that was left out says so. Its place among "the changes of its version" is not said: tried, it called the commit a release had shipped "change 11 of 23", because the next version's first work still carried the old number. A commit the console's checkout does not hold (one made on another machine and not yet sent) is not named: its first 12 characters go on being shown, and it is named the next time the page is opened after it arrives. Only a commit's own id is read: the id of a tag is not. When git does not answer whether a commit is part of what runs, neither is said. Two commits made in the same minute also show the first 12 characters of their ids. At most 120 ids are asked for in one drawing of a text, and an id that is not a commit here is not asked of the repository again for a minute. An installation that is not a checkout names none.
- **Known limit of that asking, to be lifted in a later release:** the bound of 120 ids is on one drawing of text (a message, a note), not on the page: a page that receives several long messages asks for each one's ids.
- **A path** longer than a short word is shown as its name and where it lives, from its own parts: `switch.log in sutradhar, app data` for a file under a Windows user's application data, `app in sutradhar, home folder` under a home folder, `sutradhar in work, D drive` on a drive. A path on the server is a link that opens the file, as before (a folder there is not opened, and its whole path is in the link's title). Since 0.9.97 the path of a file on a Windows machine is a link too, to the page that asks that machine for it (the last section); any other path is pressed to be copied. Whose user folder a path lies in is said from the path itself.
- **An exact time**, written with its date and offset (`2026-12-13T17:20:15+05:30`), is shown as a clock reads it on his device (the hour for today, "Yesterday", the day); a press copies the written form. When two times are seconds apart and that is the point, the agent says the difference in words.

What an approval is given, and what a switch moves to, is always the id itself.

Not in this release: tests that drive this script in a browser. (Opening a file that lives on another machine came in 0.9.97, the last section.)

## Three small things seen on a real answer (0.9.95)

0.9.94 was looked at on the owner's own console, on a real answer of the chief, the day it went out:

- **The version was read twice.** The chief wrote "version 0.9.94 at commit" and the id; the console shows that id as "0.9.94 · 14 Dec, 8:59 AM · running now". The brief now says not to write the version beside a commit.
- **The owner's own message made a phone's page wider than its screen.** Under it stands the line of what was searched before answering, and one of the things searched was the whole path of the file he had given. That line now breaks at the edge. The made-up data the release had been checked against held no such line.
- **A file's name in an answer was a download at one press, whatever its size.** The answer named two database dumps of over half a gigabyte each, as links. A file of a kind the page does not show (anything but text of up to 2 MB, the pictures, sound and video it draws, and PDF) now opens a page of its own with its name, its size, when it changed, and a Download to press.

## A file on another machine (0.9.97)

The console opens a file that is on the server. An answer often names one that is not: a drawing in a project folder on a laptop. Until 0.9.97 its path was text to copy, and the file opened only after an agent on that machine attached it.

**What the owner sees.** A path of a file on a Windows machine, written as code in an answer, is a link, and the agent's Files list names it too. A path that begins with a drive letter, or with `\\?\` and a drive letter, is taken for a file when its last part ends in an extension of one to eight letters or digits (`plan.pdf`, also in the top folder of a drive); a path whose last part has none (`D:\work\README`, or a folder) stays a chip that is pressed to be copied, since nothing in a path tells a file with no extension from a folder. A file's page can still be opened for any path by its address (`/file?path=`). Its page says the file is not on the server and offers each of his machines: "Get it from laptop". He presses one; the page says it is asking and looks again by itself every two seconds; when the file has arrived it opens as any file does (shown in the page, or with its size and a Download). A machine that looks asleep is offered too, and said to be asleep. If the machine does not send the file, the page says why in that machine's words and offers to ask again or to ask another.

**How it travels** (`sutradhar_agent/bring.py`, migration 0030):
1. His press makes one request: which runner, which path. The same file asked of the same machine again while a request stands is the same request.
2. That machine's runner looks for requests every four seconds, on a thread of its own, so a runner whose places are all taken still answers.
3. The runner decides, by its own rules, whether the file is sent. It sends it in one signed upload into the console's files folder, where a file an agent attaches goes too; or it answers with the reason.
4. A request not answered in ten minutes is over, for the page and for the machine alike: no runner is asked for it any more, an answer that arrives later is refused (an upload has to end inside the ten minutes), and none keeps an order to send a file later. The page says the machine did not answer and offers to ask again, which is a new request.

**What a machine sends, and never sends.** The console's asking is not enough: a path is text on a page, and an agent can write a page. Each runner applies its own rules to its own files.

| Rule | What it means |
|---|---|
| Only what he asks for | A file is sent when the signed-in owner presses for that file. Nothing is looked for, listed or sent by itself |
| Only from the folders this machine sends from | The setting `files_from` of that machine (`docs/SETTINGS.md`): `work` (the default) is the home folder of the user the runner runs as, the folders of the agents that work on that machine, and the folders of the owner's cards for work there (`docs/SUBJECTS.md`); `home` is the home folder only; `never` sends nothing. A drive or the top of the file system is never such a folder |
| Links are followed first | The path is resolved with every link in it followed, and the rules are read on where it really is |
| Never a hidden folder, never a name that says secret | The rule the console applies to files on the server, written once (`sutradhar_agent/served.py`): a folder or file whose name starts with a dot, and a name that says it holds a secret. Each part of the rule is read wherever it stands in a name, whatever comes before or after it: the words `secret`, `credential`, `passw`, `token`, `private`, `wallet`, `shadow`, `htpasswd`, and the endings of the kinds of file that hold a key (`.pem`, `.key`, `.p12`, `.pfx`, `.kdbx`, `.ovpn`, `.jks`, `.keystore`, `.ppk`, `.env`, a WireGuard `wg*.conf`, the SSH key names, a file that begins `keys.md`), so `server.pem.bak`, `server.pem1` and `server.pem - Copy` are refused as `server.pem` is. Read on the path as it was asked for and as it really is. It is a list of names: a file that holds a secret under a name not on it is not known by this rule, and a file that holds none under a name on it is refused (`tokenizer.py`, `report.keynote`, `shadows.png`) |
| At most 100 MB | One upload. A larger file is refused with the way round it: an agent there puts it on the server |
| Not sent twice | The runner is told the size and time of the copy the console already keeps of that path from that machine; an unchanged file is answered with "the same", and the copy kept opens |

The page itself offers nothing for a path whose name says it is never served, and such a request cannot be made.

**Limits.**
- Each asking of a changed file keeps a new copy in the console's files folder; copies are not cleaned up, as attached files are not.
- A file is read into memory on the runner and sent in one request, which is why 100 MB is the most.
- The console does not know which machine a path is on: it offers every machine, and a machine that does not have the file says so.
- A path on a second Linux machine looks like a path on the server. Its page says there is no such file on the server and offers the machines.
- The name rule reads names, not contents: a secret in a file with a plain name, inside a folder the machine sends from, is sent if he asks for that file.
- A machine switched to 0.9.97 later than the console does not answer until it is switched: the page then says it did not answer.

## What a tap does; three places for every ticket (0.9.99)

A walk through a real installation, signed in as its owner at phone and desktop width, found the console showing him records to operate where it should show what is asked of him. He pressed "Already done" on a release that was out and was told to say something first; he closed a ticket an agent held and could find it only by typing its number into search; its page read "Waiting on you" at the top, as every ticket's did.

**A row says what a tap does.** The four buttons of a waiting row are named by their result: **Send answer**, **Already done, close it**, **Not needed, close it**, **Note only**. One line under them says the rest: sending starts work on the answer, closing needs no words, a note changes nothing. A close with no words is recorded as "Closed as done, with no words added." (or "as not needed"); an answer or a note is his words, so an empty one is still refused. After a tap the row says what became of it and how many are left for him, and the counts at the top and in the sidebar go down.

**The waiting list is in groups.** "This week" first: what is urgent or has a day near or past. Then one group for each area, the fullest first, each folded with its count; the first is open when nothing is due. The marks (one for each area) and the sort went with that release, and are back in another form since 1.1.2 ("Sort and filter on every list", below): a mark for each area stood in one row, on a phone two of them fitted, and the order the server gives is the order he would take them in. The find box stays, takes a word or a ticket's number, and opens the group a match is in. A row shows its title, what is needed, its day, how long ago it was asked and by which agent, and its number last.

**Three places hold every ticket**, as tabs over each of the three pages:

- **For you** (`/waiting`): what waits on him.
- **Work** (`/work`): what his agents hold and what waits on someone else, by area. A ticket on which nothing has moved for `stuck_after_days` (5; `docs/SETTINGS.md`) is stuck, one that waits on someone else included: it stands first in its area with a mark and one line of why (how many days, and which agent touched it last; or that he wrote on it last and nobody picked it up). The areas with something stuck come first and are open; a list of twelve or fewer is shown whole.
- **Finished** (`/finished`): what was closed in the last 30 days, to be read and not answered. What he asked for comes first, each with the proof it was closed on; his agents' own work is folded below it, and what was closed as not needed below that. "What he asked for" is told from the ticket's source or the first words of its ask naming the owner, or from his having opened it; a ticket an agent opened on his word without saying so counts as the agent's own.

The numbers that stood beside agents in the sidebar are gone: they counted the tickets each agent had last put in his hands, and beside the one count of what waits on him they read as a second answer to the same question.

**A ticket's page opens with what matters for its state.** The line at the top leads back to the place the ticket is in (Waiting on you, Work or Finished). Then one heading and one paragraph: "What is asked of you" (the next step) for a ticket that waits on him, "Where it stands" for one an agent holds (it says that nothing is asked of him, then the agents' next step), "The result" (the proof it was closed on, else the last words said) for a finished one. Then the form, with the same named buttons; an Answer is offered only on a ticket that waits on him. "What happened" shows the last three entries, newest first; the whole log, the review's verdict and the ticket's fields are folded under "Everything, from the start" and "The record". Nothing was removed from the page.

**Checked in a browser by the suite.** `tests/test_pages_browser.py` runs the console and presses what a person presses, in Chromium through `playwright` (both named in `requirements-dev.txt`; without them the tests are skipped and say so): an empty answer is refused and changes nothing; one tap closes, the row says so and the counts go down; the find box shows the one row and opens its group; a ticket reached from Work leads back to Work; no page scrolls sideways at 390 px.

**Read by a first-time user before it went out.** The text of the new screens, with made-up tickets, was given to a model of another maker with seven tasks (close an item without typing, send an answer, leave a note, find what is stuck, find what was finished, say whether a ticket an agent holds asks anything of you, find how a ticket got here) and it said where it was unsure. Four of its points were taken: the close button reads "Already done, close it" (it had read "Done, close it" as closing without an answer), the line under a row's buttons says a note changes nothing, the Finished page counts what was closed as not needed too, and a ticket an agent holds says that nothing is asked of him before it gives the agents' next step (that step alone read as an order to him). Its points on the approval card and on what a stuck row can say of its cause are kept for later.

Not built in 0.9.99 (most of it is built in 1.0.1, the next section), and kept then for the release that changes how a ticket behaves: choices of an ask as buttons, a "later" for a ticket, a word of his on finished work opening a new ticket, an Undo after a tap, stuck work going to the chief, and a ticket closing by itself when its evidence is in (`docs/DESIGN.md`, "What has not caught up"). Talk, Search, Activity, Routines and Settings are as they were.

## How a ticket behaves: one tap, later, not right, closed by itself (1.0.1)

0.9.99 changed what the pages say. This release changes what a ticket does, by the owner's rule of 15 Dec 2026: what an agent can finish by itself is never put in his hands; it closes by itself and he can read it; what he has to say about it opens a new ticket.

**Fixed answers are buttons.** An agent that asks a question with a few fixed answers gives them with the ticket: `choices="Do it myself | Use the agency"` (two to four, with ` | ` between them; a list is taken too). Each is a button on the waiting row and on the ticket's page. On the row the box and the other buttons are then folded under "Something else", so the tap is what stands in front of him; on the ticket's page the box stays open under the buttons and reads "Or say it in your words". Such tickets stand under **One tap** on the waiting list, after "This week". A tap sends that answer as his words, with anything he typed under it, and starts the work as any answer does. The button itself carries the answer, so it works with the page's script off; an answer that is not among the ticket's own is refused. His answer clears the choices: they were for that question. The agents' brief tells them to give choices and to write the ticket's title as the question.

**Later.** One tap takes a ticket that waits on him off the list, and out of its count (at the top, in the sidebar, in what `sut now` prints), for `later_days` (7; `docs/SETTINGS.md`), counted in the installation's own time zone, by which the day it comes back is read everywhere. It still waits on him: it stands under **Later** at the foot of the list with the day it is back, and on that day it is on the list again by itself. **Bring back** returns it at once; an answer ends the putting off. A ticket that does not wait on him cannot be put off.

**Not right.** A finished ticket's page has a box, "What is wrong, missing, or should be different?", and one button. His words open a new ticket for whoever did the work (the agent that last worked the finished one, else the chief), titled "Not right: ..." and marked as following it (`follows`); work on it starts at once, as with an answer. The finished ticket gets a note of what he said and stays closed: it is the record of what was delivered. With no agent that worked it and no chief, his words are refused and nothing is recorded.

**A ticket that names its commit closes itself.** A ticket for something that is finished when a commit runs everywhere (a release, a fix that goes out with one) carries `closes_at_commit`, the full commit. Once a minute the console closes each such ticket whose commit runs on the console and on every runner, with that as its evidence and a note that says so. Not while one machine runs something else or has not said what it runs; not with a stage still open; and not past a review that stands in the way of a closing (`docs/REVIEW.md`). That rule is not loosened: a commit the owner has named as trusted starts reviews and clears none. So the ticket of a release he shipped on his own word past a "fix first" is not closed by the console; it stays with the agents, in sight on the Work page (one that waited on him is moved there by the console, once, with the reason, unless what waits is the card of that review, which stays until he answers it), and he closes it with one tap if he wants it gone. Whether naming a commit to ship should also close its ticket is his to decide (`docs/DESIGN.md`, open decisions). The agents' brief says that finished work is never put in his hands for a look.

**Start it now.** On the Work page a ticket an agent holds whose last word is the owner's, with nothing moved since for `stuck_after_days`, is stuck with a reason ("You wrote on it ... and nobody has picked it up") and a button. A tap sends his own last words on it to whoever worked the ticket, else the chief, as an answer is sent. Refused, saying why (in 1.0.1; since 1.0.2 a ticket someone wrote on after him is started at its next step): someone wrote on it after him; it is not with his agents; work on it already waits or runs; answers do not start work in this installation.

Checked in a browser by the suite as well: a tap on a fixed answer.

Not built: an Undo after a tap; stuck work going to the chief by itself; a busy service told apart from a usage limit in the notice; the check of a draft kept behind a draft that is held. Talk, Search, Activity, Routines and Settings are as they were.

## A ticket the agents hold takes his word, or a start, from its own page (1.0.2)

On the day 1.0.1 went out the owner opened the first ticket on the Work page. It had been brought in twelve days before and nobody had started it. Its title asked him to type yes; its page said "Nothing is asked of you"; the words he typed had no button, because Send answer stood only on a ticket that waits on him; and Start it now was offered only where his own words were the last entry in the log, while his yes was inside the text the ticket was brought in with.

**The page says how it stands.** For a ticket the agents hold, the first line is the one the Work page gives for it: "Never started. It has been on the list for 12 days and no agent has worked on it.", "Stuck: nothing has moved for 9 days. Vidur touched it last.", "Vidur moved it today.", or, while work on it waits or runs, who has it now. "Nothing is asked of you" is gone. Under it stands **What was asked**: the ticket's ask, whole, with what he said in it before (an ask that opens with its own title says it once), and then the agents' next step.

**One main button.** On such a page the first button is **Start it now**, or **Tell the agents** while work on the ticket waits or runs. Since 1.3.3, while work waits or runs, the box and its buttons are folded behind one line, "Nothing is needed from you. Say something to the agents anyway": a page that said nothing was needed and still held out a box had him type "proceed", which would have started the work a second time. And what a ticket asks of him is shown as an agent's message is: a full path to a file on the server, written bare or in backticks, is a link that opens the file in the console. With words in the box they are recorded as his and sent on as an answer is, to whoever last worked the ticket, else the chief; they are his approval of the page he read, so the form says which version that was, and a ticket someone changed since is refused as an Answer is. The ticket's next step is left as written: it is what he asks to have done; the day is kept on the ticket (`started`). With no words it is a start and nothing more: the record says "Start it now: tapped, with no words added.", and the agent is told that he tapped, to do the next step, and that the tap approves nothing the ticket does not already hold in his own words; where the next step needs a yes it does not hold, the agent puts the ticket to him with one question. A start with no words is refused while work on the ticket already waits or runs. The two closing buttons and Note only are as before.

**Start it now on every stuck ticket of the agents'.** The Work page offers the button on each ticket an agent holds that is stuck, not only where his words were last. Where they were last, they are sent on, as in 1.0.1. Where someone wrote after him, or nobody ever wrote, his earlier words are not sent again as approval: the tap starts the next step, as above, and the row says which of the two a tap does. A ticket that waits on someone outside had no button on the row (until 1.0.6, which gave every row the closing).

Not built: stuck work going to the chief by itself, so that he need not tap at all.

## A stuck ticket is closed, or started, where it stands on the Work page (1.0.4)

The Work page listed, as stuck, work that had been finished days before and whose tickets nobody had closed: releases from before a ticket closed by itself, and release tickets that stay with the agents because their last review said fix first. Each such row offered one thing, **Start it now**, which would have sent an agent to do finished work again. To close one the owner had to open its page.

A stuck row now carries two buttons: **Start it now**, as before, and beside it, quieter, **Already done, close it**. The second is the owner's own closing, the same one the ticket's page has: it needs no words, it records that he said it is done, and because it is his tap it also closes a ticket an agent may not close past its review. Both act in place: the row says what became of the ticket ("Closed as done. It is under Finished." or "Started. Your agents have it."), its buttons go, and the counts at the top and on the area follow, so a list is cleared tap by tap without the page moving. Without the page's script the first button starts the ticket and opens its page, as before, and the second closes it and comes back to the list.

A ticket that is moving had no buttons on the Work page (until 1.0.6, below).

## A closing from a row that is out of date is not taken (1.0.5)

The Work page is built to stay put while the owner clears it, so a row on screen can be older than its ticket. An agent may in the meantime have turned a stuck ticket into a question for him; his tap on **Already done, close it** on the old row closed the ticket and recorded that he said it was done, and the question never appeared on his list. A review of 1.0.4 found it.

Each row of the Work page now carries the version of the ticket it showed, as the answer box always has. A closing, as done or as not needed, of a ticket that someone other than the owner changed after the page showed it is refused: the row says who changed it and that it was not closed, and its buttons stay. The same holds for the closing buttons on a ticket's own page and on the Waiting list, which already carried the version. The owner's own change in between does not count. A page opened before this release says no version, and its closing is taken as before.

## Every row of the Work page has the closing (1.0.6)

The closing of 1.0.4 stood only on a stuck row, one on which nothing had moved for `stuck_after_days`. The finished work that prompted it was mostly newer than that: releases that had gone out in the last days, whose tickets stay with the agents because their last review said fix first. Their rows were moving, so the button reached none of them.

Every row now carries **Already done, close it**. A stuck row that can be started has it beside **Start it now**, as before. Any other row (one that is moving, one that waits on someone outside) has it alone, quiet, under the title; the title and the line under it open the ticket. It acts in place as in 1.0.4, and the counts follow: a row that was moving leaves the moving count, a stuck one the stuck count. It is the owner's own closing, so the rule of 1.0.5 holds: a ticket someone else changed after the page was drawn is not closed, and the row says so. A ticket with a stage that is not done is not closed as done; the row gives the reason.

Not built: taking a closing back. A ticket closed by mistake is found under Finished, where **Not right** opens a follow-up for whoever worked it.

## Finished work shows the work (1.0.7)

The owner asked for a brochure and was told, rightly, that it was ready in three colours. He could not find it. The three paths in the answer were plain text, because the folder's name had a space in it; the ticket's page gave one of the three, also as text; Finished listed the ticket folded under "your agents' own work", below forty releases of the tool; and the answer ended with the agent's private notes. The test for this release was his: open Finished, see the work, open it.

**Finished is by area.** The area something was last finished in stands first, with its four newest rows and "Show N more". Who asked is no longer guessed at. The area of the tool's own work (the setting `tool_area`) is last and folded, then what was closed as not needed.

**A row says what became of it.** The plain words an agent wrote for the owner come first (a note's text between `PLAIN:` and `TECHNICAL`), else the note the ticket was closed with, else evidence that is a sentence, else the last thing an agent said. Under it stand the files the ticket's evidence names and the web pages it points at.

**The files are shown as what they are** (`sutradhar_console/results.py`): a picture as itself, a PDF by its first page, anything else by its kind, each with its name and size, opened by a press. Only kinds made to be looked at are shown (documents, sheets, slides, pictures, sound, video, archives, Markdown text); a log or a script stays in the record. Only what the console would serve is shown. They stand on the Finished row (three at most; a row of the tool's own area shows none, its proofs being reports and dumps), at the top of a finished ticket's page, and in a thread under the first words of the answer that names them. An answer's "Details, for the record" counts only when nothing above it names a file. The first page of a PDF is drawn by `pdftoppm` (the package `poppler-utils`) when the server has it, once for each version of the file, and kept in the console's files folder under a name that is never served; without it the card says PDF.

**A path with a space in it** is a link in an answer and is read whole from a ticket's evidence. It is told from a command by what stands at each space: never after a file's ending, never before an option or another path; and where the only space is in the file's own name, only for a kind made to be looked at.

**An agent's notes on a thread stay private.** They were taken out of an answer to a message of his, and not out of the answer of a step he had approved, which goes on in the same session. They are now taken out of every answer, kept for the thread, and not shown from answers stored before.

**A start or a Later from a page that is out of date is refused,** as a closing is since 1.0.5: the row carries the version of the ticket it showed, and a tap on a ticket someone else changed since says who changed it and that nothing was done. A page that says no version is taken as before.

## What runs where, and the history of versions (1.0.7)

`/let-through` lists what the second look let run without asking him, with the reason (`docs/GATE.md`, "The second look"); Waiting on you links to it while there is any of the last day.

Settings opens with one line: the version, and whether every machine reports it. It leads to `/versions`.

**What runs where** is each machine's own word: a runner says its version and the commit it was started from each time it asks for work, and its version with each sign of life while it is busy; the page shows when it last did. A machine that has said nothing since the console started is shown as not known, with what it said before; it is never counted as up to date. Two machines on one version from different commits are said to differ; one that does not say its commit (a runner from before 1.0.8, busy since the console started) is named. "On this version since" comes from the note the machine's runner signs on a release's ticket when it starts again after a switch; a note an agent wrote does not count.

**The history** is read from the repository the console runs from (`sutradhar_console/versions.py`): each version with its day, what it brought in the words of its commit, the commits that followed it, and when each machine started on it. A copy that is not a checkout has no history to show and says so.

## Ready to start (1.1.9)

Some work is the agents' own and needs nothing from the owner but his go. It used to stand among the questions, or lie open on Work where nobody began it. It now has a group of its own, **Ready to start**, on "For you" and on "Work" at once, so that he meets it wherever he looks: the title says what would be done, and one tap begins it. An agent puts a ticket there by giving it an answer that starts with "Start": `status=waiting-owner choices="Start it | Not needed"`.

## Sort and filter on every list (1.1.2)

The owner had asked for sorting and narrowing, got them in 0.9.90, and three days later asked where they had gone. 0.9.99 had taken them out with the row of marks that did not fit a phone, and the two pages it added had neither, nor a find box.

**One bar on For you, Work and Finished** (`templates/_find.html`): a box that finds by a word or a ticket's number, and one button, "Sort and filter", that opens a small menu.

- **Sort by** usual order, created, last change ("Finished" on that page), due date, urgency, or ticket number. Every one but the usual order runs both ways, by two buttons that say what each gives ("Oldest first", "Newest first"; for a due date "Soonest first", "Latest first"). Finished has no due date and no urgency: neither says anything of work that is over. A ticket with no due date stands last whichever way the list runs.
- **Show** everything, or only what is urgent, due soon, an approval, stuck, of one area, or of one agent, each with its count. What nothing on the page would match is not offered. The agent is the one that put the ticket in the owner's hands, else the one that wrote on it last.

**With nothing chosen a page stands in its groups**, as before, and every visit begins so. With a sort, a find or a narrowing its rows stand in one list, since an order inside folded groups is not the order asked for, and each row then says its area, when it was created and its number. With **Keep areas together** (since 1.1.5, offered in the menu once something is chosen) the same rows stand under a heading for each area with its count, open and in the order asked for within it; the area whose first ticket comes first in that order stands first. "Later" and "Closed as not needed" are not mixed into that list: their rows are sorted and found where they stand. A line above the list says what is shown and in what order, with Reset beside it, so a list that is not whole never looks whole.

**Nothing chosen outlives the visit** (1.1.5). It is there again only when he comes back to a list from a ticket he opened in it, by the browser's Back or the line at the top of the ticket. Until then a sort was kept on the device for each page, so one sort took the groups away for every later visit. A visit that begins with all of it, in its groups, also keeps nothing that waits on him out of sight because of a choice made before.

**When a ticket was created** is when its first entry was written. A ticket brought in from an older system is as old as the day its ask names, where it names one; all of those were written to the ledger in one go, and that day says nothing about them.

All of it needs the page's script; without it the bar is not drawn. The standby console has its find box, and no menu.

## What each ticket is, on his list (1.2.6)

The owner asked for two things on his Waiting list: that every ticket show what kind it is, so he can narrow the list and close whole groups at once, and that opening a ticket be enough to know what it is, how it came, what it will do, and what he is advised to answer.

**Tags.** Every card shows its area, who raised it ("From You", "From Old list" for a ticket brought in from an older list, "From" an agent's name, "From The console"), and how urgent it is: "Urgent", its day, or "No date". Who raised it is read from the first event in the ticket's log. A tap on a tag (its area, who raised it, "No date", "Urgent") narrows the list to that kind, as the Show menu does; it does not open the card, which opens from its title. The Show menu has "No date" and a "From" group beside "Area" and "Put to you by" (the agent that put it on his list; called "Agent" until 1.2.6).

**A write-up.** A ticket may carry `brief`, written by an agent from the ticket's own log:

```
sut set T-0001 'brief={"what": "...", "how": "...", "yes": "...", "no": "..."}' \
               'proposal={"outcome": "answer", "reason": "...", "recommendation": "..."}'
```

- `what`: what it is, in plain words; `how`: who raised it, when and from what; `yes`: what happens if he says yes; `no`: what happens if he says no or leaves it. Exactly these four, each words of at most 1,200 characters; `{}` takes one back. Anything else is refused when it is written.
- The suggested answer is the ticket's `proposal` (above), so a ticket with both stands in its group under "Proposed for you", where "Read what this is" opens the write-up and "Do just this one" carries out that ticket alone, whatever else in the group is ticked. A ticket narrowed out of sight is never carried out with its group.
- When the ticket has changed since its write-up was written (any change of its fields, not a note), the write-up says it was written before that and may be behind.
- `sut tickets --brief-due` lists the tickets waiting on him with no write-up, or one older than the ticket's last change. It prints nothing when there are none, so a routine can use it as its script and start a model only when there is something to write.

**A job that ends without saying.** When a job leaves its ticket without saying whether it is finished, the chief looks at it first (1.3.2; `docs/INTAKE.md`, section 5): the ticket's page and the Work page say "... the chief, has it", and nothing rings. What the chief cannot look at, or does not settle in two turns, comes back to him, with the reason in the line. Where it comes to him directly, it has the next step "The work on this ended without saying whether it is finished. What it did is in the note below: say what happens next." (and how many earlier runs ended with it). The note still names each job by its number, for whoever needs it.
