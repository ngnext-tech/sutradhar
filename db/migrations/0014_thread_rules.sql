-- Sutradhar 0014: a thread remembers the rules its session was started with.
--
-- A thread continues its model session from one message to the next (0013). A session holds
-- what the agent was told when it began: who it is and its standing rules. When the owner
-- changes a profile or a rule, a continued session would go on under the old ones. The runner
-- now records a fingerprint of them with the session and starts a new session from the notes
-- when they differ.

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table threads add column session_rules text not null default '' check (length(session_rules) <= 64);
