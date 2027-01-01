/**
 * MODULE · Persone — the people of the node (E.D., 30 October 2026).
 *
 * Add a person by ORCID with the profile chosen explicitly (a person starts as a
 * user); change a profile; give or reset the password for the field; take
 * somebody off the node. Every rule is the server's (`app/people.py`,
 * `app/keycloak_admin.py`): this page offers the acts and shows the sentence
 * when one is refused. A password typed here goes to the node once and is shown
 * nowhere, ever.
 */
import { api, confirmTyped, escapeHtml, fieldPasswords, nodeFacts, refreshTrial, register } from "../console.js";
import { PROFILE_WORD, button, chips, drawer, head, profileChip, tag, toast } from "../kit.js";
import { LOCALE, t } from "../i18n.js";

let filter = "all";

/** La frase del nodo nella lingua di chi legge: l'italiano a chi legge in
 *  italiano, l'inglese a tutti gli altri (come l'avviso del collaudo). */
const said = (pair) => (pair ? (LOCALE === "it" ? pair.it : pair.en) || pair.en || "" : "");
const day = (iso) => String(iso || "").replace("T", " ").slice(0, 16);

async function render(root) {
  const data = await api.get("/admin/people?keycloak=true");
  //: un nodo istituzionale non dà password di campo: il pannello non le mostra
  //: e non le offre (E.D., 19 dic 2026). La regola la dice il nodo, non questa
  //: pagina — vedi `app/node_kind.py:gives_field_passwords`.
  data.field_passwords = await fieldPasswords();
  //: il minimo lo dichiara il nodo (`sign_in` su `/v1/node`): 4 sul campo, 8 altrove
  data.password_min = (await nodeFacts())?.sign_in?.min_length || 8;
  data.kind = (await nodeFacts())?.kind || "";
  const people = data.people || [];
  root.innerHTML = "";
  const add = button(t("people.add"), () => addDialog(data, root), "pri");
  const actions = [add];
  if (data.test_people) actions.unshift(button(t("people.test"), () => void addTestPeople(people, root)));
  head(root, t("people.title"),
    escapeHtml(t("people.lead")), actions);

  const facts = [];
  facts.push(t("people.fact.create", { who: data.create_policy === "anyone" ? t("people.fact.create.anyone") : t("people.fact.create.editors") }));
  facts.push(data.keycloak_ready ? t("people.fact.keycloak.up")
    : t("people.fact.keycloak.down"));
  if (data.test_people) facts.push(t("people.fact.testAllowed"));
  //: GLI UTENTI DI COLLAUDO (E.D., 1 gen 2027): il numero, detto anche qui;
  //: l'avviso grosso e rosso sta sotto la barra, su ogni pannello
  if (data.trial_users) facts.push(t("people.fact.trial", { n: data.trial_users }));
  const note = document.createElement("p");
  note.className = "k-note";
  note.textContent = facts.join(" · ");
  root.appendChild(note);

  //: CHIEDERE L'ACCESSO (1 gen 2027, MICRO-angolo-3): su un istituzionale le
  //: richieste stanno qui, in cima, prima dell'elenco. La regola è del server
  //: (`app/access_requests.py`): qui si offrono i gesti
  if (data.kind === "institutional") await accessBox(root);

  const counts = { all: people.length };
  for (const p of people) counts[p.profile] = (counts[p.profile] || 0) + 1;
  counts.trial = people.filter((p) => p.trial_user).length;
  root.appendChild(chips([
    ["all", t("people.filter.all"), counts.all],
    ["super", PROFILE_WORD().super, counts.super || 0],
    ["creator", PROFILE_WORD().creator, counts.creator || 0],
    ["user", PROFILE_WORD().user, counts.user || 0],
    ...(counts.trial ? [["trial", t("people.filter.trial"), counts.trial]] : []),
  ], filter, (k) => { filter = k; void render(root); }));

  const wrap = document.createElement("div");
  wrap.className = "k-tw";
  const list = people.filter((p) => filter === "all" || p.profile === filter
    || (filter === "trial" && p.trial_user));
  wrap.innerHTML = `<table class="k-table"><thead><tr>
      <th>${t("people.col.person")}</th><th>${t("people.col.profile")}</th>
      <th>${t("people.col.signin")}</th><th class="num">${t("people.col.rooms")}</th><th>${t("people.col.groups")}</th></tr></thead>
    <tbody>${list.map((p) => `<tr class="k-click" tabindex="0" data-orcid="${escapeHtml(p.orcid)}">
      <td class="k-title"><b>${escapeHtml(p.name || t("people.noName"))}${p.test ? " " + tag(t("people.tag.test"), "och") : ""}${p.trial_user ? " " + tag(t("people.tag.trial"), "warn") : ""}${p.name_proposal ? " " + tag(t("people.tag.nameProposal"), "info") : ""}</b><small>${escapeHtml(p.orcid)}</small></td>
      <td>${profileChip(p.profile)}${p.profile_source === "deployment" ? ` <span class="k-faint" title="${escapeHtml(t("people.profile.fromDeployment"))}">⚙</span>` : ""}</td>
      <td>${signin(p, data.field_passwords)}</td>
      <td class="num">${p.rooms}</td>
      <td>${(p.groups || []).map((g) => tag(g, "info")).join(" ") || '<span class="k-faint">—</span>'}</td></tr>`).join("")}</tbody></table>`;
  root.appendChild(wrap);
  wrap.querySelectorAll("tr[data-orcid]").forEach((tr) => {
    const open = () => openPerson(people.find((p) => p.orcid === tr.dataset.orcid), data, root);
    tr.addEventListener("click", open);
    tr.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
  });

  try {
    const log = await api.get("/admin/log?limit=12");
    if (log.length) {
      const box = document.createElement("div");
      box.innerHTML = `<h2 style="margin:22px 0 8px">${escapeHtml(t("people.log.title"))}</h2>
        <div class="k-list">${log.slice().reverse().map((e) => `<div class="k-li"><div><b>${escapeHtml(describe(e))}</b>
          <small>${escapeHtml(`${String(e.at || "").replace("T", " ").slice(0, 16)} · ${e.by || "—"}`)}</small></div><span></span></div>`).join("")}</div>`;
      root.appendChild(box);
    }
  } catch { /* the log is a courtesy */ }
}

