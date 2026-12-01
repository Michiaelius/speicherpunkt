"""App und Datenbank zusammen, gegen echtes Postgres + PostgREST (siehe lokal_supabase.py).
A: Datenbank-Regeln und Revisionszähler, B: Aufräumen der Schnittstelle aus Version 8,
C: Abgleich in der App (Playwright): zwei Geräte, gleichzeitiges Schreiben, ältere Datenbank ohne rev, Konto löschen."""
import sys, json, pathlib, shutil, re, http.server, threading, functools, urllib.request, urllib.error
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import lokal_supabase as Lm

ok, why = Lm.available()
if not ok:
    print("ÜBERSPRUNGEN: " + why); sys.exit(0)
from playwright.sync_api import sync_playwright

OUT = pathlib.Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
SITE = OUT / "site"
if SITE.exists(): shutil.rmtree(SITE)
shutil.copytree(sys.argv[1], SITE)

problems = []
def check(c, m):
    if not c: problems.append(m)

L = Lm.Local().start()
def rest(method, path, body=None, jwt=None, prefer=None):
    h = {"apikey": Lm.KEY, "Content-Type": "application/json"}
    if jwt: h["Authorization"] = "Bearer " + jwt
    if prefer: h["Prefer"] = prefer
    r = urllib.request.Request(L.url + "/rest/v1" + path, data=None if body is None else json.dumps(body).encode(), method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=30) as x: b = x.read(); return x.status, (json.loads(b) if b else None)
    except urllib.error.HTTPError as e:
        b = e.read()
        try: return e.code, json.loads(b) if b else None
        except Exception: return e.code, b.decode(errors="replace")

