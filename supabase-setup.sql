-- Speicherpunkt: einmal im Supabase SQL Editor ausführen.
-- Eine Zeile pro Person. Jede Person sieht und ändert nur ihre eigene Zeile.

create table if not exists public.sp_state (
  user_id    uuid primary key default auth.uid() references auth.users (id) on delete cascade,
  data       jsonb  not null,
  updated_at bigint not null default 0
);

alter table public.sp_state enable row level security;

drop policy if exists "sp_state lesen"   on public.sp_state;
drop policy if exists "sp_state anlegen" on public.sp_state;
drop policy if exists "sp_state ändern"  on public.sp_state;
drop policy if exists "sp_state löschen" on public.sp_state;

create policy "sp_state lesen"   on public.sp_state for select to authenticated using (auth.uid() = user_id);
create policy "sp_state anlegen" on public.sp_state for insert to authenticated with check (auth.uid() = user_id);
create policy "sp_state ändern"  on public.sp_state for update to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
create policy "sp_state löschen" on public.sp_state for delete to authenticated using (auth.uid() = user_id);

grant select, insert, update, delete on public.sp_state to authenticated;
revoke all on public.sp_state from anon;

-- Vorschläge für Mini-Schritte: Tageskontingent pro Person (schützt vor Kosten durch Missbrauch).
create table if not exists public.sp_usage (
  user_id uuid not null references auth.users (id) on delete cascade,
  day     date not null,
  n       int  not null default 0,
  primary key (user_id, day)
);
alter table public.sp_usage enable row level security;   -- keine Policies: nur die Funktion unten schreibt hier

create or replace function public.sp_take_quota()
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare c int;
begin
  if auth.uid() is null then return false; end if;
  insert into public.sp_usage (user_id, day, n) values (auth.uid(), current_date, 1)
  on conflict (user_id, day) do update set n = public.sp_usage.n + 1
  returning n into c;
  return c <= 40;   -- höchstens 40 Vorschläge pro Person und Tag
end $$;

revoke all on function public.sp_take_quota() from public, anon;
grant execute on function public.sp_take_quota() to authenticated;

-- Konto löschen: Jede Person kann ihr eigenes Konto löschen. Projekte (sp_state) und Kontingent (sp_usage)
-- werden dabei automatisch mitgelöscht (on delete cascade).
create or replace function public.sp_delete_account()
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  if auth.uid() is null then raise exception 'nicht angemeldet'; end if;
  delete from auth.users where id = auth.uid();
end $$;

revoke all on function public.sp_delete_account() from public, anon;
grant execute on function public.sp_delete_account() to authenticated;

