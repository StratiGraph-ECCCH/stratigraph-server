/**
 * MODULE · Campo — quello che il gestore del cantiere fa dal telefono
 * (E.D., 29 dicembre 2026, MICRO «entrare col telefono»).
 *
 * Solo sul nodo che si dichiara da campo (`fieldOnly`), solo per chi gestisce
 * il nodo. Due gesti, su uno schermo stretto:
 *
 * 1. **rimettere una password**: si sceglie la persona dalla lista (si scrive
 *    un pezzo del nome per trovarla) e le si dà una password, che resta
 *    TEMPORANEA come la rotta già la fa (`POST /v1/admin/people/{orcid}/password`):
 *    alla prima entrata la persona ne sceglie una sua;
 * 2. **un codice per chi non è nel biglietto**: il gestore DICHIARA l'ORCID
 *    della persona e ne risponde (`POST /v1/admin/field/enrolment-code`). La
 *    cifra di controllo si verifica qui mentre si scrive, e di nuovo sul nodo:
 *    un iD che non torna si dice, non si corregge. Il codice compare una volta,
 *    grande, col QR da far inquadrare dal telefono della persona.
 * 3. **togliere l'attesa** (E.D., 1 gen 2027): dalla quinta password
 *    sbagliata il nodo fa aspettare quella persona, 30 s, poi 1, 2, 5 minuti.
 *    Qui il gestore vede chi aspetta e gliela toglie con un gesto
 *    (`GET /v1/admin/field/waits`, `DELETE /v1/admin/field/waits/{orcid}`).
 */
import { api, escapeHtml, nodeFacts, register } from "../console.js";
import { button, head } from "../kit.js";
import { t } from "../i18n.js";

/** ISO 7064 11,2: la cifra di controllo di un ORCID. `null` se la forma non
 *  è quella di un iD, `true`/`false` se la cifra torna. Aiuta, non decide:
 *  il nodo rifà lo stesso conto. */
