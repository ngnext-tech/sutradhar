-- Sutradhar 0013: threads that keep their context.
--
-- A chat thread was one per agent (`agent/<name>`), and each message started a fresh model
-- session that saw only the last few messages as text. A thread now has a row here: the
-- notes the agent keeps about it (what it is for, what was decided, what is done, what is
-- open, the next step), and the model session it last ran in, so that the next message
-- continues that session where it can and starts a new one from the notes where it cannot.
-- An agent can have more threads than its first: `agent/<name>/<8 hex>`.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table threads (
  name            text primary key check (name ~ '^agent/[^/]+(/[0-9a-f]{8})?$'),
  agent           text not null,
  title           text not null default '' check (length(title) <= 120),
  created_at      timestamptz not null default now(),
  notes           text not null default '' check (length(notes) <= 20000),
  notes_at        timestamptz,
  session         text not null default '',
  session_cli     text not null default '',
  session_runner  text not null default '',
  session_cwd     text not null default '',
  session_at      timestamptz
);
create index threads_agent on threads (agent, created_at);

reset role;
grant select on sutradhar.threads to sutradhar_writer;
grant insert, update on sutradhar.threads to sutradhar_relay;
