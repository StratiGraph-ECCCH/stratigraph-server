/**
 * MODULE 3 · Node Health — is this node well, and what is it holding?
 *
 * The most useful panel to open first, and the one that shows the PATTERN most
 * plainly. A module is three things and nothing else:
 *
 *   1. it registers itself in the nav (`register({ id, title, render })`);
 *   2. it fetches ONE operator-scoped endpoint (`/admin/<name>`);
 *   3. it renders read-mostly.
 *
 * The shell does not change to admit it. That is the whole extension story, and
 * the four seams at the bottom of `boot.js` are the next four panels waiting for
 * their endpoint.
 *
 * Read-mostly: the actions are bringing back an earlier revision of a room
 * that does not read (MICRO-DTC6), repairing a room after its diagnosis and
 * opening again the files a repair kept closed (MICRO-RIP2) — each gated by
 * typing the room's name again. A
 * "flush the IIIF cache" button is not needed yet — a console that grows
 * actions before somebody asks grows the wrong ones.
 */
import { api, confirmTyped, escapeHtml, register, say } from "../console.js";
import { LOCALE, t } from "../i18n.js";
import { button, toast } from "../kit.js";

/** The four states, and what each one means to somebody looking at it. Colour is
 *  carried by a class so the palette stays in `console.css` (one theme, one
 *  place — a module that wrote a hex value would be a second palette). */
const STATE = {
  ok: { tag: "good", say: "answered" },
  degraded: { tag: "warn", say: "answered, but not well" },
  unreachable: { tag: "bad", say: "did not answer" },
  "not configured": { tag: "muted", say: "nobody asked for it here" },
};

async function render(root) {
  const [report, kind, klass, card] = await Promise.all([
    api.get("/admin/health"), api.get("/admin/node-kind").catch(() => null),
    api.get("/admin/node-class").catch(() => null),
    api.get("/admin/node-card").catch(() => null),
  ]);
  root.innerHTML = "";
  // LA CLASSE DEL NODO (29 dic 2026): in cima, perché chi si chiede come sta
  // questa macchina viene qui. Una lettura caduta non porta giù la pagina.
  if (klass) root.appendChild(classCard(klass, () => render(root)));
  if (kind) root.appendChild(kindCard(kind));
  // LA CARTA DEL NODO (1 gen 2027, MICRO-angolo-1): di chi è figlio e chi lo
  // gestisce, come li legge chiunque su `GET /v1/node`.
  if (card) root.appendChild(nodeCard(card, () => render(root)));

  const verdict = STATE[report.verdict] ?? STATE.degraded;
  const head = document.createElement("div");
  head.className = "head";
  head.innerHTML = `<h1>Node Health
      <span class="tag ${verdict.tag}">${escapeHtml(report.verdict)}</span></h1>
    <p class="muted">
      Every probe ran under a wall clock of <b>${report.deadline_s}s</b> —
      «unreachable» means it did not answer in that time, which is a fact and not
      a guess. A service that is <em>not configured</em> is not a failure.
    </p>`;
  root.appendChild(head);

  const table = document.createElement("table");
  table.className = "wide";
  table.innerHTML = `<thead><tr>
      <th>service</th><th>state</th><th class="num">latency</th>
      <th>where</th><th>what it said</th>
    </tr></thead><tbody></tbody>`;
  const body = table.querySelector("tbody");

  for (const check of report.checks) {
    const meta = STATE[check.state] ?? STATE.degraded;
    const row = document.createElement("tr");
    row.className = check.state === "unreachable" ? "warn-row" : "";
    row.innerHTML = `
      <td><b>${escapeHtml(check.name)}</b></td>
      <td><span class="tag ${meta.tag}">${escapeHtml(check.state)}</span></td>
      <td class="num">${check.latency_ms == null
        ? "—" : escapeHtml(check.latency_ms) + " ms"}</td>
      <td class="mono small">${escapeHtml(check.target ?? "—")}</td>
      <td>${escapeHtml(check.detail)}</td>`;
    body.appendChild(row);
    const facts = factsRow(check);
    if (facts) body.appendChild(facts);
  }
  root.appendChild(table);
  root.appendChild(roomFaults(report.room_faults, () => render(root),
    report.repair_available));
  root.appendChild(heldFiles(report.held_files, () => render(root)));
  root.appendChild(versions(report.versions));
}

