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

-- The owner's signature, made by the console with his key when he presses: of a "do not ask" for a kind, of a sentence
-- he kept, and of a yes with the steps it was given for. Without it such a row counts for nothing, whoever wrote it.
alter table risk_rules add column mark text not null default '';
alter table owner_rules add column mark text not null default '';
alter table approvals add column mark text not null default '';

create table settings_seen (
  one  boolean primary key default true check (one),
  held jsonb not null,
  at   timestamptz not null default now()
);

-- Only the console writes his rules, his approvals and the queue. The check before commands asks about a command that
-- would write them by another door, but a command can be written in more ways than a pattern knows (a name in a shell
-- variable, a file of SQL, a program). So the tables refuse every login but the console's own: the superuser's too,
-- which an agent with sudo can use. A migration says that it is one.
create function only_the_console() returns trigger language plpgsql as $$
begin
  if coalesce(current_setting('sutradhar.migrating', true), '') <> 'yes' and not exists (
      select 1 from pg_auth_members m join pg_roles r on r.oid = m.roleid join pg_roles u on u.oid = m.member
      where r.rolname = 'sutradhar_relay' and u.rolname = session_user) then
    raise exception 'only the console writes %: the owner changes his rules and answers requests there', tg_table_name;
  end if;
  return null;
end $$;
create trigger only_the_console before insert or update or delete or truncate on risk_rules for each statement execute function only_the_console();
create trigger only_the_console before insert or update or delete or truncate on owner_rules for each statement execute function only_the_console();
create trigger only_the_console before insert or update or delete or truncate on approvals for each statement execute function only_the_console();
create trigger only_the_console before insert or update or delete or truncate on approval_acts for each statement execute function only_the_console();
create trigger only_the_console before insert or update or delete or truncate on jobs for each statement execute function only_the_console();

reset role;
grant select on sutradhar.owner_rules to sutradhar_writer;
grant insert, update on sutradhar.owner_rules to sutradhar_relay;
grant delete on sutradhar.risk_rules to sutradhar_relay;        -- "Take back" of a rule for one kind
grant select, insert, update on sutradhar.settings_seen to sutradhar_relay;
