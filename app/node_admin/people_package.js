/**
 * PIECES · the people package by hand, and the trust list (E.D., 30 October
 * 2026; the rules are in `app/transfer.py`).
 *
 * This was the panel «Trasferimenti» until 28 December 2026. It spoke as if the
 * node were the field one, and beside «Sincronizzazione» it was a second place
 * to pair two nodes: E.D. could not tell how a node is added. Now there is one
 * place — «Sincronizzazione» — and these gestures live under its «gestures by
 * hand» (`sincronizzazione.js`, `byHand`); the old address `#transfers` lands
 * there. Nothing here registers a panel.
 *
 * What stays the same: passwords never travel; a package is accepted only from
 * a trusted node; profiles travel as proposals, confirmed here one by one.
 */
import { api, confirmNamed, escapeHtml, fieldPasswords } from "./console.js";
import { PROFILE_WORD, button, profileChip, tag, toast } from "./kit.js";
import { t } from "./i18n.js";

/** The trust list: who is on it, with the gesture to take a node off it.
 *  `again()` redraws the page that holds it. */
export function trustList(trusted, again) {
  const box = document.createElement("div");
  const names = Object.keys(trusted || {});
  box.innerHTML = `<div class="k-list">${names.map((n) => `<div class="k-li"><div><b>${escapeHtml(n)}</b>
      <small>${escapeHtml(trusted[n].fingerprint)} · ${escapeHtml(String(trusted[n].added_at || "").slice(0, 10))}</small></div><span data-n="${escapeHtml(n)}"></span></div>`).join("")
      || `<div class="k-li"><span class="k-faint">${escapeHtml(t("transfers.trusted.none"))}</span></div>`}</div>`;
  box.querySelectorAll("[data-n]").forEach((slot) => slot.appendChild(button(t("transfers.trusted.remove"), async () => {
    if (!confirmNamed(t("transfers.trusted.remove.confirm"), slot.dataset.n)) return;
    try { await api.del(`/admin/trusted-nodes/${encodeURIComponent(slot.dataset.n)}`); toast(t("transfers.trusted.removed")); }
    catch (error) { toast(error.message, "bad"); }
    await again();
  }, "warn")));
  return box;
}

/** The package of the people, made here and brought in here: for a pair made
 *  without a ticket (with a ticket the people travel inside it). */
