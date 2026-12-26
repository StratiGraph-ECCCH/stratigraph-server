/**
 * MODULE · Problems — the node's register of problems (MICRO-DTC8, point 4;
 * E.D. 26 Dec 2026: «un log sul server sta registrando tutti i problemi così
 * che mi aiuti in futuro quando siamo operativi?»).
 *
 * One line per problem, however many times it happened: case number, kind,
 * level, first and last time, how many times, the node's version, the route.
 * Opening a line shows its message and its trace. Filters (open / resolved /
 * all, kind, level, words), «Resolved» — and a resolved problem that comes back
 * opens again by itself, which the line says. «Export» hands over ONE file that
 * a person and an assistant can both read.
 *
 * MICRO-DTC9: the errors the TOOLS sent (EMStudio, with the person's consent)
 * are told apart from the node's own — a filter «node / tools», a «tool» tag
 * with its name, and the TOOL's version in the version column (the node's
 * version beside it means nothing for an error that happened in EMStudio).
 *
 * Only the node's operator (`GET /v1/admin/problems`).
 */
import { api, escapeHtml, register } from "../console.js";
import { button, head, tag, toast } from "../kit.js";
import { t } from "../i18n.js";

const KINDS = ["", "http", "log", "room_fault", "sync", "lifecycle", "client"];
const LEVELS = ["", "ERROR", "WARNING", "INFO"];
const LEVEL_TAG = { ERROR: "bad", CRITICAL: "bad", WARNING: "warn", INFO: "" };
const ORIGINS = ["", "node", "tools"];
const state = { status: "open", origin: "", kind: "", level: "", q: "" };

function query() {
  const p = new URLSearchParams();
  for (const [key, value] of Object.entries(state)) if (value) p.set(key, value);
  return p.toString();
}

async function render(root) {
  const said = await api.get(`/admin/problems?${query()}`);
  const reg = said.register || {};
  root.innerHTML = "";
  const exportButton = button(t("problems.export"), async () => {
    try { await api.download(`/admin/problems/export?${query()}`, "problems.md"); }
    catch (error) { toast(error.message, "bad"); }
  });
  head(root, t("problems.title"), escapeHtml(t("problems.lead", {
    store: reg.store || "—", days: reg.keep_days ?? "—", max: reg.max_entries ?? "—",
  })), [exportButton]);

  const tools = document.createElement("p");
  tools.className = "k-faint small";
  tools.textContent = reg.clients
    ? t("problems.tools.on", { days: reg.client_keep_days ?? "—" })
    : t("problems.tools.off");
  root.appendChild(tools);

  if (reg.write_failures || reg.dropped || reg.durable === false) {
    const warn = document.createElement("p");
    warn.className = "warn-row small";
    warn.textContent = [
      reg.durable === false ? t("problems.notDurable") : "",
      reg.write_failures ? t("problems.writeFailures", { n: reg.write_failures,
        last: reg.last_failure || "" }) : "",
      reg.dropped ? t("problems.dropped", { n: reg.dropped }) : "",
    ].filter(Boolean).join(" · ");
    root.appendChild(warn);
  }

  root.appendChild(filters(root));

  const table = document.createElement("div");
  table.className = "k-tw";
  table.innerHTML = `<table class="k-table"><thead><tr>
      <th>${escapeHtml(t("problems.col.case"))}</th>
      <th>${escapeHtml(t("problems.col.what"))}</th>
      <th class="num">${escapeHtml(t("problems.col.count"))}</th>
      <th>${escapeHtml(t("problems.col.first"))}</th>
      <th>${escapeHtml(t("problems.col.last"))}</th>
      <th>${escapeHtml(t("problems.col.version"))}</th><th></th></tr></thead>
    <tbody></tbody></table>`;
  const body = table.querySelector("tbody");
  if (!said.problems.length) {
    body.innerHTML = `<tr><td colspan="7" class="k-faint">${escapeHtml(t("problems.none"))}</td></tr>`;
  }
  for (const p of said.problems) body.appendChild(row(p, root));
  root.appendChild(table);
}

function filters(root) {
  const form = document.createElement("form");
  form.className = "k-actions";
  form.style.margin = "10px 0";
  const option = (value, label, chosen) =>
    `<option value="${escapeHtml(value)}"${value === chosen ? " selected" : ""}>${escapeHtml(label)}</option>`;
  form.innerHTML = `
    <select name="status">${["open", "resolved", "all"].map((s) =>
      option(s, t(`problems.status.${s}`), state.status)).join("")}</select>
    <select name="origin">${ORIGINS.map((o) =>
      option(o, t(`problems.origin.${o || "any"}`), state.origin)).join("")}</select>
    <select name="kind">${KINDS.map((k) =>
      option(k, k ? t(`problems.kind.${k}`) : t("problems.kind.any"), state.kind)).join("")}</select>
    <select name="level">${LEVELS.map((l) =>
      option(l, l || t("problems.level.any"), state.level)).join("")}</select>
    <input name="q" placeholder="${escapeHtml(t("problems.search"))}" value="${escapeHtml(state.q)}">
    <button type="submit" class="k-btn">${escapeHtml(t("problems.filter"))}</button>`;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const data = new FormData(form);
    for (const key of Object.keys(state)) state[key] = String(data.get(key) || "");
    void render(root);
  });
  form.querySelectorAll("select").forEach((s) =>
    s.addEventListener("change", () => form.requestSubmit()));
  return form;
}

