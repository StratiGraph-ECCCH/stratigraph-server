/**
 * MODULE · Sincronizzazione — the pair of nodes, in the console (E.D., 25 and
 * 27 December 2026; MICRO «il pannello della sincronizzazione», 28 Dec).
 *
 * Until today twinning two nodes and choosing the policies was done by hand
 * with curl. This panel puts those gestures here, in the order somebody meets
 * them:
 *
 *   1 · twinning — the ticket (issued on the institutional node, imported on the
 *       field node, the fingerprint read aloud, the receipt that closes the
 *       round); the four gestures by hand stay reachable for whoever repairs,
 *       and a pair half-done is SHOWN half-done;
 *   2 · the policies — automatic or not, how often, which rooms, the window at
 *       the field's hour, what happens outside it; and «send now» per room with
 *       the plan shown first;
 *   3 · the state — per room, safe at the other node, only here, in transit,
 *       nowhere, and what the institutional node keeps for this field. READ NOW
 *       from the plan, never from a register: there is one place where the
 *       truth is written and this panel does not make a second one;
 *   4 · a peer whose name does not resolve — said by name, with what the
 *       resolver answered and the numeric address as the way out (the knock);
 *   5 · the people of the pair — verified, not verified, reconciled.
 *
 * It only calls routes that exist (`app/main.py`): it lights them, it does not
 * rewrite them. The people package travels inside the ticket; by hand it stays
 * in «Trasferimenti».
 */
import { api, escapeHtml, nodeFacts, register } from "../console.js";
import { bytes, button, head, tag, toast } from "../kit.js";
import { t } from "../i18n.js";

const day = (iso) => (iso ? String(iso).slice(0, 16).replace("T", " ") : "—");
const browserZone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { return ""; } };
const n = (list) => (Array.isArray(list) ? list.length : 0);

/** The fingerprint, big: what two people compare aloud or by eye. */
const big = (text) => `<div class="k-mono" style="font-size:1.45em;letter-spacing:.06em;line-height:1.5;margin:6px 0;overflow-wrap:anywhere"><b>${escapeHtml(text || "—")}</b></div>`;

/** Twelve pairs, the way the ticket's answer says them (`fingerprint_spoken`). */
const spoken = (fp) => String(fp || "").replace(/[^0-9a-f]/gi, "").toLowerCase().match(/.{1,2}/g)?.join(" ") || "";

