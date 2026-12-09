-- Sutradhar 0019: a review records the commits it covers.
--
-- A review said "fix first" for one commit, and a later ship for a different commit cleared the ticket,
-- although the first commit was never shipped (found by the product's own review of 0.9.75 to 0.9.77).
-- `sut review` now sends every commit between base and head; the console keeps those it can prove by
-- git's own hashes to be ancestors of the head. A fix first is cleared only by a later ship that covers
-- the commit it was said for (docs/REVIEW.md).

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table code_reviews add column if not exists covers text[] not null default '{}';

reset role;
