-- Sutradhar 0011: only connected jobs wait for each other.
--
-- Until now a runner was never handed a second job for an agent it was busy with, so
-- everything sent to one agent stood in one line: on 2026-12-05 a second ask, the owner's
-- next message and a later task waited up to thirty minutes behind one long task.
--
-- 1. Every job carries its links (`links`): the things that connect it to other jobs.
--      ticket:T-0042        its ticket, and each ticket a short reply was bound to
--      thread:agent/NAME    a chat message, among the chat messages of that thread
--      message:ID           an ask split out of one message of the owner's, with its siblings
--      routine:NAME         one routine, with its own earlier run
--      session:ID           an approved step carried out in a stopped job's session
--      folder:PATH          a project folder it works in (known when queued, or added by the
--                           runner as the job starts; never the agent's own folder)
--    They are set by a trigger when the job is inserted, so no code path can forget them.
-- 2. `claim_next` hands a job out only if no running job and no older waiting job shares a
--    link with it. A job with no shared link starts at once, up to `p_per_agent` running
--    jobs for one agent. A job marked `beside` (an approved step whose stopped job still
--    runs) is exempt, as before. Claims are taken one at a time, so two runners cannot be
--    handed two connected jobs in the same instant.
-- 3. `claim_job` stays as it was, for going back.

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table jobs add column links text[] not null default '{}';

create function folder_link(p text) returns text
language sql immutable as $$
  select 'folder:' || rtrim(lower(replace(btrim(p), chr(92), '/')), '/')
$$;

create function job_links(p_kind text, p_ticket text, p jsonb) returns text[]
language plpgsql immutable as $$
declare
  out text[] := '{}';
  b   jsonb;
begin
  if p_kind = 'remind' then          -- said by the runner at its time; waits for nothing
    return out;
  end if;
  if p_ticket is not null then
    out := out || ('ticket:' || p_ticket);
  end if;
  if jsonb_typeof(p->'bound') = 'array' then
    for b in select * from jsonb_array_elements(p->'bound') loop
      if coalesce(b->>'id', '') <> '' and not (('ticket:' || (b->>'id')) = any(out)) then
        out := out || ('ticket:' || (b->>'id'));
      end if;
    end loop;
  end if;
  if p_kind = 'talk' and coalesce(p->>'thread', '') <> '' then
    out := out || ('thread:' || (p->>'thread'));
  end if;
  if coalesce(p->>'from_message', '') <> '' then
    out := out || ('message:' || (p->>'from_message'));
  end if;
  if p_kind = 'routine' and coalesce(p->>'routine', '') <> '' then
    out := out || ('routine:' || (p->>'routine'));
  end if;
  if coalesce(p->>'resume_session', '') <> '' then
    out := out || ('session:' || (p->>'resume_session'));
  end if;
  if coalesce(p->>'cwd', '') <> '' then
    out := out || folder_link(p->>'cwd');
  end if;
  return out;
end $$;

create function jobs_set_links() returns trigger
language plpgsql as $$
begin
  new.links := job_links(new.kind, new.ticket_id, new.payload);
  return new;
end $$;

create trigger jobs_links before insert on jobs
  for each row execute function jobs_set_links();

create function claim_next(p_runner text, p_per_agent integer) returns setof jobs
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
begin
  perform pg_advisory_xact_lock(hashtext('sutradhar.claim'));
  return query
  update jobs
     set state = 'claimed', claimed_by = p_runner, claimed_at = now(),
         heartbeat_at = now(), attempts = attempts + 1
   where id = (
     select j.id from jobs j
      where j.state = 'queued' and j.not_before <= now()
        and (j.runner is null or j.runner = p_runner)
        and (coalesce(j.payload->>'beside', '') = 'true' or (
              (j.agent is null
               or (select count(*) from jobs c where c.state = 'claimed' and c.agent = j.agent) < p_per_agent)
          and not exists (select 1 from jobs c where c.state = 'claimed' and c.links && j.links)
          and not exists (select 1 from jobs q
                           where q.state = 'queued' and q.id <> j.id and q.links && j.links
                             and (q.front and not j.front
                                  or (q.front = j.front and q.created_at < j.created_at)))))
      order by j.front desc, j.created_at
      for update of j skip locked
      limit 1)
  returning *;
end $$;

reset role;

revoke all on function sutradhar.claim_next(text, integer) from public;
grant execute on function sutradhar.claim_next(text, integer) to sutradhar_relay;