/** LE RICHIESTE D'ACCESSO: l'interruttore, quelle in attesa con «Accogli»
 *  (scegliendo il profilo) e «Chiudi» (con una riga facoltativa), gli esiti
 *  recenti. Chi la legge e quanto si tiene: la frase del nodo. */
async function accessBox(root) {
  let got;
  try { got = await api.get("/admin/access-requests"); } catch { return; }
  const box = document.createElement("section");
  box.className = "k-card p-access";
  box.dataset.access = "";
  const waiting = got.requests.filter((r) => r.state === "pending");
  const done = got.requests.filter((r) => r.state !== "pending");
  box.innerHTML = `<h2 style="margin:0">${escapeHtml(t("people.access.title"))} · ${waiting.length}</h2>
    <p class="k-faint">${escapeHtml(t("people.access.lead"))}</p>
    <p class="k-note">${escapeHtml(got.on ? t("people.access.on") : t("people.access.off"))}</p>
    <div data-switch></div>
    ${waiting.length ? `<div class="k-list">${waiting.map((r) => `<div class="k-li" data-orcid="${escapeHtml(r.orcid)}">
      <div><b>${escapeHtml(r.name || r.orcid)}</b><small>${escapeHtml(r.orcid)} · ${escapeHtml(t("people.access.asked", { at: day(r.asked_at) }))} · ${escapeHtml(t("people.access.deleteAfter", { at: day(r.delete_after).slice(0, 10) }))}</small>
        <p style="margin:6px 0 0;white-space:pre-wrap">${escapeHtml(r.text || "")}</p></div>
      <div class="p-access-acts"><label>${escapeHtml(t("people.access.profile"))}
        <select data-profile>${["user", "creator", "super"].map((k) => `<option value="${k}">${escapeHtml(PROFILE_WORD()[k])}</option>`).join("")}</select></label>
        <span data-acts></span></div></div>`).join("")}</div>`
    : `<p class="k-faint">${escapeHtml(t("people.access.none"))}</p>`}
    ${done.length ? `<details><summary>${escapeHtml(t("people.access.recent"))} · ${done.length}</summary>
      <div class="k-list">${done.map((r) => `<div class="k-li"><div><b>${escapeHtml(r.name || r.orcid)}</b><small>${escapeHtml(r.orcid)} · ${escapeHtml(t(`people.access.state.${r.state}`))} · ${escapeHtml(day(r.decided_at))} · ${escapeHtml(t("people.access.deleteAfter", { at: day(r.delete_after).slice(0, 10) }))}</small></div><span></span></div>`).join("")}</div></details>` : ""}
    <p class="k-faint">${escapeHtml(said(got.privacy))}</p>`;
  box.querySelector("[data-switch]").appendChild(button(
    got.on ? t("people.access.switchOff") : t("people.access.switchOn"), async () => {
      try { await api.put("/admin/access-requests", { on: !got.on }); await render(root); }
      catch (error) { toast(error.message, "bad"); }
    }, got.on ? "" : "pri"));
  box.querySelectorAll(".k-li[data-orcid]").forEach((row) => {
    const orcid = row.dataset.orcid;
    const who = waiting.find((r) => r.orcid === orcid);
    const acts = row.querySelector("[data-acts]");
    acts.appendChild(button(t("people.access.accept"), async () => {
      const profile = row.querySelector("[data-profile]").value;
      try {
        await api.post(`/admin/access-requests/${encodeURIComponent(orcid)}/accept`, { profile });
        toast(t("people.access.accepted", { name: who?.name || orcid, profile: PROFILE_WORD()[profile] }));
        await render(root);
      } catch (error) { toast(said(error.payload) || error.message, "bad"); }
    }, "pri"));
    acts.appendChild(button(t("people.access.close"), async () => {
      const note = window.prompt(t("people.access.closeNote"), "");
      if (note === null) return;
      try {
        await api.post(`/admin/access-requests/${encodeURIComponent(orcid)}/close`, { note });
        toast(t("people.access.closed"));
        await render(root);
      } catch (error) { toast(said(error.payload) || error.message, "bad"); }
    }));
  });
  root.appendChild(box);
}

