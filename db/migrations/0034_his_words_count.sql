-- Sutradhar 0034: the owner's words count (docs/GATE.md, "Your words").
--
-- owner_rules:  what he said about how things are to be treated from now on, as one plain sentence that was read back to
--               him. A sentence is only "offered" until he says yes; "kept" is in force; the rest is the record.
--     effect    'run': what it names runs without asking him; 'ask': it is always asked; 'tell': how work is to be done,
--               told to every agent.
--     kinds     the kinds of action it speaks of, as the check names them (none for 'tell').
--     whole     every action of those kinds, with no limit: no model is needed to apply it.
--     closed    kinds he named that no rule can let through (data, payments, his rules, a folder to be trusted).
-- approvals.settled   how the words he wrote with his yes stand to the command he was shown: '' or 'as shown', or
--                     'change': the command is to be changed first, and as shown it does not run.
-- approvals.question  the one short question he is asked back when that cannot be told.
-- approvals.wanted    how he chose to have a kind treated from now on, with the first of two presses.
-- approval_acts.ruled the sentence of his because of which this step was asked.
-- looks.rules         the rules of his that let a command run.
-- settings_seen       the settings as the console last knew them, so that a change made outside its pages is told to him.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table owner_rules (
  id         uuid primary key,
  state      text not null default 'offered' check (state in ('offered', 'kept', 'declined', 'taken back', 'closed')),
  effect     text not null check (effect in ('run', 'ask', 'tell')),
  kinds      text[] not null default '{}',
  whole      boolean not null default false,
  plain      text not null,
  words      text not null default '',
  closed     text[] not null default '{}',
  approval   uuid references approvals(id),
  offered_at timestamptz not null default now(),
  kept_at    timestamptz,
  ended_at   timestamptz
);
create index owner_rules_kept on owner_rules (kept_at) where state = 'kept';
create index owner_rules_approval on owner_rules (approval) where approval is not null;

alter table approvals add column settled text not null default '' check (settled in ('', 'as shown', 'change'));
alter table approvals add column question text not null default '';
alter table approvals add column wanted jsonb;
alter table approval_acts add column ruled text not null default '';
alter table looks add column rules uuid[] not null default '{}';

create table settings_seen (
  one  boolean primary key default true check (one),
  held jsonb not null,
  at   timestamptz not null default now()
);

reset role;
grant select on sutradhar.owner_rules to sutradhar_writer;
grant insert, update on sutradhar.owner_rules to sutradhar_relay;
grant delete on sutradhar.risk_rules to sutradhar_relay;        -- "Take back" of a rule for one kind
grant select, insert, update on sutradhar.settings_seen to sutradhar_relay;
