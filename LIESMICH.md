# Speicherpunkt

Web-App für Menschen, die beim Dranbleiben Mühe haben: Vor dem Aufhören einen Speicherpunkt setzen,
beim Zurückkommen sehen, wo man war, und genau einen nächsten Mini-Schritt.

Statische Seite (GitHub Pages) plus Supabase für Konten, Abgleich und KI-Vorschläge.

## Dateien

| Datei / Ordner | Zweck |
| --- | --- |
| `index.html` | die ganze App (Aussehen, Logik, Texte) |
| `willkommen/` | Landingpage mit Warteliste (speicherpunkt.zbinden.space/willkommen/) |
| `beta/` | Einstieg für Tester (speicherpunkt.zbinden.space/beta/): Einrichten in vier Schritten, Bitte um Rückmeldung |
| `404.html` | Hinweis bei falscher Adresse |
| `admin/` | Übersicht für den Betreiber (speicherpunkt.zbinden.space/admin/), nur für eingetragene Konten |
| `datenschutz.html`, `impressum.html` | Rechtstexte; gelb markierte Stellen vor dem Veröffentlichen ausfüllen |
| `seiten.css` | gemeinsames Aussehen von Landingpage und Rechtstexten |
| `sw.js` | Offline-Cache, damit die App ohne Internet startet |
| `manifest.webmanifest`, `icons/` | macht die App installierbar |
| `fonts/` | Lora und Inter, mitgeliefert (keine Anfragen an Google) |
| `supabase-setup.sql` | Tabellen und Regeln in Supabase |
| `supabase/functions/suggest-step/index.ts` | Edge Function für KI-Vorschläge |
| `supabase/functions/push/index.ts` | Edge Function, die fällige Erinnerungen als Mitteilung verschickt |
| `entwicklung/tests/` | automatische Tests (werden nicht von der App geladen) |
| `AENDERUNGEN.md` | was sich in welcher Version geändert hat |

## Neue Version ausrollen

1. Alle Dateien im GitHub-Repository ersetzen: Add file → Upload files, dann den **Inhalt** dieses Ordners
   (alle Dateien **und Ordner**) per Drag-and-drop ins Fenster ziehen. Nicht über „choose your files“,
   sonst landen alle Dateien ohne Ordner im Hauptordner und die Willkommensseite überschreibt die App.
2. In `sw.js` steht `const VERSION = "sp-v12";`. Bei jeder neuen Version hochzählen,
   damit installierte Apps die neuen Dateien laden.
3. Die Version steht auch in `index.html` (`APP_VERSION`) und unten in den Einstellungen der App.
   So siehst du auf dem Handy, ob die neue Version angekommen ist.

## Supabase einrichten (einmalig)

1. **SQL Editor:** Inhalt von `supabase-setup.sql` einfügen und ausführen. Darf mehrmals ausgeführt werden.
2. **Authentication → URL Configuration:** Site URL `https://speicherpunkt.zbinden.space`
3. **Authentication → Sign In / Providers → Email:** „Confirm email“ aus (Testphase).
4. **E-Mails für „Passwort vergessen“:** siehe nächster Abschnitt.

## Eigener E-Mail-Absender (SMTP)

Ohne eigenen Absender verschickt Supabase nur E-Mails an Mitglieder des eigenen Supabase-Teams, höchstens etwa 2 pro Stunde.
Fremde Nutzer bekommen dann keinen Link zum Zurücksetzen des Passworts.

1. Bei Infomaniak ein Postfach auf der eigenen Domain anlegen, zum Beispiel `speicherpunkt@zbinden.space`
   (braucht einen E-Mail-Dienst bei Infomaniak), und dafür ein Passwort erstellen.
2. Supabase → Authentication → Emails → Tab **SMTP Settings** → **Enable Custom SMTP** einschalten.
3. Eintragen:

   | Feld | Wert |
   | --- | --- |
   | Sender email address | die Adresse des Postfachs, z. B. `speicherpunkt@zbinden.space` |
   | Sender name | `Speicherpunkt` |
   | Host | `mail.infomaniak.com` |
   | Port number | `587` (falls das nicht geht: `465`) |
   | Username | die vollständige Adresse des Postfachs |
   | Password | das Passwort des Postfachs |

4. **Save changes**. Danach in der App abmelden und „Passwort vergessen?“ mit der eigenen Adresse ausprobieren.
5. Erst wenn das klappt: Authentication → Sign In / Providers → Email → „Confirm email“ einschalten.
   Dann muss jede neue Person ihre Adresse bestätigen, und niemand kann sich mit einer fremden Adresse anmelden.

Die deutschen Texte der E-Mails lassen sich unter Authentication → Emails → Templates anpassen.

Projekt-URL und öffentlicher Schlüssel stehen in `index.html` bei `SP_CONFIG` und in `willkommen/warteliste.js`.
Die Supabase-Adresse steht zusätzlich in der `Content-Security-Policy` oben in `index.html` und `willkommen/index.html`.
Ändert sie sich, an allen vier Stellen anpassen.

**Warteliste anschauen:** Supabase → Table Editor → Tabelle `sp_waitlist` (E-Mail, Antwort auf die Frage, Quelle, Datum).
Die Quelle kommt aus dem Link: `…/willkommen/?q=instagram` speichert „instagram“. So siehst du, welcher Kanal Leute bringt.

**Konto löschen:** läuft über die Datenbankfunktion `sp_delete_account` und löscht Konto, Projekte und Kontingent.

Daten: eine Zeile pro Person in `sp_state`, geschützt durch Row Level Security.
Abgleich: projektweise, die jüngere Änderung gewinnt; Löschungen werden mitgeführt.