/** The n-th test iD (range 0000-0000-…, which ORCID never issues), with its
 *  ISO 7064 11,2 check digit — the same rule as `people.test_orcid`. */
function testOrcid(n) {
  const base = ("00000000" + String(n).padStart(7, "0")).slice(-15);
  let total = 0;
  for (const ch of base) total = (total + Number(ch)) * 2;
  const r = (12 - (total % 11)) % 11;
  const d = base + (r === 10 ? "X" : String(r));
  return `${d.slice(0, 4)}-${d.slice(4, 8)}-${d.slice(8, 12)}-${d.slice(12, 16)}`;
}

const NUMBERS = ["Uno", "Due", "Tre", "Quattro", "Cinque", "Sei", "Sette", "Otto", "Nove", "Dieci",
  "Undici", "Dodici", "Tredici", "Quattordici", "Quindici", "Sedici", "Diciassette", "Diciotto", "Diciannove", "Venti"];

/** Test people in one gesture, only where the node allows them: iDs in the
 *  range ORCID never issues, names «Prova …», profile user. Their password is
 *  given one by one, from each person's panel. */
async function addTestPeople(people, root) {
  const how = Number(window.prompt(t("people.test.prompt"), "5"));
  if (!how || how < 1) return;
  const taken = new Set(people.map((p) => p.orcid));
  let n = 1, made = 0;
  while (made < Math.min(how, 20) && n < 999) {
    const id = testOrcid(n);
    if (!taken.has(id)) {
      try {
        await api.put(`/admin/people/${id}`, { name: `Prova ${NUMBERS[n - 1] || n}`, profile: "user" });
        made++;
      } catch (error) { toast(error.message, "bad"); break; }
    }
    n++;
  }
  toast(t("people.test.added", { made }));
  await render(root);
}