/** THE ROOMS THAT DO NOT READ (MICRO-DTC6): each open fault with its room, its
 *  title, since when, the error and what to do — and, when an earlier revision
 *  still reads, the button that brings it back. The button is the operator's
 *  gesture: the room's name is typed again, and nothing starts by itself. */
function roomFaults(faults, again, canRepair) {
  const box = document.createElement("section");
  box.className = "card";
  box.style.marginBottom = "18px";
  const open = (faults && faults.open) || [];
  const past = (faults && faults.history) || [];
  box.innerHTML = `<h2>${escapeHtml(t("health.faults.title"))}
      ${open.length ? `<span class="tag bad">${open.length}</span>` : ""}</h2>
    <p class="muted small">${escapeHtml(t("health.faults.lead"))}</p>`;
  if (!open.length) {
    const fine = document.createElement("p");
    fine.textContent = t("health.faults.none");
    box.appendChild(fine);
  }
  for (const fault of open) {
    const row = document.createElement("div");
    row.className = "warn-row";
    row.style.margin = "10px 0";
    row.innerHTML = `<p><b>${escapeHtml(fault.title || fault.room)}</b>
        <span class="mono small">${escapeHtml(fault.room)}</span>
        · ${escapeHtml(t("health.faults.since"))} ${escapeHtml(fault.since)}
        · ${escapeHtml(t("health.faults.failures"))}: ${escapeHtml(fault.failures)}</p>
      <p class="small">${escapeHtml(t("health.faults.error"))}: <span class="mono">${escapeHtml(fault.error)}</span></p>
      <p class="small">${escapeHtml(t("health.faults.todo"))}: ${escapeHtml(fault.what_to_do)}</p>`;
    const n = fault.last_readable_revision;
    if (n !== null && n !== undefined) {
      const act = document.createElement("button");
      act.className = "warn";
      act.textContent = t("health.faults.restore", { n });
      act.addEventListener("click", async () => {
        if (!confirmTyped(t("health.faults.restore.what", { n }), fault.room)) return;
        try {
          const done = await api.post(
            `/admin/rooms/${encodeURIComponent(fault.room)}/restore-revision`,
            { revision: n, confirm_room_id: fault.room });
          say(done.reads ? t("health.faults.restored", { n, m: done.revision })
            : t("health.faults.restored.unread", { n }), done.reads ? "info" : "warn");
          void again();
        } catch (error) {
          say(error.message, "error");
        }
      });
      row.appendChild(act);
    }
    if (canRepair) row.appendChild(repairButton(fault.room, again));
    box.appendChild(row);
  }
  if (canRepair) box.appendChild(diagnoseAny(again));
  if (past.length) {
    const list = document.createElement("details");
    list.innerHTML = `<summary>${escapeHtml(t("health.faults.history"))} (${past.length})</summary>
      <ul class="small">${past.map((f) => `<li><span class="mono">${escapeHtml(f.room)}</span>
        ${escapeHtml(f.since)} → ${escapeHtml(t("health.faults.closed"))} ${escapeHtml(f.closed)}
        · ${escapeHtml(f.error)}</li>`).join("")}</ul>`;
    box.appendChild(list);
  }
  return box;
}

/** REPAIRING A ROOM (MICRO-RIP2): the button under a fault (the DTC6 warning
 *  leads here), and a field to diagnose any room by its id. */
function repairButton(room, again) {
  const wrap = document.createElement("div");
  const open = document.createElement("button");
  open.textContent = t("health.repair.open");
  const panel = document.createElement("div");
  open.addEventListener("click", async () => {
    panel.innerHTML = "";
    try {
      panel.appendChild(await repairPanel(room, again));
    } catch (error) {
      say(error.message, "error");
    }
  });
  wrap.appendChild(open);
  wrap.appendChild(panel);
  return wrap;
}