export function peoplePackage(me, rooms, again) {
  const box = document.createElement("div");
  const active = rooms.filter((r) => !r.implicit && !r.archived_at);
  box.innerHTML = `<h4>${escapeHtml(t("transfers.make.title"))}</h4>
    <p class="k-faint">${escapeHtml(t("transfers.make.why"))}</p>
    <div class="k-list">${active.map((r) => `<label class="k-li"><span><b>${escapeHtml(r.title || r.room_id)}</b><small>${escapeHtml(r.room_id)}</small></span>
      <input type="checkbox" data-pkroom value="${escapeHtml(r.room_id)}"></label>`).join("") || `<div class="k-li"><span class="k-faint">—</span></div>`}</div>
    <div class="k-form" data-make style="margin-top:8px"><input id="k-x-more" placeholder="${escapeHtml(t("transfers.make.others"))}"></div>
    <h4>${escapeHtml(t("transfers.receive.title"))}</h4>
    <p class="k-faint">${escapeHtml(t("transfers.receive.why"))}</p>
    <div class="k-form"><input type="file" id="k-r-file" accept="application/json,.json"></div><div id="k-r-out"></div>`;
  box.querySelector("[data-make]").appendChild(button(t("transfers.make.button"), async () => {
    const chosen = [...box.querySelectorAll("[data-pkroom]:checked")].map((c) => c.value);
    const more = box.querySelector("#k-x-more").value.split(",").map((s) => s.trim()).filter(Boolean);
    if (!chosen.length && !more.length) { toast(t("transfers.make.empty"), "bad"); return; }
    try {
      const pkg = await api.post("/admin/people-transfer/export", { rooms: chosen, people: more });
      const blob = new Blob([JSON.stringify(pkg, null, 1)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `persone-${me.node.replace(/[^a-z0-9.-]+/gi, "_")}-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a); a.click(); a.remove();
      toast(t("transfers.make.done", { n: pkg.people.length }));
    } catch (error) { toast(error.message, "bad"); }
  }, "pri"));
  box.querySelector("#k-r-file").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    let pkg;
    try { pkg = JSON.parse(await file.text()); } catch { toast(t("transfers.receive.notJson"), "bad"); return; }
    await preview(box.querySelector("#k-r-out"), pkg);
  });
  return box;
}

async function preview(out, pkg) {
  let view;
  try { view = await api.post("/admin/people-transfer/preview", pkg); }
  catch (error) { out.innerHTML = `<p class="k-note bad">${escapeHtml(error.message)}</p>`; return; }
  out.innerHTML = `
    <p class="k-note ${view.trusted ? "" : "bad"}">${escapeHtml(view.trusted
      ? t("transfers.receive.from", { sender: view.sender, fingerprint: view.fingerprint, when: String(view.made_at || "").slice(0, 16).replace("T", " "), by: view.made_by || "—" })
      : view.why)}</p>
    <div class="k-tw"><table class="k-table"><thead><tr><th>${t("transfers.col.bring")}</th><th>${t("transfers.col.person")}</th>
      <th>${t("transfers.col.here")}</th><th>${t("transfers.col.proposed")}</th><th>${t("transfers.col.accept")}</th><th>ORCID</th></tr></thead>
    <tbody>${view.people.map((p) => `<tr>
      <td><input type="checkbox" data-inc="${escapeHtml(p.orcid)}" ${p.refused ? "disabled" : "checked"}></td>
      <td class="k-title"><b>${escapeHtml(p.name || "—")}${p.test ? " " + tag(t("transfers.tag.test"), "och") : ""}</b><small>${escapeHtml(p.orcid)}</small>${p.refused ? `<small> · ${escapeHtml(p.refused)}</small>` : ""}</td>
      <td>${p.current ? profileChip(p.current) : tag(t("transfers.tag.new"), "info")}</td>
      <td>${profileChip(p.proposed)}</td>
      <td>${(p.current || "user") !== p.proposed ? `<input type="checkbox" data-acc="${escapeHtml(p.orcid)}" aria-label="${escapeHtml(t("transfers.accept") + (PROFILE_WORD()[p.proposed] || p.proposed))}">` : '<span class="k-faint">—</span>'}</td>
      <td>${p.verified ? tag(t("transfers.tag.verified"), "ok") : tag(t("transfers.tag.toVerify"), "warn")}</td></tr>`).join("")}</tbody></table></div>
    ${view.groups.length ? `<p class="k-faint">${escapeHtml(t("transfers.teams") + view.groups.map((g) => `${g.name || g.id}${g.here ? t("transfers.teams.here") : ""}`).join(", "))}</p>` : ""}
    <div data-slot></div>`;
  if (!view.trusted) return;
  out.querySelector("[data-slot]").appendChild(button(t("transfers.bringIn"), async () => {
    const include = [...out.querySelectorAll("[data-inc]:checked")].map((c) => c.dataset.inc);
    const accept = [...out.querySelectorAll("[data-acc]:checked")].map((c) => c.dataset.acc);
    try {
      const done = await api.post("/admin/people-transfer/import", { package: pkg, include, accept_profiles: accept });
      out.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t("transfers.done.title"))}</span>
        <span>${escapeHtml(t("transfers.done.counts", { added: done.added.length, updated: done.updated.length, profiles: done.profiles_applied.length, groups: done.groups_created.length }))}</span>
        ${done.to_verify.length ? `<span>${escapeHtml(t("transfers.done.toVerify") + done.to_verify.join(", "))}</span>` : ""}
        ${done.notes.map((n) => `<span class="k-faint">${escapeHtml(n)}</span>`).join("")}</div>
        ${await fieldPasswords()
          // Su un nodo istituzionale le persone che tornano dal campo accedono
          // con ORCID: mandarle a dare una password di campo sarebbe mandarle a
          // una porta che questo nodo non apre (19 dic 2026).
          ? `<p class="k-note">${escapeHtml(t("transfers.done.passwords"))}</p>` : ""}`;
    } catch (error) { toast(error.message, "bad"); }
  }, "pri"));
}