function describe(e) {
  const who = e.orcid || e.room || "";
  switch (e.kind) {
    case "person.put": return t("people.log.profile", { who, profile: PROFILE_WORD()[e.profile] || e.profile });
    case "person.remove": return t("people.log.removed", { who });
    case "person.password": return t("people.log.password", { who });
    case "person.trial_marked": return t("people.log.trialMarked", { who });
    case "person.trial_unmarked": return t("people.log.trialUnmarked", { who });
    case "access_request.asked": return t("people.log.accessAsked", { who });
    case "access_request.accepted": return t("people.log.accessAccepted", { who });
    case "access_request.closed": return t("people.log.accessClosed", { who });
    case "access_request.withdrawn": return t("people.log.accessWithdrawn", { who });
    case "access_request.deleted": return t("people.log.accessDeleted", { who, days: e.kept_days });
    case "access_requests.switched": return t(e.on ? "people.log.accessOn" : "people.log.accessOff");
    case "room.rescue": return t("people.log.rescue", { room: e.room, owner: e.owner });
    default: return `${e.kind} ${who}`;
  }
}

function signin(p, fp) {
  const k = p.keycloak;
  if (!k) return '<span class="k-faint">—</span>';
  if (!k.exists) return tag(t("people.signin.noAccount"), "warn");
  const bits = [];
  if (k.enabled === false) bits.push(tag(t("people.signin.disabled"), "warn"));
  bits.push(k.orcid_linked ? tag("ORCID ✓", "ok") : tag(t("people.signin.neverOrcid")));
  if (fp !== false) bits.push(k.password ? tag(t("people.signin.fieldPassword"), "info") : "");
  return bits.join(" ");
}

function addDialog(data, root) {
  const dialog = document.createElement("dialog");
  dialog.className = "k-dialog";
  dialog.innerHTML = `<form method="dialog">
    <h2>${escapeHtml(t("people.add"))}</h2>
    <label>ORCID <input id="k-p-orcid" required placeholder="0000-0002-1825-0097" autocomplete="off"></label>
    <label>${escapeHtml(t("people.add.name"))} <input id="k-p-name" autocomplete="off"></label>
    <label>${escapeHtml(t("people.col.profile"))}
      <select id="k-p-profile">${["user", "creator", "super"].map((k) => `<option value="${k}">${escapeHtml(PROFILE_WORD()[k])}</option>`).join("")}</select></label>
    ${data.test_people ? `<p class="k-faint">${escapeHtml(t("people.add.testHint"))}</p>` : ""}
    <p class="k-note" id="k-p-out" hidden></p>
    <menu><button value="cancel" class="k-btn">${escapeHtml(t("people.add.cancel"))}</button>
      <button value="ok" class="k-btn pri" id="k-p-ok">${escapeHtml(t("people.add.submit"))}</button></menu></form>`;
  document.body.appendChild(dialog);
  dialog.addEventListener("close", () => dialog.remove());
  dialog.querySelector("#k-p-ok").addEventListener("click", async (e) => {
    e.preventDefault();
    const orcid = dialog.querySelector("#k-p-orcid").value.trim();
    const out = dialog.querySelector("#k-p-out");
    try {
      const person = await api.put(`/admin/people/${encodeURIComponent(orcid)}`, {
        name: dialog.querySelector("#k-p-name").value.trim(),
        profile: dialog.querySelector("#k-p-profile").value,
      });
      toast(t("people.add.done", { orcid: person.orcid }) + (person.notes || []).join(" · "));
      dialog.close();
      await render(root);
    } catch (error) { out.hidden = false; out.textContent = error.message; }
  });
  dialog.showModal();
}

