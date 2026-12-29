/**
 * MODULE · Risorse — la scorta del nodo (E.D., 23–24 dicembre 2026).
 *
 * Che cosa il nodo tiene in casa delle risorse pubbliche di StratiGraph (i
 * percorsi di training, i vocabolari A e B, il frasario…), di quando, quanto
 * pesa, che cosa in rete è più nuovo — e una riga per ogni cosa che manca, con
 * il PERCHÉ, non solo l'assenza. «Aggiorna» per tutta la scorta o per una voce.
 *
 * Legge `GET /v1/scorta` (pubblica); aggiorna con `POST /v1/admin/scorta/update`
 * (gestori). Il corpo nomina una voce dell'elenco, mai un indirizzo.
 */
import { api, escapeHtml, register } from "../console.js";
import { bytes, button, head, tag, toast } from "../kit.js";
import { t } from "../i18n.js";

/** Where a copy came from, short: the host and the file (the whole address in the tooltip). */
const origin = (from) => {
  if (!from) return "";
  try { const u = new URL(from); return `${u.host} · ${u.pathname.split("/").pop()}`; } catch { return from; }
};
const day = (iso) => (iso ? String(iso).slice(0, 16).replace("T", " ") : "—");

async function update(root, id, btn) {
  if (btn) btn.disabled = true;
  try {
    const got = await api.post("/admin/scorta/update", id ? { id } : {});
    const holes = (got.missing || []).filter((m) => m.code !== "not_built").length;
    toast(holes ? t("resources.updated.holes", { n: holes }) : t("resources.updated"), holes ? "bad" : "");
  } catch (error) {
    toast(error.message, "bad");
  }
  await render(root);
}

async function render(root) {
  const s = await api.get("/scorta");
  root.innerHTML = "";
  const all = button(t("resources.update"), (e) => update(root, null, e.currentTarget), "pri");
  if (s.running) all.disabled = true;
  const copy = s.list_copy || {};
  head(root, t("resources.title"), escapeHtml(t("resources.lead", {
    kind: s.node_kind,
    auto: s.auto ? t("resources.auto.on") : t("resources.auto.off"),
    when: day(s.taken_at),
    list: copy.source === "online" ? t("resources.list.online", { written: copy.written || "—" })
                                   : t("resources.list.image", { written: copy.written || "—" }),
  })), [all]);

  if (s.running) {
    const p = document.createElement("p");
    p.className = "k-lead";
    p.textContent = t("resources.running", { since: day(s.running.since) });
    root.appendChild(p);
  }

  const have = document.createElement("section");
  have.innerHTML = `<h3>${escapeHtml(t("resources.have.title"))} (${(s.items || []).length})</h3>
    <div class="k-tw"><table class="k-table"><thead><tr>
      <th>${t("resources.col.item")}</th><th>${t("resources.col.version")}</th>
      <th class="num">${t("resources.col.size")}</th><th>${t("resources.col.taken")}</th>
      <th>${t("resources.col.newer")}</th><th></th></tr></thead>
    <tbody>${(s.items || []).map((i) => `<tr>
      <td><strong>${escapeHtml(i.id)}</strong> ${i.tier ? tag(t("resources.tier", { tier: i.tier })) : ""}
        <div class="k-faint k-mono" title="${escapeHtml((i.from || "") + (i.sha256 ? "\nsha256 " + i.sha256 : ""))}">${escapeHtml(origin(i.from))}</div></td>
      <td class="k-mono">${escapeHtml(i.version || "—")}</td>
      <td class="num">${bytes(i.bytes)}</td>
      <td>${day(i.taken_at)}${i.checked_at ? `<div class="k-faint">${escapeHtml(t("resources.checked", { when: day(i.checked_at) }))}</div>` : ""}</td>
      <td>${i.newer ? tag(t("resources.newer", { release: i.newer.release || "" }), "warn") : `<span class="k-faint">—</span>`}</td>
      <td class="k-acts" data-item="${escapeHtml(i.kind === "phrasebook" ? "" : i.id)}"></td></tr>`).join("")
      || `<tr><td colspan="6" class="k-faint">${escapeHtml(t("resources.have.none"))}</td></tr>`}</tbody></table></div>`;
  root.appendChild(have);
  have.querySelectorAll("[data-item]").forEach((slot) => {
    if (!slot.dataset.item) return;
    slot.appendChild(button(t("resources.updateOne"), (e) => update(root, slot.dataset.item, e.currentTarget)));
  });

  const miss = document.createElement("section");
  miss.innerHTML = `<h3>${escapeHtml(t("resources.missing.title"))} (${(s.missing || []).length})</h3>
    <ul class="k-list" style="list-style:none;margin:0;padding:0">${(s.missing || []).map((m) => `<li class="k-li"><div>
      ${tag(m.code, m.code === "not_built" ? "och" : "warn")} <strong>${escapeHtml(m.id)}</strong> — ${escapeHtml(m.why || "")}
      ${m.keeps ? `<div class="k-faint">${escapeHtml(t("resources.keeps", { what: m.keeps }))}</div>` : ""}</div></li>`).join("")
      || `<li class="k-li k-faint">${escapeHtml(t("resources.missing.none"))}</li>`}</ul>`;
  root.appendChild(miss);

  const never = document.createElement("section");
  never.innerHTML = `<h3>${escapeHtml(t("resources.never.title"))}</h3>
    <ul class="k-list" style="list-style:none;margin:0;padding:0">${(s.excluded || []).map((e) => `<li class="k-li"><div><strong>${escapeHtml(e.id)}</strong> <span class="k-faint">${escapeHtml(e.why)}</span></div></li>`).join("")}
    ${(s.elsewhere || []).map((e) => `<li class="k-li"><div><strong>${escapeHtml(e.id)}</strong> <span class="k-faint">${escapeHtml(t("resources.elsewhere"))}: ${escapeHtml(e.why)}</span></div></li>`).join("")}</ul>`;
  root.appendChild(never);

  if (s.space) {
    const p = document.createElement("p");
    p.className = "k-faint";
    p.textContent = t("resources.space", { free: bytes(s.space.free), reserve: bytes(s.space.reserve) });
    root.appendChild(p);
  }

  // LA CLASSE DEL NODO (29 dic 2026): sta in «Salute del nodo», non qui —
  // una pagina sola per «come sta questa macchina»; da qui un rimando
  const machine = document.createElement("p");
  machine.className = "k-faint";
  machine.innerHTML = `<a href="#health">${escapeHtml(t("resources.machine"))}</a>`;
  root.appendChild(machine);
}

register({ id: "resources", title: () => t("resources.title"), render });
