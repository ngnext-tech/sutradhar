-- Sutradhar 0007: runs that survive.
--
-- 1. A job put back after its runner stopped answering keeps what was recorded on it (the
--    model session it was in), so the next attempt can carry on instead of starting again.
-- 2. A runner that works on several jobs at once says which agents it is already busy
--    with, and is not handed a second job for the same agent.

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
         claimed_by = null, claimed_at = null
   where state = 'claimed' and heartbeat_at < now() - p_after;
  get diagnostics n = row_count;
  return n;
end $$;

create function claim_job(p_runner text, p_busy text[]) returns setof jobs
language sql security definer set search_path = sutradhar, pg_temp as $$
  update jobs
     set state = 'claimed', claimed_by = p_runner, claimed_at = now(),
         heartbeat_at = now(), attempts = attempts + 1
   where id = (select id from jobs
                where state = 'queued' and not_before <= now()
                  and (runner is null or runner = p_runner)
                  and (agent is null or not (agent = any(p_busy)))
                order by created_at
                for update skip locked
                limit 1)
  returning *
$$;

reset role;

revoke all on function sutradhar.claim_job(text, text[]) from public;
grant execute on function sutradhar.claim_job(text, text[]) to sutradhar_relay;
