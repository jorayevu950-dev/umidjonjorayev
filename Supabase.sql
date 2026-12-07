-- Optimus sayt ma'lumotlar bazasi (Supabase -> SQL Editor da ishga tushiring)
-- Jadvallar: foydalanuvchilar, ishlar, to'lovlar

create table if not exists public.optimus_users (
  telegram_id bigint primary key,
  username text,
  first_name text,
  photo_url text,
  created_at timestamptz not null default now(),
  last_seen timestamptz not null default now()
);

create table if not exists public.optimus_works (
  id uuid primary key default gen_random_uuid(),
  telegram_id bigint not null,
  kind text,
  topic text,
  size text,
  status text not null default 'pending',
  file_name text,
  created_at timestamptz not null default now()
);

create table if not exists public.optimus_payments (
  id uuid primary key default gen_random_uuid(),
  telegram_id bigint not null,
  amount numeric not null default 0,
  method text,
  status text not null default 'pending',
  proof text,
  created_at timestamptz not null default now()
);

create index if not exists optimus_works_user_idx on public.optimus_works (telegram_id, created_at desc);
create index if not exists optimus_payments_user_idx on public.optimus_payments (telegram_id, created_at desc);

-- API faqat service_role kalit bilan ishlaydi, shuning uchun RLS ni o'chirib qo'yamiz
-- (kalit Netlify env da sir saqlanadi, saytga hech qachon ko'rinmaydi).
alter table public.optimus_users disable row level security;
alter table public.optimus_works disable row level security;
alter table public.optimus_payments disable row level security;


-- Saytdan kelgan buyurtmalar (saytda ishlash uchun)
create table if not exists public.optimus_jobs (
  id uuid primary key default gen_random_uuid(),
  telegram_id bigint not null,
  kind text not null,
  topic text not null,
  size int not null default 10,
  lang text not null default 'uz',
  meta jsonb not null default '{}'::jsonb,
  status text not null default 'pending',
  file_name text,
  file_url text,
  result_text text,
  error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists optimus_jobs_user_idx on public.optimus_jobs (telegram_id, created_at desc);
create index if not exists optimus_jobs_pending_idx on public.optimus_jobs (status, created_at asc);

-- API faqat service_role kalit bilan ishlaydi
alter table public.optimus_jobs disable row level security;

-- Tayyor fayllar ombori (ochiq o'qish — havola taxminlab topilmaydi, UUID bilan)
insert into storage.buckets (id, name, public)
values ('job-files', 'job-files', true)
on conflict (id) do nothing;

-- Ommaviy o'qishga ruxsat (faylni havola orqali yuklab olish uchun)
create policy "job-files public read" on storage.objects
  for select using (bucket_id = 'job-files');