function diagnoseAny(again) {
  const form = document.createElement("form");
  form.style.marginTop = "12px";
  form.innerHTML = `<label class="small">${escapeHtml(t("health.repair.diagnose"))}
      <input name="room" class="mono" placeholder="${escapeHtml(t("health.repair.diagnose.placeholder"))}"></label>
    <button type="submit">${escapeHtml(t("health.repair.open"))}</button>
    <div class="panel"></div>`;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const room = form.elements.room.value.trim();
    const panel = form.querySelector(".panel");
    panel.innerHTML = "";
    if (!room) return;
    try {
      panel.appendChild(await repairPanel(room, again));
    } catch (error) {
      say(error.message, "error");
    }
  });
  return form;
}

/** The diagnosis of one room, its ways back, and the gesture. The confirmation
 *  carries the diagnosis's `basis` and the chosen way's digest: if the room
 *  changed meanwhile, the node refuses it and the page says so. */
async function repairPanel(room, again) {
  const report = await api.get(`/rooms/${encodeURIComponent(room)}/repair`);
  const box = document.createElement("div");
  box.className = "card";
  box.style.margin = "10px 0";
  const current = report.current || {};
  const live = report.live || {};
  box.innerHTML = `<h3>${escapeHtml(t("health.repair.title", { room: report.title || room }))}</h3>
    <p class="muted small">${escapeHtml(t("health.repair.lead"))}</p>
    <p class="small">${escapeHtml(t("health.repair.current"))}:
      ${current.revision == null ? "" : `rev. ${escapeHtml(current.revision)} ·`}
      <span class="tag ${current.reads ? "good" : "bad"}">${escapeHtml(t(current.reads
        ? "health.repair.reads" : "health.repair.unreadable"))}</span>
      ${current.error ? `<span class="mono">${escapeHtml(current.error)}</span>` : ""}</p>
    <p class="small">${escapeHtml(t("health.repair.findings"))}:</p>
    <ul class="small">${(report.findings || []).map((f) => `<li><span class="mono">${escapeHtml(f.code)}</span>
      (${escapeHtml(f.severity)}) ${escapeHtml(f.message)}</li>`).join("")
      || `<li>${escapeHtml(t("health.repair.none"))}</li>`}</ul>
    <p class="small">${escapeHtml(t("health.repair.earlier"))}:
      ${(report.earlier_revisions || []).map((r) => `rev. ${escapeHtml(r.revision)}
        <span class="tag ${r.reads ? "good" : "bad"}">${escapeHtml(t(r.reads
          ? "health.repair.reads" : "health.repair.unreadable"))}</span>`).join(" ")
        || escapeHtml(t("health.repair.none"))}</p>
    <p class="small">${escapeHtml(t("health.repair.live"))}: ${escapeHtml(live.open
      ? t("health.repair.live.open", { members: live.members, unsaved: live.unsaved })
      : t("health.repair.live.none"))}</p>
    <h4>${escapeHtml(t("health.repair.methods"))}</h4>`;
  for (const way of report.methods || []) {
    const row = document.createElement("div");
    row.className = way.available ? "" : "muted";
    row.style.margin = "8px 0";
    const saved = Object.entries(way.saved || {}).map(([graph, n]) =>
      `${escapeHtml(graph)}: ${escapeHtml(n.nodes)} / ${escapeHtml(n.edges)}`).join(" · ");
    row.innerHTML = `<p><b>${escapeHtml(t("health.repair.method." + way.method))}</b>
        ${way.method === report.recommended
          ? `<span class="tag good">${escapeHtml(t("health.repair.recommended"))}</span>` : ""}
        ${way.available ? "" : `<span class="tag muted">${escapeHtml(t("health.repair.unavailable"))}</span>`}</p>
      ${way.available ? "" : `<p class="small">${escapeHtml(way.why_not)}</p>`}
      ${(way.notes || []).map((n) => `<p class="small muted">${escapeHtml(n)}</p>`).join("")}
      ${saved ? `<p class="small">${escapeHtml(t("health.repair.saved"))}: ${saved}</p>` : ""}
      ${(way.lost || []).length ? `<details class="small"><summary>${escapeHtml(t("health.repair.lost"))}
        (${way.lost.length})</summary><ul>${way.lost.map((l) => `<li>${escapeHtml(l.what)}</li>`).join("")}</ul></details>` : ""}
      ${(way.held || []).length ? `<details class="small" open><summary>${escapeHtml(t("health.repair.held"))}
        (${way.held.length})</summary><ul>${way.held.map((h) => `<li><span class="mono">${escapeHtml(h.digest)}</span>
        ${escapeHtml(h.why)}</li>`).join("")}</ul></details>` : ""}`;
    if (way.available) {
      const act = document.createElement("button");
      act.className = "warn";
      act.textContent = t("health.repair.apply");
      act.addEventListener("click", async () => {
        if (!confirmTyped(t("health.repair.apply.what"), room)) return;
        try {
          await api.post(`/rooms/${encodeURIComponent(room)}/repair/apply`, {
            confirm_room_id: room, method: way.method,
            basis: report.basis, sha256: way.sha256,
          });
          say(t("health.repair.applied"), "info");
          void again();
        } catch (error) {
          say(error.message, "error");
        }
      });
      row.appendChild(act);
    }
    box.appendChild(row);
  }
  if ((report.repairs || []).length) {
    const past = document.createElement("details");
    past.innerHTML = `<summary>${escapeHtml(t("health.repair.repairs"))} (${report.repairs.length})</summary>
      <ul class="small">${report.repairs.map((r) => `<li>${escapeHtml(r.at)} · ${escapeHtml(r.by || "—")}
        (${escapeHtml(r.as)}) · ${escapeHtml(r.method)} · rev. ${escapeHtml(r.from && r.from.revision)}
        → ${escapeHtml(r.to && r.to.revision)} · ${escapeHtml((r.lost || []).length)}
        ${escapeHtml(t("health.repair.lost"))}</li>`).join("")}</ul>`;
    box.appendChild(past);
  }
  return box;
}

