-- Sutradhar 0010: a step the owner approved goes first.
--
-- 1. A job can be marked to go to the front of the line (`front`). The console marks the
--    job that carries out an approved action, so the owner's yes does not wait behind
--    whatever else is queued for that agent.
-- 2. Such a job may run beside the job it was stopped in, when that one is still running:
--    its payload says `beside`, and the rule "never two jobs for one agent" does not hold
--    it back. It is one exact action that is already defined.

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table jobs add column front boolean not null default false;

create or replace function claim_job(p_runner text, p_busy text[]) returns setof jobs
language sql security definer set search_path = sutradhar, pg_temp as $$
  update jobs
     set state = 'claimed', claimed_by = p_runner, claimed_at = now(),
         heartbeat_at = now(), attempts = attempts + 1
   where id = (select id from jobs
                where state = 'queued' and not_before <= now()
                  and (runner is null or runner = p_runner)
                  and (agent is null or not (agent = any(p_busy)) or coalesce(payload->>'beside', '') = 'true')
                order by front desc, created_at
                for update skip locked
                limit 1)
  returning *
$$;

reset role;