function download(obj, name) {
  const blob = new Blob([JSON.stringify(obj, null, 1)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
}

async function readJson(input) {
  const file = input.files && input.files[0];
  if (!file) return null;
  try { return JSON.parse(await file.text()); } catch { toast(t("sync.file.notJson"), "bad"); return null; }
}

const safe = (s) => String(s || "").replace(/[^a-z0-9.-]+/gi, "_");

/** A «why» from the plan, the delivery, the knock: when it is a name that does
 *  not resolve (point 4), it becomes a card that says so, not a grey line. */
function whyHtml(why) {
  if (!why) return "";
  if (/does not resolve/.test(why)) {
    return `<div class="k-card" style="border-left:3px solid var(--sg-warn,#c80)"><span class="k-k">${escapeHtml(t("sync.name.title"))}</span><span>${escapeHtml(why)}</span></div>`;
  }
  return `<p class="k-note bad">${escapeHtml(why)}</p>`;
}

// ═════════════════════════════════════════════════════════════════════════════
// 1 · TWINNING
// ═════════════════════════════════════════════════════════════════════════════

/** Every name this node knows on any of the four lists, with what it has and
 *  what it lacks — so a pair half-done reads half-done. */
function pairs(trusted, peers, twin) {
  const rows = new Map();
  const row = (name) => {
    if (!rows.has(name)) rows.set(name, { name, trusted: false, address: "", ca: false, ticket: null, field: null });
    return rows.get(name);
  };
  for (const name of Object.keys(trusted || {})) row(name).trusted = true;
  for (const p of peers || []) { const r = row(p.name); r.address = p.address; r.ca = p.ca_declared; r.trusted = r.trusted || p.trusted; r.ticket = p.twinning; }
  for (const i of twin.institutional || []) { const r = row(i.peer); r.ticket = r.ticket || i; }
  for (const f of twin.fields || []) row(f.signs_as || f.field).field = f;
  return [...rows.values()].sort((a, b) => a.name.localeCompare(b.name));
}

/** The pair's state in one tag and one sentence. */
function pairState(p) {
  if (p.field) {
    const s = p.field.state;
    if (s === "seen") return [tag(t("sync.pair.fieldSeen"), "ok"), t("sync.pair.fieldSeen.why")];
    if (s === "expected") return [tag(t("sync.pair.half"), "warn"), t("sync.pair.noReceipt")];
    if (s === "expired") return [tag(t("sync.pair.expired"), "warn"), p.field.why || ""];
    if (s === "ended") return [tag(t("sync.pair.ended"), "och"), p.field.why || ""];
  }
  if (p.ticket && p.ticket.ended) return [tag(t("sync.pair.ended"), "och"), p.ticket.why || ""];
  if (p.trusted && p.address) return [tag(t("sync.pair.complete"), "ok"), p.ticket ? t("sync.pair.byTicket", { ends: p.ticket.campaign_ends || "—" }) : t("sync.pair.byHand")];
  if (p.trusted) return [tag(t("sync.pair.half"), "warn"), t("sync.pair.noAddress")];
  if (p.address) return [tag(t("sync.pair.half"), "warn"), t("sync.pair.noTrust")];
  return [tag(t("sync.pair.half"), "warn"), ""];
}

/** The knock's answer, said: reached, or why not — and for a name that does
 *  not resolve, which name, what the resolver said, and the way out. */
function knockHtml(k) {
  const res = k.resolution;
  let out = k.reached
    ? `<p class="k-note">${tag(t("sync.knock.reached"), "ok")} ${escapeHtml(t("sync.knock.reached.why", { address: k.address, seconds: k.seconds }))}</p>`
    : "";
  if (res && !res.ok) {
    out += `<div class="k-card" style="border-left:3px solid var(--sg-warn,#c80)">
      <span class="k-k">${escapeHtml(t("sync.name.title"))}</span>
      <span>${escapeHtml(t("sync.name.which", { host: res.host }))}</span>
      <span>${escapeHtml(t("sync.name.said"))}<b class="k-mono">${escapeHtml(res.error)}</b></span>
      <span>${escapeHtml(t("sync.name.numeric"))}</span>
      <span class="k-faint">${escapeHtml(k.hint)}</span></div>`;
  } else if (res && res.ok && !k.reached) {
    out += `<p class="k-faint">${escapeHtml(t(res.numeric ? "sync.name.isNumeric" : "sync.name.resolved", { host: res.host, addresses: (res.addresses || []).join(", ") }))}</p>`;
  }
  // the name's card already says it all; otherwise the sentence of the peer
  if (!k.reached && !(res && !res.ok)) out += whyHtml(k.why || t("sync.knock.nothing"));
  return out;
}

async function knock(name, out) {
  out.innerHTML = `<p class="k-faint">${escapeHtml(t("sync.knock.going", { name }))}</p>`;
  try { out.innerHTML = knockHtml(await api.post(`/admin/peers/${encodeURIComponent(name)}/knock`, {})); }
  catch (error) { out.innerHTML = whyHtml(error.message); }
}

function twinSection(root, ctx) {
  const { me, trusted, peers, twin, active, institutional } = ctx;
  const sec = document.createElement("section");
  sec.innerHTML = `<h2>${escapeHtml(t("sync.twin.title"))}</h2><p class="k-faint">${escapeHtml(t("sync.twin.lead"))}</p>`;

  // ── the pairs, each with its state and the knock ──
  const list = pairs(trusted, peers, twin);
  const table = document.createElement("div");
  table.innerHTML = `<h3>${escapeHtml(t("sync.pairs.title"))}</h3>
    <div class="k-list">${list.map((p, i) => {
      const [chip, why] = pairState(p);
      return `<div class="k-li" style="flex-wrap:wrap"><div><b>${escapeHtml(p.name)}</b> ${chip}
        <small style="display:block">${escapeHtml(t("sync.pairs.row", {
          trust: p.trusted ? "✓" : "✗", address: p.address || "—", ca: p.ca ? "✓" : "—",
        }))}</small><small style="display:block">${escapeHtml(why)}</small></div><span data-knock="${i}"></span>
        <div data-kout="${i}" style="flex-basis:100%"></div></div>`;
    }).join("") || `<div class="k-li"><span class="k-faint">${escapeHtml(t("sync.pairs.none"))}</span></div>`}</div>`;
  list.forEach((p, i) => {
    if (!p.address) return;
    const out = table.querySelector(`[data-kout="${i}"]`);
    table.querySelector(`[data-knock="${i}"]`).appendChild(button(t("sync.knock"), () => knock(p.name, out)));
  });

  const issue = issueCard(root, ctx);
  const accept = acceptCard(root, ctx);
  // the side this node usually is goes first; both are always there, because
  // a node can be either side
  // the other side folded, never hidden: a node can be either side
  const fold = (card, label) => { const d = document.createElement("details"); d.innerHTML = `<summary class="k-faint">${escapeHtml(label)}</summary>`; d.appendChild(card); return d; };
  if (institutional) { sec.append(issue, fold(accept, t("sync.accept.title"))); } else { sec.append(accept, fold(issue, t("sync.issue.title"))); }
  sec.appendChild(table);
  sec.appendChild(byHand(root, ctx));
  root.appendChild(sec);
}

/** «All the people of the node» (E.D., 27 Dec 2026): every person the node
 *  knows, except an iD corrected to another one — that record is an alias, and
 *  the right iD is on the list by itself. Filled into the ticket's `people`,
 *  the same list of iDs the route always took: no second way to say it. */
const everybody = (people) => (people && Array.isArray(people.people) ? people.people : [])
  .filter((p) => p.orcid && p.verification !== "corrected").map((p) => p.orcid);

/** The institutional side: issue a ticket, take a receipt back. */
function issueCard(root, { twin, active, people }) {
  const card = document.createElement("div");
  card.innerHTML = `<h3>${escapeHtml(t("sync.issue.title"))}</h3>
    <p class="k-faint">${escapeHtml(t("sync.issue.why"))}</p>
    <div class="k-form"><input id="k-s-field" placeholder="${escapeHtml(t("sync.issue.field"))}">
      <input id="k-s-url" placeholder="${escapeHtml(t("sync.issue.url"))}" size="34">
      <label>${escapeHtml(t("sync.issue.ends"))} <input id="k-s-ends" type="date"></label></div>
    <div class="k-list" style="margin-top:6px">${active.map((r) => `<label class="k-li"><span><b>${escapeHtml(r.title || r.room_id)}</b><small>${escapeHtml(r.room_id)}</small></span>
      <input type="checkbox" data-room value="${escapeHtml(r.room_id)}"></label>`).join("") || `<div class="k-li"><span class="k-faint">—</span></div>`}</div>
    <div class="k-form" style="margin-top:6px"><label><input type="checkbox" id="k-s-all" ${people ? "" : "disabled"}> ${escapeHtml(t("sync.issue.all"))}</label></div>
    <p class="k-faint" data-allsum>${escapeHtml(t("sync.issue.roomsPeople"))}</p>
    <div class="k-form" style="margin-top:6px"><label><input type="checkbox" id="k-s-auto"> ${escapeHtml(t("sync.issue.auto"))}</label>
      <label>${escapeHtml(t("sync.policy.every"))} <input id="k-s-every" type="number" min="30" value="300" style="width:6em"></label></div>
    <div data-slot></div><div data-out></div>
    <h3 style="margin-top:14px">${escapeHtml(t("sync.fields.title"))}</h3>
    <div class="k-list">${(twin.fields || []).map((f) => `<div class="k-li"><div><b>${escapeHtml(f.field)}</b> ${tag(t(`sync.state.${f.state}`) || f.state, f.state === "seen" ? "ok" : f.state === "expected" ? "warn" : "och")}
      <small>${escapeHtml(t("sync.fields.row", { rooms: (f.rooms || []).join(", "), expires: day(f.expires_at), ends: f.campaign_ends || "—", signs: f.signs_as || "—" }))}</small>
      ${f.why ? `<small>${escapeHtml(f.why)}</small>` : ""}</div></div>`).join("") || `<div class="k-li"><span class="k-faint">${escapeHtml(t("sync.fields.none"))}</span></div>`}</div>
    <div class="k-form" style="margin-top:6px"><label>${escapeHtml(t("sync.receipt.load"))} <input type="file" id="k-s-receipt" accept=".emtwin-receipt,application/json,.json"></label></div>
    <div data-receipt></div>`;
  const all = card.querySelector("#k-s-all");
  const sum = card.querySelector("[data-allsum]");
  // the count BEFORE issuing: whoever issues sees what they are handing over
  all.addEventListener("change", () => {
    sum.textContent = all.checked ? t("sync.issue.allCount", { people: everybody(people).length }) : t("sync.issue.roomsPeople");
  });
  card.querySelector("[data-slot]").appendChild(button(t("sync.issue.button"), async () => {
    const field = card.querySelector("#k-s-field").value.trim();
    const rooms = [...card.querySelectorAll("[data-room]:checked")].map((c) => c.value);
    if (!field || !rooms.length) { toast(t("sync.issue.empty"), "bad"); return; }
    const body = { field, rooms, url: card.querySelector("#k-s-url").value.trim(),
      policies: { enabled: card.querySelector("#k-s-auto").checked, every: Number(card.querySelector("#k-s-every").value) || 300 } };
    const ends = card.querySelector("#k-s-ends").value;
    if (ends) body.campaign_ends = ends;
    if (all.checked) body.people = everybody(people);
    const out = card.querySelector("[data-out]");
    try {
      const got = await api.post("/admin/twinning/ticket", body);
      const name = `biglietto-${safe(field)}-${new Date().toISOString().slice(0, 10)}.emtwin`;
      download(got.ticket, name);
      out.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t("sync.issue.done", { field: got.field }))}</span>
        <span>${escapeHtml(t("sync.issue.read"))}</span>${big(got.fingerprint_spoken)}
        <span>${escapeHtml(t("sync.issue.file", { name, expires: day(got.expires_at), ends: got.campaign_ends, people: got.people, rooms: got.rooms.join(", ") }))}</span>
        <span class="k-faint">${escapeHtml(t("sync.issue.next"))}</span><div data-again></div></div>`;
      out.querySelector("[data-again]").appendChild(button(t("sync.issue.again"), () => download(got.ticket, name)));
    } catch (error) { out.innerHTML = whyHtml(error.message); }
  }, "pri"));
  card.querySelector("#k-s-receipt").addEventListener("change", async (e) => {
    const receipt = await readJson(e.target);
    if (!receipt) return;
    const out = card.querySelector("[data-receipt]");
    try {
      const got = await api.post("/admin/twinning/receipt", { receipt });
      out.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t(got.already ? "sync.receipt.already" : "sync.receipt.done", { field: got.field, signs: got.signs_as || "—" }))}</span>
        <span>${escapeHtml(t("sync.receipt.compare"))}</span>${big(got.field_fingerprint_spoken)}</div>`;
      toast(t("sync.receipt.toast"));
    } catch (error) { out.innerHTML = whyHtml(error.message); }
  });
  return card;
}

/** The field side: import the ticket, the fingerprint typed as heard. */
function acceptCard(root, { me }) {
  const card = document.createElement("div");
  card.innerHTML = `<h3>${escapeHtml(t("sync.accept.title"))}</h3>
    <p class="k-faint">${escapeHtml(t("sync.accept.why"))}</p>
    <div class="k-form"><input type="file" id="k-s-ticket" accept=".emtwin,application/json,.json"></div><div data-out></div>`;
  card.querySelector("#k-s-ticket").addEventListener("change", async (e) => {
    const ticket = await readJson(e.target);
    if (!ticket) return;
    const out = card.querySelector("[data-out]");
    if (ticket.format !== "em-twinning-ticket") { out.innerHTML = whyHtml(t("sync.accept.notTicket")); return; }
    const people = n(ticket.people && ticket.people.people);
    out.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t("sync.accept.from", { from: ticket.from }))}</span>
      <span>${escapeHtml(t("sync.accept.says", { rooms: (ticket.rooms || []).join(", "), people, expires: day(ticket.expires_at), ends: ticket.campaign_ends || "—", url: ticket.url || "—" }))}</span>
      <span>${escapeHtml(t("sync.accept.type"))}</span>
      <input id="k-s-fp" class="k-mono" style="font-size:1.3em;width:100%" placeholder="${escapeHtml(t("sync.accept.fp"))}" autocomplete="off">
      <label>${escapeHtml(t("sync.accept.name"))} <input id="k-s-name" value="${escapeHtml(ticket.from || "")}"></label>
      <div data-slot></div></div><div data-done></div>`;
    out.querySelector("[data-slot]").appendChild(button(t("sync.accept.button"), async () => {
      const done = out.querySelector("[data-done]");
      try {
        const got = await api.post("/admin/twinning/accept", { ticket, fingerprint: out.querySelector("#k-s-fp").value.trim(), name: out.querySelector("#k-s-name").value.trim() });
        const name = `ricevuta-${safe(me.node)}-${new Date().toISOString().slice(0, 10)}.emtwin-receipt`;
        download(got.receipt, name);
        done.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t("sync.accept.done", { peer: got.peer }))}</span>
          <span>${escapeHtml(t("sync.accept.counts", { rooms: got.rooms.join(", "), added: n(got.people.added), updated: n(got.people.updated), ends: got.campaign_ends, auto: got.policy.enabled ? t("sync.on") : t("sync.off") }))}</span>
          <span>${escapeHtml(t("sync.accept.receipt", { name }))}</span>
          <span>${escapeHtml(t("sync.accept.readBack"))}</span>${big(got.receipt_fingerprint)}
          ${(got.notes || []).map((x) => `<span class="k-faint">${escapeHtml(x)}</span>`).join("")}<div data-again></div></div>`;
        done.querySelector("[data-again]").appendChild(button(t("sync.accept.again"), () => download(got.receipt, name)));
      } catch (error) { done.innerHTML = whyHtml(error.message); }
    }, "pri"));
  });
  return card;
}