/** THE FILES A REPAIR KEEPS CLOSED (MICRO-RIP2): the operator sees the list;
 *  a person opens a file again by typing the room's name. */
function heldFiles(held, again) {
  const box = document.createElement("section");
  box.className = "card";
  box.style.marginBottom = "18px";
  const list = held || [];
  box.innerHTML = `<h2>${escapeHtml(t("health.repair.held.title"))}
      ${list.length ? `<span class="tag bad">${list.length}</span>` : ""}</h2>
    <p class="muted small">${escapeHtml(t("health.repair.held.lead"))}</p>`;
  if (!list.length) {
    const fine = document.createElement("p");
    fine.textContent = t("health.repair.held.none");
    box.appendChild(fine);
    return box;
  }
  for (const file of list) {
    const row = document.createElement("div");
    row.className = "warn-row";
    row.innerHTML = `<p class="small"><span class="mono">${escapeHtml(file.room)}</span>
      · <span class="mono">${escapeHtml(file.digest)}</span> · ${escapeHtml(file.since)}
      — ${escapeHtml(file.why)}</p>`;
    const act = document.createElement("button");
    act.textContent = t("health.repair.release");
    act.addEventListener("click", async () => {
      if (!confirmTyped(t("health.repair.release.what"), file.room)) return;
      try {
        await api.post(`/rooms/${encodeURIComponent(file.room)}/repair/release`,
          { confirm_room_id: file.room, digests: [file.digest] });
        say(t("health.repair.released"), "info");
        void again();
      } catch (error) {
        say(error.message, "error");
      }
    });
    row.appendChild(act);
    box.appendChild(row);
  }
  return box;
}

/** WHAT KIND OF NODE THIS IS (30 Oct 2026, `app/node_kind.py`): the kind the
 *  node declares, and what it lacks for that kind, in sentences. Advice, except
 *  the one rule the server enforces (no test people on an institutional node). */
