-- Sutradhar 0004: the double-question method.
--
-- risk_rules: how each type of high-risk action is treated. Seeded "ask twice"; from then
--             on a row changes only by the owner's answer on the console.
-- approvals:  one row per action an agent was stopped on. One approval lets that exact
--             action run once.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table risk_rules (
  action_type text primary key,
  treatment   text not null check (treatment in ('never ask', 'always ask', 'ask twice')),
  decided_by  text not null,                 -- 'seed', or 'owner'
  decided_at  timestamptz not null default now(),
  note        text not null default ''
);

insert into risk_rules (action_type, treatment, decided_by, note) values
  ('delete',     'ask twice', 'seed', 'Deleting anything: files, git history, data, remote items'),
  ('pay',        'ask twice', 'seed', 'Paying or buying'),
  ('post',       'ask twice', 'seed', 'Posting publicly or sending in the owner''s name; pushing code'),
  ('production', 'ask twice', 'seed', 'Changing production: services, deploys, DNS');

create table approvals (
  id            uuid primary key,
  action_type   text not null,
  fingerprint   text not null,               -- sha256 of the type and the exact action
  summary       text not null,
  detail        jsonb not null default '{}',
  requested_by  text not null references writers(name),
  requested_at  timestamptz not null default now(),
  job_id        uuid,
  first_of_type boolean not null default false,
  needed        integer not null check (needed in (1, 2)),
  confirmations integer not null default 0,
  state         text not null default 'pending'
                check (state in ('pending', 'approved', 'refused', 'used')),
  answer        text not null default '',
  decided_at    timestamptz,
  used_at       timestamptz
);
create index approvals_lookup on approvals (requested_by, fingerprint, requested_at desc);
create index approvals_pending on approvals (requested_at) where state = 'pending';

reset role;
grant select on sutradhar.risk_rules, sutradhar.approvals to sutradhar_writer;
grant insert, update on sutradhar.risk_rules, sutradhar.approvals to sutradhar_relay;
