-- Sutradhar core schema: writers, tickets, signed events, messages, jobs, runs.
-- Applied by `python -m sutradhar_db migrate`, as a database superuser, in one transaction.
--
-- Rules this file enforces by mechanism:
--   * an event is written only through append_event(); nothing has INSERT on the table
--   * the writer of an event is taken from the login role, never from the caller's claim
--   * every event carries an Ed25519 signature that is checked before the row exists
--   * events chain by SHA-256 per ticket and can never be updated or deleted
--   * a ticket's current state is a fold of its events and can be rebuilt from them

do $$
begin
  if not exists (select from pg_roles where rolname = 'sutradhar_owner') then
    create role sutradhar_owner nologin;
  end if;
  if not exists (select from pg_roles where rolname = 'sutradhar_writer') then
    create role sutradhar_writer nologin;
  end if;
end $$;

create schema sutradhar authorization sutradhar_owner;
create table sutradhar.schema_migrations (
  version text primary key,
  applied_at timestamptz not null default now()
);
alter table sutradhar.schema_migrations owner to sutradhar_owner;

-- Signature check. plpython3u is an untrusted language, so this one function is
-- created by the superuser; it uses the distribution's python3-cryptography.
create extension if not exists plpython3u;

create function sutradhar.ed25519_verify(pub bytea, msg bytea, sig bytea) returns boolean
language plpython3u immutable strict as $$
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature
try:
    Ed25519PublicKey.from_public_bytes(pub).verify(sig, msg)
    return True
except (InvalidSignature, ValueError):
    return False
$$;

set local role sutradhar_owner;
set local search_path = sutradhar;

-- ---------------------------------------------------------------- writers

create table writers (
  name       text primary key check (name ~ '^[a-z0-9][a-z0-9-]*$'),
  db_role    name not null unique,
  kind       text not null check (kind in ('owner', 'agent', 'script')),
  created_at timestamptz not null default now(),
  retired_at timestamptz
);

create table writer_keys (
  key_id     text primary key,
  writer     text not null references writers(name),
  pubkey     bytea not null check (octet_length(pubkey) = 32),
  added_at   timestamptz not null default now(),
  retired_at timestamptz
);

-- ---------------------------------------------------------------- tickets

create table tickets (
  id         text primary key check (id ~ '^T-[0-9]{4,}$'),
  fields     jsonb not null,
  status     text generated always as (fields->>'status') stored,
  lane       text generated always as (fields->>'lane') stored,
  title      text generated always as (fields->>'title') stored,
  priority   text generated always as (fields->>'priority') stored,
  last_seq   integer not null,
  head_hash  bytea not null,
  created_at timestamptz not null,
  updated_at timestamptz not null,
  check (status in ('open', 'waiting-owner', 'waiting-outside', 'done', 'dropped'))
);
create index tickets_status_lane on tickets (status, lane);

create sequence ticket_number_seq;

-- ---------------------------------------------------------------- events

create table events (
  id          uuid not null,
  ticket_id   text not null,
  seq         integer not null,
  writer      text not null references writers(name),
  key_id      text not null references writer_keys(key_id),
  kind        text not null,
  at          timestamptz not null,               -- the writer's clock; inside the signed body
  recorded_at timestamptz not null default now(), -- the server's clock; partition key
  body        text not null,                      -- the exact text that was signed
  payload     jsonb not null,
  sig         bytea not null,
  prev_hash   bytea not null,
  hash        bytea not null,
  primary key (recorded_at, id)
) partition by range (recorded_at);
create index events_ticket_seq on events (ticket_id, seq);
create index events_writer_at on events (writer, recorded_at);

-- Uniqueness across partitions: one row per event id, and one per (ticket, seq).
create table event_index (
  id          uuid primary key,
  ticket_id   text not null,
  seq         integer not null,
  recorded_at timestamptz not null,
  unique (ticket_id, seq)
);

-- ---------------------------------------------------------------- messages

create table messages (
  id          uuid not null,
  thread      text not null,
  ticket_id   text,
  sender      text not null references writers(name),
  recipient   text not null,
  body        text not null,
  at          timestamptz not null,
  recorded_at timestamptz not null default now(),
  primary key (recorded_at, id)
) partition by range (recorded_at);
create index messages_thread on messages (thread, recorded_at);
create index messages_ticket on messages (ticket_id, recorded_at) where ticket_id is not null;

