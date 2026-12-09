-- Sutradhar 0017: reviews of a release by a second model, kept as facts.
--
-- `sut review` asks for a review of a change on a ticket. The console picks the reviewer (another
-- tool, another model, or the same model in a fresh session), queues it, and records here how the
-- review was done and what it said. A ticket whose last review says "fix first", or whose review has
-- not finished, is not closed by an agent (docs/REVIEW.md).

set local role sutradhar_owner;
set local search_path = sutradhar;

create table code_reviews (
  id          uuid primary key,
  ticket_id   text not null references tickets(id),
  pass        integer not null default 1 check (pass between 1 and 9),
  state       text not null check (state in ('waiting', 'running', 'done', 'failed', 'not-reviewed')),
  tool        text not null default '',
  model       text not null default '',
  how         text not null default '',
  why         text not null default '',
  verdict     text not null default '' check (verdict in ('', 'ship', 'fix first', 'not reviewed')),
  findings    text not null default '' check (length(findings) <= 60000),
  head        text not null default '',
  base        text not null default '',
  lines       integer not null default 0,
  tokens      bigint not null default 0,
  requested_by text not null default '',
  created_at  timestamptz not null default now(),
  done_at     timestamptz
);
create index code_reviews_ticket on code_reviews (ticket_id, created_at);

reset role;
grant select on sutradhar.code_reviews to sutradhar_writer;
grant insert, update on sutradhar.code_reviews to sutradhar_relay;
