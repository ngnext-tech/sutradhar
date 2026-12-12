-- Sutradhar 0027: a pass after "fix first" reads only what changed since the last review.
--
-- Every pass of a review read the whole change from the accepted base, so each pass found new rare cases in code
-- the earlier passes had already read, and one release took more than eighteen passes. Now a pass that follows a
-- "fix first" from the same base is a fix-check: it reads the change from the commit the last review read
-- (`since`) to the new head, and checks that each earlier finding is closed. A fix-check's "ship" accepts
-- nothing and closes nothing: the full review of the whole range from the base still has to say ship, once, at
-- the end (docs/REVIEW.md).

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table code_reviews
  add column kind  text not null default 'full' check (kind in ('full', 'fix-check')),
  add column since text not null default '';

-- A review's answer is kept whole: its findings are what the next pass is told to check, so a cut one would lose any
-- finding past the cut. An answer longer than this is refused and the review fails (sutradhar_console/app.py).
alter table code_reviews drop constraint if exists code_reviews_findings_check;
alter table code_reviews add constraint code_reviews_findings_check check (length(findings) <= 1000000);

-- Before 0.9.87 any writer could queue a job of a kind only the console makes: a routine (whose script a runner runs
-- under its own name), intake, or a turn of the owner's chat. One an agent queued and that still waits is cancelled,
-- with the reason, so an upgrade never runs it.
update jobs set state = 'cancelled', finished_at = now(),
       result = coalesce(result, '{}'::jsonb) || jsonb_build_object('error',
         'cancelled at the upgrade to 0.9.87: an agent queued a kind of job only the console makes')
 where state = 'queued' and kind in ('routine', 'intake', 'talk')
   and created_by in (select name from writers where kind = 'agent');

-- A job waiting for a usage window to reset (docs/ROUTING.md) waits as a job held for a limit does: it keeps no
-- other job connected to it waiting behind it, the owner's own Answer on the same ticket included. Otherwise as 0025.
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
                             and not (q.not_before > now() and (q.result ? 'held_cli' or q.result ? 'waits_window' or q.kind = 'codereview'))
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
