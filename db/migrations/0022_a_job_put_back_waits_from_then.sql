-- Sutradhar 0022: a job put back after its runner went quiet is free to start from then, not from its creation.
--
-- The console counts a queued job as not moving once it has been free to start for ten minutes and no runner took
-- it; a ticket is then brought back to the owner instead of waiting on it. A job put back by requeue_stale_jobs kept
-- the not_before it was created with, so the moment it was put back it already looked ten minutes old, and its ticket
-- went to his Waiting list while the job was about to start again. not_before now moves to the time it was put back
-- (never earlier than it was). Nothing else changes: the order of the queue is by created_at, as before.

set local role sutradhar_owner;
set local search_path = sutradhar;

create or replace function requeue_stale_jobs(p_after interval) returns integer
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
declare n integer;
begin
  update jobs
     set state = case when attempts >= 3 then 'failed' else 'queued' end,
         finished_at = case when attempts >= 3 then now() end,
         result = case when attempts >= 3
                       then coalesce(result, '{}'::jsonb) || jsonb_build_object('error', 'runner stopped answering, 3 attempts')
                       else coalesce(result, '{}'::jsonb) || jsonb_build_object('interrupted', true) end,
         not_before = case when attempts >= 3 then not_before else greatest(not_before, now()) end,
         claimed_by = null, claimed_at = null
   where state = 'claimed' and heartbeat_at < now() - p_after;
  get diagnostics n = row_count;
  return n;
end $$;

reset role;

revoke all on function sutradhar.requeue_stale_jobs(interval) from public;