function openPerson(p, data, root) {
  drawer({
    title: p.name || p.orcid,
    subtitle: p.orcid,
    chips: profileChip(p.profile) + (p.test ? " " + tag(t("people.tag.test"), "och") : "")
      + (p.trial_user ? " " + tag(t("people.tag.trial"), "warn") : ""),
    onClose: () => void render(root),
    tabs: [
      ["profile", t("people.tab.profile"), (b, d) => tabProfile(b, d, p, data)],
      //: su un istituzionale la porta della password è aperta per gli utenti di
      //: collaudo soltanto (E.D., 1 gen 2027): la linguetta c'è per loro
      ...(data.field_passwords === false && !p.trial_user ? []
        : [["password", t("people.tab.password"), (b) => tabPassword(b, p, data)]]),
      ...(p.registered ? [["trial", t("people.tab.trial"), (b, d) => tabTrial(b, d, p, data)]] : []),
      ["rooms", t("people.tab.rooms"), (b) => tabRooms(b, p)],
      ["remove", t("people.tab.remove"), (b, d) => tabRemove(b, d, p, data)],
    ],
  });
}

function tabProfile(body, drawerCtl, p, data) {
  const self = data.you && data.you === p.orcid;
  const fixed = p.profile_source === "deployment";
  body.innerHTML = `
    <div class="k-form"><label for="k-name">${escapeHtml(t("people.add.name"))}</label><input id="k-name" value="${escapeHtml(p.name || "")}"></div>
    <div class="k-list">${["user", "creator", "super"].map((k) => `<label class="k-li"><span><b>${escapeHtml(PROFILE_WORD()[k])}</b><small>${escapeHtml({
      user: t("people.profile.user"),
      creator: t("people.profile.creator"),
      super: t("people.profile.super"),
    }[k])}</small></span><input type="radio" name="k-prof" value="${k}" ${p.profile === k ? "checked" : ""} ${self || fixed ? "disabled" : ""}></label>`).join("")}</div>
    ${self ? `<p class="k-note">${escapeHtml(t("people.profile.notYourself"))}</p>` : ""}
    ${fixed ? `<p class="k-note">${escapeHtml(t("people.profile.deployment"))}</p>` : ""}`;
  if (p.name_proposal) proposalBox(body, drawerCtl, p);
  body.appendChild(button(t("people.profile.save"), async () => {
    const chosen = body.querySelector('input[name="k-prof"]:checked');
    const payload = { name: body.querySelector("#k-name").value.trim() };
    if (chosen && !chosen.disabled && chosen.value !== p.profile) payload.profile = chosen.value;
    try {
      const out = await api.put(`/admin/people/${encodeURIComponent(p.orcid)}`, payload);
      Object.assign(p, out);
      toast(t("people.profile.saved"));
      drawerCtl.reopen();
    } catch (error) { toast(error.message, "bad"); }
  }, "pri"));
}

/** IL NOME CHE VIAGGIA COME PROPOSTA (1 gen 2027, `app/travelling.py` §5): il
 *  nome di oggi e quello proposto, le parole della porta scritte dal server, gli
 *  omonimi (`same_name`), e il gesto. Il nome rimandato è quello letto qui: se
 *  nel frattempo la proposta è cambiata, il server rifiuta. */
