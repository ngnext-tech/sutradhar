-- Sutradhar 0015: the chief may add an agent.
--
-- The chief (an agent whose profile says `chief: true`) writes a new agent on the owner's yes:
-- its profile file and a signing key. The console registers the key through this function. It
-- adds an agent writer with no database login and one key, and nothing else: it cannot add an
-- owner or a script, a login, or a key to a writer that exists.

set local role sutradhar_owner;
set local search_path = sutradhar;

create function register_agent_key(p_name text, p_key_id text, p_pubkey bytea) returns void
language plpgsql security definer set search_path = sutradhar, pg_temp as $$
begin
  if p_name !~ '^[a-z0-9][a-z0-9-]{0,29}$' or p_name ~ '^runner-' or p_name in ('owner', 'console')
     or p_key_id !~ '^[0-9a-f]{8,64}$' then
    raise exception 'bad agent name or key id';
  end if;
  if exists (select 1 from writers where name = p_name) then
    raise exception 'a writer named % exists', p_name;
  end if;
  insert into writers (name, db_role, kind) values (p_name, ('-' || p_name)::name, 'agent');
  insert into writer_keys (key_id, writer, pubkey) values (p_key_id, p_name, p_pubkey);
end $$;
revoke all on function register_agent_key(text, text, bytea) from public;

reset role;
grant execute on function sutradhar.register_agent_key(text, text, bytea) to sutradhar_relay;
