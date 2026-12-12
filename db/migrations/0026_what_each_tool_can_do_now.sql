-- Sutradhar 0026: whether each tool can run now, kept as a record the console reads and the runners keep true.
--
-- Until now a tool found out of credits was marked in the console's memory only, and the mark cleared when a run on
-- that tool succeeded or the owner pressed Try now. The picker never sent such a tool a run, so the mark never
-- cleared by itself, and a console restart forgot it. Now one row per tool, model and runner says whether it is
-- usable, at a limit until a time, out of credits, or broken, from what and when, with the tool's own report as
-- evidence. Every run keeps it true; a runner sends a small test call to a tool that is out (backing off between
-- tries) and reports what the tool itself said. The choice of a reviewer reads it, a carry-on ends when it says
-- the tool is back, `sut tools` prints it; no model decides it (docs/ROUTING.md, "Whether a tool can run now").
--
-- model '' is the tool's account on that machine (credits, a login, a limit of the whole account); a named model is a
-- limit of that model alone.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table tool_state (
  runner        text not null,
  cli           text not null,
  model         text not null default '',
  state         text not null check (state in ('usable', 'limited', 'credits', 'broken')),
  until         timestamptz,                  -- limited: when the tool said its limit resets
  since         timestamptz not null default now(),   -- when it entered this state
  checked_at    timestamptz not null default now(),
  source        text not null default '' check (source in ('', 'run', 'hold', 'probe', 'owner', 'windows')),
  evidence      jsonb not null default '{}'::jsonb,
  windows       jsonb not null default '[]'::jsonb,   -- how full each usage window was, as the tool last reported it
  next_probe_at timestamptz,                  -- when the runner tries it again; null: nothing to try
  probe_fails   integer not null default 0,
  primary key (runner, cli, model)
);

reset role;
grant select on sutradhar.tool_state to sutradhar_writer;
grant insert, update on sutradhar.tool_state to sutradhar_relay;