/** LA CLASSE DEL NODO (29 dic 2026, `app/node_class.py`): «questa macchina è
 *  un nodo di classe B», che cosa aspettarsi, il tempo dei comandi MISURATO
 *  qui (non quello della tabella), la macchina come il nodo la legge e quello
 *  che non sa. Le frasi di «che cosa aspettarsi» e delle note vengono dal
 *  server in italiano e inglese: le soglie e le loro parole stanno in un posto
 *  solo. Il bottone rifà il collaudo, in sottofondo, e la pagina lo segue. */
function classCard(r, again) {
  const box = document.createElement("section");
  box.className = "k-card";
  box.style.marginBottom = "18px";
  const lang = LOCALE === "it" ? "it" : "en";
  const name = r.class === "below_a" ? t("health.class.below") : t("health.class.is", { c: r.class });
  const basis = t(`health.class.basis.${r.basis}`);
  const probe = r.probe_is_here && r.probe ? r.probe : null;
  const secs = (x) => (x == null ? "—" : Number(x).toLocaleString(LOCALE, { maximumFractionDigits: 2 }) + " s");
  const gib = (b) => (b == null ? t("health.class.unknown") : (b / 1073741824).toLocaleString(LOCALE, { maximumFractionDigits: 1 }) + " GB");
  const yes = (v) => (v === true ? t("health.class.yes") : v === false ? t("health.class.no") : t("health.class.tbm"));
  const e = r.expect || {};
  const m = r.machine || {};
  const gpu = m.gpu || {};
  const gpuText = gpu.state === "seen"
    ? (gpu.devices || []).map((d) => `${d.name}${d.memory_bytes ? " · " + gib(d.memory_bytes) : ""}`).join(", ")
    : gpu.state === "none" ? t("health.class.gpu.none") : t("health.class.unknown");
  const mem = m.memory || {};
  const memText = mem.limit_bytes
    ? t("health.class.mem.limit", { limit: gib(mem.limit_bytes), machine: gib(mem.machine_bytes) })
    : gib(mem.bytes);
  const disk = m.disk || {};
  const runs = probe ? (probe.runs || []).map((x) =>
    `${escapeHtml(x.file)} (${secs(x.audio_s)} → ${secs(x.seconds)})`).join(" · ") : "";
  box.innerHTML = `<span class="k-k">${escapeHtml(t("health.class.label"))}</span>
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
      <b style="font-size:1.25rem">${escapeHtml(name)}</b>
      <span class="tag ${r.basis === "probe" ? "good" : "muted"}" style="width:auto">${escapeHtml(basis)}</span>
      ${r.provisional ? `<span class="tag warn" style="width:auto">${escapeHtml(t("health.class.provisional"))}</span>` : ""}
    </div>
    <ul style="margin:8px 0">${((e.expect || {})[lang] || []).map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>
    <p class="small">${escapeHtml(t("health.class.commands"))}: <b>${escapeHtml(probe
      ? t("health.class.measured", { s: secs(probe.seconds), when: String(probe.at || "").slice(0, 10) })
      : t("health.class.notMeasured"))}</b>
      · ${escapeHtml(t("health.class.table"))} ${escapeHtml((e.probe_said || {})[lang] || "—")}
      · ${escapeHtml(t("health.class.mode"))} <span class="mono">${escapeHtml(e.commands || "—")}</span>
      · ${escapeHtml(t("health.class.diary"))} ${escapeHtml(yes(e.diary))}
      · ${escapeHtml(t("health.class.localModel"))} ${escapeHtml(yes(e.local_model))}</p>
    ${runs ? `<p class="muted small">${escapeHtml(t("health.class.runs", { engine: probe.engine || "—" }))} ${runs}</p>` : ""}
    ${(r.notes || []).map((n) => `<p class="k-note ${n.level === "info" ? "" : "bad"}">${escapeHtml(n[lang] || n.en)}</p>`).join("")}
    <details class="small" style="margin-top:8px"><summary>${escapeHtml(t("health.class.machine"))}</summary>
      <p>${escapeHtml(t("health.class.cpu"))}: <b>${escapeHtml((m.cpu || {}).model || t("health.class.unknown"))}</b>
        · ${escapeHtml(t("health.class.cpus"))}: <b>${escapeHtml((m.cpu || {}).cpus ?? t("health.class.unknown"))}</b>
        · ${escapeHtml(m.arch || "")} · ${escapeHtml(m.os || "")}${m.container ? " · " + escapeHtml(t("health.class.container")) : ""}${m.wsl ? " · WSL" : ""}</p>
      <p>${escapeHtml(t("health.class.memory"))}: <b>${escapeHtml(memText)}</b>
        · GPU: <b>${escapeHtml(gpuText)}</b>
        · ${escapeHtml(t("health.class.disk"))}: <b>${escapeHtml(disk.known ? human(disk.free) : t("health.class.unknown"))}</b></p>
      ${(m.unknown || []).map((u) => `<p class="muted">${escapeHtml(u[lang] || u.en)}</p>`).join("")}
      <p class="muted">${escapeHtml(t("health.class.thresholds", { v: (r.thresholds || {}).version || "" }))}</p>
    </details>`;
  const act = document.createElement("button");
  act.textContent = r.running ? t("health.class.running") : t("health.class.probe");
  act.disabled = Boolean(r.running) || !(r.engine && r.engine.declared);
  if (!(r.engine && r.engine.declared)) act.title = t("health.class.noEngine");
  act.addEventListener("click", async () => {
    act.disabled = true;
    act.textContent = t("health.class.running");
    try {
      await api.post("/admin/node-class/probe", {});
      for (let i = 0; i < 60; i += 1) {
        await new Promise((ok) => setTimeout(ok, 3000));
        const now = await api.get("/admin/node-class");
        if (!now.running) break;
      }
    } catch (error) {
      say(error.message, "bad");
    }
    again();
  });
  box.appendChild(act);
  return box;
}

