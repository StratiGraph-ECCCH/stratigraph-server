/**
 * La pagina della cartolina: legge iD, nome e codice dal frammento e lascia
 * scegliere la password (E.D., 29 dicembre 2026). Vedi `enrol.html` e
 * `app/field_entry.py`.
 */
import { t } from "./i18n.js";

const BASE = window.location.pathname.replace(/\/home(\/.*)?$/, "") + "/v1";

/** Il frammento della cartolina: `v=1&id=…&n=…&c=…`. */
export function readCard(hash) {
  const q = new URLSearchParams(String(hash || "").replace(/^#/, ""));
  return { v: q.get("v") || "", orcid: q.get("id") || "", name: q.get("n") || "",
           code: q.get("c") || "" };
}

const card = readCard(window.location.hash);
// il codice non resta nella barra degli indirizzi né nella cronologia
try { history.replaceState(null, "", window.location.pathname); } catch { /* niente */ }

const $ = (id) => document.getElementById(id);
const form = $("enrol-form");

async function start() {
  let min = 4;
  try {
    const node = await (await fetch(BASE + "/node")).json();
    min = node?.sign_in?.min_length || min;
  } catch { /* il nodo risponde alla rotta, e la rotta dirà il minimo */ }
  if (!card.orcid || !card.code) {
    $("enrol-hello").textContent = t("enrol.nocard");
    $("enrol-why").textContent = t("enrol.nocard.why");
    return;
  }
  $("enrol-hello").textContent = card.name ? t("enrol.hello", { name: card.name }) : t("enrol.helloAnon");
  $("enrol-why").textContent = t("enrol.why", { min });
  $("enrol-pw-label").textContent = t("enrol.pw");
  $("enrol-again-label").textContent = t("enrol.again");
  $("enrol-go").textContent = t("enrol.go");
  form.querySelectorAll("input").forEach((i) => { i.minLength = min; });
  form.hidden = false;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const said = $("enrol-said");
  const pw = form.elements.password.value;
  if (pw !== form.elements.again.value) { said.textContent = t("enrol.differ"); return; }
  said.textContent = "";
  let answer, got;
  try {
    answer = await fetch(BASE + "/enrol", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ orcid: card.orcid, code: card.code, password: pw }),
    });
    got = await answer.json().catch(() => ({}));
  } catch (error) { said.textContent = error.message; return; }
  if (!answer.ok) { said.textContent = String(got.detail || answer.status); return; }
  form.hidden = true;
  $("enrol-done").hidden = false;
  $("enrol-done").textContent = t("enrol.done", { name: card.name || card.orcid });
  const into = $("enrol-in");
  into.hidden = false;
  into.textContent = t("enrol.in");
});

void start();
