create table if not exists public.brightswipe_applications (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users (id) on delete cascade,
    job_id text not null,
    employer_name text not null,
    job_title text not null,
    created_at timestamptz not null default now(),
    tracking_status text check (tracking_status in (
        'Applied', 'In review', 'Interviewing', 'Offer', 'Rejected', 'Withdrawn'
    )),
    unique (user_id, job_id)
);

alter table public.brightswipe_applications enable row level security;
revoke all on public.brightswipe_applications from anon, authenticated;
grant select on public.brightswipe_applications to authenticated;
grant select, insert, update on public.brightswipe_applications to service_role;

create policy "Users read their own BrightSwipe history"
on public.brightswipe_applications
for select to authenticated
using ((select auth.uid()) = user_id);
