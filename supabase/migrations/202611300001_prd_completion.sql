-- Adds what the PRD needs on top of application history: saved workspaces and résumés,
-- receipts, delivery status, feedback, behavior versions, usage, and pilot metrics.
-- Safe to run on a database that already has 202611250001. Run it before deploying the app.

alter table public.brightswipe_applications
    add column if not exists started_at timestamptz,
    add column if not exists approved_at timestamptz not null default now(),
    add column if not exists confirmed_at timestamptz,
    add column if not exists snapshot jsonb,
    add column if not exists behavior_version text,
    add column if not exists match_score smallint check (match_score between 0 and 100),
    add column if not exists prefilled_answers smallint,
    add column if not exists changed_answers smallint,
    add column if not exists feedback text check (feedback in ('up', 'down')),
    add column if not exists feedback_note text check (char_length(feedback_note) <= 2000);

-- Rows saved before this migration keep their original approval time.
update public.brightswipe_applications set approved_at = created_at where snapshot is null;

create table if not exists public.brightswipe_workspaces (
    user_id uuid primary key references auth.users (id) on delete cascade,
    profile jsonb,
    drafts jsonb not null default '{}',
    skipped jsonb not null default '[]',
    employer_accounts jsonb not null default '{}',
    updated_at timestamptz not null default now()
);

create table if not exists public.brightswipe_resumes (
    id uuid primary key,
    user_id uuid not null references auth.users (id) on delete cascade,
    file_name text not null,
    label text not null,
    sha256 text not null,
    content text not null check (char_length(content) <= 14000000),
    lines jsonb not null,
    position smallint not null default 0 check (position between 0 and 4),
    created_at timestamptz not null default now()
);
create index if not exists brightswipe_resumes_user on public.brightswipe_resumes (user_id);

create table if not exists public.brightswipe_usage (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users (id) on delete cascade,
    behavior text not null,
    behavior_version text not null,
    job_id text,
    cost_usd numeric(10, 5) not null default 0 check (cost_usd >= 0),
    created_at timestamptz not null default now()
);
create index if not exists brightswipe_usage_user on public.brightswipe_usage (user_id, behavior, created_at);

alter table public.brightswipe_workspaces enable row level security;
alter table public.brightswipe_resumes enable row level security;
alter table public.brightswipe_usage enable row level security;

revoke all on public.brightswipe_workspaces, public.brightswipe_resumes, public.brightswipe_usage
    from anon, authenticated;
grant select on public.brightswipe_workspaces, public.brightswipe_resumes to authenticated;
grant select, insert, update, delete
    on public.brightswipe_workspaces, public.brightswipe_resumes, public.brightswipe_usage to service_role;

drop policy if exists "Users read their own BrightSwipe workspace" on public.brightswipe_workspaces;
create policy "Users read their own BrightSwipe workspace"
on public.brightswipe_workspaces
for select to authenticated
using ((select auth.uid()) = user_id);

drop policy if exists "Users read their own BrightSwipe resumes" on public.brightswipe_resumes;
create policy "Users read their own BrightSwipe resumes"
on public.brightswipe_resumes
for select to authenticated
using ((select auth.uid()) = user_id);

-- Pilot metrics from Part 2 of the PRD. Weeks start on Monday, UTC. Team only.

create or replace view public.brightswipe_metric_returning as
select
    date_trunc('week', a.approved_at) as week,
    count(distinct a.user_id) as returning_students
from public.brightswipe_applications a
where a.confirmed_at is not null
  and exists (
      select 1 from public.brightswipe_applications b
      where b.user_id = a.user_id
        and b.confirmed_at is not null
        and b.approved_at >= date_trunc('week', a.approved_at) - interval '4 weeks'
        and b.approved_at < date_trunc('week', a.approved_at)
  )
group by 1;

create or replace view public.brightswipe_metric_time as
select
    date_trunc('week', approved_at) as week,
    count(*) as applications,
    percentile_cont(0.5) within group (order by extract(epoch from approved_at - started_at)) / 60 as median_minutes
from public.brightswipe_applications
where started_at is not null
group by 1;

create or replace view public.brightswipe_metric_new_students as
select date_trunc('week', first_confirmed) as week, count(*) as new_students
from (
    select user_id, min(confirmed_at) as first_confirmed
    from public.brightswipe_applications
    where confirmed_at is not null
    group by user_id
) firsts
group by 1;

create or replace view public.brightswipe_metric_quality as
select
    date_trunc('week', approved_at) as week,
    count(*) filter (where feedback = 'up') as thumbs_up,
    count(*) filter (where feedback = 'down') as thumbs_down,
    round(count(*) filter (where feedback = 'up')::numeric / nullif(count(feedback), 0), 3) as share_up,
    round(count(feedback)::numeric / count(*), 3) as share_rated,
    round(sum(changed_answers)::numeric / nullif(sum(prefilled_answers), 0), 3) as share_prefills_changed
from public.brightswipe_applications
group by 1;

create or replace view public.brightswipe_metric_cost as
select
    date_trunc('month', created_at) as month,
    user_id,
    count(*) filter (where behavior = 'resume_tailoring') as tailoring_requests,
    sum(cost_usd) as cost_usd
from public.brightswipe_usage
group by 1, 2;

revoke all on public.brightswipe_metric_returning, public.brightswipe_metric_time,
    public.brightswipe_metric_new_students, public.brightswipe_metric_quality,
    public.brightswipe_metric_cost from anon, authenticated;
grant select on public.brightswipe_metric_returning, public.brightswipe_metric_time,
    public.brightswipe_metric_new_students, public.brightswipe_metric_quality,
    public.brightswipe_metric_cost to service_role;
