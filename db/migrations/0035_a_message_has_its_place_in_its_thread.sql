-- Sutradhar 0035: a message has its place in its thread (docs/THREADS.md, "Reading from where it was left").
--
-- A page that stands open, and the phone's app, read a thread from where they left it. "Where" was a time: the time of
-- the last message drawn, and the next read asked for what is newer. Two things were lost that way, for good. A page
-- that slept through more messages than one answer holds was given the newest of them and never the oldest. And a
-- message is stamped when it is written but can be seen only when its transaction ends: one written before the last
-- message a reader saw, and ended after, has an older time than the reader's place, however long its transaction took.
--
-- So a message gets a place in its thread: 1, 2, 3. The place is given by whoever reads the thread next, to every
-- message of the thread that has ended its transaction and has no place yet, in the order they were written. A
-- reader's place is the number of the last message it was given, and "after my place" cannot leave one out: a message
-- whose transaction is still open cannot be seen by the one that gives the places, and will get a higher one later.
-- The place is the one order of a thread: every reader draws by it.
--
-- The writer of a message takes no lock for this and does nothing at the end of its transaction. (A first form gave
-- the place in a trigger put off to the end of the writer's transaction, under a lock held to the commit. A writer can
-- make such a trigger run early, with SET CONSTRAINTS from inside a function or a DO block, and then holds that lock
-- while it still asks for others: with a second writer that holds the lock on a ticket, a ring.)
--
-- message_index.thread   the message's thread. Filled by a trigger before the row is written, from the message itself,
--                        for a writer that does not name it: a call of the old post_message that began before this
--                        migration and went on after it writes its index row without one.
-- message_index.seq      the order of writing, from a sequence.
-- message_index.pos      the place; empty until the thread is next read.
-- thread_places          each thread's last place given. Its row is locked by the one that gives the next places.
-- place_thread(thread)   gives the places. Called by a reader before it reads. It does nothing in a transaction that
--                        has already written something: such a one reads what has a place, and holds no lock of
--                        this kind while it goes on. The lock is on one thread and is held by a transaction that only
--                        reads, so it is in no ring with the locks on tickets.
-- What is on record gets its places by time (and id within one instant), which is the order it was read in so far.

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table message_index add column thread text, add column seq bigint, add column pos bigint;
create sequence message_written;

create table thread_places (
  thread text primary key,
  last   bigint not null
);

update message_index i set thread = m.thread, pos = m.n
  from (select id, thread, row_number() over (partition by thread order by recorded_at, id) as n from messages) m
 where m.id = i.id;
insert into thread_places (thread, last)
  select thread, max(pos) from message_index group by thread;

alter table message_index alter column thread set not null;
create unique index message_index_place on message_index (thread, pos);
create index message_index_unplaced on message_index (thread) where pos is null;

create function message_indexed() returns trigger
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
begin
  if new.thread is null then          -- a writer from before places: the message it has just written says which
    select thread into new.thread from messages where recorded_at = new.recorded_at and id = new.id;
  end if;
  new.seq := nextval('message_written');
  new.pos := null;                    -- a place is given by the next reader, never by the writer
  return new;
end $$;

create trigger message_indexed before insert on message_index
  for each row execute function message_indexed();

create function place_thread(p_thread text) returns void
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
declare
  v_last bigint;
  n      bigint;
begin
  if pg_current_xact_id_if_assigned() is not null then
    return;                           -- this transaction has written something: it gives no places
  end if;
  if not exists (select from message_index where thread = p_thread and pos is null) then
    return;
  end if;
  insert into thread_places as p (thread, last) values (p_thread, 0)
    on conflict (thread) do update set last = p.last
    returning last into v_last;       -- the thread's row is locked from here to the end of this reader's transaction
  update message_index i set pos = v_last + o.k
    from (select id, row_number() over (order by seq) as k
            from message_index where thread = p_thread and pos is null) o
   where i.id = o.id;
  get diagnostics n = row_count;
  update thread_places set last = v_last + n where thread = p_thread;
end $$;

-- p_body is canonical JSON: {"at","id","recipient","sender","text","thread","ticket"}
-- As it was (0002), and the index row names the thread.
create or replace function post_message(p_body text, p_sig bytea, p_key_id text) returns messages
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
  insert into message_index (id, recorded_at, thread) values (v_id, v_now, b->>'thread');
  return m;
end $$;

reset role;
revoke all on function sutradhar.message_indexed() from public;
revoke all on function sutradhar.place_thread(text) from public;
grant execute on function sutradhar.place_thread(text) to sutradhar_writer;
