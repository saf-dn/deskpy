-- 1. Buat Tabel Users
CREATE TABLE IF NOT EXISTS public.users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    plan TEXT DEFAULT 'free',
    devices TEXT[] DEFAULT '{}',
    max_devices INT DEFAULT 2,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- 2. Buat Tabel Quota untuk melacak penggunaan per hari (Free) atau per bulan (Premium)
CREATE TABLE IF NOT EXISTS public.quota (
    user_id UUID REFERENCES public.users(id) ON DELETE CASCADE,
    period TEXT NOT NULL,
    used_count INT DEFAULT 0,
    PRIMARY KEY (user_id, period)
);

-- 3. Aktifkan Row Level Security (RLS) - Opsional, tapi baik untuk keamanan
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.quota ENABLE ROW LEVEL SECURITY;

-- Berikan akses baca/tulis ke anon/service_role
CREATE POLICY "Allow all operations for anon" ON public.users FOR ALL USING (true);
CREATE POLICY "Allow all operations for anon" ON public.quota FOR ALL USING (true);
