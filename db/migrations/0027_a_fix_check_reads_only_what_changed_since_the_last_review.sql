-- Sutradhar 0027: a pass after "fix first" reads only what changed since the last review.
--
-- Every pass of a review read the whole change from the accepted base, so each pass found new rare cases in code
-- the earlier passes had already read, and one release took more than eighteen passes. Now a pass that follows a
-- "fix first" from the same base is a fix-check: it reads the change from the commit the last review read
-- (`since`) to the new head, and checks that each earlier finding is closed. A fix-check's "ship" accepts
-- nothing and closes nothing: the full review of the whole range from the base still has to say ship, once, at
-- the end (docs/REVIEW.md).

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table code_reviews
  add column kind  text not null default 'full' check (kind in ('full', 'fix-check')),
  add column since text not null default '';

-- A review's answer is kept whole: its findings are what the next pass is told to check, so a cut one would lose any
-- finding past the cut. An answer longer than this is refused and the review fails (sutradhar_console/app.py).
alter table code_reviews drop constraint if exists code_reviews_findings_check;
alter table code_reviews add constraint code_reviews_findings_check check (length(findings) <= 1000000);

reset role;