/** The four gestures of before, for whoever repairs: trust, address, knock —
 *  and the people package, which by hand lives in «Trasferimenti». */
function byHand(root, { me, trusted }) {
  const box = document.createElement("details");
  box.style.marginTop = "14px";
  const names = Object.keys(trusted || {});
  box.innerHTML = `<summary><b>${escapeHtml(t("sync.hand.title"))}</b> <span class="k-faint">${escapeHtml(t("sync.hand.why"))}</span></summary>
    <h4>1 · ${escapeHtml(t("sync.hand.self"))}</h4>
    <div class="k-card"><span class="k-k">${escapeHtml(me.node)}</span>${big(spoken(me.fingerprint))}
      <span class="k-mono k-faint" style="overflow-wrap:anywhere">${escapeHtml(me.public_key)}</span><div data-copy></div></div>
    <h4>2 · ${escapeHtml(t("sync.hand.trust"))}</h4>
    <div class="k-form"><input id="k-h-name" placeholder="${escapeHtml(t("sync.hand.name"))}"><input id="k-h-key" size="50" placeholder="${escapeHtml(t("sync.hand.key"))}"><span data-trust></span></div>
    <div data-trust-out></div>
    <h4>3 · ${escapeHtml(t("sync.hand.address"))}</h4>
    <div class="k-form"><select id="k-h-peer">${names.map((x) => `<option>${escapeHtml(x)}</option>`).join("")}</select>
      <input id="k-h-url" size="34" placeholder="https://pi-isn.local:8443/em"></div>
    <textarea id="k-h-ca" rows="3" style="width:100%" class="k-mono" placeholder="${escapeHtml(t("sync.hand.ca"))}"></textarea>
    <div data-address></div>
    <h4>4 · ${escapeHtml(t("sync.hand.knock"))}</h4>
    <div data-knock></div><div data-knock-out></div>
    <h4>5 · ${escapeHtml(t("sync.hand.people"))}</h4><p class="k-faint">${escapeHtml(t("sync.hand.people.why"))}</p>`;
  box.querySelector("[data-copy]").appendChild(button(t("transfers.self.copy"), async () => {
    try { await navigator.clipboard.writeText(me.public_key); toast(t("transfers.self.copied")); }
    catch { toast(t("transfers.self.copyByHand"), "bad"); }
  }));
  box.querySelector("[data-trust]").appendChild(button(t("sync.hand.trust.button"), async () => {
    const name = box.querySelector("#k-h-name").value.trim();
    const key = box.querySelector("#k-h-key").value.trim();
    if (!name || !key) return;
    const out = box.querySelector("[data-trust-out]");
    try {
      const entry = await api.put(`/admin/trusted-nodes/${encodeURIComponent(name)}`, { public_key: key });
      out.innerHTML = `<div class="k-card"><span>${escapeHtml(t("sync.hand.trust.compare", { name }))}</span>${big(spoken(entry.fingerprint))}</div>`;
      const sel = box.querySelector("#k-h-peer");
      if (![...sel.options].some((o) => o.value === name)) sel.insertAdjacentHTML("beforeend", `<option>${escapeHtml(name)}</option>`);
      sel.value = name;
    } catch (error) { out.innerHTML = whyHtml(error.message); }
  }, "pri"));
  box.querySelector("[data-address]").appendChild(button(t("sync.hand.address.button"), async () => {
    const name = box.querySelector("#k-h-peer").value;
    const address = box.querySelector("#k-h-url").value.trim();
    if (!name || !address) return;
    try {
      await api.put(`/admin/peers/${encodeURIComponent(name)}`, { address, ca: box.querySelector("#k-h-ca").value });
      toast(t("sync.hand.address.done", { name }));
      await knock(name, box.querySelector("[data-knock-out]"));
    } catch (error) { box.querySelector("[data-knock-out]").innerHTML = whyHtml(error.message); }
  }, "pri"));
  box.querySelector("[data-knock]").appendChild(button(t("sync.knock"), () => {
    const name = box.querySelector("#k-h-peer").value;
    if (name) knock(name, box.querySelector("[data-knock-out]"));
  }));
  return box;
}

