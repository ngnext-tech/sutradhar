-- Sutradhar 0037: one job, one run (docs/SURVIVE.md, "One job, one run").
--
-- current_run    the run that holds the job now, made when a runner that knows of runs takes it. Every report of that run
--                carries it, and what another run says of the job changes nothing. Null: the job is not held, or by a
--                runner from before 1.4.0, for which everything stays as it was.
-- silent_since   the last sign of life of a run that went quiet in work that may have changed something. The job stays
--                held: whether that run has ended is not known, and a second one beside it could do the same work twice.
--                It goes on when the run answers again, when its machine says it has ended, or when the owner says to go
--                on without it.
-- past_runs      the runs that held it before: which, when it was replaced, and why.
--
-- Columns are only added, so the version before runs on this database as it is. A job it takes has no current_run (a
-- job put back has none either), and is put back after a silence as it always was.

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table jobs add column current_run uuid,
                 add column silent_since timestamptz,
                 add column past_runs jsonb not null default '[]';

-- Whether the run that holds this job may have changed something: a model was started in it (its row in runs has the
-- run's id), or it runs a routine's script. A review reads only; so does an answer-only turn of a tool with an enforced
-- read-only mode. A session window is opened once.
create function run_may_have_acted(j jobs) returns boolean
language sql stable set search_path = sutradhar, pg_temp as $$
  select j.kind <> 'codereview' and (
           (j.kind = 'routine' and coalesce(j.payload->>'script', '') <> '')
           or j.kind = 'session'
           or exists (select 1 from runs r where r.id = j.current_run
                         and not (coalesce(j.payload->>'answer_only', '') = 'true' and r.cli in ('claude', 'codex'))))
$$;

create or replace function requeue_stale_jobs(p_after interval) returns integer
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
declare n integer;
begin
  update jobs j
     set state = case when attempts >= 3 then 'failed' else 'queued' end,
         finished_at = case when attempts >= 3 then now() end,
         result = case when attempts >= 3
                       then coalesce(result, '{}'::jsonb) || jsonb_build_object('error', 'runner stopped answering, 3 attempts')
                       else coalesce(result, '{}'::jsonb) || jsonb_build_object('interrupted', true) end,
         not_before = case when attempts >= 3 then not_before else greatest(not_before, now()) end,
         claimed_by = null, claimed_at = null, silent_since = null, current_run = null,
         past_runs = past_runs || case when current_run is null then '[]'::jsonb else jsonb_build_array(jsonb_build_object(
                       'run', current_run, 'runner', claimed_by, 'at', now(), 'why', 'it went quiet before it had changed anything')) end
   where state = 'claimed' and heartbeat_at < now() - p_after and (current_run is null or not run_may_have_acted(j));
  get diagnostics n = row_count;
  update jobs j set silent_since = heartbeat_at
   where state = 'claimed' and heartbeat_at < now() - p_after and current_run is not null and silent_since is null;
  return n;
end $$;

reset role;

-- What an open page from before places had asks after a restore (0035 gave no right to read it, so that page's next
-- question failed instead of being answered from the record).
grant select on sutradhar.thread_places to sutradhar_writer;

revoke all on function sutradhar.run_may_have_acted(sutradhar.jobs) from public;
revoke all on function sutradhar.requeue_stale_jobs(interval) from public;
grant execute on function sutradhar.requeue_stale_jobs(interval) to sutradhar_relay;