create table message_index (
  id          uuid primary key,
  recorded_at timestamptz not null
);

-- ---------------------------------------------------------------- jobs and runs

create table jobs (
  id           uuid primary key,
  kind         text not null,
  ticket_id    text references tickets(id),
  agent        text,
  runner       text,                       -- which machine must take it; null means any
  payload      jsonb not null default '{}',
  state        text not null default 'queued'
               check (state in ('queued', 'claimed', 'done', 'failed', 'cancelled')),
  created_by   text not null references writers(name),
  created_at   timestamptz not null default now(),
  not_before   timestamptz not null default now(),
  claimed_by   text,
  claimed_at   timestamptz,
  heartbeat_at timestamptz,
  finished_at  timestamptz,
  attempts     integer not null default 0,
  result       jsonb
);
create index jobs_queue on jobs (not_before, created_at) where state = 'queued';
create index jobs_ticket on jobs (ticket_id);

create table runs (
  id              uuid primary key,
  job_id          uuid references jobs(id),
  ticket_id       text references tickets(id),
  agent           text,
  runner          text not null,
  cli             text not null,
  model           text,
  cwd             text,
  started_at      timestamptz not null default now(),
  ended_at        timestamptz,
  exit_code       integer,
  transcript_path text,
  summary         text
);
create index runs_ticket on runs (ticket_id, started_at);
create index runs_job on runs (job_id);

-- ---------------------------------------------------------------- partitions

create function ensure_month_partition(p_parent text, p_at timestamptz) returns void
language plpgsql as $$
declare
  m date := date_trunc('month', p_at at time zone 'UTC')::date;
  n text := format('%s_%s', p_parent, to_char(m, 'YYYY_MM'));
begin
  if p_parent not in ('events', 'messages') then
    raise exception 'not a partitioned table: %', p_parent;
  end if;
  if to_regclass(format('sutradhar.%I', n)) is null then
    execute format(
      'create table sutradhar.%I partition of sutradhar.%I for values from (%L) to (%L)',
      n, p_parent, m::text || ' 00:00:00+00', (m + interval '1 month')::date::text || ' 00:00:00+00');
  end if;
end $$;

select ensure_month_partition(t, now() + (i || ' month')::interval)
from unnest(array['events', 'messages']) t, generate_series(0, 2) i;

-- ---------------------------------------------------------------- append-only guard

create function forbid_change() returns trigger language plpgsql as $$
begin
  raise exception '% on % is not allowed: the event log is append-only', tg_op, tg_table_name;
end $$;

create trigger events_append_only before update or delete on events
  for each row execute function forbid_change();
create trigger events_no_truncate before truncate on events
  for each statement execute function forbid_change();

-- ---------------------------------------------------------------- the fold

-- One step of the fold. append_event() and tickets_from_events both use it, so the
-- stored state and the rebuilt state cannot follow different rules.
create function ticket_fold_step(state jsonb, kind text, payload jsonb) returns jsonb
language sql immutable as $$
  select case kind
    when 'ticket.created'  then payload->'fields'
    when 'ticket.imported' then payload->'fields'
    when 'ticket.changed'  then state || (payload->'set')
    else state
  end
$$;

create aggregate ticket_fold(text, jsonb) (
  sfunc = ticket_fold_step, stype = jsonb, initcond = '{}'
);

create view tickets_from_events as
select ticket_id as id,
       ticket_fold(kind, payload order by seq) as fields,
       max(seq) as last_seq,
       (array_agg(hash order by seq desc))[1] as head_hash,
       min(recorded_at) as created_at,
       max(recorded_at) as updated_at
from events
group by ticket_id;

-- Rows where the stored ticket differs from what its events say. Empty when healthy.
create view tickets_drift as
select coalesce(t.id, e.id) as id,
       case when t.id is null then 'missing from tickets'
            when e.id is null then 'ticket has no events'
            else 'stored state differs from events' end as problem
from tickets t
full join tickets_from_events e on e.id = t.id
where t.id is null or e.id is null
   or t.fields is distinct from e.fields
   or t.last_seq is distinct from e.last_seq
   or t.head_hash is distinct from e.head_hash;

-- The ledger rules from docs/LEDGER-FORMAT.md, same as `sutradhar.py check`.
create function check_ticket_fields(p_id text, f jsonb) returns void
language plpgsql immutable as $$
declare
  k text;
  st text := f->>'status';
