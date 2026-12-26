-- Sutradhar 0036: a send is made once, and wholly (docs/THREADS.md, "A send is made once, and wholly").
--
-- owner_receipts   one row for each deliberate act of the owner that carried an id of its own (the page makes one for
--                  each send; a send repeated because its answer was lost carries the same one). The row is written in
--                  the same transaction as what the act did, so either both are there or neither.
--     operation    what kind of act ('talk.send': a message to an agent).
--     intent       the id the page gave it.
--     payload      a hash of what the act was (the agent, the thread, the tool, the authority of the session it came
--                  from, the words): the same id with the same payload is the same act and is answered with `result`;
--                  with another payload it is refused.
--     result       what the first one came to, as it was answered.
-- A row is kept for good: with it gone, the same send arriving late would be made a second time.
--
-- His message, the console's answer to it and the work it starts are one transaction now. They stand in the order they
-- were written, because a message's place is given by the order of writing within one transaction (0035); the time a
-- message is stamped with stays the time its transaction began, as it was.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table owner_receipts (
  owner     text not null default 'owner',
  operation text not null,
  intent    text not null,
  payload   text not null,
  result    jsonb not null default '{}',
  at        timestamptz not null default now(),
  primary key (owner, operation, intent)
);

reset role;
grant select on sutradhar.owner_receipts to sutradhar_writer;
grant insert, update on sutradhar.owner_receipts to sutradhar_relay;
