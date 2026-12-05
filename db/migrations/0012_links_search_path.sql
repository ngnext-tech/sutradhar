-- Sutradhar 0012: the functions of 0011 find each other whoever calls them.
--
-- `job_links` called `folder_link` by its bare name, which is looked up in the caller's
-- search path. The console's sessions set that path, so queueing worked; a session that
-- does not (an administrator's, a restore, a future writer) got "function folder_link(text)
-- does not exist", and an insert into `jobs` from such a session would have failed in the
-- trigger. Each function now carries its own search path.

set local role sutradhar_owner;
set local search_path = sutradhar;

alter function folder_link(text) set search_path = sutradhar, pg_temp;
alter function job_links(text, text, jsonb) set search_path = sutradhar, pg_temp;
alter function jobs_set_links() set search_path = sutradhar, pg_temp;

reset role;
