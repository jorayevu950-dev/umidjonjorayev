-- Optimus: Supabase -> SQL Editor da BIR MARTA ishga tushiring. Qayta ishga tushirsa ham xavfsiz.

-- Foydalanuvchi balansi (bot yangilab turadi, sayt faqat ko'rsatadi)
alter table optimus_users add column if not exists balance bigint not null default 0;

-- Kirish kodlari: bir martalik, yashirin "poll" kalit bilan
alter table optimus_auth_codes add column if not exists poll_hash text;
alter table optimus_auth_codes add column if not exists ip_hash text;
create index if not exists optimus_auth_codes_ip_idx on optimus_auth_codes (ip_hash, created_at);

-- Buyurtmalar
alter table optimus_jobs add column if not exists price integer not null default 0;
alter table optimus_jobs add column if not exists order_id text;
alter table optimus_jobs add column if not exists error text;
alter table optimus_jobs add column if not exists result_text text;
alter table optimus_jobs add column if not exists file_name text;
alter table optimus_jobs add column if not exists file_url text;
alter table optimus_jobs add column if not exists started_at timestamptz;
alter table optimus_jobs add column if not exists finished_at timestamptz;
alter table optimus_jobs add column if not exists created_at timestamptz not null default now();
create index if not exists optimus_jobs_status_idx on optimus_jobs (status, created_at);
create index if not exists optimus_jobs_user_idx on optimus_jobs (telegram_id, created_at);

-- To'lovlar: botdagi chek raqami (ext_id) bo'yicha yangilanadi
alter table optimus_payments add column if not exists ext_id text;
create unique index if not exists optimus_payments_ext_idx on optimus_payments (ext_id);

-- Ishlar tarixi
alter table optimus_works add column if not exists created_at timestamptz not null default now();
create index if not exists optimus_works_user_idx on optimus_works (telegram_id, created_at);

-- Fayllar uchun YOPIQ bucket (faqat imzolangan havola orqali yuklanadi)
insert into storage.buckets (id, name, public) values ('job-files', 'job-files', false)
on conflict (id) do update set public = false;

-- RLS yoqilgan bo'lib qolsin (policy yo'q: faqat server kaliti ishlaydi)
alter table optimus_users enable row level security;
alter table optimus_jobs enable row level security;
alter table optimus_works enable row level security;
alter table optimus_payments enable row level security;
alter table optimus_auth_codes enable row level security;