function row(p, root) {
  const tr = document.createElement("tr");
  const reopened = p.reopened ? ` ${tag(t("problems.reopened", { n: p.reopened }), "warn")}` : "";
  const resolved = p.status === "resolved" ? ` ${tag(t("problems.status.resolved"))}` : "";
  const fromTool = p.kind === "client";
  const d = p.detail || {};
  const toolTag = fromTool ? ` ${tag(t("problems.tool", { tool: d.tool || p.logger || "?" }), "warn")}` : "";
  const version = fromTool
    ? `<span title="${escapeHtml(t("problems.toolVersion"))}">${escapeHtml(d.tool_version || "—")}</span>
       <div class="k-faint">${escapeHtml(t("problems.toolVersion"))}</div>`
    : escapeHtml(p.node_version || "—");
  tr.innerHTML = `
    <td class="k-mono">${escapeHtml(p.case)}</td>
    <td>${tag(p.level, LEVEL_TAG[p.level] || "")} ${fromTool ? "" : tag(t(`problems.kind.${p.kind}`) || p.kind)}${toolTag}${reopened}${resolved}
      <div class="small">${escapeHtml(p.message)}</div>
      ${p.route ? `<div class="k-faint k-mono small">${escapeHtml(p.route)}</div>` : ""}</td>
    <td class="num">${escapeHtml(p.count)}</td>
    <td class="small">${escapeHtml(p.first_seen || "—")}</td>
    <td class="small">${escapeHtml(p.last_seen || "—")}</td>
    <td class="k-mono small">${version}</td>
    <td class="k-acts"></td>`;
  const acts = tr.querySelector(".k-acts");
  acts.appendChild(button(t("problems.open"), async () => {
    const next = tr.nextElementSibling;
    if (next && next.classList.contains("problem-detail")) { next.remove(); return; }
    try {
      const full = await api.get(`/admin/problems/${encodeURIComponent(p.case)}`);
      tr.after(detail(full));
    } catch (error) { toast(error.message, "bad"); }
  }));
  const verb = p.status === "resolved" ? "reopen" : "resolve";
  acts.appendChild(button(t(`problems.${verb}`), async () => {
    const note = verb === "resolve" ? (window.prompt(t("problems.resolve.note")) ?? null) : "";
    if (note === null) return;
    try {
      await api.post(`/admin/problems/${encodeURIComponent(p.case)}/${verb}`, { note });
      toast(t(`problems.${verb}d`, { case: p.case }));
    } catch (error) { toast(error.message, "bad"); }
    await render(root);
  }, verb === "resolve" ? "pri" : ""));
  return tr;
}

function detail(p) {
  const tr = document.createElement("tr");
  tr.className = "problem-detail";
  const d = p.detail || {};
  const fromTool = p.kind === "client";
  const facts = fromTool ? [
    `${t("problems.tool", { tool: d.tool || p.logger || "?" })} ${d.tool_version || ""}`,
    d.system ? `${t("problems.system")}: ${d.system}` : "",
    d.gesture ? `${t("problems.gesture")}: ${d.gesture}` : "",
    d.consent_at ? `${t("problems.consentAt")}: ${d.consent_at}` : "",
    d.same_as ? `${t("problems.sameAs")}: ${d.same_as}` : "",
    d.sender ? `${t("problems.sender")}: ${d.sender}` : "",
    p.status === "resolved" ? `${t("problems.resolvedAt")}: ${p.status_at || ""} ${p.status_note || ""}` : "",
  ].filter(Boolean) : [
    p.logger ? `${t("problems.logger")}: ${p.logger}` : "",
    p.status_code ? `${t("problems.statusCode")}: ${p.status_code}` : "",
    (p.versions || []).length ? `${t("problems.versions")}: ${p.versions.join(", ")}` : "",
    p.status === "resolved" ? `${t("problems.resolvedAt")}: ${p.status_at || ""} ${p.status_note || ""}` : "",
    Object.keys(p.detail || {}).length ? JSON.stringify(p.detail) : "",
  ].filter(Boolean);
  tr.innerHTML = `<td colspan="7">
    <p class="small">${facts.map(escapeHtml).join(" · ")}</p>
    ${p.trace ? `<pre class="k-mono small" style="white-space:pre-wrap;max-height:24em;overflow:auto">${escapeHtml(p.trace)}</pre>`
      : `<p class="k-faint small">${escapeHtml(t("problems.noTrace"))}</p>`}</td>`;
  return tr;
}

register({ id: "problems", title: () => t("problems.title"), render });
