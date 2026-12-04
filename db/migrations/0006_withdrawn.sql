-- Sutradhar 0006: an approval request can be withdrawn.
--
-- A card that nobody can usefully answer any more leaves the owner's waiting list without
-- pretending he refused it: the run that asked was a scheduled one and has ended, or the
-- writer that asked takes its request back. The row stays, with who withdrew it and why.

set local role sutradhar_owner;
set local search_path = sutradhar;

alter table approvals drop constraint approvals_state_check;
alter table approvals add constraint approvals_state_check
  check (state in ('pending', 'approved', 'refused', 'used', 'withdrawn'));

reset role;
