-- All tables. Running this again is safe.
do $$ begin
  if not exists (select from pg_roles where rolname = 'office') then create role office login; end if;
end $$;
create schema if not exists office;

create table if not exists office.users (
  id bigint generated always as identity primary key,
  email text not null unique check (email = lower(email)),
  name text not null,
  sees text not null check (sees in ('finance', 'people', 'all')),
  password_hash text not null,
  blocked boolean not null default false,
  created_at timestamptz not null default now()
);
create table if not exists office.sessions (
  hash text primary key,
  user_id bigint references office.users on delete cascade,
  workspace text not null default 'main',
  expires_at timestamptz not null
);

create table if not exists office.files (
  sha text primary key,
  type text not null,
  data bytea not null
);
alter table office.files alter column data set storage external;

create table if not exists office.documents (
  id bigint generated always as identity primary key,
  workspace text not null default 'main',
  sha text references office.files,
  name text not null,
  source text not null,                  -- upload, mail, drive, sample
  sender text not null default '',
  added_by bigint references office.users on delete set null,
  added_at timestamptz not null default now(),
  status text not null default 'queued' check (status in ('queued', 'reading', 'review', 'done', 'failed', 'aside')),
  kind text,
  as_kind text,                          -- a person said what it is
  pages int not null default 0,
  fields jsonb not null default '{}',
  as_read jsonb not null default '{}',   -- what the AI read, before any correction
  issues jsonb not null default '{}',
  other jsonb not null default '{}',     -- the second reading, where it differs
  note text not null default '',
  same_as bigint,
  key1 text, key2 text,
  attempts int not null default 0,
  next_try timestamptz not null default now(),
  read_at timestamptz,
  seconds real,
  usd numeric not null default 0,
  done_by text,
  done_at timestamptz,
  version int not null default 1,
  sheet_state text not null default '',  -- '', waiting, sent, failed
  sheet_tries int not null default 0,
  alerted boolean not null default false
);
create index if not exists documents_list on office.documents (workspace, status, added_at desc);
create index if not exists documents_queue on office.documents (next_try) where status in ('queued', 'reading');
create index if not exists documents_key1 on office.documents (workspace, key1);
create index if not exists documents_key2 on office.documents (workspace, key2);
create index if not exists documents_sha on office.documents (sha);

create table if not exists office.history (
  id bigint generated always as identity primary key,
  document_id bigint references office.documents on delete cascade,
  at timestamptz not null default now(),
  who text not null,
  what text not null
);
create index if not exists history_document on office.history (document_id);

-- The category a person chose for a supplier. Used for the next document of the same supplier.
create table if not exists office.suppliers (
  workspace text not null,
  supplier text not null,
  category text not null,
  primary key (workspace, supplier)
);

-- Letters and Drive files that were already collected
create table if not exists office.collected (
  source text not null,
  ref text not null,
  at timestamptz not null default now(),
  primary key (source, ref)
);
create table if not exists office.spend (
  day date primary key,
  usd numeric not null default 0
);
-- State of the connections, shown in the office: mail, drive, sheets, telegram, claude
create table if not exists office.health (
  name text primary key,
  ok boolean not null,
  message text not null default '',
  at timestamptz not null default now(),
  alerted boolean not null default false
);

grant usage on schema office to office;
grant select, insert, update, delete on all tables in schema office to office;
grant usage on all sequences in schema office to office;