begin
  if jsonb_typeof(f) is distinct from 'object' then
    raise exception '%: fields must be an object', p_id;
  end if;
  foreach k in array array['id', 'title', 'status', 'lane', 'asked', 'source', 'ask',
                           'done_means', 'next_step', 'waiting_on', 'due', 'evidence'] loop
    if not f ? k then raise exception '%: missing field: %', p_id, k; end if;
  end loop;
  if f->>'id' is distinct from p_id then
    raise exception '%: id in fields does not match', p_id;
  end if;
  if st is null or st not in ('open', 'waiting-owner', 'waiting-outside', 'done', 'dropped') then
    raise exception '%: unknown status: %', p_id, st;
  end if;
  if coalesce(f->>'ask', '') = '' then raise exception '%: ask is empty', p_id; end if;
  if coalesce(f->>'done_means', '') = '' then raise exception '%: done_means is empty', p_id; end if;
  if st in ('open', 'waiting-owner', 'waiting-outside') and coalesce(f->>'next_step', '') = '' then
    raise exception '%: next_step is empty on a live ticket', p_id;
  end if;
  if st like 'waiting%' and coalesce(f->>'waiting_on', '') = '' then
    raise exception '%: waiting_on is empty on a waiting ticket', p_id;
  end if;
  if jsonb_typeof(f->'evidence') is distinct from 'array' then
    raise exception '%: evidence must be a list', p_id;
  end if;
  if st in ('done', 'dropped') and jsonb_array_length(f->'evidence') = 0 then
    raise exception '%: closed without evidence', p_id;
  end if;
end $$;

-- ---------------------------------------------------------------- append_event

-- The only way an event is written.
--   p_body   canonical JSON text: {"at","id","kind","payload","ticket","writer"}
--   p_sig    Ed25519 signature over the UTF-8 bytes of p_body
--   p_key_id which of the writer's keys signed it
-- Sending the same event id again returns the stored row and writes nothing.
create function append_event(p_body text, p_sig bytea, p_key_id text) returns events
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
declare
  b        jsonb := p_body::jsonb;
  w        text;
  pub      bytea;
  v_id     uuid;
  v_ticket text;
  v_kind   text;
  v_at     timestamptz;
  v_pay    jsonb;
  v_now    timestamptz := now();
  idx      event_index%rowtype;
  t        tickets%rowtype;
  ev       events%rowtype;
  v_seq    integer;
  v_prev   bytea;
  v_fields jsonb;
  v_hash   bytea;
  v_num    bigint;
