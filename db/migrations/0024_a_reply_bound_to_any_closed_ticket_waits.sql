-- Sutradhar 0024: a chat reply bound to any closed ticket is not handed out until the console takes that ticket off.
--
-- 0023 refused a turn of his only when every ticket his reply was bound to was done or dropped. Bound to two, with
-- one closed by a signed ledger write the console did not see as it happened, the turn was handed out before the
-- sweep took the closed one off, still bound to both, and told to act on his answer on the ticket he had closed.
-- claim_next now refuses such a turn while any of its bound tickets is done or dropped; the console's sweep takes
-- that ticket off the binding within a minute (or cancels a turn left bound to nothing open), and the turn is then
-- handed out bound only to what is open. A turn refused so does not hold up work behind it, as before. Each guard
-- stays wrapped in coalesce(..., false): a turn with no binding has a null type there. Otherwise as 0023.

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
               or (select count(*) from jobs c where c.state = 'claimed' and c.agent = j.agent) < p_per_agent)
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
