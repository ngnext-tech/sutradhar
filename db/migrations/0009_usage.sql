-- Sutradhar 0009: what each session spent in tokens, and which session a fork came from.
--
-- Derived, like 0008: read from the transcripts in the archive and rebuilt from them at
-- will. The one exception is marked: figures taken over from the owner's corpus for
-- sessions whose transcript no longer exists anywhere (origin 'corpus').

set local role sutradhar_owner;
set local search_path = sutradhar;

-- A unit of spend as one session's file holds it. The same unit may be listed by several
-- sessions (a resumed or forked session repeats what an earlier one holds): the report
-- counts it once, for the earliest. See sutradhar_memory/usage.py.
create table mem_use (
  session     text not null,
  unit        text not null,            -- c:<answer id> (claude) | x:<step> (codex) | corpus:<model> (taken over whole)
  model       text not null default '',
  at          timestamptz,
  fresh       bigint not null default 0,   -- input that was not read from a cache
  cache_read  bigint not null default 0,
  cache_write bigint not null default 0,
  output      bigint not null default 0,
  reasoning   bigint not null default 0,   -- part of output where the CLI reports it; never added again
  total       bigint not null default 0,   -- the CLI's own total for the unit, where it gives one
  origin      text not null default 'file',  -- file | corpus
  primary key (session, unit)
);
create index mem_use_unit on mem_use (unit);

alter table mem_sessions
  add column parent      text not null default '',   -- the session a fork or a spawned subagent came from
  add column started     timestamptz,                -- when the session says it began (its month in the report)
  add column first_model text not null default '';   -- for spend recorded before the session names a model

alter table mem_files
  add column use_loaded bigint not null default 0,   -- bytes read so far for usage
  add column use_state  jsonb;                       -- what the usage reader carries from one pass to the next

reset role;
grant select on sutradhar.mem_use to sutradhar_writer;
grant insert, update, delete on sutradhar.mem_use to sutradhar_relay;
