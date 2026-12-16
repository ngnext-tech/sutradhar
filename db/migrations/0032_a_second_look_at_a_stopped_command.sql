-- Sutradhar 0032: the second look at a command the check before commands stopped.
--
-- One row for each look (docs/GATE.md, "The second look"): what was asked about, what each model answered, and whether
-- it passed without the owner being asked. What passed is listed for him on the console; for a request he was asked
-- about, `approval` names the card, which shows him the sentence.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table looks (
  id            uuid primary key,
  at            timestamptz not null default now(),
  action_type   text not null,
  fingerprint   text not null,
  summary       text not null,
  detail        jsonb not null default '{}',
  requested_by  text not null references writers(name),
  job_id        uuid,
  passed        boolean not null,
  what          text not null default '',       -- one plain sentence: what the command would change
  answers       jsonb not null default '[]',    -- each model, its verdict, its sentence, its seconds
  approval      uuid references approvals(id)
);
create index looks_passed on looks (at desc) where passed;
create index looks_approval on looks (approval) where approval is not null;

reset role;
grant select on sutradhar.looks to sutradhar_writer;
grant insert, update on sutradhar.looks to sutradhar_relay;
