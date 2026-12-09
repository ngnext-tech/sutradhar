-- Sutradhar 0016: a job held for a usage limit does not hold back the work connected to it.
--
-- Jobs that share a link (a ticket, a thread, a project folder) wait for each other, oldest first
-- (0011). A job held because its tool reached its limit is queued with a later start; it counted
-- as an older waiting job, so every connected job waited for the limit to pass, even one that runs
-- on another tool or another agent. A held job no longer counts. Work for the same tool still waits:
-- it reaches the same limit and is held in turn.

set local role sutradhar_owner;
set local search_path = sutradhar;

create or replace function claim_next(p_runner text, p_per_agent integer) returns setof jobs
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
                             and not (q.not_before > now() and q.result ? 'held_cli')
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
