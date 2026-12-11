-- Sutradhar 0019: a review does not wait for the work on its ticket that asked for it.
--
-- Jobs on one ticket wait for each other (0011). A job that builds a change and asks for its review
-- (`sut review`) runs on the ticket the review is for, so the review waited for the job while the job
-- waited for the review: neither moved until the job gave up. The same with a follow-up queued on the
-- ticket before the review: the follow-up waits for the job, the review for the follow-up. A review
-- reads a fixed range of commits from an archive and writes only its verdict, so it waits only for
-- another review it is connected to, running or queued before it. Every other job still waits for
-- everything it is connected to, a review included.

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
          and not exists (select 1 from jobs c where c.state = 'claimed' and c.links && j.links
                                                  and (j.kind <> 'codereview' or c.kind = 'codereview'))
          and not exists (select 1 from jobs q
                           where q.state = 'queued' and q.id <> j.id and q.links && j.links
                             and (j.kind <> 'codereview' or q.kind = 'codereview')
                             and not (q.not_before > now() and (q.result ? 'held_cli' or q.kind = 'codereview'))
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
