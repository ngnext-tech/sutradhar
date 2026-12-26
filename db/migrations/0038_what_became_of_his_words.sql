-- Sutradhar 0038: what became of his words (docs/LIVE.md).
--
-- message_runs   one row for each time a message of the owner's was given to a run that was already at work.
--     turn         the message's own queued job. It stays queued until the run has accounted for the message, so words
--                  given to a run that then dies are simply the next turn. Null: passed on from another thread.
--     offered_at   written to the running tool. Null: passed on, not fetched by its runner yet.
--     taken_at     the tool put it into its conversation (it repeats the message back when it does).
--     account      what the run said became of it as it ended: done, needs you, not mine. Null: it never said.
--     interrupt    the owner asked that the command running now be stopped so that this is read at once.
-- run_steps      what a run did, step by step, in a few words each (the tool, and its description, file or pattern; never
--                a command, an address or a prompt, which can hold a secret). Kept 14 days.
--
-- Tables are only added, so the version before runs on this database as it is.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table message_runs (
  message     uuid not null,
  run         uuid not null,
  job         uuid not null references jobs(id),
  turn        uuid references jobs(id),
  offered_at  timestamptz,
  taken_at    timestamptz,
  account     text check (account in ('done', 'needs you', 'not mine')),
  said        text not null default '',
  interrupt   boolean not null default false,
  made_at     timestamptz not null default now(),
  primary key (message, run)
);
create index message_runs_job on message_runs (job);
create index message_runs_turn on message_runs (turn) where turn is not null;

create table run_steps (
  run   uuid not null,
  n     integer not null,
  job   uuid not null references jobs(id),
  at    timestamptz not null default now(),
  step  text not null,
  primary key (run, n)
);
create index run_steps_job on run_steps (job, at);
create index run_steps_old on run_steps (at);

reset role;
grant select on sutradhar.message_runs, sutradhar.run_steps to sutradhar_writer;
grant insert, update on sutradhar.message_runs to sutradhar_relay;
grant insert, delete on sutradhar.run_steps to sutradhar_relay;
