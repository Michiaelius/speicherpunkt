// Speicherpunkt: Übersicht für den Betreiber. Nutzt die Anmeldung der App (gleiche Adresse, gleicher Browser).
// Alle Daten kommen aus den Datenbankfunktionen sp_admin_* (siehe supabase-setup.sql); die prüfen den Zugriff selbst.
(() => {
  "use strict";
  const CFG = window.SP_CONFIG || { url: "https://satqwruqmwgcflcggbul.supabase.co", key: "sb_publishable_U214RD6vhA1GlMfMPG04Xw_Z2g_qF3l" };
  const SKEY = "speicherpunkt.session";
  const $main = document.getElementById("main");
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = v => new Intl.NumberFormat("de-CH").format(Number(v) || 0);
  const fmtDT = new Intl.DateTimeFormat("de-CH", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const fmtD = new Intl.DateTimeFormat("de-CH", { day: "numeric", month: "short" });
  const when = v => { const t = Date.parse(v); return isFinite(t) ? fmtDT.format(t) : "–"; };
  function ago(v) {
    const t = Date.parse(v); if (!isFinite(t)) return "nie";
    const min = Math.round((Date.now() - t) / 60000);
    if (min < 1) return "gerade eben"; if (min < 60) return "vor " + min + " Min.";
    const h = Math.round(min / 60); if (h < 48) return "vor " + h + " Std.";
    return "vor " + Math.round(h / 24) + " Tagen";
  }

  // ---------- Anmeldung (von der App übernommen) ----------
  function readSession() { try { return JSON.parse(localStorage.getItem(SKEY) || "null"); } catch { return null; } }
  async function token() {
    let s = readSession();
    if (!s || !s.access_token) return null;
    if (s.expires_at - 60000 > Date.now()) return s;
    try {
      const r = await fetch(CFG.url + "/auth/v1/token?grant_type=refresh_token", { method: "POST", headers: { apikey: CFG.key, "Content-Type": "application/json" }, body: JSON.stringify({ refresh_token: s.refresh_token }) });
      if (!r.ok) { const again = readSession(); return again && again.refresh_token !== s.refresh_token ? again : null; }
      const d = await r.json();
      s = { access_token: d.access_token, refresh_token: d.refresh_token, expires_at: Date.now() + (d.expires_in || 3600) * 1000, user: { id: d.user && d.user.id, email: d.user && d.user.email } };
      localStorage.setItem(SKEY, JSON.stringify(s));   // die App übernimmt die erneuerte Anmeldung
      return s;
    } catch { const e = new Error("offline"); e.code = "offline"; throw e; }
  }
  async function rpc(name, body) {
    const s = await token();
    if (!s) { const e = new Error("signed_out"); e.code = "signed_out"; throw e; }
    let r;
    try { r = await fetch(CFG.url + "/rest/v1/rpc/" + name, { method: "POST", headers: { apikey: CFG.key, Authorization: "Bearer " + s.access_token, "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }); }
    catch { const e = new Error("offline"); e.code = "offline"; throw e; }
    const txt = await r.text(); let d = null; try { d = txt ? JSON.parse(txt) : null; } catch {}
    if (!r.ok) { const e = new Error((d && d.message) || ("HTTP " + r.status)); e.status = r.status; throw e; }
    return d;
  }

  // ---------- Bausteine ----------
  const tile = (v, l, s) => `<div class="tile"><span class="v">${esc(v)}</span><span class="l">${esc(l)}</span>${s ? `<span class="s">${esc(s)}</span>` : ""}</div>`;
  const status = (kind, text) => `<p class="status ${kind}"><span class="ic" aria-hidden="true">${kind === "ok" ? "✓" : kind === "warn" ? "!" : "✕"}</span><span><strong>${kind === "ok" ? "In Ordnung" : kind === "warn" ? "Hinweis" : "Problem"}:</strong> ${esc(text)}</span></p>`;
  function table(cols, rows, empty) {
    if (!rows || !rows.length) return `<p class="note">${esc(empty)}</p>`;
    return `<div class="scroll"><table><thead><tr>${cols.map(c => `<th class="${c.n ? "n" : ""}">${esc(c.h)}</th>`).join("")}</tr></thead><tbody>${
      rows.map(r => `<tr>${cols.map(c => `<td class="${c.n ? "n" : c.w ? "wrapt" : ""}">${c.f ? c.f(r) : esc(r[c.k])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  }
  // Balken: Geräte pro Tag, 14 Tage. Eine Reihe, eine Farbe; Werte beim Darüberfahren und in der Tabelle darunter.
  function chart(days) {
    const W = 340, H = 150, pad = { l: 2, r: 2, t: 20, b: 22 }, n = days.length, max = Math.max(1, ...days.map(d => d.geraete));
    const slot = (W - pad.l - pad.r) / n, bw = Math.min(18, slot - 4), base = H - pad.b, hh = H - pad.t - pad.b;
    let g = `<line class="axis" x1="${pad.l}" x2="${W - pad.r}" y1="${base + .5}" y2="${base + .5}"/>`;
    days.forEach((d, i) => {
      const x = pad.l + i * slot + (slot - bw) / 2, h = d.geraete ? Math.max(3, d.geraete / max * hh) : 0, y = base - h, r = Math.min(4, h, bw / 2);
      const label = fmtD.format(Date.parse(d.tag)) + ": " + num(d.geraete) + (d.geraete === 1 ? " Gerät" : " Geräte");
      g += `<g><title>${esc(label)}</title><rect class="hit" x="${pad.l + i * slot}" y="${pad.t}" width="${slot}" height="${hh}"/>`;
      if (h) g += `<path class="bar" d="M${x},${base}V${y + r}Q${x},${y} ${x + r},${y}H${x + bw - r}Q${x + bw},${y} ${x + bw},${y + r}V${base}Z"/>`;
      if (d.geraete === max && d.geraete > 0 && days.findIndex(q => q.geraete === max) === i || i === n - 1) g += `<text class="val" x="${x + bw / 2}" y="${y - 5}" text-anchor="middle">${num(d.geraete)}</text>`;
      if (i === 0 || i === n - 1 || i === Math.floor(n / 2)) g += `<text x="${x + bw / 2}" y="${H - 5}" text-anchor="${i === 0 ? "start" : i === n - 1 ? "end" : "middle"}">${esc(i === n - 1 ? "heute" : fmtD.format(Date.parse(d.tag)))}</text>`;
      g += `</g>`;
    });
    return `<figure class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Geräte pro Tag in den letzten 14 Tagen, höchster Wert ${num(max)}">${g}</svg>
      <figcaption class="chart-cap">Geräte, die die App an diesem Tag geöffnet haben (letzte 14 Tage)</figcaption>
      <details><summary>Als Tabelle</summary>${table([{ h: "Tag", f: r => esc(fmtD.format(Date.parse(r.tag))) }, { h: "Geräte", k: "geraete", n: true }], days.slice().reverse(), "")}</details></figure>`;
  }
  const pct = (a, b) => b ? Math.round(a / b * 100) + " %" : "–";

  // ---------- Ansicht ----------
  let data = null, found = null, busy = false, msg = "";
  function pushStatus(p) {
    if (!p.schluessel) return status("bad", "Der Zeitplan ist noch nie durchgelaufen. Prüfe, ob die Edge Function «push» angelegt ist und supabase-setup.sql «Zeitplan aktiv» gemeldet hat.");
    const last = Date.parse(p.letzter_lauf), calls = p.aufrufe || [];
    const isBad = c => c.zeitueberschreitung || (c.status && c.status >= 400) || (!c.status && c.meldung);
    const c0 = calls[0];
    if (c0 && isBad(c0)) return status("bad", "Der letzte Aufruf der Funktion «push» (" + when(c0.zeit) + ") ist fehlgeschlagen: " + (c0.zeitueberschreitung ? "Die Funktion hat nicht rechtzeitig geantwortet." : (c0.status || "keine Antwort") + (c0.meldung ? ", " + c0.meldung : "")));
    if (calls.slice(1).some(isBad)) return status("warn", "Der letzte Aufruf hat geklappt, ein früherer in den letzten Stunden nicht. Einzelheiten unter «Letzte Läufe und Aufrufe».");
    if (!p.geraete) return status("ok", "Eingerichtet. Noch kein Gerät hat Erinnerungen eingeschaltet, deshalb läuft der Versand nicht.");
    if (!isFinite(last) || Date.now() - last > 15 * 60000) return status("warn", "Der letzte Lauf war " + ago(p.letzter_lauf) + ". Erwartet wird alle 5 Minuten.");
    return status("ok", "Läuft. Letzter Lauf " + ago(p.letzter_lauf) + ".");
  }
  function render() {
    const d = data, k = d.konten, a = d.daten, p = d.push, z = d.zaehlung, f = d.feedback, w = d.warteliste;
    const fbLabel = { gut: "Ja, es hilft", mittel: "Geht so", schlecht: "Eher nicht" };
    $main.innerHTML = `
      <div class="bar-top"><h1>Wie läuft <em>Speicherpunkt?</em></h1><div class="row"><span class="stand" id="stand">Stand ${esc(when(d.stand))}</span><button id="reload" ${busy ? "disabled" : ""}>Aktualisieren</button></div></div>
      ${msg ? `<p class="note" id="msg" role="status">${esc(msg)}</p>` : ""}
      <section class="sec" aria-labelledby="h-n"><h2 id="h-n">Nutzung</h2>
        <div class="tiles" id="tiles-nutzung">${tile(num(k.total), "Konten", "+" + num(k.neu_7_tage) + " in 7 Tagen")}${tile(num(a.konten_aktiv_7_tage), "Konten mit Änderung in 7 Tagen")}
          ${tile(num(z.geraete_7_tage), "Geräte in 7 Tagen", num(z.heute) + " heute")}${tile(num(a.projekte), "Projekte", num(a.fertig) + " fertig, " + num(a.ruht) + " ruhen")}
          ${tile(num(a.speicherpunkte), "Speicherpunkte")}${tile(num(a.erinnerungen_offen), "Erinnerungen geplant")}</div>
        ${chart(z.tage || [])}</section>
      <section class="sec" aria-labelledby="h-w"><h2 id="h-w">Kommen sie wieder?</h2>
        <p class="note">Pro Woche, in der Geräte zum ersten Mal kamen: Wie viele waren danach wieder da?</p>
        ${table([{ h: "Startwoche", f: r => esc(fmtD.format(Date.parse(r.startwoche))) }, { h: "Geräte", k: "geraete", n: true },
          { h: "Woche 1", n: true, f: r => num(r.zurueck_in_woche_1) + " (" + pct(r.zurueck_in_woche_1, r.geraete) + ")" },
          { h: "Woche 2", n: true, f: r => num(r.zurueck_in_woche_2) + " (" + pct(r.zurueck_in_woche_2, r.geraete) + ")" },
          { h: "Später", n: true, f: r => num(r.zurueck_spaeter) + " (" + pct(r.zurueck_spaeter, r.geraete) + ")" }], z.wiederkehr, "Noch keine Daten.")}</section>
      <section class="sec" aria-labelledby="h-p"><h2 id="h-p">Erinnerungen</h2>
        <div id="push-status">${pushStatus(p)}</div>
        <div class="tiles">${tile(num(p.geraete), "Geräte mit Erinnerungen", num(p.konten) + " Konten")}${tile(num(p.gesendet_24_std), "Mitteilungen in 24 Std.", num(p.gesendet_3_tage) + " in 3 Tagen")}</div>
        <div class="row"><button id="tick">Zeitplan jetzt auslösen</button></div>
        <details><summary>Letzte Läufe und Aufrufe</summary>
          ${p.zeitplan === null ? `<p class="note">Zeitplan (pg_cron) ist nicht lesbar oder nicht eingerichtet.</p>` : table([{ h: "Zeit", f: r => esc(when(r.zeit)) }, { h: "Status", k: "status" }, { h: "Meldung", k: "meldung", w: true }], p.zeitplan, "Noch kein Lauf.")}
          ${p.aufrufe === null ? "" : table([{ h: "Zeit", f: r => esc(when(r.zeit)) }, { h: "Antwort", f: r => esc(r.zeitueberschreitung ? "Zeitüberschreitung" : r.status || "–") }, { h: "Inhalt", k: "meldung", w: true }], p.aufrufe, "Keine Aufrufe in den letzten Stunden.")}</details></section>
      <section class="sec" aria-labelledby="h-f"><h2 id="h-f">Rückmeldungen</h2>
        <div class="tiles">${tile(num(f.gut), fbLabel.gut)}${tile(num(f.mittel), fbLabel.mittel)}${tile(num(f.schlecht), fbLabel.schlecht)}</div>
        ${table([{ h: "Zeit", f: r => esc(when(r.zeit)) }, { h: "Antwort", f: r => esc(fbLabel[r.antwort] || "–") }, { h: "Text", w: true, f: r => `<span class="fbtext">${esc(r.text || "")}</span>` }, { h: "Tage", k: "tage", n: true }, { h: "Version", k: "version" }], f.eintraege, "Noch keine Rückmeldungen. Die Frage erscheint 14 Tage nach dem ersten Projekt.")}</section>
      <section class="sec" aria-labelledby="h-s"><h2 id="h-s">Support</h2>
        <label for="q">Konto nachschlagen (E-Mail-Adresse)</label>
        <div class="row"><input type="text" id="q" inputmode="email" autocomplete="off" autocapitalize="off" spellcheck="false" value="${esc(found && found.q || "")}"><button class="primary" id="find">Suchen</button></div>
        <div id="found">${foundHtml()}</div>
        <p class="note">Zu sehen sind technische Angaben, nie der Inhalt von Projekten.</p></section>
      <section class="sec" aria-labelledby="h-k"><h2 id="h-k">Neueste Konten</h2>
        ${table([{ h: "E-Mail", k: "email", w: true }, { h: "Erstellt", f: r => esc(when(r.erstellt)) }, { h: "Bestätigt", f: r => r.bestaetigt ? "ja" : "nein" }, { h: "Projekte", k: "projekte", n: true }, { h: "Geräte", k: "geraete", n: true }], d.neueste_konten, "Noch keine Konten.")}</section>
      <section class="sec" aria-labelledby="h-wl"><h2 id="h-wl">Warteliste (${num(w.total)})</h2>
        ${table([{ h: "Zeit", f: r => esc(when(r.zeit)) }, { h: "E-Mail", k: "email", w: true }, { h: "Antwort", k: "antwort", w: true }, { h: "Quelle", k: "quelle" }], w.eintraege, "Noch niemand eingetragen.")}</section>
      <section class="sec" aria-labelledby="h-t"><h2 id="h-t">Technik</h2>
        <div class="tiles">${tile(num(d.datenbank_mb) + " MB", "Datenbank")}${tile(num(d.vorschlaege.heute), "KI-Vorschläge heute", num(d.vorschlaege.sieben_tage) + " in 7 Tagen")}${tile(num(k.bestaetigt) + " / " + num(k.total), "Konten bestätigt")}</div></section>`;
  }
  function foundHtml() {
    if (!found) return "";
    if (found.err) return `<p class="err">${esc(found.err)}</p>`;
    const u = found.u;
    if (!u.gefunden) return `<p class="note" id="nf">Kein Konto mit dieser Adresse.</p>`;
    const rows = [["E-Mail", u.email], ["Erstellt", when(u.erstellt)], ["Adresse bestätigt", u.bestaetigt ? "ja" : "nein"], ["Gesperrt", u.gesperrt ? "ja" : "nein"], ["Letzte Anmeldung", u.letzte_anmeldung ? when(u.letzte_anmeldung) : "–"],
      ["Projekte", num(u.projekte)], ["Speicherpunkte", num(u.speicherpunkte)], ["Erinnerungen geplant", num(u.erinnerungen_offen)],
      ["Zuletzt abgeglichen", u.zuletzt_geaendert ? when(u.zuletzt_geaendert) + " (" + ago(u.zuletzt_geaendert) + ")" : "noch nie"], ["Datenmenge", u.datenmenge_kb == null ? "–" : num(u.datenmenge_kb) + " KB"],
      ["Geräte mit Erinnerungen", num(u.geraete)], ["Mitteilungen in 3 Tagen", num(u.mitteilungen_3_tage)], ["Letzte Mitteilung", u.letzte_mitteilung ? when(u.letzte_mitteilung) : "–"], ["KI-Vorschläge heute", num(u.vorschlaege_heute)]];
    const mail = "mailto:" + encodeURIComponent(u.email) + "?subject=" + encodeURIComponent("Speicherpunkt");
    return `<dl id="user">${rows.map(r => `<dt>${esc(r[0])}</dt><dd>${esc(r[1])}</dd>`).join("")}</dl>
      <h3>Kontakt</h3>
      <div class="row"><a class="btn" id="mail" href="${esc(mail)}">E-Mail schreiben</a><button id="reset">Link zum Zurücksetzen des Passworts schicken</button></div>
      <label for="m">Kurze Nachricht als Mitteilung aufs Gerät (höchstens 200 Zeichen)</label>
      <div class="row"><input type="text" id="m" maxlength="200" ${u.geraete ? "" : "disabled"}><button id="sendmsg" ${u.geraete ? "" : "disabled"}>Senden</button><button id="probe" ${u.geraete ? "" : "disabled"}>Probe-Mitteilung</button></div>
      ${u.geraete ? "" : `<p class="note">Dieses Konto hat auf keinem Gerät Erinnerungen eingeschaltet. Mitteilungen gehen deshalb nicht, E-Mail schon.</p>`}
      ${u.betreiber ? `<p class="note" id="isadmin">Das ist ein Betreiber-Konto. Sperren und Löschen geht hier nicht.</p>` : `<h3>Konto</h3>
      <div class="row"><button id="lock">${u.gesperrt ? "Konto entsperren" : "Konto sperren"}</button></div>
      <p class="note">${u.gesperrt ? "Gesperrt: Die Person kann sich nicht anmelden. Ihre Projekte sind noch da." : "Sperren: Die Person kann sich nicht mehr anmelden, ihre Projekte bleiben erhalten. Lässt sich rückgängig machen."}</p>
      <details id="del-box"><summary>Konto endgültig löschen</summary>
        <p class="note">Löscht das Konto mit allen Projekten, auf allen Geräten. Das lässt sich nicht rückgängig machen. Gedacht für den Fall, dass die Person das wünscht.</p>
        <label for="delmail">Zur Bestätigung die E-Mail-Adresse des Kontos eintippen</label>
        <div class="row"><input type="text" id="delmail" autocomplete="off" autocapitalize="off" spellcheck="false"><button id="del" class="danger">Endgültig löschen</button></div></details>`}`;
  }
  function gate(title, html) { $main.innerHTML = `<h1>${title}</h1><section class="sec">${html}</section>`; }

  async function load(note) {
    busy = true; msg = note || "";
    try {
      const s = await token();
      if (!s) return gate("Bitte zuerst <em>anmelden.</em>", `<p>Diese Seite nutzt die Anmeldung der App. Öffne die App, melde dich an und komm hierher zurück.</p><div class="row"><a class="btn" href="../">Zur App</a></div>`);
      const admin = await rpc("sp_is_admin");
      if (!admin) return gate("Kein <em>Zugriff.</em>", `<p id="noadmin">Angemeldet als <strong>${esc(s.user.email || "")}</strong>. Dieses Konto ist nicht als Betreiber eingetragen.</p>
        <p class="note">Bist du der Betreiber? Dann führ das einmal im Supabase SQL Editor aus und lade diese Seite neu:</p>
        <pre id="sql">insert into public.sp_admins (user_id) values ('${esc(s.user.id)}') on conflict do nothing;</pre>`);
      data = await rpc("sp_admin_overview"); busy = false; render();
    } catch (e) {
      busy = false;
      if (e.code === "signed_out") return gate("Bitte zuerst <em>anmelden.</em>", `<p>Die Anmeldung ist abgelaufen. Öffne die App, melde dich an und komm hierher zurück.</p><div class="row"><a class="btn" href="../">Zur App</a></div>`);
      const text = e.code === "offline" ? "Keine Verbindung." : e.status === 404 ? "Die Übersicht ist in der Datenbank noch nicht eingerichtet. Führ supabase-setup.sql im SQL Editor nochmals aus." : "Laden hat nicht geklappt (" + e.message + ").";
      if (data) { msg = text; render(); } else gate("Übersicht <em>nicht verfügbar.</em>", `<p class="err" id="loaderr">${esc(text)}</p><div class="row"><button id="reload">Nochmals versuchen</button></div>`);
    }
  }
  $main.addEventListener("click", async e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.id === "reload") { b.disabled = true; load(); }
    else if (b.id === "tick") {
      b.disabled = true;
      try { const r = await rpc("sp_admin_tick"); await new Promise(res => setTimeout(res, 2500)); load("Zeitplan: " + r + "."); } catch (err) { msg = "Auslösen hat nicht geklappt (" + err.message + ")."; render(); }
    } else if (b.id === "find") find();
    else if (found && found.u && ["reset", "sendmsg", "lock", "del"].includes(b.id)) {
      const u = found.u; b.disabled = true;
      try {
        if (b.id === "reset") {
          const r = await fetch(CFG.url + "/auth/v1/recover?redirect_to=" + encodeURIComponent(new URL("../", location.href).href), { method: "POST", headers: { apikey: CFG.key, "Content-Type": "application/json" }, body: JSON.stringify({ email: u.email }) });
          msg = r.ok ? "E-Mail zum Zurücksetzen an " + u.email + " verschickt. Die Person setzt ihr neues Passwort selbst." : r.status === 429 ? "Zu viele E-Mails in kurzer Zeit. Versuch es später nochmals." : "Versand hat nicht geklappt (HTTP " + r.status + ").";
        } else if (b.id === "sendmsg") {
          const t = (document.getElementById("m").value || "").trim();
          if (!t) { b.disabled = false; return; }
          const n = await rpc("sp_admin_push_message", { p_user: u.id, p_text: t }); msg = n ? "Nachricht an " + n + (n === 1 ? " Gerät" : " Geräte") + " unterwegs." : "Kein Gerät angemeldet.";
        } else if (b.id === "lock") {
          await rpc("sp_admin_lock", { p_user: u.id, p_lock: !u.gesperrt }); msg = u.gesperrt ? "Konto entsperrt." : "Konto gesperrt. Offene Anmeldungen enden spätestens nach einer Stunde.";
          found = { q: u.email, u: await rpc("sp_admin_user", { p_email: u.email }) };
        } else {
          const typed = (document.getElementById("delmail").value || "").trim().toLowerCase();
          if (typed !== String(u.email).toLowerCase()) { msg = "Die eingetippte Adresse stimmt nicht mit dem Konto überein. Nichts gelöscht."; render(); window.scrollTo(0, 0); return; }
          const ok = await rpc("sp_admin_delete_user", { p_user: u.id, p_email: typed });
          msg = ok ? "Konto " + u.email + " ist gelöscht." : "Nichts gelöscht (Konto nicht gefunden).";
          if (ok) { found = null; return load(msg); }
        }
      } catch (err) { msg = "Das hat nicht geklappt (" + err.message + ")."; }
      render(); window.scrollTo(0, 0);
    }
    else if (b.id === "probe" && found && found.u) {
      b.disabled = true;
      try { const n = await rpc("sp_admin_push_test", { p_user: found.u.id }); msg = n ? "Probe-Mitteilung an " + n + (n === 1 ? " Gerät" : " Geräte") + " unterwegs." : "Kein Gerät angemeldet."; }
      catch (err) { msg = "Probe hat nicht geklappt (" + err.message + ")."; }
      render(); window.scrollTo(0, 0);
    }
  });
  $main.addEventListener("keydown", e => { if (e.key === "Enter" && e.target.id === "q") find(); });
  async function find() {
    const q = (document.getElementById("q").value || "").trim(); if (!q) return;
    try { found = { q, u: await rpc("sp_admin_user", { p_email: q }) }; } catch (err) { found = { q, err: "Suche hat nicht geklappt (" + err.message + ")." }; }
    document.getElementById("found").innerHTML = foundHtml();
  }
  load();
})();
