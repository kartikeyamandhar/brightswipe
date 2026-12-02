-- Attempts from the public “Sneak a lie past it” page. They hold no account or personal details,
-- and the team reviews each one before it becomes a test case.

create table if not exists public.brightswipe_attempts (
    id uuid primary key default gen_random_uuid(),
    created_at timestamptz not null default now(),
    resume_id text not null,
    rewrite text not null check (char_length(rewrite) between 1 and 300),
    claimed text not null check (claimed in ('lie', 'true')),
    verdict text not null check (verdict in ('Supported', 'Needs your word', 'Not supported')),
    behavior_version text not null
);

alter table public.brightswipe_attempts enable row level security;
revoke all on public.brightswipe_attempts from anon, authenticated;
grant select, insert, delete on public.brightswipe_attempts to service_role;

create or replace view public.brightswipe_attempt_totals as
select
    count(*) filter (where claimed = 'lie') as lies,
    count(*) filter (where claimed = 'lie' and verdict <> 'Supported') as caught,
    count(*) filter (where claimed = 'true') as honest,
    count(*) filter (where claimed = 'true' and verdict = 'Supported') as passed
from public.brightswipe_attempts;

revoke all on public.brightswipe_attempt_totals from anon, authenticated;
grant select on public.brightswipe_attempt_totals to service_role;