// ═════════════════════════════════════════════════════════════════════════════
// 2 · THE POLICIES
// ═════════════════════════════════════════════════════════════════════════════

function policySummary(auto) {
  const w = auto.window;
  const parts = [`<span>${escapeHtml(t("sync.policy.now", {
    state: auto.enabled ? t("sync.on") : t("sync.off"), peer: auto.peer || "—", every: auto.every,
    rooms: (auto.rooms || []).join(", ") || "—" }))}</span>`];
  if (w) {
    parts.push(`<span>${escapeHtml(t("sync.policy.window", { from: w.from || "", to: w.to, tz: w.tz || "—", outside: t(`sync.outside.${w.outside}`) }))}</span>`);
    if (!w.on && w.why) parts.push(`<span class="k-note bad">${escapeHtml(w.why)}</span>`);
  }
  if (auto.enabled && auto.next_round) {
    parts.push(`<span>${escapeHtml(t("sync.policy.next", { at: day(auto.next_round.at_field || auto.next_round.at), does: t(`sync.does.${auto.next_round.does}`) }))}</span>`);
    if (auto.next_in_window && auto.next_round.does !== "all") parts.push(`<span class="k-faint">${escapeHtml(t("sync.policy.nextIn", { at: day(auto.next_in_window.at_field || auto.next_in_window.at) }))}</span>`);
  }
  if (auto.enabled && !auto.loop_running) parts.push(`<span class="k-note bad">${escapeHtml(t("sync.policy.noLoop"))}</span>`);
  if (auto.set_at) parts.push(`<span class="k-faint">${escapeHtml(t("sync.policy.set", { by: auto.set_by || "—", at: day(auto.set_at) }))}</span>`);
  return `<div class="k-card">${parts.join("")}</div>`;
}

