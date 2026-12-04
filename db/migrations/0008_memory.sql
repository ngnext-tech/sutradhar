-- Sutradhar 0008: what is searched.
--
-- Session history, merged from every place it lives, and Sutradhar's own files. All of it
-- is derived: the raw transcripts in the archive and the files on disk stay the truth and
-- these tables can be rebuilt from them. Nothing here is signed and nothing here is the
-- ledger.
--
-- A message is stored once, under its own key. A session is a list of the messages it
-- holds, so two sessions may list the same message (a thread that was forked, spliced or
-- copied between machines) without the message being stored twice.

set local role sutradhar_owner;
set local search_path = sutradhar;

-- Words as they are searched: lower case, every run of other characters a break. An
-- address, a path or a file name is then a run of plain words, and is found as a phrase.
create function mem_words(t text) returns text language sql immutable parallel safe as
$$ select regexp_replace(lower(coalesce(t, '')), '[^[:alnum:]]+', ' ', 'g') $$;

create table mem_messages (
  key      text primary key,
  at       timestamptz,               -- null where the CLI records no time
  role     text not null,             -- user, agent, tool, brief, summary, note
  said     text not null default '',  -- the words
  command  text not null default '',  -- what was run
  output   text not null default '',  -- a trimmed copy of what came back
  origin   text not null default 'file',   -- file | corpus (not an original transcript) | prompt (the owner's prompt only)
  seen     int not null default 0,    -- bit set of the kinds of place it was found in:
                                      --   1 laptop files, 2 workhorse files, 4 laptop corpus, 8 workhorse corpus, 16 prompt history
  tsv      tsvector generated always as (
             setweight(to_tsvector('simple', mem_words(left(said, 60000))), 'A') ||
             setweight(to_tsvector('simple', mem_words(left(command, 6000))), 'B') ||
             setweight(to_tsvector('simple', mem_words(left(output, 5000))), 'C')) stored
);
create index mem_messages_tsv on mem_messages using gin (tsv);
create index mem_messages_at on mem_messages (at);

create table mem_sessions (
  id        text primary key,
  tool      text not null,            -- claude, codex, grok
  kind      text not null default 'main',   -- main | subagent | digest
  folder    text not null default '',
  title     text not null default '',
  first_at  timestamptz,
  last_at   timestamptz,
  messages  int not null default 0
);

-- Which messages a session holds, in the order they were read.
create table mem_in (
  session  text not null,
  key      text not null,
  seq      bigint not null,
  primary key (session, key)
);
create index mem_in_key on mem_in (key);
create index mem_in_order on mem_in (session, seq);

-- Each file that was read: where it is, which CLI wrote it, and how far it has been read.
create table mem_files (
  place     text not null,            -- runner-laptop, runner-home, or the name of a corpus
  tool      text not null,
  path      text not null,
  session   text not null default '',
  loaded    bigint not null default 0,     -- bytes read so far
  records   bigint not null default 0,     -- messages read from it
  loaded_at timestamptz not null default now(),
  primary key (place, tool, path)
);

-- Sutradhar's own files, in pieces small enough to show as a hit.
create table mem_docs (
  path     text not null,
  part     int not null,
  changed  timestamptz not null,
  body     text not null,
  tsv      tsvector generated always as (to_tsvector('simple', mem_words(body))) stored,
  primary key (path, part)
);
create index mem_docs_tsv on mem_docs using gin (tsv);

-- Every search that was run, by whom and for which job.
create table mem_searches (
  id      bigserial primary key,
  at      timestamptz not null default now(),
  writer  text not null,
  job     text not null default '',
  q       text not null,
  hits    int not null default 0
);
create index mem_searches_job on mem_searches (job) where job <> '';
create index mem_searches_writer on mem_searches (writer, at desc);

reset role;
grant select on sutradhar.mem_messages, sutradhar.mem_sessions, sutradhar.mem_in, sutradhar.mem_files,
                sutradhar.mem_docs, sutradhar.mem_searches to sutradhar_writer;
grant insert, update, delete on sutradhar.mem_messages, sutradhar.mem_sessions, sutradhar.mem_in, sutradhar.mem_files,
                sutradhar.mem_docs to sutradhar_relay;
grant insert on sutradhar.mem_searches to sutradhar_relay;
grant usage on sequence sutradhar.mem_searches_id_seq to sutradhar_relay;
grant execute on function sutradhar.mem_words(text) to sutradhar_writer, sutradhar_relay;