function kindCard(kind) {
  const box = document.createElement("section");
  box.className = "k-card";
  box.style.marginBottom = "18px";
  const word = LOCALE === "it" ? kind.word_it : kind.word_en;
  const lines = (kind.checks || []).map((c) =>
    `<p class="k-note ${c.level === "info" ? "" : "bad"}">${escapeHtml(LOCALE === "it" ? c.it : c.en)}</p>`).join("");
  box.innerHTML = `<span class="k-k">${escapeHtml(t("health.kind.label"))}</span>
    <b style="font-size:1.1rem">${escapeHtml(word)}</b>
    ${lines || `<p class="k-note">${escapeHtml(t("health.kind.fine"))}</p>`}`;
  return box;
}

/** WHO MANAGES THIS NODE, and whose child it is (1 Jan 2027, MICRO-angolo-1).
 *  One free line written here by the manager — a person or an office — empty
 *  until somebody writes it, never filled from the register's operators. The
 *  sentence beside it says the truth that matters: the card is public. */
function nodeCard(card, again) {
  const box = document.createElement("section");
  box.className = "k-card node-card";
  box.style.marginBottom = "18px";
  const said = (card.managed_by && card.managed_by.text) || "";
  const parent = card.parent || "";
  box.innerHTML = `<span class="k-k">${escapeHtml(t("health.card.label"))}</span>
    <p class="node-card-parent">${escapeHtml(parent ? t("health.card.parent", { name: parent }) : t("health.card.noParent"))}</p>
    <label class="node-card-managed"><b>${escapeHtml(t("health.card.managedBy"))}</b><br>
      <input name="managed_by" type="text" maxlength="${Number(card.managed_by_max) || 160}"
        value="${escapeHtml(said)}" placeholder="${escapeHtml(t("health.card.placeholder"))}"
        autocomplete="off" style="width:100%;max-width:36rem"></label>
    <p class="k-note node-card-public">${escapeHtml(t("health.card.public"))}</p>
    <div class="k-acts"></div>`;
  const input = box.querySelector("input[name=managed_by]");
  box.querySelector(".k-acts").appendChild(button(t("health.card.save"), async () => {
    try {
      await api.put("/admin/node-card", { managed_by: input.value });
      toast(t("health.card.saved"));
    } catch (error) { toast(error.message, "bad"); }
    await again();
  }, "pri"));
  return box;
}