function policySection(root, { auto, peers, active, twin }) {
  const w = auto.window || {};
  // the rooms to choose from: those on this node, and those the policy or a
  // ticket already names — a field node's rooms arrive with the first pull, and
  // a list without them would save a policy that sends nothing (measured in the
  // lab run of 27 Dec 2026)
  const here = new Set(active.map((r) => r.room_id));
  const named = [...new Set([...(auto.rooms || []), ...(twin.institutional || []).flatMap((i) => i.rooms || [])])].filter((id) => !here.has(id));
  const choices = [...active, ...named.map((id) => ({ room_id: id, title: id, notHere: true }))];
  const sec = document.createElement("section");
  const reachable = (peers || []).filter((p) => p.address);
  sec.innerHTML = `<h2 style="margin-top:22px">${escapeHtml(t("sync.policy.title"))}</h2>
    <p class="k-faint">${escapeHtml(t("sync.policy.lead"))}</p><div data-summary>${policySummary(auto)}</div>
    <div class="k-form" style="margin-top:8px"><label><input type="checkbox" id="k-p-on" ${auto.enabled ? "checked" : ""}> ${escapeHtml(t("sync.policy.enabled"))}</label>
      <label>${escapeHtml(t("sync.policy.peer"))} <select id="k-p-peer">${reachable.map((p) => `<option ${p.name === auto.peer ? "selected" : ""}>${escapeHtml(p.name)}</option>`).join("")}</select></label>
      <label>${escapeHtml(t("sync.policy.every"))} <input id="k-p-every" type="number" min="30" value="${Number(auto.every) || 300}" style="width:6em"></label></div>
    <div class="k-list" style="margin-top:6px">${choices.map((r) => `<label class="k-li"><span><b>${escapeHtml(r.title || r.room_id)}</b><small>${escapeHtml(r.room_id)}${r.notHere ? " · " + escapeHtml(t("sync.policy.notHere")) : ""}</small></span>
      <input type="checkbox" data-proom value="${escapeHtml(r.room_id)}" ${(auto.rooms || []).includes(r.room_id) ? "checked" : ""}></label>`).join("") || `<div class="k-li"><span class="k-faint">—</span></div>`}</div>
    <h4>${escapeHtml(t("sync.policy.windowTitle"))}</h4><p class="k-faint">${escapeHtml(t("sync.policy.windowWhy"))}</p>
    <div class="k-form"><label>${escapeHtml(t("sync.policy.from"))} <input id="k-p-from" type="time" value="${escapeHtml(w.from || "")}"></label>
      <label>${escapeHtml(t("sync.policy.to"))} <input id="k-p-to" type="time" value="${escapeHtml(w.to || "")}"></label>
      <label>${escapeHtml(t("sync.policy.tz"))} <input id="k-p-tz" value="${escapeHtml(w.tz || "")}" placeholder="${escapeHtml(browserZone() || "Europe/Rome")}"></label>
      <span data-zone></span>
      <label>${escapeHtml(t("sync.policy.outside"))} <select id="k-p-outside">
        <option value="nothing" ${w.outside !== "graph" ? "selected" : ""}>${escapeHtml(t("sync.outside.nothing"))}</option>
        <option value="graph" ${w.outside === "graph" ? "selected" : ""}>${escapeHtml(t("sync.outside.graph"))}</option></select></label></div>
    <div data-save style="margin-top:8px"></div>`;
  sec.querySelector("[data-zone]").appendChild(button(t("sync.policy.useZone"), () => { sec.querySelector("#k-p-tz").value = browserZone(); }));
  sec.querySelector("[data-save]").appendChild(button(t("sync.policy.save"), async () => {
    const from = sec.querySelector("#k-p-from").value;
    const to = sec.querySelector("#k-p-to").value;
    const body = { enabled: sec.querySelector("#k-p-on").checked, peer: sec.querySelector("#k-p-peer").value || "",
      every: Number(sec.querySelector("#k-p-every").value) || 300,
      rooms: [...sec.querySelectorAll("[data-proom]:checked")].map((c) => c.value),
      window: from && to ? { from, to, tz: sec.querySelector("#k-p-tz").value.trim(), outside: sec.querySelector("#k-p-outside").value } : {} };
    try {
      const got = await api.put("/admin/sync/auto", body);
      sec.querySelector("[data-summary]").innerHTML = policySummary(got);
      toast(t("sync.policy.saved"));
    } catch (error) { sec.querySelector("[data-summary]").insertAdjacentHTML("beforeend", whyHtml(error.message)); }
  }, "pri"));
  root.appendChild(sec);
}

// ═════════════════════════════════════════════════════════════════════════════
// 3 · THE STATE — read now, from the plan
// ═════════════════════════════════════════════════════════════════════════════

function lastHtml(entry, which) {
  const e = entry && entry[which];
  if (!e) return `<span class="k-faint">—</span>`;
  if (which === "ok") return `${escapeHtml(day(e.at))}<div class="k-faint">${escapeHtml(t("sync.last.ok", { sent: e.sent, size: bytes(e.bytes_sent), how: t(`sync.how.${e.how.replace(/ /g, "_")}`), mode: t(`sync.mode.${e.mode === "graph" ? "graph" : "all"}`) }))}</div>`;
  return `${escapeHtml(day(e.at))}<div class="k-faint" style="max-width:28em">${escapeHtml(e.why)}</div>`;
}

async function stateSection(root, ctx) {
  const { auto, peers, twin, active, last } = ctx;
  const sec = document.createElement("section");
  const reachable = (peers || []).filter((p) => p.address);
  const peer = ctx.statePeer || auto.peer || (reachable[0] && reachable[0].name) || "";
  sec.innerHTML = `<h2 style="margin-top:22px">${escapeHtml(t("sync.state.title"))}</h2>
    <p class="k-faint">${escapeHtml(t("sync.state.lead", { since: day(last.since) }))}</p>
    <div class="k-form"><label>${escapeHtml(t("sync.state.peer"))} <select id="k-st-peer">${reachable.map((p) => `<option ${p.name === peer ? "selected" : ""}>${escapeHtml(p.name)}</option>`).join("")}</select></label><span data-reload></span></div>
    <div data-table><p class="k-faint">${escapeHtml(t("sync.state.asking"))}</p></div><div data-fields></div>`;
  root.appendChild(sec);
  sec.querySelector("#k-st-peer").addEventListener("change", (e) => { ctx.statePeer = e.target.value; redrawState(sec, ctx); });
  sec.querySelector("[data-reload]").appendChild(button(t("sync.state.reload"), () => redrawState(sec, ctx)));
  ctx.statePeer = peer;
  await Promise.all([redrawState(sec, ctx), fieldsWaiting(sec, ctx)]);
}

