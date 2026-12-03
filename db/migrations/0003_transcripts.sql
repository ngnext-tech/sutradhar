-- Sutradhar 0003: an inventory of the session archive.
--
-- The archive itself is raw transcript files on the server's disk, byte for byte
-- as each CLI wrote them. This table only says what has arrived; it can be rebuilt from
-- the files at any time and is never the truth.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table transcripts (
  runner   text not null,            -- which machine's runner sent it
  tool     text not null,            -- which CLI wrote it: claude, codex
  path     text not null,            -- path below that tool's transcript folder
  bytes    bigint not null,
  first_at timestamptz not null default now(),
  last_at  timestamptz not null default now(),
  primary key (runner, tool, path)
);
create index transcripts_last on transcripts (last_at desc);

reset role;
grant select on sutradhar.transcripts to sutradhar_writer;
grant insert, update on sutradhar.transcripts to sutradhar_relay;
