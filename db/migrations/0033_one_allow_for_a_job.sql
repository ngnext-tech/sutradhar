-- Sutradhar 0033: one allow for a job (docs/GATE.md, "One allow for a job").
--
-- Until now one request was one action. A request is now a card that holds every step of one job the check stopped, or
-- the agent said it still needs: each is a row here, and the owner's one answer is for all the rows the card showed him.
--   approvals.root_job  the job a piece of work began with. A step he approved runs as a job of its own; what that step
--                       asks for later belongs to the same piece of work.
--   approvals.version   goes up whenever the card changes, so that a yes given to an older card is not taken.
--   approvals.told_at   when he was told of it. A card of a job that still runs is told when the job ends (or after
--                       some minutes), so that he is told once, of the whole card.
--   looks.within        the request whose yes covered this command, for one that ran as a changed form of an approved step.

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table approvals add column root_job uuid;
alter table approvals add column version integer not null default 1;
alter table approvals add column told_at timestamptz default now();
update approvals set root_job = job_id, told_at = requested_at;
create index approvals_root on approvals (root_job) where root_job is not null;

create table approval_acts (
  approval     uuid not null references approvals(id),
  n            integer not null,
  action_type  text not null,
  fingerprint  text not null,
  summary      text not null,
  detail       jsonb not null default '{}',
  scripts      jsonb not null default '[]',    -- the text of each script file the command runs, as the check read it
  cwd          text not null default '',
  why          text not null default '',       -- the agent's own words, when it named the step ahead
  what         text not null default '',       -- one plain sentence, as a model read the command
  needed       integer not null default 1,
  added_at     timestamptz not null default now(),
  used_at      timestamptz,
  dropped_at   timestamptz,                    -- left out of his yes, or taken back by the agent
  dropped_by   text not null default '',       -- 'owner', or the agent
  primary key (approval, n)
);
create index approval_acts_fingerprint on approval_acts (fingerprint);
insert into approval_acts (approval, n, action_type, fingerprint, summary, detail, needed, added_at, used_at)
  select id, 1, action_type, fingerprint, summary, detail, needed, requested_at,
         case when state = 'used' then coalesce(used_at, decided_at, now()) end from approvals;

alter table looks add column within uuid references approvals(id);

reset role;
grant select on sutradhar.approval_acts to sutradhar_writer;
grant insert, update on sutradhar.approval_acts to sutradhar_relay;