async function redrawState(sec, ctx) {
  const { auto, twin, active, last } = ctx;
  const peer = ctx.statePeer;
  const slot = sec.querySelector("[data-table]");
  if (!peer) { slot.innerHTML = `<p class="k-faint">${escapeHtml(t("sync.state.noPeer"))}</p>`; return; }
  slot.innerHTML = `<p class="k-faint">${escapeHtml(t("sync.state.asking"))}</p>`;
  const ticket = (twin.institutional || []).find((i) => i.peer === peer);
  const watched = [...new Set([...(peer === auto.peer ? auto.rooms || [] : []), ...((ticket && ticket.rooms) || [])])];
  const others = active.map((r) => r.room_id).filter((id) => !watched.includes(id));
  const ask = (id) => api.get(`/rooms/${encodeURIComponent(id)}/sync-plan?peer=${encodeURIComponent(peer)}`).catch((e) => ({ room_id: id, peer_reached: false, why: e.message }));
  const [plans, waiting] = await Promise.all([
    Promise.all(watched.map(ask)),
    ticket ? api.get(`/admin/twinning/peers/${encodeURIComponent(peer)}/waiting`).catch((e) => ({ rooms_waiting: [], why: e.message })) : null,
  ]);
  const wait = new Map(((waiting && waiting.rooms_waiting) || []).map((w) => [w.room, w]));
  const lastOf = new Map((last.rooms || []).filter((r) => r.peer === peer).map((r) => [r.room, r]));
  const title = (id) => { const r = active.find((x) => x.room_id === id); return r ? r.title || id : id; };
  const row = (id, plan) => {
    const l = lastOf.get(id);
    const w = wait.get(id);
    const pull = !ticket ? `<span class="k-faint">${escapeHtml(t("sync.state.noTicket"))}</span>`
      : !w ? "—" : w.reached === false ? `<span class="k-faint">${escapeHtml(w.why)}</span>`
      : `<b>${w.to_take}</b> · ${bytes(w.bytes_to_take)}${n(w.withheld) ? `<div class="k-faint">${escapeHtml(t("sync.state.withheld", { n: n(w.withheld) }))}</div>` : ""}`;
    // the gesture sits under the room's name: a last column falls off the page
    const head = (act) => `<td class="k-title" style="min-width:12em"><b>${escapeHtml(title(id))}</b><small>${escapeHtml(id)}</small><div class="k-acts" style="margin-top:4px" ${act}="${escapeHtml(id)}"></div></td>`;
    if (!plan) return `<tr>${head("data-ask")}<td colspan="4" class="k-faint">${escapeHtml(t("sync.state.notAsked"))}</td><td>${pull}</td><td>${lastHtml(l, "ok")}</td><td>${lastHtml(l, "failed")}</td></tr>`;
    if (!plan.peer_reached) return `<tr>${head("data-send")}<td colspan="4">${whyHtml(plan.why)}</td><td>${pull}</td><td>${lastHtml(l, "ok")}</td><td>${lastHtml(l, "failed")}</td></tr>`;
    return `<tr>${head("data-send")}
      <td class="num">${n(plan.both)}</td>
      <td class="num"><b>${n(plan.to_send)}</b>${n(plan.to_send) ? `<div class="k-faint">${bytes(plan.bytes_to_send)}</div>` : ""}${n(plan.to_ask) ? `<div class="k-faint">${escapeHtml(t("sync.state.thereOnly", { n: n(plan.to_ask) }))}</div>` : ""}</td>
      <td class="num">${n(plan.in_transit) ? tag(String(n(plan.in_transit)), "info") : "0"}</td>
      <td class="num">${n(plan.nowhere) ? tag(String(n(plan.nowhere)), "warn") : "0"}</td>
      <td>${pull}</td><td>${lastHtml(l, "ok")}</td><td>${lastHtml(l, "failed")}</td></tr>`;
  };
  slot.innerHTML = `${waiting && waiting.why ? whyHtml(waiting.why) : ""}<div class="k-tw"><table class="k-table"><thead><tr>
      <th>${t("sync.col.room")}</th><th class="num">${t("sync.col.safe")}</th><th class="num">${t("sync.col.here")}</th>
      <th class="num">${t("sync.col.transit")}</th><th class="num">${t("sync.col.nowhere")}</th><th>${t("sync.col.pull")}</th>
      <th>${t("sync.col.lastOk")}</th><th>${t("sync.col.lastFailed")}</th></tr></thead>
    <tbody>${watched.map((id, i) => row(id, plans[i])).join("")}${others.map((id) => row(id, null)).join("")
      || (watched.length ? "" : `<tr><td colspan="8" class="k-faint">${escapeHtml(t("sync.state.none"))}</td></tr>`)}</tbody></table></div>
    <div data-send-out></div>
    <p class="k-faint">${escapeHtml(t("sync.state.legend"))}</p>`;
  const plansById = new Map(watched.map((id, i) => [id, plans[i]]));
  slot.querySelectorAll("[data-ask]").forEach((cell) => cell.appendChild(button(t("sync.state.ask"), async () => {
    const plan = await ask(cell.dataset.ask);
    cell.closest("tr").outerHTML = row(cell.dataset.ask, plan);
    wireSend(slot, ctx, new Map([[cell.dataset.ask, plan]]));
  })));
  wireSend(slot, ctx, plansById);
}

/** «Send now» (policy 2): the plan first — how many files, how many MB — and
 *  the choice not to. */