try:
    # ================= A: Datenbank =================
    m = L.signup("michael@example.ch", "geheim123"); M = m["access_token"]; MID = m["user"]["id"]
    w = L.signup("partnerin@example.ch", "geheim456"); W = w["access_token"]; WID = w["user"]["id"]
    st, _ = rest("POST", "/sp_state", {"user_id": MID, "data": {"v": 2, "projects": [], "deleted": {}}, "updated_at": 1}, jwt=M, prefer="return=minimal")
    check(st == 201, f"A Zeile anlegen {st}")
    st, j = rest("POST", "/sp_state", {"user_id": MID, "data": {"v": 2, "projects": []}, "updated_at": 1}, jwt=M, prefer="return=minimal")
    check(st == 409 and j.get("code") == "23505", f"A doppeltes Anlegen gibt 409/23505: {st} {j}")
    st, j = rest("GET", "/sp_state?select=data,updated_at,rev", jwt=M); check(j[0]["rev"] == 0, f"A rev beginnt bei 0: {j}")
    st, j = rest("PATCH", f"/sp_state?user_id=eq.{MID}&rev=eq.0&select=rev", {"data": {"v": 2, "projects": []}, "updated_at": 2}, jwt=M, prefer="return=representation")
    check(st == 200 and j == [{"rev": 1}], f"A bedingtes Schreiben klappt: {st} {j}")
    st, j = rest("PATCH", f"/sp_state?user_id=eq.{MID}&rev=eq.0&select=rev", {"data": {"v": 2, "projects": []}, "updated_at": 3}, jwt=M, prefer="return=representation")
    check(st == 200 and j == [], f"A veraltete rev schreibt nicht: {st} {j}")
    st, j = rest("POST", "/sp_state?on_conflict=user_id", {"user_id": MID, "data": {"v": 2, "projects": []}, "updated_at": 4}, jwt=M, prefer="resolution=merge-duplicates,return=minimal")
    check(st in (200, 201), f"A alte App-Version (upsert) geht weiterhin: {st} {j}")
    check(L.psql(f"select rev from sp_state where user_id = '{MID}'") == "2", "A upsert erhöht rev")
    st, j = rest("PATCH", f"/sp_state?user_id=eq.{MID}&rev=eq.2&select=rev", {"data": {"v": 2, "projects": [{"id": "x"}]}}, jwt=W, prefer="return=representation")
    check(st == 200 and j == [], f"A fremde Zeile nicht änderbar: {st} {j}")
    st, j = rest("GET", "/sp_state?select=data", jwt=W); check(j == [], f"A fremde Zeile nicht lesbar: {j}")
    st, j = rest("GET", "/sp_state?select=data"); check(st in (401, 403) or j == [], f"A ohne Anmeldung nichts lesbar: {st} {j}")
    st, j = rest("PATCH", f"/sp_state?user_id=eq.{MID}&select=rev", {"rev": 99}, jwt=M, prefer="return=representation")
    check(j == [{"rev": 3}], f"A rev lässt sich nicht von Hand setzen: {j}")

    # ================= B: Aufräumen der Schnittstelle aus Version 8 =================
    L.psql("""create table if not exists public.sp_api_tokens (user_id uuid primary key references auth.users (id) on delete cascade, token_hash text);
      create or replace function public.sp_api_open(p_token text, p_count boolean default true) returns jsonb language sql as $$ select '{}'::jsonb $$;
      create or replace function public.sp_api_write(p_token text, p_rev bigint, p_data jsonb) returns jsonb language sql as $$ select '{}'::jsonb $$;
      create or replace function public.sp_api_token_new() returns text language sql as $$ select 'x' $$;
      create or replace function public.sp_api_token_info() returns json language sql as $$ select '{}'::json $$;
      create or replace function public.sp_api_token_revoke() returns void language sql as $$ select $$;""")
    L.psql(f"insert into sp_api_tokens values ('{MID}', 'abc')")
    data_before = L.psql(f"select data::text || rev from sp_state where user_id = '{MID}'")
    L.psql_file(Lm.APP / "supabase-setup.sql"); L.reload_schema()
    left = L.psql("select count(*) from pg_proc where proname like 'sp_api%'") + "/" + L.psql("select count(*) from pg_class where relname = 'sp_api_tokens'")
    check(left == "0/0", f"B Teile der Schnittstelle nicht aufgeräumt: {left}")
    check(L.psql(f"select data::text || rev from sp_state where user_id = '{MID}'") == data_before, "B Aufräumen hat Projekte oder rev verändert")
    st, j = rest("POST", "/rpc/sp_api_open", {"p_token": "sp_" + "0" * 64}); check(st == 404, f"B sp_api_open nicht mehr erreichbar: {st}")
    L.psql_file(Lm.APP / "supabase-setup.sql"); check(True, "zweimal ausführen geht")

    # ================= D: Erinnerungen (Push) und anonyme Zählung =================
    import time as _t
    x = L.signup("push@example.ch", "geheim789"); X = x["access_token"]; XID = x["user"]["id"]
    for tbl in ("sp_push_subs", "sp_push_sent", "sp_push_keys", "sp_push_nonce", "sp_visits", "sp_wiederkehr"):
        for who, tok in (("anon", None), ("angemeldet", X)):
            st, j = rest("GET", f"/{tbl}?select=*", jwt=tok); check(st in (401, 403), f"D {who} darf {tbl} nicht lesen ({st})")
    for fn in ("sp_push_tick", "sp_push_nonce_ok", "sp_push_zeitplan"):
        st, j = rest("POST", f"/rpc/{fn}", {"p_nonce": "11111111-2222-4333-8444-555555555555"} if fn.endswith("_ok") else {}, jwt=X); check(st in (401, 403, 404), f"D {fn} von aussen aufrufbar ({st})")
    st, j = rest("POST", "/rpc/sp_push_public_key", {}); check(st in (401, 403), f"D anon bekommt keinen Schlüssel ({st})")
    st, j = rest("POST", "/rpc/sp_push_public_key", {}, jwt=X); check(st == 200 and j is None, f"D vor dem ersten Lauf kein Schlüssel: {st} {j}")
    EP = "https://fcm.googleapis.com/fcm/send/geraet-1"; KEYS = {"p_p256dh": "B" + "A" * 86, "p_auth": "A" * 22}
    st, j = rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP, **KEYS}); check(st in (401, 403), f"D anon kann kein Gerät anmelden ({st})")
    st, j = rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": "http://unsicher.example/x", **KEYS}, jwt=X); check(st == 400, f"D Adresse ohne https abgelehnt ({st})")
    st, j = rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP, "p_p256dh": "kurz", "p_auth": "A" * 22}, jwt=X); check(st == 400, f"D kaputter Schlüssel abgelehnt ({st})")
    st, j = rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP, **KEYS}, jwt=X); check(st in (200, 204), f"D Gerät anmelden ({st} {j})")
    st, j = rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP, **KEYS}, jwt=X); check(L.psql("select count(*) from sp_push_subs") == "1", "D doppeltes Anmelden gibt keine zweite Zeile")
    nonce = lambda: L.psql("insert into sp_push_nonce default values returning nonce")
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": "11111111-2222-4333-8444-555555555555"}); check(j == {"status": 401}, f"D falscher Einmal-Code: {j}")
    old_n = L.psql("insert into sp_push_nonce (created_at) values (now() - interval '6 minutes') returning nonce")
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": old_n}); check(j == {"status": 401}, f"D abgelaufener Einmal-Code: {j}")
    n1 = nonce()
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": n1}); check(j == {"status": 200, "keys": None, "due": []}, f"D ohne Schlüssel nichts fällig: {j}")
    st, j = rest("POST", "/rpc/sp_push_setkeys", {"p_nonce": "11111111-2222-4333-8444-555555555555", "p_pub": "B" * 87, "p_priv": "{}"}); check(j == {"status": 401}, f"D Schlüssel setzen ohne Code: {j}")
    st, j = rest("POST", "/rpc/sp_push_setkeys", {"p_nonce": n1, "p_pub": "B" * 87, "p_priv": '{"d":"geheim"}'}); check(j["status"] == 200 and j["keys"]["pub"] == "B" * 87, f"D Schlüssel setzen: {j}")
    st, j = rest("POST", "/rpc/sp_push_setkeys", {"p_nonce": n1, "p_pub": "C" * 87, "p_priv": "{}"}); check(j["keys"]["pub"] == "B" * 87, f"D Schlüssel werden nicht überschrieben: {j}")
    st, j = rest("POST", "/rpc/sp_push_public_key", {}, jwt=X); check(j == "B" * 87, f"D App bekommt den öffentlichen Schlüssel: {j}")
    check("geheim" not in json.dumps(j), "D privater Schlüssel sichtbar")
    now = int(_t.time() * 1000); H = 3600000
    proj = lambda pid, name, rat, **kw: {"id": pid, "name": name, "created": now, "paused": False, "finished": None, "remindAt": rat, "mod": now, "saves": [{"id": "s0", "at": now, "where": "", "next": "alt"}, {"id": "s1", "at": now, "where": "", "next": "Schritt von " + name}], **kw}
    data = {"v": 2, "deleted": {}, "projects": [
        proj("faellig", "Steuern", now - H), proj("zukunft", "Später", now + H), proj("alt", "Vorgestern", now - 50 * H),
        proj("ruht", "Ruht", now - H, paused=True), proj("fertig", "Fertig", now - H, finished=now), proj("ohne", "Ohne", None),
        {"id": "kaputt", "remindAt": "morgen"}, "unsinn", {"id": 5, "remindAt": now - H}]}
    rest("POST", "/sp_state", {"user_id": XID, "data": data, "updated_at": 1}, jwt=X, prefer="return=minimal")
    rest("PATCH", f"/sp_state?user_id=eq.{WID}", {"data": {"v": 2, "projects": [proj("fremd", "Von der Partnerin", now - H)]}}, jwt=W)
    rest("POST", "/sp_state", {"user_id": WID, "data": {"v": 2, "projects": [proj("fremd", "Von der Partnerin", now - H)]}, "updated_at": 1}, jwt=W, prefer="return=minimal")
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": n1}); due = j.get("due", [])
    check(len(due) == 1 and due[0]["project"] == "faellig" and due[0]["name"] == "Steuern" and due[0]["next"] == "Schritt von Steuern" and due[0]["endpoint"] == EP and due[0]["remind"] == now - H, f"D genau die eine fällige Erinnerung: {due}")
    check(j["keys"]["priv"] == '{"d":"geheim"}', "D Funktion bekommt den privaten Schlüssel")
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": n1}); check(j["due"] == [], f"D zweiter Lauf schickt nichts doppelt: {j['due']}")
    st, j = rest("POST", "/rpc/sp_push_report", {"p_nonce": "11111111-2222-4333-8444-555555555555", "p_gone": [due[0]["sub"]], "p_failed": []}); check(j == {"status": 401} and L.psql("select count(*) from sp_push_subs") == "1", "D Melden ohne Code ändert nichts")
    st, j = rest("POST", "/rpc/sp_push_report", {"p_nonce": n1, "p_gone": [], "p_failed": [{"sub": due[0]["sub"], "project": "faellig", "remind": now - H}]})
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": n1}); check(len(j["due"]) == 1, f"D Fehlgeschlagenes kommt beim nächsten Lauf nochmals: {j['due']}")
    rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP + "-zwei", **KEYS}, jwt=X)
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": n1}); check(len(j["due"]) == 1 and j["due"][0]["endpoint"] == EP + "-zwei", f"D zweites Gerät bekommt die Erinnerung auch, das erste nicht nochmals: {j['due']}")
    st, j = rest("POST", "/rpc/sp_push_unsubscribe", {"p_endpoint": EP}, jwt=W); check(L.psql("select count(*) from sp_push_subs") == "2", "D fremdes Gerät lässt sich nicht abmelden")
    st, j = rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP, **KEYS}, jwt=W)
    check(L.psql(f"select user_id from sp_push_subs where endpoint = '{EP}'") == WID and L.psql("select count(*) from sp_push_subs") == "2", "D Gerät wechselt zum neu angemeldeten Konto")
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": n1}); check(len(j["due"]) == 1 and j["due"][0]["name"] == "Von der Partnerin", f"D nach dem Wechsel nur noch Erinnerungen des neuen Kontos: {j['due']}")
    gid = L.psql(f"select id from sp_push_subs where endpoint = '{EP}-zwei'")
    rest("POST", "/rpc/sp_push_report", {"p_nonce": n1, "p_gone": [gid], "p_failed": []}); check(L.psql("select count(*) from sp_push_subs") == "1" and L.psql(f"select count(*) from sp_push_sent where sub_id = '{gid}'") == "0", "D abgemeldetes Gerät wird entfernt")
    rest("POST", "/rpc/sp_push_unsubscribe", {"p_endpoint": EP}, jwt=W); check(L.psql("select count(*) from sp_push_subs") == "0", "D eigenes Gerät abmelden")
    # Probe ohne pg_net: wird vorgemerkt und kommt mit dem nächsten Lauf
    rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP, **KEYS}, jwt=X)
    st, j = rest("POST", "/rpc/sp_push_test", {"p_endpoint": EP}, jwt=W); check(j is False, f"D Probe für fremdes Gerät: {st} {j}")
    st, j = rest("POST", "/rpc/sp_push_test", {"p_endpoint": EP}); check(st in (401, 403), f"D Probe ohne Anmeldung ({st})")
    st, j = rest("POST", "/rpc/sp_push_test", {"p_endpoint": EP}, jwt=X); check(st == 200 and j is True, f"D Probe anfordern: {st} {j}")
    st, j = rest("POST", "/rpc/sp_push_test", {"p_endpoint": EP}, jwt=X); check(j is False, f"D zweite Probe innert 30 Sekunden abgelehnt: {j}")
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": n1}); pr = [d for d in j["due"] if d["project"] == ""]
    check(len(pr) == 1 and pr[0]["endpoint"] == EP and "Probe" in pr[0]["text"] and pr[0]["name"] == "Speicherpunkt", f"D Probe wird ausgeliefert: {j['due']}")
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": n1}); check(not [d for d in j["due"] if d["project"] == ""], "D Probe kommt nur einmal")
    rest("POST", "/rpc/sp_push_unsubscribe", {"p_endpoint": EP}, jwt=X)
    # Zeitplan (pg_net wird hier durch eine Attrappe ersetzt)
    L.psql("create schema if not exists net; create table if not exists net.calls (url text, body jsonb, headers jsonb); alter table net.calls add column if not exists timeout int; create or replace function net.http_post(url text, body jsonb, headers jsonb, timeout_milliseconds int default 5000) returns bigint language sql as $$ insert into net.calls values (url, body, headers, timeout_milliseconds); select 1::bigint $$;")
    L.psql("select sp_push_tick()"); check(L.psql("select count(*) from net.calls") == "0", "D ohne Geräte kein Aufruf")
    rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP, **KEYS}, jwt=X); L.psql("select sp_push_tick()")
    call = json.loads(L.psql("select row_to_json(c)::text from net.calls c"))
    check(call["timeout"] == 25000, f"D Zeitlimit für den Aufruf: {call.get('timeout')}")
    check(call["url"] == "https://satqwruqmwgcflcggbul.supabase.co/functions/v1/push" and "apikey" not in json.dumps(call["headers"]).lower(), f"D Aufruf der Funktion: {call}")
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": call["body"]["nonce"]}); check(j["status"] == 200 and len(j["due"]) == 1, f"D Einmal-Code aus dem Zeitplan gilt: {j}")
    L.psql("truncate net.calls; update sp_push_subs set test_at = null"); st, j = rest("POST", "/rpc/sp_push_test", {"p_endpoint": EP}, jwt=X)
    check(j is True and L.psql("select count(*) from net.calls") == "1", f"D Probe löst den Versand sofort aus: {j}")
    check(L.psql("select count(*) from sp_push_nonce where created_at < now() - interval '1 hour'") == "0", "D alte Codes aufgeräumt")
    L.psql("truncate sp_push_keys; truncate net.calls; delete from sp_push_subs"); L.psql("select sp_push_tick()"); check(L.psql("select count(*) from net.calls") == "1", "D ohne Schlüssel läuft der Zeitplan trotzdem (legt sie an)")
    check("NICHT aktiv" in L.psql("select sp_push_zeitplan()"), "D Zeitplan meldet fehlende Erweiterung verständlich")
    rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP, **KEYS}, jwt=X)
    rest("POST", "/rpc/sp_delete_account", {}, jwt=X); check(L.psql("select count(*) from sp_push_subs") == "0", "D Konto löschen entfernt die Geräte")
    # Rückmeldungen: nur eintragen, nie lesen
    st, j = rest("POST", "/sp_feedback", {"rating": "gut", "note": "Hilft mir", "days": 15, "version": "11"}, prefer="return=minimal"); check(st == 201, f"D Rückmeldung ohne Anmeldung ({st} {j})")
    st, j = rest("POST", "/sp_feedback", {"rating": None, "note": "Nur Text", "days": 20, "version": "11"}, jwt=W, prefer="return=minimal"); check(st == 201, f"D Rückmeldung nur mit Text ({st} {j})")
    for bad in ({"rating": "super"}, {"rating": None, "note": None}, {"rating": "gut", "note": "x" * 1001}, {"rating": "gut", "days": -1}):
        st, j = rest("POST", "/sp_feedback", bad, prefer="return=minimal"); check(st == 400, f"D ungültige Rückmeldung angenommen: {bad} ({st})")
    for tok in (None, W):
        st, j = rest("GET", "/sp_feedback?select=*", jwt=tok); check(st in (401, 403), f"D Rückmeldungen von aussen lesbar ({st})")
        st, j = rest("DELETE", "/sp_feedback?rating=eq.gut", jwt=tok); check(st in (401, 403), f"D Rückmeldungen von aussen löschbar ({st})")
    check(L.psql("select count(*) from sp_feedback") == "2", "D genau zwei Rückmeldungen gespeichert")
    # Zählung
    DEV = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    st, j = rest("POST", "/rpc/sp_seen", {"p_device": DEV}); check(st in (200, 204), f"D Zählung ohne Anmeldung ({st} {j})")
    rest("POST", "/rpc/sp_seen", {"p_device": DEV}); check(L.psql("select count(*) from sp_visits") == "1", "D ein Eintrag pro Gerät und Tag")
    st, j = rest("POST", "/rpc/sp_seen", {"p_device": "kein-uuid"}); check(st == 400, f"D kaputte Gerätenummer abgelehnt ({st})")
    L.psql("""truncate sp_visits; insert into sp_visits values
      ('00000000-0000-4000-8000-000000000001','2026-11-02'), ('00000000-0000-4000-8000-000000000001','2026-11-05'), ('00000000-0000-4000-8000-000000000001','2026-11-12'),
      ('00000000-0000-4000-8000-000000000002','2026-11-03'), ('00000000-0000-4000-8000-000000000002','2026-11-30'),
      ('00000000-0000-4000-8000-000000000003','2026-11-04'),
      ('00000000-0000-4000-8000-000000000004','2026-11-10'), ('00000000-0000-4000-8000-000000000004','2026-11-11')""")
    rows = L.psql("select startwoche || ':' || geraete || ':' || zurueck_in_woche_1 || ':' || zurueck_in_woche_2 || ':' || zurueck_spaeter from sp_wiederkehr order by startwoche").split("\n")
    check(rows == ["2026-11-02:3:1:1:1", "2026-11-09:1:1:0:0"], f"D Auswertung Wiederkehr: {rows}")

    # ================= E: Übersicht für den Betreiber (Datenbank) =================
    for fn, args in (("sp_admin_overview", {}), ("sp_admin_user", {"p_email": "partnerin@example.ch"}), ("sp_admin_push_test", {"p_user": WID}), ("sp_admin_tick", {})):
        st, j = rest("POST", f"/rpc/{fn}", args); check(st in (401, 403), f"E {fn} ohne Anmeldung ({st})")
        st, j = rest("POST", f"/rpc/{fn}", args, jwt=W); check(st == 403, f"E {fn} für normales Konto ({st} {j})")
    st, j = rest("POST", "/rpc/sp_admin_guard", {}, jwt=W); check(st in (401, 403, 404), f"E guard von aussen ({st})")
    st, j = rest("GET", "/sp_admins?select=*", jwt=W); check(st in (401, 403), f"E sp_admins lesbar ({st})")
    st, j = rest("POST", "/sp_admins", {"user_id": WID}, jwt=W); check(st in (401, 403) and L.psql("select count(*) from sp_admins") == "0", f"E normales Konto kann sich nicht selbst eintragen ({st})")
    st, j = rest("POST", "/rpc/sp_is_admin", {}, jwt=M); check(j is False, f"E vor dem Eintragen kein Betreiber: {j}")
    L.psql(f"insert into sp_admins (user_id) values ('{MID}')")
    st, j = rest("POST", "/rpc/sp_is_admin", {}, jwt=M); check(j is True, f"E nach dem Eintragen Betreiber: {j}")
    rest("POST", "/sp_waitlist", {"email": "wartend@example.ch", "note": "Dranbleiben", "source": "test"}, prefer="return=minimal")
    st, ov = rest("POST", "/rpc/sp_admin_overview", {}, jwt=M)
    check(st == 200 and set(ov) >= {"stand", "konten", "daten", "push", "zaehlung", "warteliste", "feedback", "neueste_konten", "vorschlaege", "datenbank_mb"}, f"E Übersicht: {st} {str(ov)[:300]}")
    if st == 200:
        check(ov["konten"]["total"] == int(L.psql("select count(*) from auth.users")) == 2, f"E Konten: {ov['konten']}")
        check(ov["daten"]["projekte"] == 1 and ov["daten"]["konten_mit_projekt"] == 1 and ov["daten"]["speicherpunkte"] == 2, f"E Projekte: {ov['daten']}")
        check(len(ov["zaehlung"]["tage"]) == 14 and ov["zaehlung"]["geraete_total"] == 4 and len(ov["zaehlung"]["wiederkehr"]) == 2, f"E Zählung: {ov['zaehlung']}")
        check(ov["feedback"]["total"] == 2 and ov["feedback"]["gut"] == 1 and ov["feedback"]["eintraege"][0]["text"] in ("Hilft mir", "Nur Text"), f"E Rückmeldungen: {ov['feedback']}")
        check(ov["warteliste"]["total"] == 1 and ov["warteliste"]["eintraege"][0]["email"] == "wartend@example.ch", f"E Warteliste: {ov['warteliste']}")
        check(ov["push"]["schluessel"] is False and ov["push"]["zeitplan"] is None and ov["push"]["geraete"] == 0, f"E Push: {ov['push']}")
        check({k["email"] for k in ov["neueste_konten"]} == {"michael@example.ch", "partnerin@example.ch"}, f"E neueste Konten: {ov['neueste_konten']}")
        check("Von der Partnerin" not in json.dumps(ov) and "Schritt von" not in json.dumps(ov), "E Übersicht enthält Projektinhalte")
    st, j = rest("POST", "/rpc/sp_admin_user", {"p_email": " Partnerin@Example.ch "}, jwt=M)
    check(st == 200 and j.get("gefunden") and j["id"] == WID and j["projekte"] == 1 and j["speicherpunkte"] == 2 and j["geraete"] == 0, f"E Konto nachschlagen: {st} {j}")
    check("Von der Partnerin" not in json.dumps(j), "E Konto-Angaben enthalten Projektinhalte")
    st, j = rest("POST", "/rpc/sp_admin_user", {"p_email": "niemand@example.ch"}, jwt=M); check(j == {"gefunden": False}, f"E unbekanntes Konto: {j}")
    st, j = rest("POST", "/rpc/sp_admin_push_test", {"p_user": WID}, jwt=M); check(j == 0, f"E Probe ohne Gerät: {j}")
    rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP, **KEYS}, jwt=W); L.psql("truncate net.calls")
    st, j = rest("POST", "/rpc/sp_admin_push_test", {"p_user": WID}, jwt=M)
    check(j == 1 and L.psql("select count(*) from net.calls") == "1" and L.psql("select count(*) from sp_push_subs where test_at is not null") == "1", f"E Probe an ein Konto: {j}")
    st, j = rest("POST", "/rpc/sp_admin_tick", {}, jwt=M); check(j == "ausgelöst", f"E Zeitplan auslösen: {j}")
    # Nachricht, Sperren, Löschen
    v = L.signup("opfer@example.ch", "geheim000"); V = v["access_token"]; VID = v["user"]["id"]
    rest("POST", "/sp_state", {"user_id": VID, "data": {"v": 2, "projects": [proj("p", "Geheimes Projekt", None)]}, "updated_at": 1}, jwt=V, prefer="return=minimal")
    for fn, args in (("sp_admin_push_message", {"p_user": WID, "p_text": "Hallo"}), ("sp_admin_lock", {"p_user": WID, "p_lock": True}), ("sp_admin_delete_user", {"p_user": WID, "p_email": "partnerin@example.ch"})):
        st, j = rest("POST", f"/rpc/{fn}", args); check(st in (401, 403), f"E {fn} ohne Anmeldung ({st})")
        st, j = rest("POST", f"/rpc/{fn}", args, jwt=V); check(st == 403, f"E {fn} für normales Konto ({st} {j})")
    check(L.psql(f"select count(*) from auth.users where id = '{WID}' and banned_until is null") == "1", "E normales Konto konnte sperren oder löschen")
    L.psql("update sp_push_subs set test_at = null")
    st, j = rest("POST", "/rpc/sp_admin_push_message", {"p_user": WID, "p_text": "  Dein Problem ist behoben.  "}, jwt=M); check(j == 1, f"E Nachricht an Konto: {st} {j}")
    for bad in ("", "   ", "x" * 201):
        st, j = rest("POST", "/rpc/sp_admin_push_message", {"p_user": WID, "p_text": bad}, jwt=M); check(st == 400, f"E ungültige Nachricht angenommen ({st})")
    L.psql("insert into sp_push_keys (pub, priv) values (repeat('B', 87), '{}') on conflict do nothing")
    nn = nonce(); st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": nn}); ms_ = [d for d in j["due"] if d["project"] == ""]
    check(len(ms_) == 1 and ms_[0]["text"] == "Dein Problem ist behoben." and ms_[0]["endpoint"] == EP, f"E Nachricht wird ausgeliefert: {j['due']}")
    st, j = rest("POST", "/rpc/sp_push_claim", {"p_nonce": nn}); check(not j["due"], f"E Nachricht kommt nur einmal: {j['due']}")
    L.psql(f"insert into auth.sessions (user_id) values ('{VID}')"); rest("POST", "/rpc/sp_push_subscribe", {"p_endpoint": EP + "-v", **KEYS}, jwt=V)
    st, j = rest("POST", "/rpc/sp_admin_lock", {"p_user": VID, "p_lock": True}, jwt=M)
    check(j is True and L.psql(f"select banned_until > now() + interval '50 years' from auth.users where id = '{VID}'") == "t" and L.psql(f"select count(*) from auth.sessions where user_id = '{VID}'") == "0" and L.psql(f"select count(*) from sp_push_subs where user_id = '{VID}'") == "0", f"E sperren: {st} {j}")
    check(L.psql(f"select count(*) from sp_state where user_id = '{VID}'") == "1", "E Sperren hat Projekte gelöscht")
    st, j = rest("POST", "/rpc/sp_admin_user", {"p_email": "opfer@example.ch"}, jwt=M); check(j.get("gesperrt") is True and j.get("betreiber") is False, f"E gesperrt wird angezeigt: {j}")
    st, j = rest("POST", "/rpc/sp_admin_lock", {"p_user": VID, "p_lock": False}, jwt=M); check(j is True and L.psql(f"select banned_until is null from auth.users where id = '{VID}'") == "t", "E entsperren")
    st, j = rest("POST", "/rpc/sp_admin_lock", {"p_user": MID, "p_lock": True}, jwt=M); check(st == 400 and L.psql(f"select banned_until is null from auth.users where id = '{MID}'") == "t", f"E eigenes Konto sperrbar ({st})")
    st, j = rest("POST", "/rpc/sp_admin_delete_user", {"p_user": MID, "p_email": "michael@example.ch"}, jwt=M); check(st == 400, f"E eigenes Konto löschbar ({st})")
    st, j = rest("POST", "/rpc/sp_admin_delete_user", {"p_user": VID, "p_email": "falsch@example.ch"}, jwt=M); check(j is False and L.psql(f"select count(*) from auth.users where id = '{VID}'") == "1", f"E Löschen mit falscher Adresse: {j}")
    st, j = rest("POST", "/rpc/sp_admin_delete_user", {"p_user": VID, "p_email": " Opfer@Example.ch "}, jwt=M)
    check(j is True and L.psql(f"select count(*) from auth.users where id = '{VID}'") == "0" and L.psql(f"select count(*) from sp_state where user_id = '{VID}'") == "0", f"E Konto löschen: {j}")
    del L.users["opfer@example.ch"]

    # ================= C: Abgleich in der App =================
    class Q(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=str(SITE.resolve())))
    threading.Thread(target=web.serve_forever, daemon=True).start()
    URL = f"http://127.0.0.1:{web.server_address[1]}/index.html"
    idx = SITE / "index.html"
    for idx in (SITE / "index.html", SITE / "admin" / "index.html"):
        idx.write_text(idx.read_text(encoding="utf-8").replace("connect-src 'self' https://satqwruqmwgcflcggbul.supabase.co", "connect-src 'self' " + L.url), encoding="utf-8")
    INIT = "window.SP_CONFIG = { url: %s, key: %s };" % (json.dumps(L.url), json.dumps(Lm.KEY))

    def db_state():
        return json.loads(L.psql(f"select data::text from sp_state where user_id = '{MID}'") or "{}")
    def names(): return [p.get("name") for p in db_state().get("projects", [])]

    with sync_playwright() as p:
        b = p.chromium.launch()
        errs = []
        def device(name, mobile=True, dark=False):
            ctx = b.new_context(viewport={"width": 390, "height": 844} if mobile else {"width": 1200, "height": 900}, locale="de-CH",
                                timezone_id="Europe/Zurich", color_scheme="dark" if dark else "light")
            ctx.add_init_script(INIT)
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: errs.append(name + ": " + str(e)))
            pg.on("console", lambda msg: errs.append(name + " console: " + msg.text) if msg.type == "error" and "Failed to load resource" not in msg.text else None)
            pg.goto(URL); pg.wait_for_timeout(300)
            return ctx, pg
        def login(pg, email, pw):
            pg.click("button:has-text('Einstellungen')"); pg.fill("#f-email", email); pg.fill("#f-pass", pw)
            pg.click("#account button[type=submit]"); pg.wait_for_timeout(900)
        def resync(pg, ms=1500):
            pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))"); pg.wait_for_timeout(ms)
        def new_project(pg, name, step, wait=2200):
            pg.click("text=+ Neues Projekt"); pg.fill("#f-name", name); pg.fill("#f-next", step)
            pg.click("form[data-form=save] button[type=submit]"); pg.wait_for_timeout(wait)

        # ---- E: Übersichtsseite im Browser ----
        ADMIN = URL.replace("index.html", "admin/")
        ctxa, ad = device("admin")
        ad.goto(ADMIN); ad.wait_for_timeout(500)
        check("anmelden" in ad.text_content("main") and ad.locator(".tile").count() == 0, "E Seite ohne Anmeldung: " + ad.text_content("main")[:120])
        ad.goto(URL); ad.wait_for_timeout(300); login(ad, "partnerin@example.ch", "geheim456")
        ad.goto(ADMIN); ad.wait_for_timeout(700)
        check(ad.locator("#noadmin").count() == 1 and WID in ad.text_content("#sql") and ad.locator(".tile").count() == 0, "E Seite für normales Konto: " + ad.text_content("main")[:200])
        ad.goto(URL); ad.wait_for_timeout(300); ad.click("button:has-text('Einstellungen')"); ad.click("[data-action=logout]"); ad.click("[data-action=logout-yes]"); ad.wait_for_timeout(900)
        ad.fill("#f-email", "michael@example.ch"); ad.fill("#f-pass", "geheim123"); ad.click("#account button[type=submit]"); ad.wait_for_timeout(900)
        ad.goto(ADMIN); ad.wait_for_timeout(900)
        t = ad.text_content("main")
        check(ad.locator("#tiles-nutzung .tile").count() == 6 and "Kommen sie wieder?" in t and "wartend@example.ch" in t and "Hilft mir" in t, "E Übersicht im Browser: " + t[:300])
        check(ad.locator(".chart svg").count() == 1 and ad.locator(".chart svg title").count() == 14, f"E Diagramm: {ad.locator('.chart svg title').count()} Tage")
        check("Problem" in ad.text_content("#push-status") or "Hinweis" in ad.text_content("#push-status") or "In Ordnung" in ad.text_content("#push-status"), "E Status der Erinnerungen fehlt")
        check(not ad.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1"), "E Seite sprengt die Breite auf dem Handy")
        ad.screenshot(path=str(OUT / "admin_handy.png"), full_page=True)
        ad.fill("#q", "partnerin@example.ch"); ad.click("#find"); ad.wait_for_timeout(500)
        check("partnerin@example.ch" in ad.text_content("#user") and "Von der Partnerin" not in ad.text_content("main") and ad.locator("#probe").is_enabled(), "E Konto nachschlagen im Browser: " + ad.text_content("#found")[:200])
        L.psql("truncate net.calls"); ad.click("#probe"); ad.wait_for_timeout(600)
        check("1 Gerät" in ad.text_content("#msg") and L.psql("select count(*) from net.calls") == "1", "E Probe aus der Übersicht: " + ad.text_content("main")[:200])
        ad.fill("#m", "Ist behoben, danke fürs Melden."); ad.click("#sendmsg"); ad.wait_for_timeout(600)
        check("Nachricht an 1 Gerät" in ad.text_content("#msg") and L.psql("select msg from sp_push_subs where msg is not null") == "Ist behoben, danke fürs Melden.", "E Nachricht aus der Übersicht: " + ad.text_content("#msg"))
        ad.fill("#q", "partnerin@example.ch"); ad.click("#find"); ad.wait_for_timeout(500)
        check(ad.get_attribute("#mail", "href").startswith("mailto:partnerin%40example.ch"), "E Link E-Mail schreiben: " + str(ad.get_attribute("#mail", "href")))
        ad.click("#reset"); ad.wait_for_timeout(500)
        check(L.recover and L.recover[-1]["email"] == "partnerin@example.ch" and L.recover[-1]["redirect_to"] == URL.replace("index.html", "") and "verschickt" in ad.text_content("#msg"), f"E Passwort-Link: {L.recover} {ad.text_content('#msg')}")
        L.signup("weg@example.ch", "geheim111")
        ad.fill("#q", "weg@example.ch"); ad.click("#find"); ad.wait_for_timeout(500)
        ad.click("#lock"); ad.wait_for_timeout(700)
        check("gesperrt" in ad.text_content("#msg") and ad.text_content("#lock") == "Konto entsperren" and L.psql("select banned_until is not null from auth.users where email = 'weg@example.ch'") == "t", "E Sperren im Browser: " + ad.text_content("#msg"))
        ad.click("#lock"); ad.wait_for_timeout(700); check(ad.text_content("#lock") == "Konto sperren", "E Entsperren im Browser")
        ad.click("#del-box summary"); ad.fill("#delmail", "falsch@example.ch"); ad.click("#del"); ad.wait_for_timeout(500)
        check("Nichts gelöscht" in ad.text_content("#msg") and L.psql("select count(*) from auth.users where email = 'weg@example.ch'") == "1", "E Löschen mit falscher Adresse im Browser")
        ad.click("#del-box summary"); ad.fill("#delmail", "Weg@example.ch"); ad.click("#del"); ad.wait_for_timeout(900)
        check("ist gelöscht" in ad.text_content("#msg") and L.psql("select count(*) from auth.users where email = 'weg@example.ch'") == "0", "E Löschen im Browser: " + ad.text_content("main")[:200])
        del L.users["weg@example.ch"]
        ad.fill("#q", "michael@example.ch"); ad.click("#find"); ad.wait_for_timeout(500)
        check(ad.locator("#isadmin").count() == 1 and ad.locator("#lock").count() == 0 and ad.locator("#del").count() == 0, "E Betreiber-Konto ohne Sperren und Löschen")
        ad.screenshot(path=str(OUT / "admin_support.png"), full_page=True)
        ad.fill("#q", "niemand@example.ch"); ad.press("#q", "Enter"); ad.wait_for_timeout(400); check(ad.locator("#nf").count() == 1, "E unbekanntes Konto im Browser")
        ad.evaluate("() => { const s = JSON.parse(localStorage.getItem('speicherpunkt.session')); s.expires_at = 0; localStorage.setItem('speicherpunkt.session', JSON.stringify(s)); }")
        ad.reload(); ad.wait_for_timeout(900)
        check(ad.locator("#tiles-nutzung .tile").count() == 6 and ad.evaluate("JSON.parse(localStorage.getItem('speicherpunkt.session')).expires_at > Date.now()"), "E abgelaufene Anmeldung wird nicht erneuert")
        ad.click("#tick"); ad.wait_for_timeout(3400); check("ausgelöst" in ad.text_content("#msg"), "E Zeitplan auslösen im Browser: " + ad.text_content("main")[:200])
        ctxd, add = device("admin-pc", mobile=False, dark=True)
        add.goto(URL); add.wait_for_timeout(300); login(add, "michael@example.ch", "geheim123"); add.goto(ADMIN); add.wait_for_timeout(900)
        add.screenshot(path=str(OUT / "admin_pc_dunkel.png"), full_page=True); ctxd.close(); ctxa.close()
        rest("POST", "/rpc/sp_push_unsubscribe", {"p_endpoint": EP}, jwt=W)

        ctx, ph = device("phone")
        login(ph, "michael@example.ch", "geheim123")
        check(ph.evaluate("!!localStorage.getItem('speicherpunkt.session')"), "C Anmeldung in der App")
        new_project(ph, "Steuererklärung", "Lohnausweis suchen")
        check("Steuererklärung" in names(), f"C Projekt vom Handy in der Datenbank: {names()}")

        ctx2, pc = device("pc", mobile=False, dark=True)
        login(pc, "michael@example.ch", "geheim123")
        check("Lohnausweis suchen" in pc.text_content("main"), "C PC sieht Projekt vom Handy")

        # Gleichzeitig: Der PC schreibt genau zwischen Lesen und Schreiben des Handys.
        fired = []
        def pc_schreibt_dazwischen():
            st, rows = rest("GET", "/sp_state?select=data,rev", jwt=L.session(MID, "michael@example.ch")["access_token"])
            d = rows[0]["data"]; t = 1795000000000 + len(d["projects"])
            d["projects"].append({"id": "vompc0000001", "name": "Vom PC dazwischen", "created": t, "paused": False, "finished": None, "remindAt": None, "mod": 9e12,
                                  "saves": [{"id": "s1", "at": t, "where": "", "next": "Nicht verlieren"}]})
            st, j = rest("PATCH", f"/sp_state?user_id=eq.{MID}&rev=eq.{rows[0]['rev']}&select=rev", {"data": d}, jwt=L.session(MID, "michael@example.ch")["access_token"], prefer="return=representation")
            fired.append(len(j or []))
        L.after_state_get = pc_schreibt_dazwischen; n0 = len(L.calls)
        new_project(ph, "Auf dem Handy", "Lokal angelegt", wait=3000)
        check(fired == [1], f"C Testhaken ausgelöst: {fired}")
        check("Vom PC dazwischen" in names() and "Auf dem Handy" in names(), f"C nichts geht verloren bei gleichzeitigem Schreiben: {names()}")
        patches = L.calls[n0:].count(("PATCH", "/rest/v1/sp_state"))
        check(patches == 3, f"C einmal der PC, dann das Handy zweimal (abgewiesen, dann nach neuem Lesen): {patches} PATCH")
        resync(ph); resync(pc)
        for dev, pg in (("Handy", ph), ("PC", pc)):
            check("Vom PC dazwischen" in pg.text_content("main") and "Auf dem Handy" in pg.text_content("main"), f"C {dev} zeigt beide Projekte")

        # Abgleich ohne Änderung liest nur
        n0 = len(L.calls); resync(ph); resync(ph); resync(pc)
        idle = [c for c in L.calls[n0:] if c[1] == "/rest/v1/sp_state" and c[0] != "GET"]
        check(not idle and L.calls[n0:].count(("GET", "/rest/v1/sp_state")) == 3, f"C Abgleich ohne Änderung schreibt nichts: {L.calls[n0:]}")

        # Beide Geräte ändern verschiedene Projekte, dann Abgleich
        ph.click(".proj:has-text('Steuererklärung')") if ph.locator(".proj:has-text('Steuererklärung')").count() else ph.get_by_role("button", name="Weitermachen", exact=True).click()
        ph.wait_for_timeout(200); ph.click("[data-action=save]"); ph.fill("#f-where", "Lohnausweis gefunden"); ph.fill("#f-next", "Formular öffnen")
        ph.click("form[data-form=save] button[type=submit]")
        new_project(pc, "Vom PC", "Am PC angelegt", wait=2500)
        resync(ph); resync(pc)
        stx = db_state(); steuer = next(p for p in stx["projects"] if p["name"] == "Steuererklärung")
        check(steuer["saves"][-1]["next"] == "Formular öffnen" and "Vom PC" in names(), f"C beide Änderungen in der Datenbank: {names()}")
        check("Formular öffnen" in pc.text_content("main") or "Steuererklärung" in pc.text_content("main"), "C PC sieht Änderung vom Handy")

        # Einstellungen: keine Spur der Schnittstelle
        pc.click("button:has-text('Einstellungen')")
        check(pc.locator("#api").count() == 0 and "Token" not in pc.text_content("main"), "C Schnittstelle noch sichtbar")
        pc.screenshot(path=str(OUT / "c_pc_dunkel_einstellungen.png"), full_page=True)
        pc.click("button:has-text('Übersicht')")

        # Ältere Datenbank ohne rev-Spalte: App gleicht weiterhin ab
        L.psql("drop trigger if exists sp_state_bump on public.sp_state; alter table public.sp_state drop column rev")
        L.reload_schema()
        new_project(ph, "Ohne rev", "Trotzdem speichern", wait=2500)
        check("Ohne rev" in names(), "C ohne rev-Spalte wird trotzdem abgeglichen")
        check(ph.evaluate("localStorage.getItem('speicherpunkt.pending')") is None, "C ohne rev: nichts bleibt hängen")
        L.psql_file(Lm.APP / "supabase-setup.sql"); L.reload_schema()
        check(L.psql(f"select rev from sp_state where user_id = '{MID}'") == "0", "C Setup erneut ausgeführt: rev wieder da")
        new_project(pc, "Nach Reparatur", "x", wait=2500)
        check("Nach Reparatur" in names() and "Ohne rev" in names(), f"C nach erneutem Setup: {names()}")

        # Konto löschen
        pc.click("button:has-text('Einstellungen')")
        pc.click("[data-action=delete-account]"); pc.fill("#f-delete", "löschen"); pc.click("[data-action=delete-account-yes]"); pc.wait_for_timeout(800)
        check(L.psql(f"select count(*) from sp_state where user_id = '{MID}'") == "0", "C Konto löschen entfernt die Projekte")
        check(L.psql(f"select count(*) from auth.users where id = '{MID}'") == "0", "C Konto löschen entfernt das Konto")
        check(L.psql(f"select count(*) from auth.users where id = '{WID}'") == "1", "C Konto der Partnerin unberührt")
        b.close()
    check(not errs, "Fehler in der Seite: " + "; ".join(errs[:5]))
finally:
    L.stop()

print("\n".join("PROBLEM: " + x for x in problems) if problems else "ALL OK")