begin
  select name into w from writers where db_role = session_user and retired_at is null;
  if w is null then
    raise exception 'login % is not a registered writer', session_user;
  end if;
  if b->>'writer' is distinct from w then
    raise exception 'event names writer % but was sent by %', b->>'writer', w;
  end if;
  select pubkey into pub from writer_keys
   where key_id = p_key_id and writer = w and retired_at is null;
  if pub is null then
    raise exception 'key % is not an active key of writer %', p_key_id, w;
  end if;
  if not ed25519_verify(pub, convert_to(p_body, 'UTF8'), p_sig) then
    raise exception 'signature does not verify for writer %', w;
  end if;

  v_id     := (b->>'id')::uuid;
  v_ticket := b->>'ticket';
  v_kind   := b->>'kind';
  v_at     := (b->>'at')::timestamptz;
  v_pay    := b->'payload';
  if v_id is null or v_ticket is null or v_kind is null or v_at is null
     or jsonb_typeof(v_pay) is distinct from 'object' then
    raise exception 'event body must carry id, ticket, kind, at and an object payload';
  end if;
  if v_at > v_now + interval '5 minutes' then
    raise exception 'event time % is in the future', v_at;
  end if;

  perform pg_advisory_xact_lock(hashtextextended(v_ticket, 0));

  select * into idx from event_index where id = v_id;
  if found then
    select * into ev from events where recorded_at = idx.recorded_at and id = v_id;
    if ev.body is distinct from p_body then
      raise exception 'event id % was already used with different content', v_id;
    end if;
    return ev;
  end if;

  select * into t from tickets where id = v_ticket for update;

  if v_kind in ('ticket.created', 'ticket.imported') then
    if jsonb_typeof(v_pay->'fields') is distinct from 'object' then
      raise exception '%: payload.fields must be an object', v_kind;
    end if;
    if v_kind = 'ticket.created' and t.id is not null then
      raise exception 'ticket % already exists', v_ticket;
    end if;
  elsif v_kind = 'ticket.changed' then
    if jsonb_typeof(v_pay->'set') is distinct from 'object' or v_pay->'set' = '{}'::jsonb then
      raise exception 'ticket.changed: payload.set must be a non-empty object';
    end if;
    if (v_pay->'set') ? 'id' then
      raise exception 'ticket.changed: the id of a ticket cannot change';
    end if;
  elsif v_kind = 'ticket.note' then
    if coalesce(v_pay->>'text', '') = '' then
      raise exception 'ticket.note: payload.text is empty';
    end if;
  else
    raise exception 'unknown event kind: %', v_kind;
  end if;

  if t.id is null then
    if v_kind not in ('ticket.created', 'ticket.imported') then
      raise exception 'no such ticket: %', v_ticket;
    end if;
    v_seq  := 1;
    v_prev := decode(repeat('00', 32), 'hex');
    v_fields := ticket_fold_step('{}'::jsonb, v_kind, v_pay);
  else
    v_seq  := t.last_seq + 1;
    v_prev := t.head_hash;
    v_fields := ticket_fold_step(t.fields, v_kind, v_pay);
  end if;

  perform check_ticket_fields(v_ticket, v_fields);

  v_hash := sha256(v_prev || convert_to(p_body, 'UTF8') || p_sig);

  perform ensure_month_partition('events', v_now);

  insert into events (id, ticket_id, seq, writer, key_id, kind, at, recorded_at,
                      body, payload, sig, prev_hash, hash)
  values (v_id, v_ticket, v_seq, w, p_key_id, v_kind, v_at, v_now,
          p_body, v_pay, p_sig, v_prev, v_hash)
  returning * into ev;

  insert into event_index (id, ticket_id, seq, recorded_at)
  values (v_id, v_ticket, v_seq, v_now);

  if t.id is null then
    insert into tickets (id, fields, last_seq, head_hash, created_at, updated_at)
    values (v_ticket, v_fields, v_seq, v_hash, v_now, v_now);
    v_num := substring(v_ticket from 3)::bigint;
    perform setval('ticket_number_seq',
                   greatest(v_num, (select last_value from ticket_number_seq)));
  else
    update tickets
       set fields = v_fields, last_seq = v_seq, head_hash = v_hash, updated_at = v_now
     where id = v_ticket;
  end if;

  return ev;
end $$;

-- A fresh ticket id for a writer that is about to send ticket.created.
create function next_ticket_id() returns text
language sql security definer set search_path = sutradhar, pg_temp as $$
  select 'T-' || lpad(nextval('ticket_number_seq')::text, 4, '0')
$$;

-- Throw the stored state away and recompute it from the events. Owner only.
create function rebuild_tickets() returns integer
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
declare n integer;
begin
  lock table tickets in exclusive mode;
  delete from tickets where id not in (select id from tickets_from_events);
  insert into tickets (id, fields, last_seq, head_hash, created_at, updated_at)
  select id, fields, last_seq, head_hash, created_at, updated_at from tickets_from_events
  on conflict (id) do update
    set fields = excluded.fields, last_seq = excluded.last_seq, head_hash = excluded.head_hash,
        created_at = excluded.created_at, updated_at = excluded.updated_at;
  get diagnostics n = row_count;
  return n;
end $$;

-- ---------------------------------------------------------------- privileges

reset role;

revoke all on schema sutradhar from public;
revoke all on all tables in schema sutradhar from public;
revoke all on all functions in schema sutradhar from public;
revoke all on all sequences in schema sutradhar from public;

grant usage on schema sutradhar to sutradhar_writer;
grant select on all tables in schema sutradhar to sutradhar_writer;
grant execute on function sutradhar.ed25519_verify(bytea, bytea, bytea) to sutradhar_owner, sutradhar_writer;
grant execute on function sutradhar.append_event(text, bytea, text) to sutradhar_writer;
grant execute on function sutradhar.next_ticket_id() to sutradhar_writer;
grant execute on function sutradhar.ticket_fold_step(jsonb, text, jsonb) to sutradhar_writer;
grant execute on function sutradhar.ticket_fold(text, jsonb) to sutradhar_writer;

-- New partitions are created by sutradhar_owner inside append_event; writers read
-- them through the parent table, so no further grants are needed per partition.
