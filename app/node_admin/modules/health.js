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
 * Read-mostly: the one action is bringing back an earlier revision of a room
 * that does not read (MICRO-DTC6), gated by typing the room's name again. A
 * "flush the IIIF cache" button is not needed yet — a console that grows
 * actions before somebody asks grows the wrong ones.
 */
import { api, confirmTyped, escapeHtml, register, say } from "../console.js";
import { LOCALE, t } from "../i18n.js";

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
  const [report, kind] = await Promise.all([
    api.get("/admin/health"), api.get("/admin/node-kind").catch(() => null),
  ]);
  root.innerHTML = "";
  if (kind) root.appendChild(kindCard(kind));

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
  root.appendChild(roomFaults(report.room_faults, () => render(root)));
  root.appendChild(versions(report.versions));
}

/** THE ROOMS THAT DO NOT READ (MICRO-DTC6): each open fault with its room, its
 *  title, since when, the error and what to do — and, when an earlier revision
 *  still reads, the button that brings it back. The button is the operator's
 *  gesture: the room's name is typed again, and nothing starts by itself. */
function roomFaults(faults, again) {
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
    box.appendChild(row);
  }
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

/** WHAT KIND OF NODE THIS IS (30 Oct 2026, `app/node_kind.py`): the kind the
 *  node declares, and what it lacks for that kind, in sentences. Advice, except
 *  the one rule the server enforces (no test people on an institutional node). */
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
    return `${escapeHtml(key)}: <b>${escapeHtml(String(value))}</b>`;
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
function versions(versions) {
  const box = document.createElement("section");
  box.className = "card";
  const rows = Object.entries(versions || {})
    .map(([key, value]) => `<tr><td>${escapeHtml(key.replace(/_/g, " "))}</td>
      <td class="mono">${escapeHtml(value ?? "—")}</td></tr>`).join("");
  box.innerHTML = `<h2>Versions in view</h2>
    <p class="muted">What this node speaks. A future <em>drift</em> panel compares
      these with what its consumers speak (EMStudio, EMtools, the chatbot) —
      these are the ones already knowable from here.</p>
    <table>${rows}</table>`;
  return box;
}

register({ id: "health", title: () => t("health.title"), render });