## Erinnerungen als Mitteilung (Push)

1. `supabase-setup.sql` im SQL Editor ausführen. Ganz unten im Ergebnis muss stehen:
   **„Zeitplan aktiv: Erinnerungen werden alle 5 Minuten geprüft.“**
   Steht dort „NICHT aktiv“, unter Database → Extensions `pg_cron` und `pg_net` einschalten und nochmals ausführen.
2. Edge Functions → Deploy a new function → Via Editor → Name **`push`**,
   Inhalt von `supabase/functions/push/index.ts` → Deploy.
3. In den Einstellungen der Funktion **„Verify JWT“ ausschalten**. Secrets braucht sie keine:
   Das Schlüsselpaar für die Mitteilungsdienste erzeugt sie beim ersten Lauf selbst und legt es in der Datenbank ab.
4. Fünf Minuten warten (erster Lauf). Dann in der App: Einstellungen → Erinnerungen → **Erinnerungen einschalten**
   → **Probe-Mitteilung zeigen**. Die Probe geht den ganzen Weg über den Server und erscheint nach wenigen Sekunden.

So läuft es: Alle 5 Minuten ruft die Datenbank (`sp_push_tick`) die Funktion `push` mit einem Einmal-Code auf.
Nur mit diesem Code bekommt die Funktion die fälligen Erinnerungen. Sie verschlüsselt jede Mitteilung für genau ein Gerät.
Fällig heisst: Die gewählte Erinnerung (jeweils 8 Uhr morgens) ist erreicht, das Projekt ruht nicht und ist nicht abgeschlossen.

iPhone und iPad: Mitteilungen gehen nur, wenn die App auf dem Home-Bildschirm installiert ist. Die App weist darauf hin.

Kontrolle: Edge Functions → push → Logs, oder im SQL Editor `select * from cron.job_run_details order by start_time desc limit 5;`

## Kommen die Leute wieder?

Supabase → Table Editor → **sp_wiederkehr**. Eine Zeile pro Woche, in der Geräte zum ersten Mal kamen:
wie viele Geräte, und wie viele davon in Woche 1, in Woche 2 oder später wieder da waren.
Gezählt wird anonym (zufällige Gerätenummer und Datum, höchstens einmal pro Tag); in den Einstellungen der App abschaltbar.

## Übersicht für den Betreiber

Unter **speicherpunkt.zbinden.space/admin/**: Nutzung (Konten, Geräte pro Tag), Wiederkehr, Zustand der Erinnerungen,
Rückmeldungen, Warteliste, neueste Konten und Support-Werkzeuge: Konto nachschlagen, E-Mail schreiben, Link zum Zurücksetzen
des Passworts schicken, kurze Nachricht oder Probe als Mitteilung aufs Gerät, Konto sperren und entsperren, Konto löschen,
Zeitplan sofort auslösen. Ein Passwort direkt setzen kann die Übersicht bewusst nicht: Die Person wählt es über den Link selbst.
Betreiber-Konten lassen sich in der Übersicht weder sperren noch löschen. Die Seite zeigt technische Angaben, nie den Inhalt von Projekten.

Einrichten:
1. `supabase-setup.sql` im SQL Editor ausführen.
2. In der App anmelden, dann `/admin/` öffnen. Die Seite zeigt eine Zeile SQL mit der Nummer des eigenen Kontos.
   Diese Zeile einmal im SQL Editor ausführen und die Seite neu laden.

Eingetragene Konten sehen in der App unten in den Einstellungen den Link „Betreiber-Übersicht“, alle anderen nicht.

Zugriff haben nur Konten in der Tabelle `sp_admins`. Geprüft wird in der Datenbank (Funktionen `sp_admin_*`), nicht in der Seite:
Wer die Adresse kennt, aber nicht eingetragen ist, bekommt keine Daten. Zugriff entziehen: Zeile in `sp_admins` löschen.

## Rückmeldungen lesen

Nach zwei Wochen fragt die App auf der Startseite einmal: „Hilft es dir beim Dranbleiben?“ (Ja / Geht so / Eher nicht, dazu ein freiwilliger Satz).
Die Antworten stehen in Supabase → Table Editor → **sp_feedback**: Antwort, Text, Anzahl Tage seit dem ersten Projekt, App-Version, Datum.
Sie sind anonym. „Später“ fragt nach einer Woche nochmals, „Nicht mehr fragen“ nie mehr.

## KI-Vorschläge für Mini-Schritte (optional)

1. Edge Functions → Deploy a new function → Via Editor → Name `suggest-step`,
   Inhalt von `supabase/functions/suggest-step/index.ts` → Deploy.
2. In den Einstellungen der Funktion „Verify JWT“ ausschalten (sie prüft die Anmeldung selbst).
3. Edge Functions → Secrets → `ANTHROPIC_API_KEY` (Schlüssel aus der Claude Console).

Modell: Claude Haiku 5.5. Höchstens 40 Vorschläge pro Person und Tag (`sp_take_quota`).
Ohne Konto, offline oder ohne Funktion zeigt die App allgemeine Ideen.

## Tests

    cd entwicklung/tests
    ./run_all.sh            # testet die App zwei Ordner weiter oben

Braucht Python 3 mit Playwright (Chromium) und Node.js. Supabase wird durch `mock_supabase.py` ersetzt.
`test_db.py` braucht zusätzlich Postgres und PostgREST (`POSTGREST=/pfad/zu/postgrest ./run_all.sh`), sonst wird er übersprungen.