/** The kind, beside the console's name in the bar: one glance says which node
 *  this is. `/v1/node` is public, so this needs nobody signed in. */
api.get("/node").then((node) => {
  const sub = document.getElementById("app-sub");
  const words = { personal: t("health.kind.personal"), field: t("health.kind.field"),
    institutional: t("health.kind.institutional") };
  if (sub && words[node.kind]) sub.textContent = words[node.kind];
}).catch(() => {});

/** What a probe learned, when it learned anything worth a line: a bucket's size,
 *  the number of signing keys a realm published. Never a secret — the endpoint
 *  does not send one. */
function factsRow(check) {
  const facts = check.facts || {};
  const keys = Object.keys(facts);
  if (!keys.length) return null;
  const row = document.createElement("tr");
  const cell = document.createElement("td");
  cell.colSpan = 5;
  cell.className = "muted small";
  cell.innerHTML = keys.map((key) => {
    let value = facts[key];
    if (key === "bytes") value = human(value);
    if (key === "truncated" && value) {
      // The cap is SAID. A count that stopped at the cap and did not say so
      // would be a wrong number wearing a right one's clothes.
      return `<b>counted the first ${escapeHtml(facts.count_cap)} objects only</b>`;
    }
    if (key === "truncated" || key === "count_cap") return "";
    // `speaks` and `capabilities` are objects: in words, not «[object Object]»
    return `${escapeHtml(key)}: <b>${escapeHtml(versionText(value))}</b>`;
  }).filter(Boolean).join(" · ");
  row.appendChild(cell);
  return row;
}

function human(bytes) {
  const n = Number(bytes) || 0;
  const units = ["B", "kB", "MB", "GB", "TB"];
  let i = 0;
  let value = n;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value < 10 && i ? value.toFixed(1) : Math.round(value)} ${units[i]}`;
}

/** The versions, in one place — the anteroom of the drift panel. Showing them
 *  here is not the drift check: that one compares this node's numbers with what
 *  the consumers speak, and it needs the consumers. This is the half that is
 *  already knowable. */
/** A value of the versions table, said in words. `speaks` and `capabilities`
 *  are OBJECTS, and printed as they were they read «[object Object]» (the CNR
 *  node, 28 Dec 2026): an object becomes «key value» pairs, a yes/no becomes
 *  the list of what it can do and, apart, what it cannot. */
export function versionText(value) {
  if (value == null || value === "") return "—";
  if (Array.isArray(value)) return value.map(versionText).join(", ") || "—";
  if (typeof value !== "object") return String(value);
  const entries = Object.entries(value);
  if (!entries.length) return "—";
  if (entries.every(([, v]) => typeof v === "boolean")) {
    const yes = entries.filter(([, v]) => v).map(([k]) => k.replace(/_/g, " "));
    const no = entries.filter(([, v]) => !v).map(([k]) => k.replace(/_/g, " "));
    return (yes.join(", ") || "—") + (no.length ? ` · not: ${no.join(", ")}` : "");
  }
  return entries.map(([k, v]) => `${k.replace(/_/g, " ")} ${versionText(v)}`).join(" · ");
}

function versions(versions) {
  const box = document.createElement("section");
  box.className = "card";
  const rows = Object.entries(versions || {})
    .map(([key, value]) => `<tr><td>${escapeHtml(key.replace(/_/g, " "))}</td>
      <td class="mono">${escapeHtml(versionText(value))}</td></tr>`).join("");
  box.innerHTML = `<h2>Versions in view</h2>
    <p class="muted">What this node speaks. A future <em>drift</em> panel compares
      these with what its consumers speak (EMStudio, EMtools, the chatbot) —
      these are the ones already knowable from here.</p>
    <table>${rows}</table>`;
  return box;
}

register({ id: "health", title: () => t("health.title"), render });