function proposalBox(body, drawerCtl, p) {
  const np = p.name_proposal;
  const box = document.createElement("div");
  box.className = "k-card";
  box.dataset.nameProposal = "";
  box.innerHTML = `<h3 style="margin:0">${escapeHtml(t("people.proposal.title"))}</h3>
    <p>${escapeHtml(t("people.proposal.lead", { name: np.name, from: np.from || "—", current: np.current || "—" }))}</p>
    <p class="k-note"><b>${escapeHtml(said(np.door))}</b></p>
    ${np.same_name ? `<p class="k-note bad">${escapeHtml(said(np.same_name))}</p>
      <label class="k-li"><span>${escapeHtml(t("people.proposal.sameNameOk"))}</span><input type="checkbox" data-same></label>` : ""}
    <label class="k-li"><span>${escapeHtml(t("people.proposal.confirm", { name: np.name }))}</span><input type="checkbox" data-read></label>`;
  const decide = async (decision) => {
    const sameOk = Boolean(box.querySelector("[data-same]")?.checked);
    if (decision === "accept" && !box.querySelector("[data-read]").checked) { toast(t("people.proposal.needConfirm"), "bad"); return; }
    if (decision === "accept" && np.same_name && !sameOk) { toast(t("people.proposal.needSameName"), "bad"); return; }
    try {
      const out = await api.post(`/admin/people/${encodeURIComponent(p.orcid)}/name-proposal`,
        { decision, name: np.name, same_name: sameOk });
      if (decision === "accept") { p.name = out.name; p.name_from = out.name_from; }
      p.name_proposal = null;
      toast(decision === "accept" ? `${t("people.proposal.accepted")} · ${said(out)}` : t("people.proposal.left"));
      drawerCtl.reopen();
    } catch (error) { toast(error.message, "bad"); }
  };
  box.appendChild(button(t("people.proposal.accept", { name: np.name }), () => decide("accept"), "pri"));
  box.appendChild(button(t("people.proposal.leave"), () => decide("leave")));
  body.appendChild(box);
}

function tabPassword(body, p, data) {
  const k = p.keycloak || {};
  const why = !data.keycloak_ready ? t("people.password.noKeycloak")
    : !k.exists ? t("people.password.noAccount")
    : (!k.orcid_linked && !p.test && !p.trial_user) ? t("people.password.neverOrcid")
    : "";
  body.innerHTML = `<p class="k-note">${escapeHtml(t("people.password.why"))}</p>
    ${why ? `<p class="k-note bad">${escapeHtml(why)}</p>` : `
    <div class="k-form"><input id="k-pw1" type="password" autocomplete="new-password" placeholder="${escapeHtml(t("people.password.min", { min: p.password_min_length || data.password_min || 8 }))}">
      <input id="k-pw2" type="password" autocomplete="new-password" placeholder="${escapeHtml(t("people.password.again"))}"></div>
    <p class="k-faint">${escapeHtml(k.password ? t("people.password.exists") : t("people.password.none"))}</p>`}`;
  if (why) return;
  body.appendChild(button(k.password ? t("people.password.reset") : t("people.password.set"), async () => {
    const a = body.querySelector("#k-pw1"), b = body.querySelector("#k-pw2");
    if (a.value !== b.value) { toast(t("people.password.differ"), "bad"); return; }
    try {
      await api.post(`/admin/people/${encodeURIComponent(p.orcid)}/password`, { password: a.value, temporary: true });
      a.value = ""; b.value = "";
      toast(t("people.password.done"));
    } catch (error) { toast(error.message, "bad"); }
  }, "pri"));
}

/** UTENTE DI COLLAUDO (E.D., 1 gen 2027): il segno, con un perché e la
 *  conferma esplicita; tolto con un clic. La regola è del server
 *  (`POST|DELETE /v1/admin/people/{orcid}/trial`): qui si offre il gesto. */
