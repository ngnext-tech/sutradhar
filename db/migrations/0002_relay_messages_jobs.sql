-- Sutradhar 0002: relayed writes, signed messages, the job queue.
--
-- The console relays writes that were signed on another machine. So the proof of who
-- wrote something is now the signature alone when the login is a relay; for every other
-- login the signature must also belong to that login's own writer.

do $$
begin
  if not exists (select from pg_roles where rolname = 'sutradhar_relay') then
    create role sutradhar_relay nologin;
  end if;
end $$;

set local role sutradhar_owner;
set local search_path = sutradhar;

-- Who signed this text. Raises unless the key is active, belongs to the writer the text
-- names, the signature verifies, and the login is that writer or a relay.
create function signed_by(p_body text, p_sig bytea, p_key_id text, p_claimed text) returns text
language plpgsql stable security definer set search_path = sutradhar, pg_temp as $$
declare
  w   text;
  pub bytea;
begin
  select k.writer, k.pubkey into w, pub
    from writer_keys k join writers x on x.name = k.writer
   where k.key_id = p_key_id and k.retired_at is null and x.retired_at is null;
  if w is null then
    raise exception 'key % is not an active key', p_key_id;
  end if;
  if p_claimed is distinct from w then
    raise exception 'text names writer % but key % belongs to %', p_claimed, p_key_id, w;
  end if;
  if not pg_has_role(session_user, 'sutradhar_relay', 'member')
     and not exists (select from writers where name = w and db_role = session_user) then
    raise exception 'text names writer % but was sent by login %', w, session_user;
  end if;
  if not ed25519_verify(pub, convert_to(p_body, 'UTF8'), p_sig) then
    raise exception 'signature does not verify for writer %', w;
  end if;
  return w;
end $$;

-- Same function as in 0001, with the identity check moved into signed_by().
create or replace function append_event(p_body text, p_sig bytea, p_key_id text) returns events
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
declare
  b        jsonb := p_body::jsonb;
  w        text;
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
  w := signed_by(p_body, p_sig, p_key_id, b->>'writer');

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

-- ---------------------------------------------------------------- messages

alter table messages
  add column signed text not null,
  add column sig    bytea not null,
  add column key_id text not null references writer_keys(key_id);

-- p_body is canonical JSON: {"at","id","recipient","sender","text","thread","ticket"}
create function post_message(p_body text, p_sig bytea, p_key_id text) returns messages
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
declare
  b     jsonb := p_body::jsonb;
  w     text;
  v_id  uuid;
  v_now timestamptz := now();
  idx   message_index%rowtype;
  m     messages%rowtype;
begin
  w := signed_by(p_body, p_sig, p_key_id, b->>'sender');
  v_id := (b->>'id')::uuid;
  if v_id is null or coalesce(b->>'thread', '') = '' or coalesce(b->>'recipient', '') = ''
     or coalesce(b->>'text', '') = '' or (b->>'at') is null then
    raise exception 'message must carry id, thread, recipient, text and at';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(v_id::text, 1));
  select * into idx from message_index where id = v_id;
  if found then
    select * into m from messages where recorded_at = idx.recorded_at and id = v_id;
    if m.signed is distinct from p_body then
      raise exception 'message id % was already used with different content', v_id;
    end if;
    return m;
  end if;
  perform ensure_month_partition('messages', v_now);
  insert into messages (id, thread, ticket_id, sender, recipient, body, at, recorded_at,
                        signed, sig, key_id)
  values (v_id, b->>'thread', nullif(b->>'ticket', ''), w, b->>'recipient', b->>'text',
          (b->>'at')::timestamptz, v_now, p_body, p_sig, p_key_id)
  returning * into m;
  insert into message_index (id, recorded_at) values (v_id, v_now);
  return m;
end $$;

create trigger messages_append_only before update or delete on messages
  for each row execute function forbid_change();
create trigger messages_no_truncate before truncate on messages
  for each statement execute function forbid_change();

-- ---------------------------------------------------------------- job queue

-- Jobs and runs are working state, not the ledger. Only a relay login (the console)
-- writes them, on behalf of a caller it has already identified by signature.

create function claim_job(p_runner text) returns setof jobs
language sql security definer set search_path = sutradhar, pg_temp as $$
  update jobs
     set state = 'claimed', claimed_by = p_runner, claimed_at = now(),
         heartbeat_at = now(), attempts = attempts + 1
   where id = (select id from jobs
                where state = 'queued' and not_before <= now()
                  and (runner is null or runner = p_runner)
                order by created_at
                for update skip locked
                limit 1)
  returning *
$$;

-- A runner that died leaves its job claimed. Put such jobs back, or fail them after 3 tries.
create function requeue_stale_jobs(p_after interval) returns integer
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
declare n integer;
begin
  update jobs
     set state = case when attempts >= 3 then 'failed' else 'queued' end,
         finished_at = case when attempts >= 3 then now() end,
         result = case when attempts >= 3
                       then jsonb_build_object('error', 'runner stopped answering, 3 attempts') end,
         claimed_by = null, claimed_at = null
   where state = 'claimed' and heartbeat_at < now() - p_after;
  get diagnostics n = row_count;
  return n;
end $$;

-- ---------------------------------------------------------------- privileges

reset role;

revoke all on function sutradhar.signed_by(text, bytea, text, text) from public;
revoke all on function sutradhar.post_message(text, bytea, text) from public;
revoke all on function sutradhar.claim_job(text) from public;
revoke all on function sutradhar.requeue_stale_jobs(interval) from public;
grant execute on function sutradhar.post_message(text, bytea, text) to sutradhar_writer;
grant execute on function sutradhar.claim_job(text) to sutradhar_relay;
grant execute on function sutradhar.requeue_stale_jobs(interval) to sutradhar_relay;
grant insert, update on sutradhar.jobs, sutradhar.runs to sutradhar_relay;
