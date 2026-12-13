-- Sutradhar 0028: a step held behind its job does not hold that job back.
--
-- A step the owner approved while its job ran waits for that job to end. When the job was put back after its
-- runner restarted, the step is put back too, marked held_behind, until the job has run (0.9.88). A held job does
-- not hold back other work (docs/SURVIVE.md): the same holds for a step held behind its job, which must never be
-- an older waiting job ahead of the very job it waits for. Only that one condition changes from 0027.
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
        and not (j.created_by = 'owner' and j.payload ? 'answer' and not coalesce((j.payload->>'answer_only')::boolean, false)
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
                             and not (q.not_before > now() and (q.result ? 'held_cli' or q.result ? 'waits_window' or q.result ? 'held_behind'
                                                          or q.kind = 'codereview'))
                             and not (q.created_by = 'owner' and q.payload ? 'answer' and not coalesce((q.payload->>'answer_only')::boolean, false)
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