-- Warteliste der Landingpage. Jeder darf sich eintragen, aber niemand kann die Liste über die App lesen.
-- Anschauen: im Supabase Table Editor (Tabelle sp_waitlist).
create table if not exists public.sp_waitlist (
  id         uuid primary key default gen_random_uuid(),
  email      text not null check (char_length(email) between 6 and 254 and email ~* '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
  note       text check (note is null or char_length(note) <= 1000),
  source     text check (source is null or char_length(source) <= 50),
  created_at timestamptz not null default now()
);
create unique index if not exists sp_waitlist_email_idx on public.sp_waitlist (lower(email));
alter table public.sp_waitlist enable row level security;

drop policy if exists "sp_waitlist eintragen" on public.sp_waitlist;
create policy "sp_waitlist eintragen" on public.sp_waitlist for insert to anon, authenticated with check (true);

revoke all on public.sp_waitlist from anon, authenticated;
grant insert on public.sp_waitlist to anon, authenticated;

-- ---------------------------------------------------------------------------------------------
-- Schutz vor gleichzeitigem Schreiben (ab Version 8)
-- ---------------------------------------------------------------------------------------------
-- Revisionszähler: Jede Änderung an sp_state erhöht rev um 1. Die App schreibt nur, wenn rev seit dem
-- Lesen gleich geblieben ist. So überschreibt ein Gerät nie die Änderung eines anderen.
alter table public.sp_state add column if not exists rev bigint not null default 0;

create or replace function public.sp_state_bump()
returns trigger
language plpgsql
set search_path = public
as $$
begin
  new.rev := old.rev + 1;
  return new;
end $$;

drop trigger if exists sp_state_bump on public.sp_state;
create trigger sp_state_bump before update on public.sp_state
  for each row execute function public.sp_state_bump();

-- Die Schnittstelle für andere Programme aus Version 8 gibt es nicht mehr. Ihre Teile werden hier entfernt
-- (nichts passiert, wenn sie nie angelegt wurden). Projekte bleiben unberührt.
drop function if exists public.sp_api_open(text, boolean);
drop function if exists public.sp_api_write(text, bigint, jsonb);
drop function if exists public.sp_api_token_new();
drop function if exists public.sp_api_token_info();
drop function if exists public.sp_api_token_revoke();
drop table if exists public.sp_api_tokens;

-- ---------------------------------------------------------------------------------------------
-- Erinnerungen per Mitteilung (Push), ab Version 10
-- ---------------------------------------------------------------------------------------------
-- Ablauf: Alle 5 Minuten ruft die Datenbank die Edge Function «push» auf und gibt ihr einen Einmal-Code mit.
-- Nur mit diesem Code bekommt die Funktion die fälligen Erinnerungen. Es braucht keine Secrets.

-- Geräte, die Mitteilungen bekommen sollen. Zugriff nur über die Funktionen unten.
create table if not exists public.sp_push_subs (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references auth.users (id) on delete cascade,
  endpoint   text not null unique check (endpoint ~ '^https://' and char_length(endpoint) <= 1000),
  p256dh     text not null check (char_length(p256dh) between 80 and 100),
  auth       text not null check (char_length(auth) between 16 and 40),
  created_at timestamptz not null default now()
);
create index if not exists sp_push_subs_user_idx on public.sp_push_subs (user_id);
alter table public.sp_push_subs add column if not exists test_at timestamptz;   -- gesetzt, wenn eine Probe-Mitteilung gewünscht ist
alter table public.sp_push_subs add column if not exists msg text check (msg is null or char_length(msg) <= 200);   -- Nachricht vom Betreiber
-- Was schon verschickt wurde, damit jede Erinnerung pro Gerät nur einmal kommt.
create table if not exists public.sp_push_sent (
  sub_id     uuid not null references public.sp_push_subs (id) on delete cascade,
  project_id text not null,
  remind_at  bigint not null,
  sent_at    timestamptz not null default now(),
  primary key (sub_id, project_id, remind_at)
);
-- Schlüsselpaar, mit dem sich die App bei den Mitteilungsdiensten ausweist (wird beim ersten Lauf erzeugt).
create table if not exists public.sp_push_keys (
  id   boolean primary key default true check (id),
  pub  text not null,
  priv text not null
);
create table if not exists public.sp_push_nonce (
  nonce      uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now()
);
alter table public.sp_push_subs  enable row level security;
alter table public.sp_push_sent  enable row level security;
alter table public.sp_push_keys  enable row level security;
alter table public.sp_push_nonce enable row level security;
revoke all on public.sp_push_subs, public.sp_push_sent, public.sp_push_keys, public.sp_push_nonce from anon, authenticated;

-- App: öffentlichen Schlüssel holen (null, solange der Zeitplan noch nie gelaufen ist).
create or replace function public.sp_push_public_key()
returns text language sql security definer set search_path = public stable
as $$ select pub from public.sp_push_keys limit 1 $$;

-- App: dieses Gerät anmelden. Gehörte es vorher zu einem anderen Konto, wechselt es zum aktuellen.
create or replace function public.sp_push_subscribe(p_endpoint text, p_p256dh text, p_auth text)
returns void language plpgsql security definer set search_path = public
as $$
begin
  if auth.uid() is null then raise exception 'nicht angemeldet'; end if;
  delete from public.sp_push_subs where endpoint = p_endpoint and user_id <> auth.uid();
  insert into public.sp_push_subs (user_id, endpoint, p256dh, auth) values (auth.uid(), p_endpoint, p_p256dh, p_auth)
  on conflict (endpoint) do update set p256dh = excluded.p256dh, auth = excluded.auth;
  -- höchstens 10 Geräte pro Konto, die ältesten fallen weg
  delete from public.sp_push_subs where user_id = auth.uid() and id not in
    (select id from public.sp_push_subs where user_id = auth.uid() order by created_at desc limit 10);
end $$;

-- App: Probe-Mitteilung an dieses Gerät. Löst den Versand sofort aus (höchstens alle 30 Sekunden).
create or replace function public.sp_push_test(p_endpoint text)
returns boolean language plpgsql security definer set search_path = public
as $$
begin
  if auth.uid() is null then raise exception 'nicht angemeldet'; end if;
  update public.sp_push_subs set test_at = now()
    where endpoint = p_endpoint and user_id = auth.uid() and (test_at is null or test_at < now() - interval '30 seconds');
  if not found then return false; end if;
  begin perform public.sp_push_tick(); exception when others then null; end;   -- sonst kommt sie mit dem nächsten Lauf
  return true;
end $$;

-- App: dieses Gerät abmelden.
create or replace function public.sp_push_unsubscribe(p_endpoint text)
returns void language plpgsql security definer set search_path = public
as $$
begin
  if auth.uid() is null then raise exception 'nicht angemeldet'; end if;
  delete from public.sp_push_subs where endpoint = p_endpoint and user_id = auth.uid();
end $$;

create or replace function public.sp_push_nonce_ok(p_nonce uuid)
returns boolean language sql security definer set search_path = public stable
as $$ select exists (select 1 from public.sp_push_nonce where nonce = p_nonce and created_at > now() - interval '5 minutes') $$;

-- Edge Function: fällige Erinnerungen abholen (nur mit gültigem Einmal-Code) und als verschickt vermerken.
-- Fällig heisst: Erinnerung liegt in den letzten 24 Stunden, Projekt ruht nicht und ist nicht abgeschlossen.
create or replace function public.sp_push_claim(p_nonce uuid)
returns jsonb language plpgsql security definer set search_path = public
as $$
declare
  k public.sp_push_keys%rowtype;
  ms bigint := (extract(epoch from clock_timestamp()) * 1000)::bigint;
  res jsonb;
begin
  if not public.sp_push_nonce_ok(p_nonce) then return jsonb_build_object('status', 401); end if;
  select * into k from public.sp_push_keys limit 1;
  if not found then return jsonb_build_object('status', 200, 'keys', null, 'due', '[]'::jsonb); end if;
  with due as (
    select s.id as sub_id, s.endpoint, s.p256dh, s.auth, p ->> 'id' as pid, left(p ->> 'name', 80) as name,
           (p ->> 'remindAt')::numeric::bigint as rat, left(p -> 'saves' -> -1 ->> 'next', 200) as next
    from public.sp_push_subs s
    join public.sp_state st on st.user_id = s.user_id
    cross join lateral jsonb_array_elements(
      case when jsonb_typeof(st.data -> 'projects') = 'array' then st.data -> 'projects' else '[]'::jsonb end) p
    where jsonb_typeof(p) = 'object' and jsonb_typeof(p -> 'id') = 'string' and jsonb_typeof(p -> 'remindAt') = 'number'
      and (p ->> 'remindAt')::numeric between ms - 86400000 and ms
      and p -> 'paused' is distinct from 'true'::jsonb
      and (p -> 'finished' is null or jsonb_typeof(p -> 'finished') = 'null')
    limit 500
  ), ins as (
    insert into public.sp_push_sent (sub_id, project_id, remind_at)
    select sub_id, pid, rat from due on conflict do nothing
    returning sub_id, project_id, remind_at
  )
  select coalesce(jsonb_agg(jsonb_build_object('sub', d.sub_id, 'endpoint', d.endpoint, 'p256dh', d.p256dh, 'auth', d.auth,
           'project', d.pid, 'remind', d.rat, 'name', d.name, 'next', d.next)), '[]'::jsonb) into res
  from due d join ins i on i.sub_id = d.sub_id and i.project_id = d.pid and i.remind_at = d.rat;
  -- Probe-Mitteilungen (aus den Einstellungen der App angefordert)
  with pick as (select id, endpoint, p256dh, auth, msg from public.sp_push_subs where test_at is not null or msg is not null for update),
       upd as (update public.sp_push_subs s set test_at = null, msg = null from pick where s.id = pick.id returning s.id)
  select res || coalesce(jsonb_agg(jsonb_build_object('sub', pick.id, 'endpoint', pick.endpoint, 'p256dh', pick.p256dh, 'auth', pick.auth,
           'project', '', 'remind', 0, 'name', 'Speicherpunkt',
           'text', coalesce(pick.msg, 'Das ist eine Probe. So meldet sich die App, wenn eine Erinnerung fällig ist.'))), '[]'::jsonb) into res
  from pick join upd on upd.id = pick.id;
  return jsonb_build_object('status', 200, 'keys', jsonb_build_object('pub', k.pub, 'priv', k.priv), 'due', res);
end $$;

-- Edge Function: beim allerersten Lauf das Schlüsselpaar ablegen. Gibt das gültige Paar zurück.
create or replace function public.sp_push_setkeys(p_nonce uuid, p_pub text, p_priv text)
returns jsonb language plpgsql security definer set search_path = public
as $$
declare k public.sp_push_keys%rowtype;
begin
  if not public.sp_push_nonce_ok(p_nonce) then return jsonb_build_object('status', 401); end if;
  if p_pub is null or char_length(p_pub) not between 80 and 100 or p_priv is null or char_length(p_priv) > 600 then
    return jsonb_build_object('status', 422);
  end if;
  insert into public.sp_push_keys (pub, priv) values (p_pub, p_priv) on conflict (id) do nothing;
  select * into k from public.sp_push_keys limit 1;
  return jsonb_build_object('status', 200, 'keys', jsonb_build_object('pub', k.pub, 'priv', k.priv));
end $$;

-- Edge Function: Ergebnis melden. Abgemeldete Geräte werden entfernt, Fehlgeschlagenes beim nächsten Lauf wiederholt.
create or replace function public.sp_push_report(p_nonce uuid, p_gone uuid[], p_failed jsonb)
returns jsonb language plpgsql security definer set search_path = public
as $$
begin
  if not public.sp_push_nonce_ok(p_nonce) then return jsonb_build_object('status', 401); end if;
  if p_gone is not null then delete from public.sp_push_subs where id = any (p_gone); end if;
  if jsonb_typeof(p_failed) = 'array' then
    delete from public.sp_push_sent t using jsonb_array_elements(p_failed) f
    where t.sub_id = (f ->> 'sub')::uuid and t.project_id = f ->> 'project' and t.remind_at = (f ->> 'remind')::bigint;
  end if;
  return jsonb_build_object('status', 200);
end $$;

-- Zeitplan: räumt auf, erzeugt einen Einmal-Code und ruft die Edge Function «push» auf.
create or replace function public.sp_push_tick()
returns void language plpgsql security definer set search_path = public
as $$
declare n uuid;
begin
  delete from public.sp_push_nonce where created_at < now() - interval '1 hour';
  delete from public.sp_push_sent where sent_at < now() - interval '3 days';
  if exists (select 1 from public.sp_push_keys) and not exists (select 1 from public.sp_push_subs) then return; end if;
  insert into public.sp_push_nonce default values returning nonce into n;
  perform net.http_post(
    url := 'https://satqwruqmwgcflcggbul.supabase.co/functions/v1/push',
    body := jsonb_build_object('nonce', n),
    headers := '{"Content-Type": "application/json"}'::jsonb,
    timeout_milliseconds := 25000);   -- Standard wären 5 Sekunden; das reicht bei mehreren Geräten oder Kaltstart nicht immer
end $$;

revoke all on function public.sp_push_public_key()                 from public, anon;
revoke all on function public.sp_push_subscribe(text, text, text)  from public, anon;
revoke all on function public.sp_push_unsubscribe(text)            from public, anon;
revoke all on function public.sp_push_test(text)                   from public, anon;
grant execute on function public.sp_push_test(text)                  to authenticated;
revoke all on function public.sp_push_nonce_ok(uuid)               from public, anon, authenticated;
revoke all on function public.sp_push_tick()                       from public, anon, authenticated;
revoke all on function public.sp_push_claim(uuid)                  from public;
revoke all on function public.sp_push_setkeys(uuid, text, text)    from public;
revoke all on function public.sp_push_report(uuid, uuid[], jsonb)  from public;
grant execute on function public.sp_push_public_key()                to authenticated;
grant execute on function public.sp_push_subscribe(text, text, text) to authenticated;
grant execute on function public.sp_push_unsubscribe(text)           to authenticated;
-- Diese drei ruft die Edge Function ohne Anmeldung auf; sie prüfen den Einmal-Code selbst.
grant execute on function public.sp_push_claim(uuid)                 to anon, authenticated;
grant execute on function public.sp_push_setkeys(uuid, text, text)   to anon, authenticated;
grant execute on function public.sp_push_report(uuid, uuid[], jsonb) to anon, authenticated;

-- ---------------------------------------------------------------------------------------------
-- Anonyme Zählung: Kommen Leute wieder? (ab Version 10)
-- ---------------------------------------------------------------------------------------------
-- Pro Gerät eine zufällige Nummer und die Tage, an denen die App geöffnet wurde. Keine Verbindung zu Konto oder E-Mail.
create table if not exists public.sp_visits (
  device uuid not null,
  day    date not null default current_date,
  primary key (device, day)
);
alter table public.sp_visits enable row level security;
revoke all on public.sp_visits from anon, authenticated;

create or replace function public.sp_seen(p_device uuid)
returns void language sql security definer set search_path = public
as $$ insert into public.sp_visits (device) values (p_device) on conflict do nothing $$;
revoke all on function public.sp_seen(uuid) from public;
grant execute on function public.sp_seen(uuid) to anon, authenticated;

-- Anschauen: Supabase → Table Editor → sp_wiederkehr. Eine Zeile pro Woche, in der Geräte zum ersten Mal kamen.
create or replace view public.sp_wiederkehr as
with f as (select device, min(day) as first from public.sp_visits group by device)
select date_trunc('week', f.first)::date as startwoche,
       count(*) as geraete,
       count(*) filter (where exists (select 1 from public.sp_visits v where v.device = f.device and v.day between f.first + 1 and f.first + 7))  as zurueck_in_woche_1,
       count(*) filter (where exists (select 1 from public.sp_visits v where v.device = f.device and v.day between f.first + 8 and f.first + 14)) as zurueck_in_woche_2,
       count(*) filter (where exists (select 1 from public.sp_visits v where v.device = f.device and v.day > f.first + 14))                        as zurueck_spaeter
from f group by 1 order by 1 desc;
revoke all on public.sp_wiederkehr from anon, authenticated;

-- ---------------------------------------------------------------------------------------------
-- Rückmeldungen aus der App (ab Version 11): anonym, nur eintragen, nie über die App lesbar.
-- Anschauen: Supabase → Table Editor → sp_feedback.
-- ---------------------------------------------------------------------------------------------
create table if not exists public.sp_feedback (
  id         uuid primary key default gen_random_uuid(),
  rating     text check (rating is null or rating in ('gut', 'mittel', 'schlecht')),
  note       text check (note is null or char_length(note) <= 1000),
  days       int  check (days is null or days between 0 and 100000),
  version    text check (version is null or char_length(version) <= 10),
  created_at timestamptz not null default now(),
  check (rating is not null or note is not null)
);
alter table public.sp_feedback enable row level security;
drop policy if exists "sp_feedback eintragen" on public.sp_feedback;
create policy "sp_feedback eintragen" on public.sp_feedback for insert to anon, authenticated with check (true);
revoke all on public.sp_feedback from anon, authenticated;
grant insert on public.sp_feedback to anon, authenticated;

-- ---------------------------------------------------------------------------------------------
-- Übersicht für den Betreiber (ab Version 12): speicherpunkt.zbinden.space/admin/
-- Zugriff nur für Konten in sp_admins. Eintragen (eigene E-Mail-Adresse des App-Kontos einsetzen):
--   insert into public.sp_admins (user_id) select id from auth.users where email = 'DEINE@ADRESSE' on conflict do nothing;
-- Die Übersicht zeigt Zahlen und technische Angaben zu Konten, aber nie den Inhalt von Projekten.
-- ---------------------------------------------------------------------------------------------
create table if not exists public.sp_admins (
  user_id uuid primary key references auth.users (id) on delete cascade
);
alter table public.sp_admins enable row level security;
revoke all on public.sp_admins from anon, authenticated;

create or replace function public.sp_is_admin()
returns boolean language sql security definer set search_path = public stable
as $$ select exists (select 1 from public.sp_admins where user_id = auth.uid()) $$;

create or replace function public.sp_admin_guard()
returns void language plpgsql security definer set search_path = public
as $$
begin
  if auth.uid() is null or not exists (select 1 from public.sp_admins where user_id = auth.uid()) then
    raise exception 'kein Zugriff' using errcode = '42501';
  end if;
end $$;

create or replace function public.sp_admin_overview()
returns jsonb language plpgsql security definer set search_path = public
as $$
declare
  ms bigint := (extract(epoch from clock_timestamp()) * 1000)::bigint;
  konten jsonb; daten jsonb; push jsonb; zaehlung jsonb; warte jsonb; fb jsonb; neu jsonb; v_cron jsonb; v_net jsonb; vor jsonb;
begin
  perform public.sp_admin_guard();
  select jsonb_build_object('total', count(*), 'bestaetigt', count(*) filter (where email_confirmed_at is not null),
           'neu_7_tage', count(*) filter (where created_at > now() - interval '7 days')) into konten from auth.users;
  with pr as (
    select st.user_id, st.updated_at, e as p from public.sp_state st
    left join lateral jsonb_array_elements(case when jsonb_typeof(st.data -> 'projects') = 'array' then st.data -> 'projects' else '[]'::jsonb end) e on true
  )
  select jsonb_build_object(
    'konten_mit_projekt', count(distinct user_id) filter (where p is not null),
    'konten_aktiv_7_tage', count(distinct user_id) filter (where updated_at > ms - 7 * 86400000::bigint),
    'projekte', count(p),
    'fertig', count(p) filter (where jsonb_typeof(p -> 'finished') = 'number'),
    'ruht', count(p) filter (where p -> 'paused' = 'true'::jsonb and jsonb_typeof(p -> 'finished') is distinct from 'number'),
    'speicherpunkte', coalesce(sum(case when jsonb_typeof(p -> 'saves') = 'array' then jsonb_array_length(p -> 'saves') else 0 end), 0),
    'erinnerungen_offen', count(p) filter (where jsonb_typeof(p -> 'remindAt') = 'number' and (p ->> 'remindAt')::numeric > ms
                                             and p -> 'paused' is distinct from 'true'::jsonb and jsonb_typeof(p -> 'finished') is distinct from 'number')
  ) into daten from pr;
  begin execute $q$ select coalesce(jsonb_agg(to_jsonb(x)), '[]'::jsonb) from (select d.status, d.start_time as zeit, left(d.return_message, 200) as meldung
      from cron.job_run_details d join cron.job j on j.jobid = d.jobid where j.jobname = 'speicherpunkt-push' order by d.start_time desc limit 5) x $q$ into v_cron;
  exception when others then v_cron := null; end;
  begin execute $q$ select coalesce(jsonb_agg(to_jsonb(x)), '[]'::jsonb) from (select r.status_code as status, r.created as zeit, r.timed_out as zeitueberschreitung,
      left(coalesce(r.error_msg, r.content::text), 200) as meldung from net._http_response r order by r.created desc limit 5) x $q$ into v_net;
  exception when others then v_net := null; end;
  select jsonb_build_object(
    'geraete', (select count(*) from public.sp_push_subs),
    'konten', (select count(distinct user_id) from public.sp_push_subs),
    'schluessel', exists (select 1 from public.sp_push_keys),
    'gesendet_24_std', (select count(*) from public.sp_push_sent where sent_at > now() - interval '24 hours'),
    'gesendet_3_tage', (select count(*) from public.sp_push_sent),
    'letzter_lauf', (select max(created_at) from public.sp_push_nonce),
    'zeitplan', v_cron, 'aufrufe', v_net) into push;
  select jsonb_build_object(
    'heute', (select count(*) from public.sp_visits where day = current_date),
    'geraete_7_tage', (select count(distinct device) from public.sp_visits where day > current_date - 7),
    'geraete_total', (select count(distinct device) from public.sp_visits),
    'tage', (select jsonb_agg(jsonb_build_object('tag', g::date, 'geraete', (select count(*) from public.sp_visits v where v.day = g::date)) order by g)
             from generate_series(current_date - 13, current_date, interval '1 day') g),
    'wiederkehr', (select coalesce(jsonb_agg(to_jsonb(w)), '[]'::jsonb) from (select * from public.sp_wiederkehr limit 8) w)) into zaehlung;
  select jsonb_build_object('total', (select count(*) from public.sp_waitlist),
    'eintraege', (select coalesce(jsonb_agg(to_jsonb(w)), '[]'::jsonb) from (select email, note as antwort, source as quelle, created_at as zeit from public.sp_waitlist order by created_at desc limit 30) w)) into warte;
  select jsonb_build_object('gut', count(*) filter (where rating = 'gut'), 'mittel', count(*) filter (where rating = 'mittel'), 'schlecht', count(*) filter (where rating = 'schlecht'),
    'total', count(*),
    'eintraege', (select coalesce(jsonb_agg(to_jsonb(f)), '[]'::jsonb) from (select rating as antwort, note as text, days as tage, version, created_at as zeit from public.sp_feedback order by created_at desc limit 30) f)) into fb
  from public.sp_feedback;
  select coalesce(jsonb_agg(to_jsonb(n)), '[]'::jsonb) into neu from (
    select u.email, u.created_at as erstellt, u.email_confirmed_at is not null as bestaetigt,
           coalesce((select case when jsonb_typeof(st.data -> 'projects') = 'array' then jsonb_array_length(st.data -> 'projects') else 0 end from public.sp_state st where st.user_id = u.id), 0) as projekte,
           (select count(*) from public.sp_push_subs s where s.user_id = u.id) as geraete
    from auth.users u order by u.created_at desc limit 20) n;
  select jsonb_build_object('heute', coalesce(sum(n) filter (where day = current_date), 0), 'sieben_tage', coalesce(sum(n) filter (where day > current_date - 7), 0)) into vor from public.sp_usage;
  return jsonb_build_object('stand', now(), 'konten', konten, 'daten', daten, 'push', push, 'zaehlung', zaehlung, 'warteliste', warte,
    'feedback', fb, 'neueste_konten', neu, 'vorschlaege', vor, 'datenbank_mb', round(pg_database_size(current_database()) / 1048576.0, 1));
end $$;

-- Support: technische Angaben zu einem Konto (ohne Projektinhalte).
create or replace function public.sp_admin_user(p_email text)
returns jsonb language plpgsql security definer set search_path = public
as $$
declare u record; st record; ms bigint := (extract(epoch from clock_timestamp()) * 1000)::bigint; n_proj int := 0; n_saves int := 0; n_rem int := 0;
begin
  perform public.sp_admin_guard();
  select id, email, created_at, email_confirmed_at, last_sign_in_at, banned_until into u from auth.users where lower(email) = lower(trim(p_email)) limit 1;
  if not found then return jsonb_build_object('gefunden', false); end if;
  select data, updated_at, rev into st from public.sp_state where user_id = u.id;
  if found and jsonb_typeof(st.data -> 'projects') = 'array' then
    select count(*), coalesce(sum(case when jsonb_typeof(p -> 'saves') = 'array' then jsonb_array_length(p -> 'saves') else 0 end), 0),
           count(*) filter (where jsonb_typeof(p -> 'remindAt') = 'number' and (p ->> 'remindAt')::numeric > ms)
      into n_proj, n_saves, n_rem from jsonb_array_elements(st.data -> 'projects') p;
  end if;
  return jsonb_build_object('gefunden', true, 'id', u.id, 'email', u.email, 'erstellt', u.created_at, 'bestaetigt', u.email_confirmed_at is not null,
    'letzte_anmeldung', u.last_sign_in_at, 'gesperrt', coalesce(u.banned_until > now(), false),
    'betreiber', exists (select 1 from public.sp_admins a where a.user_id = u.id), 'projekte', n_proj, 'speicherpunkte', n_saves, 'erinnerungen_offen', n_rem,
    'zuletzt_geaendert', case when st.updated_at > 946684800000 then to_timestamp(st.updated_at / 1000.0) end, 'aenderungen', st.rev,
    'datenmenge_kb', case when st.data is not null then round(octet_length(st.data::text) / 1024.0, 1) end,
    'geraete', (select count(*) from public.sp_push_subs s where s.user_id = u.id),
    'mitteilungen_3_tage', (select count(*) from public.sp_push_sent t join public.sp_push_subs s on s.id = t.sub_id where s.user_id = u.id),
    'letzte_mitteilung', (select max(t.sent_at) from public.sp_push_sent t join public.sp_push_subs s on s.id = t.sub_id where s.user_id = u.id),
    'vorschlaege_heute', coalesce((select n from public.sp_usage where user_id = u.id and day = current_date), 0));
end $$;

-- Support: Probe-Mitteilung an alle Geräte eines Kontos. Gibt die Anzahl Geräte zurück.
create or replace function public.sp_admin_push_test(p_user uuid)
returns int language plpgsql security definer set search_path = public
as $$
declare n int;
begin
  perform public.sp_admin_guard();
  update public.sp_push_subs set test_at = now() where user_id = p_user;
  get diagnostics n = row_count;
  if n > 0 then begin perform public.sp_push_tick(); exception when others then null; end; end if;
  return n;
end $$;

-- Support: kurze Nachricht als Mitteilung an alle Geräte eines Kontos (nur wenn dort Erinnerungen eingeschaltet sind).
create or replace function public.sp_admin_push_message(p_user uuid, p_text text)
returns int language plpgsql security definer set search_path = public
as $$
declare n int; t text := trim(coalesce(p_text, ''));
begin
  perform public.sp_admin_guard();
  if char_length(t) not between 1 and 200 then raise exception 'Nachricht muss 1 bis 200 Zeichen lang sein' using errcode = '22023'; end if;
  update public.sp_push_subs set msg = t where user_id = p_user;
  get diagnostics n = row_count;
  if n > 0 then begin perform public.sp_push_tick(); exception when others then null; end; end if;
  return n;
end $$;

-- Support: Konto sperren oder entsperren. Gesperrte Konten können sich nicht mehr anmelden; offene Anmeldungen enden.
-- Die Daten bleiben erhalten. Das eigene Konto und andere Betreiber lassen sich nicht sperren.
create or replace function public.sp_admin_lock(p_user uuid, p_lock boolean)
returns boolean language plpgsql security definer set search_path = public
as $$
begin
  perform public.sp_admin_guard();
  if p_user = auth.uid() or exists (select 1 from public.sp_admins where user_id = p_user) then
    raise exception 'Betreiber-Konten lassen sich hier nicht sperren' using errcode = '22023';
  end if;
  update auth.users set banned_until = case when p_lock then now() + interval '100 years' else null end where id = p_user;
  if not found then return false; end if;
  if p_lock then
    begin execute 'delete from auth.sessions where user_id = $1' using p_user; exception when others then null; end;
    delete from public.sp_push_subs where user_id = p_user;
  end if;
  return true;
end $$;

-- Support: Konto mit allen Projekten endgültig löschen (z. B. auf Wunsch der Person). Zur Sicherheit muss die
-- E-Mail-Adresse mitgegeben werden und zur Nummer passen. Das eigene Konto und andere Betreiber sind ausgenommen.
create or replace function public.sp_admin_delete_user(p_user uuid, p_email text)
returns boolean language plpgsql security definer set search_path = public
as $$
begin
  perform public.sp_admin_guard();
  if p_user = auth.uid() or exists (select 1 from public.sp_admins where user_id = p_user) then
    raise exception 'Betreiber-Konten lassen sich hier nicht löschen' using errcode = '22023';
  end if;
  delete from auth.users where id = p_user and lower(email) = lower(trim(coalesce(p_email, '')));
  return found;
end $$;

-- Support: Zeitplan sofort auslösen (statt bis zu 5 Minuten zu warten).
create or replace function public.sp_admin_tick()
returns text language plpgsql security definer set search_path = public
as $$
begin
  perform public.sp_admin_guard();
  begin perform public.sp_push_tick(); exception when others then return 'Fehler: ' || sqlerrm; end;
  return 'ausgelöst';
end $$;

revoke all on function public.sp_is_admin()              from public, anon;
revoke all on function public.sp_admin_guard()           from public, anon, authenticated;
revoke all on function public.sp_admin_overview()        from public, anon;
revoke all on function public.sp_admin_user(text)        from public, anon;
revoke all on function public.sp_admin_push_test(uuid)   from public, anon;
revoke all on function public.sp_admin_tick()            from public, anon;
revoke all on function public.sp_admin_push_message(uuid, text) from public, anon;
revoke all on function public.sp_admin_lock(uuid, boolean)      from public, anon;
revoke all on function public.sp_admin_delete_user(uuid, text)  from public, anon;
grant execute on function public.sp_admin_push_message(uuid, text) to authenticated;
grant execute on function public.sp_admin_lock(uuid, boolean)      to authenticated;
grant execute on function public.sp_admin_delete_user(uuid, text)  to authenticated;
grant execute on function public.sp_is_admin()            to authenticated;
grant execute on function public.sp_admin_overview()      to authenticated;
grant execute on function public.sp_admin_user(text)      to authenticated;
grant execute on function public.sp_admin_push_test(uuid) to authenticated;
grant execute on function public.sp_admin_tick()          to authenticated;

-- ---------------------------------------------------------------------------------------------
-- Zeitplan für die Erinnerungen einschalten (ganz am Schluss, damit ein Fehler hier nichts anderes stört)
-- ---------------------------------------------------------------------------------------------
create or replace function public.sp_push_zeitplan()
returns text language plpgsql set search_path = public
as $$
begin
  begin execute 'create extension if not exists pg_net with schema extensions'; exception when others then
    begin execute 'create extension if not exists pg_net'; exception when others then
      return 'Zeitplan NICHT aktiv: pg_net fehlt (' || sqlerrm || '). Unter Database → Extensions «pg_net» einschalten und nochmals ausführen.';
    end;
  end;
  begin execute 'create extension if not exists pg_cron with schema pg_catalog'; exception when others then
    return 'Zeitplan NICHT aktiv: pg_cron fehlt (' || sqlerrm || '). Unter Database → Extensions «pg_cron» einschalten und nochmals ausführen.';
  end;
  begin execute $q$select cron.schedule('speicherpunkt-push', '*/5 * * * *', 'select public.sp_push_tick()')$q$;
  exception when others then return 'Zeitplan NICHT aktiv: ' || sqlerrm;
  end;
  return 'Zeitplan aktiv: Erinnerungen werden alle 5 Minuten geprüft.';
end $$;
revoke all on function public.sp_push_zeitplan() from public, anon, authenticated;

select public.sp_push_zeitplan() as erinnerungen;