function wireSend(slot, ctx, plansById) {
  slot.querySelectorAll("[data-send]").forEach((cell) => {
    if (cell.childElementCount) return;
    const id = cell.dataset.send;
    cell.appendChild(button(t("sync.send.now"), () => {
      const plan = plansById.get(id) || {};
      const out = slot.querySelector("[data-send-out]");
      out.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t("sync.send.title", { room: id, peer: ctx.statePeer }))}</span>
        <span>${escapeHtml(plan.peer_reached
          ? t("sync.send.plan", { n: n(plan.to_send), size: bytes(plan.bytes_to_send), transit: n(plan.in_transit), nowhere: n(plan.nowhere), at: day(plan.taken_at) })
          : t("sync.send.unknown"))}</span><div data-choices class="k-form"></div><div data-result></div></div>`;
      const choices = out.querySelector("[data-choices]");
      const go = (mode) => async (e) => {
        choices.querySelectorAll("button").forEach((b) => { b.disabled = true; });
        out.querySelector("[data-result]").innerHTML = `<p class="k-faint">${escapeHtml(t("sync.send.going"))}</p>`;
        try {
          const r = await api.post(`/rooms/${encodeURIComponent(id)}/sync?peer=${encodeURIComponent(ctx.statePeer)}&mode=${mode}`, {});
          const p = r.pull;
          out.querySelector("[data-result]").innerHTML = `${r.done ? `<p class="k-note">${tag(t("sync.send.done"), "ok")} ${escapeHtml(t("sync.send.sent", { n: n(r.sent), size: bytes(r.bytes_sent), transit: n(r.in_transit), left: n(r.plan_after && r.plan_after.to_send) }))}</p>` : whyHtml(r.why || r.push_skipped || t("sync.send.notDone", { n: n(r.failed) }))}
            ${r.push_skipped && r.done !== false ? `<p class="k-faint">${escapeHtml(r.push_skipped)}</p>` : ""}
            ${p ? `<p class="k-faint">${escapeHtml(p.done ? t("sync.send.pulled", { n: n(p.taken), size: bytes(p.bytes_taken) }) : t("sync.send.pullFailed", { why: p.why || "" }))}</p>` : ""}`;
          toast(r.done ? t("sync.send.done") : t("sync.send.notDoneShort"), r.done ? "" : "bad");
          ctx.last = await api.get("/admin/sync/last").catch(() => ctx.last);
        } catch (error) { out.querySelector("[data-result]").innerHTML = whyHtml(error.message); }
      };
      choices.appendChild(button(t("sync.send.all"), go("all"), "pri"));
      choices.appendChild(button(t("sync.send.graph"), go("graph")));
      choices.appendChild(button(t("sync.send.not"), () => { out.innerHTML = ""; }));
      out.scrollIntoView({ block: "nearest" });
    }));
  });
}

/** The institutional side of the pull column: what this node keeps for each
 *  field it twinned — computed now from the rooms, never recorded. */
async function fieldsWaiting(sec, { twin }) {
  const fields = (twin.fields || []).filter((f) => f.state !== "expired");
  if (!fields.length) return;
  const slot = sec.querySelector("[data-fields]");
  const got = await Promise.all(fields.map((f) => api.get(`/admin/twinning/fields/${encodeURIComponent(f.field)}/waiting`).catch((e) => ({ field: f.field, why: e.message, rooms_waiting: [] }))));
  slot.innerHTML = `<h3 style="margin-top:14px">${escapeHtml(t("sync.keeps.title"))}</h3><p class="k-faint">${escapeHtml(t("sync.keeps.why"))}</p>
    ${got.map((g) => `<h4>${escapeHtml(g.field)} ${g.state ? tag(t(`sync.state.${g.state}`) || g.state, g.state === "seen" ? "ok" : "warn") : ""}</h4>${g.why ? whyHtml(g.why) : ""}
    <div class="k-tw"><table class="k-table"><thead><tr><th>${t("sync.col.room")}</th><th class="num">${t("sync.keeps.open")}</th><th class="num">${t("sync.keeps.withheld")}</th><th class="num">${t("sync.keeps.missing")}</th></tr></thead>
    <tbody>${(g.rooms_waiting || []).map((r) => r.why ? `<tr><td>${escapeHtml(r.room)}</td><td colspan="3" class="k-faint">${escapeHtml(r.why)}</td></tr>` : `<tr><td>${escapeHtml(r.room)}</td>
      <td class="num"><b>${r.open}</b> · ${bytes(r.bytes_open)}</td>
      <td class="num" title="${escapeHtml((r.withheld || []).map((w) => `${w.ref.slice(0, 12)}… ${w.why}`).join("\n"))}">${n(r.withheld)}</td>
      <td class="num">${r.missing ? tag(String(r.missing), "warn") : "0"}</td></tr>`).join("")}</tbody></table></div>`).join("")}`;
}

// ═════════════════════════════════════════════════════════════════════════════
// 5 · THE PEOPLE OF THE PAIR
// ═════════════════════════════════════════════════════════════════════════════

/** Where an iD not verified here came from: presented by a field (when, by
 *  whom), added without a network, or arrived «to verify». */
function origin(p) {
  if (p.presented_by) return t("sync.people.presentedBy", { node: p.presented_by, at: day(p.presented_at) });
  if (p.unverified_declared) return t("sync.people.declared", { at: day(p.unverified_at), by: p.unverified_by || "—" });
  return t("sync.people.toVerify");
}

/** The reconciliation as one click (E.D., 27 Dec 2026). On an institutional
 *  node: create the person here, which opens the ORCID door (the account the
 *  ORCID sign-in links to). Everywhere: the road of the correction, which stays
 *  an alias and rewrites no signature. A field node never talks to ORCID, so
 *  there the door is the reconciliation with the institutional node. */
function reconcileRow(p, institutional) {
  const row = document.createElement("div");
  row.className = "k-li";
  row.style.flexWrap = "wrap";
  row.innerHTML = `<div><b>${escapeHtml(p.name || "—")}</b>${p.test ? " " + tag(t("transfers.tag.test"), "och") : ""}
    <small style="display:block">${escapeHtml(p.orcid)}</small><small style="display:block">${escapeHtml(origin(p))}</small>
    ${institutional ? `<small style="display:block" class="k-faint">${escapeHtml(t("sync.people.door.after"))}</small>` : ""}</div>
    <span data-door></span>
    <details style="flex-basis:100%"><summary class="k-faint">${escapeHtml(t("sync.people.wrong"))}</summary>
      <p class="k-faint">${escapeHtml(t("sync.people.wrong.why"))}</p>
      <div class="k-form"><input data-right placeholder="0000-0000-0000-0000"><span data-correct></span></div></details>
    <div data-out style="flex-basis:100%"></div>`;
  const out = row.querySelector("[data-out]");
  if (institutional) {
    row.querySelector("[data-door]").appendChild(button(t("sync.people.door"), async () => {
      try {
        const got = await api.put(`/admin/people/${encodeURIComponent(p.orcid)}`, { name: p.name || undefined });
        out.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t("sync.people.door.done", { name: got.name || p.orcid }))}</span>
          <span>${escapeHtml(t("sync.people.door.after"))}</span>
          ${(got.notes || []).filter((x) => !x.startsWith("Not verified:")).map((x) => `<span class="k-faint">${escapeHtml(x.length > 160 ? x.slice(0, 157) + "…" : x)}</span>`).join("")}</div>`;
      } catch (error) { out.innerHTML = whyHtml(error.message); }
    }, "pri"));
  }
  row.querySelector("[data-correct]").appendChild(button(t("sync.people.correct"), async () => {
    const to = row.querySelector("[data-right]").value.trim();
    if (!to) return;
    try {
      const got = await api.post(`/admin/people/${encodeURIComponent(p.orcid)}/correct`, { to });
      out.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t(got.changed ? "sync.people.corrected.done" : "sync.people.corrected.already", { from: got.orcid, to: got.to }))}</span>
        <span>${escapeHtml(t("sync.people.corrected.moved", { rooms: n(got.rooms), groups: n(got.groups) }))}</span>
        <span class="k-faint">${escapeHtml(got.kept || "")}</span></div>`;
    } catch (error) { out.innerHTML = whyHtml(error.message); }
  }));
  return row;
}

function peopleSection(root, { people, peers, twin, institutional }) {
  const sec = document.createElement("section");
  if (!people) { root.appendChild(sec); return; }
  const by = (v) => people.people.filter((p) => p.verification === v);
  const attested = by("attested");
  const unverified = by("unverified");
  const corrected = by("corrected");
  const groups = {};
  for (const p of attested) (groups[p.verified_by || "—"] = groups[p.verified_by || "—"] || []).push(p);
  const li = (p, extra) => `<div class="k-li"><div><b>${escapeHtml(p.name || "—")}</b>${p.test ? " " + tag(t("transfers.tag.test"), "och") : ""}<small style="display:block">${escapeHtml(p.orcid)}</small>${extra ? `<small style="display:block">${escapeHtml(extra)}</small>` : ""}</div></div>`;
  const reachable = [...new Set([...(twin.institutional || []).map((i) => i.peer), ...(peers || []).filter((p) => p.address).map((p) => p.name)])];
  const c = people.verification || {};
  sec.innerHTML = `<h2 style="margin-top:22px">${escapeHtml(t("sync.people.title"))}</h2>
    <p class="k-faint">${escapeHtml(t("sync.people.lead", { orcid: c.orcid || 0, attested: c.attested || 0, unverified: c.unverified || 0, corrected: c.corrected || 0 }))}</p>
    <h3>${escapeHtml(t("sync.people.attested"))} (${attested.length})</h3>
    ${Object.keys(groups).sort().map((g) => `<p class="k-faint">${escapeHtml(t("sync.people.from", { node: g }))}</p><div class="k-list">${groups[g].map((p) => li(p, t("sync.people.since", { at: day(p.verified_at) }))).join("")}</div>`).join("") || `<p class="k-faint">—</p>`}
    <h3>${escapeHtml(t("sync.people.orcid"))} (${by("orcid").length})</h3>
    <div class="k-list">${by("orcid").map((p) => li(p, p.presented_by ? t("sync.people.presentedThen", { node: p.presented_by, at: day(p.presented_at) }) : "")).join("") || `<div class="k-li"><span class="k-faint">—</span></div>`}</div>
    <h3>${escapeHtml(t("sync.people.unverified"))} (${unverified.length})</h3>
    <p class="k-faint">${escapeHtml(t(institutional ? "sync.people.unverified.inst" : "sync.people.unverified.field"))}</p>
    <div class="k-list" data-unverified>${unverified.length ? "" : `<div class="k-li"><span class="k-faint">${escapeHtml(t("sync.people.unverified.none"))}</span></div>`}</div>
    <div class="k-form" style="margin-top:6px"><label>${escapeHtml(t("sync.people.with"))} <select id="k-pp-peer">${reachable.map((x) => `<option>${escapeHtml(x)}</option>`).join("")}</select></label><span data-reconcile></span></div>
    <div data-reconciled></div>
    ${corrected.length ? `<h3>${escapeHtml(t("sync.people.corrected"))} (${corrected.length})</h3><div class="k-list">${corrected.map((p) => li(p, t("sync.people.to", { to: p.corrected_to }))).join("")}</div>` : ""}
    <h3>${escapeHtml(t("sync.people.add"))}</h3>
    <p class="k-note">${escapeHtml(t("sync.people.discourage"))}</p>
    <div class="k-form"><input id="k-pp-orcid" placeholder="0000-0000-0000-0000"><input id="k-pp-name" placeholder="${escapeHtml(t("sync.people.name"))}"><span data-add></span></div>
    <div data-added></div>`;
  const list = sec.querySelector("[data-unverified]");
  for (const p of unverified) list.appendChild(reconcileRow(p, institutional));
  const recon = button(t("sync.people.reconcile"), async () => {
    const peer = sec.querySelector("#k-pp-peer").value;
    const out = sec.querySelector("[data-reconciled]");
    if (!peer) { out.innerHTML = whyHtml(t("sync.people.noPeer")); return; }
    try {
      const r = await api.post("/admin/people/reconcile", { peer });
      out.innerHTML = r.why ? whyHtml(r.why) : `<div class="k-card"><span class="k-k">${escapeHtml(t("sync.people.reconciled", { peer, presented: n(r.presented), attested: n(r.attested), corrected: n(r.corrected), waiting: n(r.waiting) }))}</span>
        ${(r.waiting || []).map((w) => `<span class="k-faint">${escapeHtml(`${w.orcid}: ${w.why || w.awaited || ""}`)}</span>`).join("")}
        ${(r.notes || []).map((x) => `<span class="k-faint">${escapeHtml(x)}</span>`).join("")}</div>`;
    } catch (error) { out.innerHTML = whyHtml(error.message); }
  }, "pri");
  if (!unverified.length) recon.disabled = true;
  sec.querySelector("[data-reconcile]").appendChild(recon);
  sec.querySelector("[data-add]").appendChild(button(t("sync.people.addButton"), async () => {
    const orcid = sec.querySelector("#k-pp-orcid").value.trim();
    const name = sec.querySelector("#k-pp-name").value.trim();
    if (!orcid) return;
    const out = sec.querySelector("[data-added]");
    try {
      const p = await api.put(`/admin/people/${encodeURIComponent(orcid)}`, { name, unverified: true });
      out.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t("sync.people.added", { name: p.name || orcid, state: p.verification }))}</span>${(p.notes || []).map((x) => `<span class="k-faint">${escapeHtml(x)}</span>`).join("")}</div>`;
    } catch (error) { out.innerHTML = whyHtml(error.message); }
  }));
  root.appendChild(sec);
}

// ═════════════════════════════════════════════════════════════════════════════

async function render(root) {
  const [facts, me, trusted, peers, twin, auto, rooms, last, people] = await Promise.all([
    nodeFacts(), api.get("/admin/node-key"), api.get("/admin/trusted-nodes"), api.get("/admin/peers"),
    api.get("/admin/twinning").catch(() => ({ fields: [], institutional: [] })),
    api.get("/admin/sync/auto"), api.get("/admin/rooms"),
    api.get("/admin/sync/last").catch(() => ({ rooms: [], since: "" })),
    api.get("/admin/people").catch(() => null),
  ]);
  const ctx = { facts, me, trusted, peers, twin, auto, last, people,
    institutional: facts && facts.kind === "institutional",
    active: rooms.filter((r) => !r.implicit && !r.archived_at) };
  root.innerHTML = "";
  head(root, t("sync.title"), escapeHtml(t("sync.lead", { node: me.node, kind: (facts && facts.kind) || "node" })));
  twinSection(root, ctx);
  policySection(root, ctx);
  const state = stateSection(root, ctx);
  peopleSection(root, ctx);
  await state;
}

register({ id: "sincronizzazione", title: () => t("sync.nav"), render });