function tabTrial(body, drawerCtl, p, data) {
  const tr = p.trial || {};
  const institutional = data.kind === "institutional";
  body.innerHTML = `<p class="k-note">${escapeHtml(t("people.trial.why"))}</p>
    ${tr.by_definition ? `<p class="k-note">${escapeHtml(t("people.trial.byDefinition"))}</p>` : ""}
    ${tr.at ? `<p class="k-note bad">${escapeHtml(t("people.trial.marked", { at: String(tr.at).replace("T", " ").slice(0, 16), by: tr.by || "—", why: tr.why || "" }))}</p>` : ""}
    ${!p.trial_user ? `<div class="k-form"><label for="k-trial-why">${escapeHtml(t("people.trial.reason"))}</label><input id="k-trial-why" autocomplete="off"></div>
      <label class="k-li"><span>${escapeHtml(t("people.trial.confirm"))}${institutional ? `<small>${escapeHtml(t("people.trial.confirmDoor"))}</small>` : ""}</span><input type="checkbox" id="k-trial-ok"></label>` : ""}`;
  const after = async (msg) => { toast(msg); await refreshTrial(); drawerCtl.close(); };  // close → render
  if (!p.trial_user) {
    body.appendChild(button(t("people.trial.mark"), async () => {
      const why = body.querySelector("#k-trial-why").value.trim();
      const ok = body.querySelector("#k-trial-ok").checked;
      if (!why || !ok) { toast(t("people.trial.needWhy"), "bad"); return; }
      try {
        await api.post(`/admin/people/${encodeURIComponent(p.orcid)}/trial`, { why, i_confirm_trial_user: true });
        await after(t("people.trial.done"));
      } catch (error) { toast(error.message, "bad"); }
    }, "warn"));
  } else if (tr.at && !tr.by_definition) {
    body.appendChild(button(t("people.trial.unmark"), async () => {
      try {
        const out = await api.del(`/admin/people/${encodeURIComponent(p.orcid)}/trial`);
        await after(t("people.trial.undone") + (out.keycloak ? ` · ${out.keycloak}` : ""));
      } catch (error) { toast(error.message, "bad"); }
    }, "pri"));
  }
}

function tabRooms(body, p) {
  body.innerHTML = `<div class="k-card"><span class="k-k">${escapeHtml(t("people.rooms.title"))}</span><span class="k-big">${p.rooms}</span>
    ${(p.rooms_owned || []).length ? `<span>${escapeHtml(t("people.rooms.ownerOf") + p.rooms_owned.join(", "))}</span>` : ""}</div>
    <div class="k-card"><span class="k-k">${escapeHtml(t("people.rooms.groups"))}</span><span>${(p.groups || []).map((g) => tag(g, "info")).join(" ") || "—"}</span></div>
    <p class="k-note">${escapeHtml(t("people.rooms.seePermissions"))}</p>`;
}

function tabRemove(body, drawerCtl, p, data) {
  const self = data.you && data.you === p.orcid;
  body.innerHTML = `<div class="k-danger"><h3>${escapeHtml(t("people.tab.remove"))}</h3>
    <p class="k-faint">${escapeHtml(t("people.remove.why"))}</p>
    <div data-slot></div>${self ? `<p class="k-note">${escapeHtml(t("people.remove.notYourself"))}</p>` : ""}</div>`;
  const b = button(t("people.remove.button"), async () => {
    if (!confirmTyped(t("people.remove.confirm"), p.orcid)) return;
    try {
      const out = await api.del(`/admin/people/${encodeURIComponent(p.orcid)}`);
      toast(t("people.remove.done", { left: out.rooms_left.length, keycloak: out.keycloak })
        + (out.rooms_owned.length ? t("people.remove.stillOwns", { owned: out.rooms_owned.length }) : ""));
      drawerCtl.close();
    } catch (error) { toast(error.message, "bad"); }
  }, "warn");
  b.disabled = Boolean(self);
  body.querySelector("[data-slot]").appendChild(b);
}

register({ id: "people", title: () => t("people.nav"), render });
