-- Sutradhar 0030: a file the owner asks another machine for.
--
-- The console opens a file that is on the server. A file on another machine (a laptop) could be opened only after an
-- agent there attached it. Now the owner, on a file's page, asks the machine it is on for it: the request stands here,
-- that machine's runner sees it within seconds, reads the file if it is one its own rules let it send, and puts it in
-- the console's files folder, where it opens like any other. One row per request: which runner was asked for which
-- path, and what came of it (the copy kept on the server, or why not). A request nobody answered in ten minutes is
-- over; the runner is never left a standing order to send a file later (docs/CONSOLE.md, "A file on another machine").

set local role sutradhar_owner;
set local search_path = sutradhar;

create table file_requests (
  id          uuid primary key,
  runner      text not null,
  path        text not null,
  state       text not null default 'asked' check (state in ('asked', 'here', 'refused')),
  asked_at    timestamptz not null default now(),
  answered_at timestamptz,
  stored      text not null default '',       -- here: where the copy is kept on the server
  problem     text not null default '',       -- refused: why, in the words of the machine that was asked
  bytes       bigint,                         -- the file as that machine had it when it sent it
  mtime       double precision
);
create index file_requests_asked on file_requests (runner, asked_at) where state = 'asked';
create index file_requests_copy on file_requests (runner, path, answered_at) where state = 'here';

reset role;
grant select on sutradhar.file_requests to sutradhar_writer;
grant insert, update on sutradhar.file_requests to sutradhar_relay;
