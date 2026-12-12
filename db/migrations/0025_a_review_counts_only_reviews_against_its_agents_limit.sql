-- Sutradhar 0025: a review counts only its agent's running reviews against the limit per agent.
--
-- The limit per agent counted every running job of the review's agent. With the default (two per agent) and the
-- agent that reviews running two builds that each wait for their review, both places were taken by work that would
-- not end until its review ran, and the review could not be handed out even in the extra place a full runner keeps
-- for one (0020): each waited for the other. A review reads a fixed range of commits and writes only its verdict,
-- as 0019 already holds for links; now it counts only the agent's running reviews against the limit, so a review
-- never waits behind its own agent's builds, at any limit of one or more. Other work counts every running job of its
-- agent, reviews included, as before. Otherwise as 0024.

set local role sutradhar_owner;
set local search_path = sutradhar;

create or replace function claim_next(p_runner text, p_per_agent integer, p_only text default null) returns setof jobs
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
        and (p_only is null or j.kind = p_only)
        and (j.runner is null or j.runner = p_runner)
        and not (j.created_by = 'owner' and j.payload ? 'answer'
                 and exists (select 1 from tickets t where t.id = j.ticket_id and t.status in ('done', 'dropped')))
        and not coalesce(j.created_by = 'owner' and j.kind = 'talk' and jsonb_typeof(j.payload->'bound') = 'array'
                 and exists (select 1 from jsonb_array_elements(j.payload->'bound') b
                               join tickets t on t.id = b->>'id' where t.status in ('done', 'dropped')), false)
        and (coalesce(j.payload->>'beside', '') = 'true' or (
              (j.agent is null
               or (select count(*) from jobs c where c.state = 'claimed' and c.agent = j.agent
                                                 and (j.kind <> 'codereview' or c.kind = 'codereview')) < p_per_agent)
          and not exists (select 1 from jobs c where c.state = 'claimed' and c.links && j.links
                                                  and (j.kind <> 'codereview' or c.kind = 'codereview'))
          and not exists (select 1 from jobs q
                           where q.state = 'queued' and q.id <> j.id and q.links && j.links
                             and (j.kind <> 'codereview' or q.kind = 'codereview')
                             and not (q.not_before > now() and (q.result ? 'held_cli' or q.kind = 'codereview'))
                             and not (q.created_by = 'owner' and q.payload ? 'answer'
                                      and exists (select 1 from tickets t where t.id = q.ticket_id and t.status in ('done', 'dropped')))
                             and not coalesce(q.created_by = 'owner' and q.kind = 'talk' and jsonb_typeof(q.payload->'bound') = 'array'
                                      and exists (select 1 from jsonb_array_elements(q.payload->'bound') b
                                                    join tickets t on t.id = b->>'id' where t.status in ('done', 'dropped')), false)
                             and (q.front and not j.front
                                  or (q.front = j.front and q.created_at < j.created_at)))))
      order by j.front desc, j.created_at
      for update of j skip locked
      limit 1)
  returning *;
end $$;

reset role;

revoke all on function sutradhar.claim_next(text, integer, text) from public;
grant execute on function sutradhar.claim_next(text, integer, text) to sutradhar_relay;
