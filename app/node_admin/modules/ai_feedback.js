/**
 * MODULE · Riscontri sull'AI — il quadro dei pollici
 * (E.D., 29 dic 2026; MICRO del 1 gen 2027, `app/ai_feedback.py`).
 *
 * Per meccanismo quanti su e quanti giù, l'andamento per versione (motore,
 * versione del motore, frasario: una versione nuova che fa più giù si vede),
 * gli ultimi commenti. Sopra, l'interruttore del nodo e dei meccanismi, che la
 * carta del nodo dice ai client; sotto, l'esportazione per la task force del
 * frasario e per ARC. Pseudonimi, non anonimi: la pagina mostra il parlante,
 * mai un ORCID. Solo per chi gestisce il nodo (`GET /v1/admin/ai-feedback`).
 */
import { api, escapeHtml, register } from "../console.js";
import { button, head, toast } from "../kit.js";
import { LOCALE, t } from "../i18n.js";

const day = (iso) => (iso ? String(iso).slice(0, 10) : "—");
const share = (x) => (x === null || x === undefined ? "—" : `${Math.round(x * 100)}%`);

async function render(root) {
  const said = await api.get("/admin/ai-feedback");
  const words = Object.fromEntries((said.known_mechanisms || []).map((m) => [m.id, LOCALE === "it" ? m.it : m.en]));
  const name = (id) => `${escapeHtml(words[id] || id)} <span class="k-faint k-mono">${escapeHtml(id)}</span>`;
  root.innerHTML = "";
  head(root, t("aifb.title"), escapeHtml(t("aifb.lead", { n: said.picture.total })));

  // ── l'interruttore ───────────────────────────────────────────────────────
  const sw = document.createElement("section");
  sw.innerHTML = `<h3>${escapeHtml(t("aifb.switch.title"))}</h3>
    <p>${escapeHtml(said.enabled ? t("aifb.switch.on") : t("aifb.switch.off"))}</p>
    <div class="k-tw">${(said.known_mechanisms || []).map((m) => `<label style="display:block">
      <input type="checkbox" data-m="${escapeHtml(m.id)}" ${said.mechanisms.includes(m.id) ? "checked" : ""}> ${name(m.id)}</label>`).join("")}</div>
    <div class="k-acts"></div>`;
  const acts = sw.querySelector(".k-acts");
  acts.appendChild(button(said.enabled ? t("aifb.switch.turnOff") : t("aifb.switch.turnOn"), async () => {
    try { await api.put("/admin/ai-feedback", { enabled: !said.enabled }); toast(t("aifb.saved")); }
    catch (error) { toast(error.message, "bad"); }
    await render(root);
  }, said.enabled ? "warn" : "pri"));
  acts.appendChild(button(t("aifb.switch.save"), async () => {
    const chosen = [...sw.querySelectorAll("[data-m]")].filter((b) => b.checked).map((b) => b.dataset.m);
    try { await api.put("/admin/ai-feedback", { mechanisms: chosen }); toast(t("aifb.saved")); }
    catch (error) { toast(error.message, "bad"); }
    await render(root);
  }));
  root.appendChild(sw);

  // ── per meccanismo ───────────────────────────────────────────────────────
  const per = document.createElement("section");
  per.innerHTML = `<h3>${escapeHtml(t("aifb.mechanisms.title"))}</h3>
    <div class="k-tw"><table class="k-table"><thead><tr>
      <th>${t("aifb.col.mechanism")}</th><th class="num">${t("aifb.col.up")}</th>
      <th class="num">${t("aifb.col.down")}</th><th class="num">${t("aifb.col.share")}</th>
      <th class="num">${t("aifb.col.comments")}</th></tr></thead>
    <tbody>${said.picture.mechanisms.map((r) => `<tr><td>${name(r.mechanism)}</td>
      <td class="num">${r.up}</td><td class="num">${r.down}</td>
      <td class="num">${share(r.up_share)}</td><td class="num">${r.comments}</td></tr>`).join("")}</tbody></table></div>`;
  root.appendChild(per);

  // ── l'andamento per versione ─────────────────────────────────────────────
  const ver = document.createElement("section");
  ver.innerHTML = `<h3>${escapeHtml(t("aifb.versions.title"))}</h3>
    <div class="k-tw"><table class="k-table"><thead><tr>
      <th>${t("aifb.col.mechanism")}</th><th>${t("aifb.col.engine")}</th><th>${t("aifb.col.phrasebook")}</th>
      <th class="num">${t("aifb.col.up")}</th><th class="num">${t("aifb.col.down")}</th>
      <th class="num">${t("aifb.col.share")}</th><th>${t("aifb.col.from")}</th><th>${t("aifb.col.to")}</th></tr></thead>
    <tbody>${said.picture.versions.map((v) => `<tr><td class="k-mono">${escapeHtml(v.mechanism)}</td>
      <td class="k-mono">${escapeHtml(v.engine || "—")}${v.engine_version ? ` ${escapeHtml(v.engine_version)}` : ""}</td>
      <td class="k-mono">${escapeHtml(v.phrasebook_version || "—")}</td>
      <td class="num">${v.up}</td><td class="num">${v.down}</td><td class="num">${share(v.up_share)}</td>
      <td>${day(v.first)}</td><td>${day(v.last)}</td></tr>`).join("")
      || `<tr><td colspan="8" class="k-faint">${escapeHtml(t("aifb.none"))}</td></tr>`}</tbody></table></div>`;
  root.appendChild(ver);

  // ── gli ultimi commenti ──────────────────────────────────────────────────
  const com = document.createElement("section");
  com.innerHTML = `<h3>${escapeHtml(t("aifb.comments.title"))}</h3>
    <div class="k-tw"><table class="k-table"><thead><tr>
      <th>${t("aifb.col.when")}</th><th>${t("aifb.col.mechanism")}</th><th></th>
      <th>${t("aifb.col.comment")}</th><th>${t("aifb.col.engine")}</th></tr></thead>
    <tbody>${said.picture.comments.map((c) => `<tr><td>${day(c.at)}</td>
      <td class="k-mono">${escapeHtml(c.mechanism)}</td><td>${c.verdict === "up" ? "👍" : c.verdict === "down" ? "👎" : "·"}</td>
      <td>${escapeHtml(c.comment)}</td><td class="k-mono">${escapeHtml(c.engine || "—")}</td></tr>`).join("")
      || `<tr><td colspan="5" class="k-faint">${escapeHtml(t("aifb.none"))}</td></tr>`}</tbody></table></div>`;
  root.appendChild(com);

  // ── l'esportazione ───────────────────────────────────────────────────────
  const exp = document.createElement("section");
  exp.innerHTML = `<h3>${escapeHtml(t("aifb.export.title"))}</h3>
    <p class="k-faint">${escapeHtml(t("aifb.export.lead", { n: said.exports }))}</p>
    <div class="k-acts"></div>`;
  const doExport = (purpose) => async () => {
    try {
      await api.download("/admin/ai-feedback/export", "ai-feedback.zip", { purpose, with_audio: true });
      toast(t("aifb.export.done"));
    } catch (error) { toast(error.message, "bad"); }
  };
  exp.querySelector(".k-acts").appendChild(button(t("aifb.export.taskForce"), doExport("phrasebook-task-force"), "pri"));
  exp.querySelector(".k-acts").appendChild(button(t("aifb.export.arc"), doExport("arc")));
  if (said.legacy && said.legacy.path) {
    const old = document.createElement("p");
    old.className = "k-faint";
    old.textContent = t("aifb.legacy", { rows: said.legacy.rows, path: said.legacy.path });
    exp.appendChild(old);
  }
  root.appendChild(exp);
}

register({ id: "ai-feedback", title: () => t("aifb.title"), render });
