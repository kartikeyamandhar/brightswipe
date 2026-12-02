-- Live roles, two-tab save protection, plans and referrals, confirmation emails, and cost alerts.
-- Safe to run more than once. Run it before deploying this version.

-- Live roles: one shared snapshot so every server refreshes from the job boards at most every 30 minutes.
create table if not exists public.brightswipe_job_snapshots (
    id smallint primary key check (id = 1),
    catalog jsonb not null,
    fetched_at timestamptz not null
);
alter table public.brightswipe_job_snapshots enable row level security;
revoke all on public.brightswipe_job_snapshots from anon, authenticated;
grant select, insert, update on public.brightswipe_job_snapshots to service_role;

-- Two tabs: a save only lands if nobody saved since this tab loaded.
alter table public.brightswipe_workspaces
    add column if not exists revision bigint not null default 0;

-- One email per application that the employer never confirmed.
alter table public.brightswipe_applications
    add column if not exists unconfirmed_notified_at timestamptz;
create index if not exists brightswipe_applications_unconfirmed
    on public.brightswipe_applications (approved_at)
    where confirmed_at is null and unconfirmed_notified_at is null;
grant select, insert, update on public.brightswipe_applications to service_role;

-- Plans. Written only by the Stripe webhook; a student can read their own.
create table if not exists public.brightswipe_subscriptions (
    user_id uuid primary key references auth.users (id) on delete cascade,
    plan text not null check (plan in ('pro')),
    status text not null,
    stripe_customer_id text,
    stripe_subscription_id text unique,
    current_period_end timestamptz,
    updated_at timestamptz not null default now()
);
alter table public.brightswipe_subscriptions enable row level security;
revoke all on public.brightswipe_subscriptions from anon, authenticated;
grant select on public.brightswipe_subscriptions to authenticated;
grant select, insert, update, delete on public.brightswipe_subscriptions to service_role;
drop policy if exists "Users read their own BrightSwipe subscription" on public.brightswipe_subscriptions;
create policy "Users read their own BrightSwipe subscription"
on public.brightswipe_subscriptions
for select to authenticated
using ((select auth.uid()) = user_id);

-- Referrals: one invite code per student, and who invited whom.
create table if not exists public.brightswipe_referral_codes (
    user_id uuid primary key references auth.users (id) on delete cascade,
    code text not null unique check (code ~ '^[A-Z2-9]{8}$'),
    created_at timestamptz not null default now()
);
create table if not exists public.brightswipe_referrals (
    id uuid primary key default gen_random_uuid(),
    referrer_id uuid not null references auth.users (id) on delete cascade,
    referred_id uuid not null unique references auth.users (id) on delete cascade,
    created_at timestamptz not null default now(),
    completed_at timestamptz,
    check (referrer_id <> referred_id)
);
create index if not exists brightswipe_referrals_referrer on public.brightswipe_referrals (referrer_id);
alter table public.brightswipe_referral_codes enable row level security;
alter table public.brightswipe_referrals enable row level security;
revoke all on public.brightswipe_referral_codes, public.brightswipe_referrals from anon, authenticated;
grant select, insert, update, delete on public.brightswipe_referral_codes, public.brightswipe_referrals to service_role;

-- Alerts already sent, so each goes out once.
create table if not exists public.brightswipe_alerts (
    id uuid primary key default gen_random_uuid(),
    kind text not null,
    key text not null,
    detail jsonb,
    created_at timestamptz not null default now(),
    unique (kind, key)
);
alter table public.brightswipe_alerts enable row level security;
revoke all on public.brightswipe_alerts from anon, authenticated;
grant select, insert, delete on public.brightswipe_alerts to service_role;

-- The cost view now also counts AI rewording calls, which carry real cost.
create or replace view public.brightswipe_metric_cost as
select
    date_trunc('month', created_at) as month,
    user_id,
    count(*) filter (where behavior = 'resume_tailoring') as tailoring_requests,
    sum(cost_usd) as cost_usd,
    count(*) filter (where behavior = 'resume_rewording') as rewording_requests
from public.brightswipe_usage
group by 1, 2;
revoke all on public.brightswipe_metric_cost from anon, authenticated;
grant select on public.brightswipe_metric_cost to service_role;