export function orcidCheck(raw) {
  const digits = String(raw || "").toUpperCase().replace(/^HTTPS?:\/\/ORCID\.ORG\//, "").replace(/[^0-9X]/g, "");
  if (!/^\d{15}[\dX]$/.test(digits)) return null;
  let total = 0;
  for (const ch of digits.slice(0, 15)) total = (total + Number(ch)) * 2;
  const result = (12 - (total % 11)) % 11;
  return digits[15] === (result === 10 ? "X" : String(result));
}

/** La base del nodo da campo vista da questo telefono: dove sta `/home/`. */
function fieldBase() {
  return window.location.origin + window.location.pathname.replace(/\/home(\/.*)?$/, "");
}

let qrLoading = null;
function loadQr() {
  if (window.qrcode) return Promise.resolve(window.qrcode);
  qrLoading = qrLoading || new Promise((ok, no) => {
    const s = document.createElement("script");
    s.src = new URL("../../vendor/qrcode-generator-1.4.4.js", import.meta.url).href;
    s.onload = () => ok(window.qrcode);
    s.onerror = () => { qrLoading = null; no(new Error("qr")); };
    document.head.append(s);
  });
  return qrLoading;
}

/** Il contenuto del QR: la pagina d'iscrizione di QUESTO nodo, con iD, nome e
 *  codice nel frammento — che il browser non manda al server. La stessa forma
 *  di `app/field_entry.py:card_url`. */
export function cardUrl(base, orcid, name, code) {
  const q = (v) => encodeURIComponent(v || "");
  return `${String(base).replace(/\/+$/, "")}/home/enrol.html#v=1&id=${q(orcid)}&n=${q(name)}&c=${q(code)}`;
}

async function render(root) {
  const [people, facts] = await Promise.all([api.get("/admin/people"), nodeFacts()]);
  const min = facts?.sign_in?.min_length || 4;
  root.innerHTML = "";
  root.classList.add("campo");
  head(root, t("campo.title"), escapeHtml(t("campo.lead")));

  // ── 0 · chi aspetta dopo cinque prove (in cima: è la cosa urgente) ──
  const waits = document.createElement("section");
  waits.className = "campo-sec campo-waits";
  root.appendChild(waits);
  const drawWaits = async () => {
    let got;
    try { got = await api.get("/admin/field/waits"); } catch { got = { waits: [] }; }
    const rows = got.waits || [];
    waits.hidden = !rows.length;
    waits.innerHTML = `<h3>${escapeHtml(t("campo.waits.title"))}</h3>
      <p class="k-faint">${escapeHtml(t("campo.waits.why"))}</p><div class="campo-list"></div>`;
    const list = waits.querySelector(".campo-list");
    for (const w of rows) {
      const row = document.createElement("div");
      row.className = "campo-person campo-wait";
      row.dataset.orcid = w.orcid;
      const left = w.seconds_left
        ? t("campo.waits.left", { n: w.seconds_left, tries: w.failures })
        : t("campo.waits.over", { tries: w.failures });
      row.innerHTML = `<b>${escapeHtml(w.name || w.orcid)}</b> <small>${escapeHtml(left)}</small> <span data-go></span>`;
      row.querySelector("[data-go]").appendChild(button(t("campo.waits.lift"), async () => {
        try {
          await api.del(`/admin/field/waits/${encodeURIComponent(w.orcid)}`);
        } catch { /* già tolta: si ridisegna comunque */ }
        drawWaits();
      }, "pri"));
      list.appendChild(row);
    }
  };
  await drawWaits();

  // ── 1 · rimettere una password ──
  const reset = document.createElement("section");
  reset.className = "campo-sec";
  reset.innerHTML = `<h3>${escapeHtml(t("campo.reset.title"))}</h3>
    <p class="k-faint">${escapeHtml(t("campo.reset.why"))}</p>
    <input class="campo-find" type="search" placeholder="${escapeHtml(t("campo.reset.find"))}" autocomplete="off">
    <div class="campo-list"></div>`;
  root.appendChild(reset);
  const list = reset.querySelector(".campo-list");
  const rows = (people.people || []).filter((p) => p.registered && !p.corrected_to);
  const draw = (needle) => {
    const words = String(needle || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").split(/\s+/).filter(Boolean);
    const fold = (x) => String(x || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    const shown = rows.filter((p) => words.every((w) => fold(p.name).includes(w) || fold(p.orcid).includes(w)));
    list.innerHTML = "";
    for (const p of shown.slice(0, 40)) {
      const row = document.createElement("details");
      row.className = "campo-person";
      row.innerHTML = `<summary><b>${escapeHtml(p.name || "—")}</b>
          <small>${escapeHtml(p.verification === "unverified" ? t("campo.unverified") : "")}</small></summary>
        <form class="campo-pw">
          <input type="password" autocomplete="new-password" minlength="${min}" required placeholder="${escapeHtml(t("campo.reset.min", { min }))}">
          <button type="submit" class="pri">${escapeHtml(t("campo.reset.go"))}</button>
        </form><p class="campo-said" role="status"></p>`;
      row.querySelector("form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const input = row.querySelector("input");
        const said = row.querySelector(".campo-said");
        try {
          await api.post(`/admin/people/${encodeURIComponent(p.orcid)}/password`,
            { password: input.value, temporary: true });
          input.value = "";
          said.textContent = t("campo.reset.done", { name: p.name || p.orcid });
        } catch (error) { said.textContent = error.message; }
      });
      list.appendChild(row);
    }
    if (!shown.length) list.innerHTML = `<p class="k-faint">${escapeHtml(t("campo.reset.none"))}</p>`;
  };
  reset.querySelector(".campo-find").addEventListener("input", (e) => draw(e.target.value));
  draw("");

  // ── 2 · un codice per chi non è nel biglietto ──
  const issue = document.createElement("section");
  issue.className = "campo-sec";
  issue.innerHTML = `<h3>${escapeHtml(t("campo.code.title"))}</h3>
    <p class="k-faint">${escapeHtml(t("campo.code.why"))}</p>
    <p class="k-note bad campo-risk">${escapeHtml(t("campo.code.risk"))}</p>
    <form class="campo-code">
      <label>${escapeHtml(t("campo.code.orcid"))}<input name="orcid" inputmode="text" autocomplete="off" autocapitalize="characters" placeholder="0000-0000-0000-0000" required></label>
      <small class="campo-check" aria-live="polite"></small>
      <label>${escapeHtml(t("campo.code.name"))}<input name="fullname" autocomplete="off" autocapitalize="words" required></label>
      <label class="campo-answer"><input type="checkbox" name="answer" required> ${escapeHtml(t("campo.code.answer"))}</label>
      <p class="k-faint">${escapeHtml(t("campo.code.access"))}</p>
      <span data-go></span>
    </form>
    <div class="campo-issued"></div>`;
  root.appendChild(issue);
  const form = issue.querySelector("form");
  const check = issue.querySelector(".campo-check");
  form.elements.orcid.addEventListener("input", () => {
    const ok = orcidCheck(form.elements.orcid.value);
    check.textContent = ok === null ? (form.elements.orcid.value.trim() ? t("campo.code.shape") : "")
      : ok ? t("campo.code.digitOk") : t("campo.code.digitBad");
    check.className = "campo-check" + (ok === false ? " bad" : "");
  });
  const out = issue.querySelector(".campo-issued");
  const go = button(t("campo.code.go"), async () => {
    if (!form.reportValidity()) return;
    out.innerHTML = "";
    try {
      const got = await api.post("/admin/field/enrolment-code", {
        orcid: form.elements.orcid.value.trim(), name: form.elements.fullname.value.trim(),
        i_answer_for_this_id: form.elements.answer.checked });
      const until = String(got.valid_until || "").replace("T", " ").slice(0, 16);
      out.innerHTML = `<div class="k-card campo-card">
        <span class="k-k">${escapeHtml(t("campo.code.done", { name: got.name }))}</span>
        <code class="campo-big">${escapeHtml(got.code)}</code>
        <span>${escapeHtml(t("campo.code.until", { until }))}</span>
        <div class="campo-qr"></div>
        <span class="k-faint">${escapeHtml(t("campo.code.once"))}</span>
        <span class="k-faint">${escapeHtml(t("campo.code.access"))}</span></div>`;
      form.reset();
      check.textContent = "";
      try {
        const make = await loadQr();
        const qr = make(0, "M");
        qr.addData(cardUrl(fieldBase(), got.orcid, got.name, got.code), "Byte");
        qr.make();
        out.querySelector(".campo-qr").innerHTML = qr.createSvgTag({ cellSize: 5, margin: 3, scalable: true });
      } catch { /* senza QR resta il codice, da dire a voce */ }
    } catch (error) { out.innerHTML = `<p class="k-note bad">${escapeHtml(error.message)}</p>`; }
  }, "pri");
  form.querySelector("[data-go]").appendChild(go);
}

register({ id: "campo", title: () => t("campo.nav"), render, fieldOnly: true, order: 1 });
