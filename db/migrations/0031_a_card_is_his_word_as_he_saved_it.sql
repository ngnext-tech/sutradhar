-- Sutradhar 0031: a card for a client or a project counts as the owner's word only as he saved it.
--
-- A card (docs/SUBJECTS.md) is a file in the data folder, and what it says is given to every agent as the owner's
-- own standing rule for that work. A file can be written by anything that can write the folder. So the console keeps,
-- for each card, the fingerprint of the file as the owner last saved it on the console's page, signed in. A card whose
-- file does not carry that fingerprint (written by hand, or changed since) is not given to any agent and places no
-- work: the page shows it to him as changed outside the page, and his Save there accepts it.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table subject_cards (
  name      text primary key,
  sha256    text not null default '',         -- of the file as he saved it; '' once the card is set aside
  saved_at  timestamptz not null default now()
);

reset role;
grant select on sutradhar.subject_cards to sutradhar_writer;
grant insert, update on sutradhar.subject_cards to sutradhar_relay;
