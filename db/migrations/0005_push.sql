-- Sutradhar 0005: the owner's devices that asked for notifications.
--
-- One row per browser that turned notifications on. `endpoint` is the address its push
-- service gave it; `p256dh` and `auth` are that browser's public key and shared secret,
-- used to encrypt each notification so that only that browser can read it. Working
-- state: a row is removed when the push service says the browser is gone.

set local role sutradhar_owner;
set local search_path = sutradhar;

create table push_subscriptions (
  endpoint   text primary key,
  p256dh     text not null,
  auth       text not null,
  label      text not null default '',      -- what the browser calls itself, for the owner's list
  created_at timestamptz not null default now(),
  last_ok_at timestamptz,
  failures   int not null default 0
);

reset role;
grant select on sutradhar.push_subscriptions to sutradhar_writer;
grant insert, update, delete on sutradhar.push_subscriptions to sutradhar_relay;
