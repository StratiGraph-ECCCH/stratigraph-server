/**
 * THE SHELL. Everything specific to a panel lives in a module; this file only
 * knows how to (a) hold a token, (b) call the node, (c) show one module at a
 * time.
 *
 * Adding a module — the whole extension story, on purpose:
 *
 *     import { register } from "./console.js";
 *     register({ id: "corpus", title: "DTC corpus",
 *                async render(root, api) { … } });
 *
 * A module gets the panel element and an `api` that already carries the token
 * and the base path. It renders; it does not route, style the chrome, or reach
 * for the token. That is the seam the next five panels use (node health, corpus,
 * IIIF, Catalog, datamodel drift) without this file changing.
 */

import * as oidc from "./auth.js";
// Six languages, English the source. The dictionary lives HERE and the other
// faces of this server import it (`/tools/`, the showcase at `/`: `../home/
// i18n.js`) — the arrow points into the house, never out of it.
//
// The CHROME and, since 11 November 2026, the PANELS: every module asks `t()`
// with keys (it used `L(it, en)`, two languages of the six). What stays in the
// source language is a probe's own sentence — that is the NODE talking.
import { LOCALE, mountPicker, t } from "./i18n.js";

const MODULES = [];
let active = null;

/** Il nome di un modulo, nella lingua di ADESSO. Un modulo lo dichiara come
 *  funzione (`title: () => t("people.title")`), perché una stringa calcolata
 *  alla registrazione resterebbe nella lingua in cui la pagina è nata. */
export const titleOf = (m) => (typeof m.title === "function" ? m.title() : m.title);

/** Register a module. Order of registration is the order in the nav. */
export function register(module) {
  MODULES.push(module);
  // L'ORDINE LO DICE IL MODULO (`order`, 100 se tace), non l'ordine degli
  // import: un modulo che ne importa un altro lo farebbe registrare prima
  MODULES.sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
  return module;
}

// ── the node's API, with the token attached once ────────────────────────────

/** Where the API is, derived from where this page is served from.
 *
 *  Everything from `/admin` onwards is cut, so all three of the URLs a browser
 *  actually ends up on resolve to the same API: `/admin`, `/admin/` and
 *  `/admin/index.html` — and behind a reverse proxy under a prefix (`/em/admin`)
 *  it becomes `/em/v1`, which is what the dev stack serves.
 *
 *  Measured, and it is why this is not a one-line strip of a trailing slash: at
 *  `/em/admin/index.html` the first version of this produced
 *  `/em/admin/index.html/v1` and every call 404'd — with nothing on screen but
 *  "Loading…". */
import { mountBar } from "./bar.js";
import { makeConfirm } from "./confirm.js";

//: `/home` dal 9 novembre 2026; `/admin` resta riconosciuta perché la stessa
//: cartella è ancora montata lì (come file, per chi ne importa i moduli).
const BASE = window.location.pathname.replace(/\/(home|admin)(\/.*)?$/, "") + "/v1";

let token = "";
//: the node's answer to "how does a browser sign in here" (`/v1/auth-config`)
let authConfig = null;
//: the refresh token and the timer that uses it. In memory, like the access
//: token: a refresh token in web storage is a credential that outlives the tab.
let refreshToken = "";
//: ENTRATI COL NOME (29 dic 2026, `app/field_entry.py`), o DOPO UN CAMBIO DI
//: PASSWORD (1 gen 2027): la sessione l'ha aperta il nodo col suo client
//: riservato, e il rinnovo passa da lui (`POST /v1/field-sign-in/refresh`),
//: non dal realm
let fieldSession = false;
let refreshTimer = 0;
let refreshDue = 0;
const SILENT_KEY = "sg.console.silent-tried";
//: LA VIA D'USCITA. Misurato il 7 ottobre chiedendo al DOCUMENTO e non al
//: testo: questa pagina aveva ZERO ancore. Era l'isola più isolata delle
//: cinque — chi amministra un nodo ci arriva scrivendo un indirizzo e ne esce
//: allo stesso modo.
let redrawBar = async () => {};
//: IL NOME DEL NODO, quando qualcuno gliene ha dato uno (`EM_NODE_NAME`, letto
//: dalla pubblica `/v1/node`). Vuoto quando non c'è, e allora l'intestazione
//: resta quella di prima: l'indirizzo pubblico accanto a ogni titolo sarebbe
//: rumore, non un nome scelto.
let NODE_NAME = "";

//: LA VERSIONE DEL NODO, accanto al suo nome (20 dic 2026). Era dichiarata in
//: `/v1/health` e in `/v1/node` e non la disegnava nessuna pagina: chi guarda
//: un nodo e vuole sapere che cosa ci gira doveva chiederlo a una rotta. Una
//: scritta piccola nel sottotitolo costa niente e toglie una domanda a ogni
//: segnalazione di difetto, perché «su che versione?» è sempre la prima.
let NODE_VERSION = "";

export const api = {
  base: BASE,
  get hasToken() {
    return Boolean(token);
  },
  async get(path) {
    return request("GET", path);
  },
  async post(path, body) {
    return request("POST", path, body);
  },
  async put(path, body) {
    // The member route is a PUT — "state the role, idempotently" — so the shell
    // owns the verb. A module reaching for `fetch` to get one would need the
    // token, and the token is the one thing modules must not hold.
    return request("PUT", path, body);
  },
  async del(path, body) {
    return request("DELETE", path, body);
  },
  /** Il verbo che gli altri non coprono (`PATCH /v1/me/profile`). */
  async request(method, path, body) {
    return request(method, path, body);
  },
  /** IL MIO ACCOUNT QUI (1 gen 2027, MICRO-angolo-4): un'immagine del nodo
   *  letta col gettone — un `<img src>` non lo porta — e data alla pagina come
   *  indirizzo locale. `null` quando il nodo risponde 404. */
  async picture(path) {
    const headers = {};
    if (token) headers.Authorization = `Bearer ${token}`;
    const answer = await fetch(BASE + path, { headers });
    if (answer.status === 404) return null;
    if (!answer.ok) throw new Error(`${answer.status} GET ${path}`);
    return URL.createObjectURL(await answer.blob());
  },
  /** …e un file mandato così com'è (`PUT /v1/me/picture`): il corpo è il file,
   *  il formato lo legge il nodo dai primi byte. */
  async sendFile(path, file) {
    const headers = { Accept: "application/json",
                      "Content-Type": file.type || "application/octet-stream" };
    if (token) headers.Authorization = `Bearer ${token}`;
    const answer = await fetch(BASE + path, { method: "PUT", headers, body: file });
    const payload = await answer.json().catch(() => null);
    if (!answer.ok) {
      const error = new Error(payload?.detail || `${answer.status} PUT ${path}`);
      error.status = answer.status;
      error.payload = payload;
      throw error;
    }
    return payload;
  },
  /** La sessione nuova che il nodo apre dopo una password cambiata (`POST
   *  /v1/me/password`): le altre si sono chiuse, questa continua. Vero se il
   *  nodo l'ha data; il gettone resta affare di questo file. */
  adoptTokens(got) {
    if (!got || !got.access_token) return false;
    // rinnovabile dal nodo dove il nodo lo dice (`refresh_at`): dal 1 gen 2027
    // su ogni nodo che dà password sue (campo, personale, utente di collaudo);
    // senza, il gettone vale fino alla scadenza e poi la porta chiede di
    // accedere di nuovo
    if (got.refresh_at) fieldSession = true;
    adoptSession({ token: got.access_token,
                   refresh_token: got.refresh_at ? got.refresh_token : "",
                   expires_in: got.expires_in });
    return true;
  },
  /** A FILE the node makes (MICRO-DTC8: the register of problems, exported):
   *  fetched with the token here, handed to the browser as a download. The
   *  module names the path, never touches the token. With a `body` it is a
   *  POST (the exports of the voice archive and of the AI feedback say what
   *  they are for in a body, 1 Jan 2027). */
  async download(path, fallbackName = "download", body = undefined) {
    const headers = {};
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const answer = await fetch(BASE + path, body === undefined ? { headers }
      : { method: "POST", headers, body: JSON.stringify(body) });
    if (!answer.ok) throw new Error(`${answer.status} ${await answer.text()}`);
    const said = answer.headers.get("Content-Disposition") || "";
    const name = (said.match(/filename="([^"]+)"/) || [])[1] || fallbackName;
    const url = URL.createObjectURL(await answer.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 10000);
  },
};

async function request(method, path, body, retried = false) {
  const headers = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const answer = await fetch(BASE + path, {
    method, headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await answer.text();
  let payload = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = { detail: text };
  }
  if (answer.status === 401 && token && !retried) {
    //: LA SESSIONE SCADUTA (E.D., 1 nov 2026: «quando il token è scaduto
    //: andrebbe proposto un pulsante di login again»). Prima un rinnovo
    //: silenzioso e la stessa richiesta ancora una volta — un Mac che ha
    //: dormito ha saltato il timer, non ha perso la sessione; se nemmeno
    //: così passa, la frase del nodo diventa un pulsante.
    if (await renewNow()) return request(method, path, body, true);
    sessionLapsed();
    const error = new Error(t("console.session.lapsed"));
    error.status = 401;
    error.lapsed = true;
    throw error;
  }
  if (!answer.ok) {
    // The node's own sentence, surfaced as-is. Every refusal in em-server says
    // what is missing and who can grant it; replacing that with "Error 403"
    // would throw away the only useful part.
    const error = new Error(payload?.detail || `${answer.status} ${method} ${path}`);
    error.status = answer.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

// ── chrome ─────────────────────────────────────────────────────────────────

const nav = document.getElementById("nav");
const panel = document.getElementById("panel");
const whoEl = document.getElementById("who");
const dialog = document.getElementById("ask-token");

export function html(strings, ...values) {
  // Small on purpose: escaping every interpolation is the one thing a console
  // that prints ORCIDs and room names out of a database must not get wrong.
  return strings.reduce((out, chunk, i) => {
    const value = values[i - 1];
    return out + escapeHtml(value === undefined || value === null ? "" : String(value)) + chunk;
  });
}

export function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

export function say(message, kind = "info") {
  const note = document.createElement("p");
  note.className = `note ${kind}`;
  note.textContent = message;
  panel.prepend(note);
  return note;
}

/** A deliberate action asks first, and asks with the NAME in it. */
//: LE DUE CONFERME, da un posto solo e senza dizionario dentro
//: (`confirm.js`). Ri-esportate qui perché è da qui che i moduli importano —
//: la dipendenza punta in un verso, e spostarle non lo gira.
const _confirm = makeConfirm(t);
export const confirmNamed = _confirm.confirmNamed;
export const confirmTyped = _confirm.confirmTyped;

//: LA CASA È DI TUTTI (31 ott 2026): un modulo con `everyone: true` lo vede
//: chiunque abbia firmato — le sue stanze, gli strumenti — e gli altri solo
//: l'operatore. Chi decide chi è operatore resta `/v1/admin/whoami`.
let isOperator = false;
//: un modulo `fieldOnly` (il pannello del campo, 29 dic 2026) compare solo
//: dove il nodo si dichiara da campo: altrove non avrebbe niente da fare
let NODE_KIND = "";
const visible = () => MODULES.filter((m) => (isOperator || m.everyone)
  && (!m.fieldOnly || NODE_KIND === "field"));

function drawNav() {
  nav.innerHTML = "";
  for (const module of visible()) {
    const button = document.createElement("button");
    button.className = "nav-item" + (active === module ? " on" : "");
    button.textContent = titleOf(module);
    button.addEventListener("click", () => { writeAddress(module); void show(module); });
    nav.appendChild(button);
  }  // SU QUESTO NODO: le altre facce, dalla descrizione pubblica del nodo, e la
  // guida. Al posto della vecchia barra in alto (31 ott 2026, la casa unica).
  const links = document.createElement("div");
  links.className = "nav-links";
  links.innerHTML = `<span class="nav-group">${escapeHtml(t("casa.onNode"))}</span>`;
  const add = (href, text) => {
    const a = document.createElement("a");
    a.className = "nav-item nav-out"; a.href = href; a.textContent = text;
    a.target = "_blank"; a.rel = "noopener";
    links.appendChild(a);
  };
  nav.appendChild(links);
  //: GLI STRUMENTI hanno una pagina loro (11 novembre 2026): dalla casa ci si
  //: arriva per indirizzo, nella stessa scheda, come a una stanza del nodo.
  const tools = document.createElement("a");
  tools.className = "nav-item nav-out"; tools.href = "../tools/"; tools.id = "casa-tools";
  tools.textContent = t("casa.tools");
  links.appendChild(tools);
  void nodeOffers().then((offers) => {
    const find = (re) => offers.find((o) => re.test(o.name || "") && o.url && o.state !== "off by choice");
    const cat = find(/catalog/i), chat = find(/chatbot|stratifield/i);
    //: EMSTUDIO È UNA FACCIA DI QUESTO NODO quanto il catalogo (11 novembre
    //: 2026): la colonna era scritta a mano in tre voci e lui non c'era. Il suo
    //: indirizzo lo dice il nodo (`offers` → `EM_EMSTUDIO_WEB_URL`), e la voce
    //: compare solo dove il nodo lo dichiara.
    const studio = find(/^emstudio$/i);
    if (cat) add(cat.url, t("casa.catalog"));
    if (studio) add(studio.url.replace(/\/?$/, "/"), t("casa.studio"));
    if (chat) add(chat.url.replace(/\/?$/, "/"), t("casa.field"));
    add(DOCS, t("casa.guide"));
  });
}

let offersOnce = null;
function nodeOffers() {
  offersOnce = offersOnce || api.get("/node").then((n) => n?.offers || []).catch(() => []);
  return offersOnce;
}

//: QUELLO CHE IL NODO DICE DI SÉ, chiesto una volta sola e condiviso dai
//: moduli (19 dic 2026). Serve perché più di un pannello deve sapere se questo
//: nodo dà le password di campo, e la risposta sta nel nodo — non nel tipo di
//: nodo riletto da ogni pagina. Un nodo che non risponde non spegne niente: si
//: torna al comportamento di prima, che è il comportamento del nodo da campo.
let factsOnce = null;
export function nodeFacts() {
  factsOnce = factsOnce || api.get("/node").catch(() => ({}));
  return factsOnce;
}

/** Whether this node gives people a password of its own. */
export async function fieldPasswords() {
  return (await nodeFacts())?.field_passwords !== false;
}

//: L'INDIRIZZO DI UN PANNELLO (28 dic 2026, «un solo posto per fare coppia»).
//: Un clic nel menu scrive `#<id>` nell'indirizzo, e un indirizzo `#<id>`
//: riapre quel pannello all'ingresso. Un modulo che ha preso il posto di un
//: altro lo dichiara (`aliases: ["<vecchio id>"]`): chi arriva al vecchio
//: indirizzo finisce sulla pagina nuova, che sa da dove viene (`arrived`), e
//: non in un vicolo cieco. `#room=…` resta della casa e qui non si tocca.
function asked() {
  const id = decodeURIComponent((window.location.hash || "").replace(/^#/, ""));
  if (!/^[a-z][a-z0-9-]*$/i.test(id)) return null;
  const module = visible().find((m) => m.id === id || (m.aliases || []).includes(id));
  return module ? { module, alias: module.id === id ? "" : id } : null;
}

//: …e un rimando dentro una pagina (`<a href="#health">`, 29 dic 2026) apre
//: il suo pannello senza ricaricare la console. Solo i nomi dei pannelli:
//: `#room=…` non passa da `asked()` e resta della casa.
window.addEventListener("hashchange", () => {
  const there = asked();
  if (there && there.module !== active) show(there.module, { alias: there.alias });
});

function writeAddress(module) {
  try { history.replaceState(null, "", `${window.location.pathname}${window.location.search}#${module.id}`); }
  catch { /* an address that cannot be written is not a reason to stop */ }
}

export async function show(module, arrived = {}) {
  active = module;
  drawNav();
  panel.innerHTML = `<p class="muted">${escapeHtml(t("console.loadingModule", { what: titleOf(module) }))}</p>`;
  try {
    await module.render(panel, api, arrived);
  } catch (error) {
    panel.innerHTML = "";
    if (error.lapsed) sessionLapsed();       // il pulsante, non la frase nuda
    else say(error.message, "bad");
  }
  panel.focus();
}

// ── the session ────────────────────────────────────────────────────────────

async function whoami() {
  try {
    return await api.get("/admin/whoami");
  } catch (error) {
    if (error.status === 401) return null;      // no token, or not a valid one
    // ANYTHING else is said out loud rather than thrown into a module boundary
    // where nothing shows it. A 404 here means the API is not where this page
    // thinks it is, and "Loading…" for ever is the worst way to learn that.
    panel.innerHTML = "";
    say(t("console.unreachable", { base: BASE, error: error.message }), "bad");
    return undefined;                           // …and boot() stops, quietly
  }
}

/** Keep the session alive without asking again.
 *
 *  Dev tokens last minutes, and a console that logged you out mid-panel would
 *  teach people to keep the paste box open. Refreshed at 80% of the lifetime —
 *  early enough that a slow realm does not turn into an expired token, late
 *  enough that it is not a poll. */
function scheduleRefresh(seconds) {
  window.clearTimeout(refreshTimer);
  refreshDue = 0;
  if (!refreshToken || !seconds) return;
  const wait = Math.max(15, Math.floor(seconds * 0.8)) * 1000;
  refreshDue = Date.now() + wait;
  refreshTimer = window.setTimeout(async () => {
    // Said, not swallowed: the next call would 401 and the page would look
    // broken for a reason that has nothing to do with the node.
    if (!(await renewNow())) sessionLapsed();
  }, wait);
}

/** Rinnova adesso, una volta sola anche se lo chiedono in tanti. */
let renewing = null;
async function renewNow() {
  if (!refreshToken || !authConfig) return false;
  if (!renewing) {
    const renewal = fieldSession ? fieldRefresh(refreshToken) : oidc.refresh(authConfig, refreshToken);
    renewing = renewal.then((result) => {
      renewing = null;
      if (!result.ok) return false;
      token = result.token;
      refreshToken = result.refresh_token || refreshToken;
      scheduleRefresh(result.expires_in);
      return true;
    }, () => { renewing = null; return false; });
  }
  return renewing;
}

//: IL MAC CHE SI RISVEGLIA. Safari sospende i timer mentre il computer dorme:
//: al ritorno il rinnovo programmato è già in ritardo e il token è scaduto.
//: Quando la scheda torna visibile, se il rinnovo era dovuto, si fa subito.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && refreshDue
      && Date.now() >= refreshDue) {
    renewNow().then((ok) => { if (!ok) sessionLapsed(); });
  }
});

/** La sessione è finita: una riga e un pulsante, una volta sola. */
let lapsedNote = null;
function sessionLapsed() {
  window.clearTimeout(refreshTimer);
  refreshDue = 0;
  if (lapsedNote?.isConnected) return;
  lapsedNote = say(t("console.session.lapsed"), "bad");
  lapsedNote.classList.add("lapsed");
  const again = document.createElement("button");
  again.type = "button";
  again.textContent = t("console.session.again");
  again.addEventListener("click", () => {
    // il ritorno riporta qui, con la stessa query e lo stesso #modulo
    if (authConfig?.authorization_endpoint && !fieldSession) oidc.signIn(authConfig);
    else window.location.reload();          // nodo senza realm, o entrati col nome: la porta
  });
  lapsedNote.append(" ", again);
  lapsedNote.scrollIntoView({ block: "nearest" });
}

/** Il rinnovo di una sessione aperta col nome: dal nodo, nella forma di
 *  `oidc.refresh` (`{ok, token, refresh_token, expires_in}`). */
async function fieldRefresh(rt) {
  try {
    const answer = await fetch(BASE + "/field-sign-in/refresh", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: rt }),
    });
    const got = await answer.json().catch(() => ({}));
    if (!answer.ok || !got.access_token) return { ok: false };
    return { ok: true, token: got.access_token, refresh_token: got.refresh_token,
             expires_in: got.expires_in };
  } catch { return { ok: false }; }
}

/** L'INGRESSO COL NOME (E.D., 29 dic 2026). Solo dove il nodo lo offre
 *  (`field_sign_in` in `/v1/auth-config`: un nodo da campo col client del
 *  nodo configurato). Si scrive il cognome, o il nome, e la password; il nodo
 *  trova a chi corrisponde e la prova. Due cognomi uguali si distinguono con
 *  la password, e nessun iD compare. Se la password era quella temporanea del
 *  gestore, la pagina chiede di sceglierne una propria, lì. */
function nameForm() {
  const form = document.createElement("form");
  form.className = "porta-name";
  form.id = "porta-name";
  const min = authConfig?.password_min_length || 4;
  form.innerHTML = `<p class="porta-name-why">${escapeHtml(t("porta.name.why"))}</p>
    <label>${escapeHtml(t("porta.name.who"))}<input name="who" autocomplete="username" autocapitalize="words" required></label>
    <label>${escapeHtml(t("porta.name.password"))}<input name="password" type="password" autocomplete="current-password" required></label>
    <label data-new hidden>${escapeHtml(t("porta.name.new", { min }))}<input name="new_password" type="password" autocomplete="new-password" minlength="${min}"></label>
    <button type="submit" class="porta-main">${escapeHtml(t("porta.name.go"))}</button>
    <p class="porta-name-said" role="status"></p>`;
  const said = form.querySelector(".porta-name-said");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    said.textContent = "";
    said.dataset.reason = "";
    const data = Object.fromEntries(new FormData(form));
    let answer, got;
    try {
      answer = await fetch(BASE + "/field-sign-in", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ who: data.who, password: data.password,
                               new_password: data.new_password || "" }),
      });
      got = await answer.json().catch(() => ({}));
    } catch (error) { said.textContent = error.message; return; }
    // le frasi le dice il nodo, in italiano e in inglese, con un codice per le
    // macchine (`reason`, E.D. 1 gen 2027): not_listed, wrong_password,
    // first_time, must_choose, too_many, same_name
    const phrase = got[LOCALE] || got.en || got.detail;
    if (answer.status === 409 && got.must_choose) {
      form.querySelector("[data-new]").hidden = false;
      form.querySelector("[name=new_password]").required = true;
      said.textContent = got.reason ? phrase : t("porta.name.choose");
      said.dataset.reason = got.reason || "must_choose";
      return;
    }
    if (!answer.ok || !got.access_token) {
      said.textContent = got.reason ? phrase : String(got.detail || answer.status);
      said.dataset.reason = got.reason || "";
      return;
    }
    fieldSession = true;
    adoptSession({ token: got.access_token, refresh_token: got.refresh_token,
                   expires_in: got.expires_in });
    const me = await whoami();
    if (me) await enter(me);
  });
  return form;
}

/** Take the token from a completed sign-in. */
function adoptSession(result) {
  // una firma riuscita rimette la prova silenziosa per la prossima pagina:
  // il token vive in memoria, e un link aperto in questa scheda deve entrare
  sessionStorage.removeItem(SILENT_KEY);
  token = result.token;
  refreshToken = result.refresh_token || "";
  scheduleRefresh(result.expires_in);
}

async function boot() {
  // LA BARRA PER PRIMA, prima della firma e prima di sapere chi sei: chi arriva
  // qui per sbaglio deve poter uscire, e un visitatore ne vede meno voci — non
  // una barra rotta. `read` passa dal `request` del guscio, così il token (che
  // qui non c'è ancora) resta l'affare di una sola funzione.
  redrawBar = await mountBar(document.getElementById("node-bar"), {
    read: (path) => request("GET", path), operator: false, t,
  });
  //: …e dallo stesso posto il nome del nodo, per l'intestazione
  const told = await request("GET", "/node").catch(() => null);
  NODE_NAME = String(told?.name || "");
  NODE_VERSION = String(told?.version || "");
  TRIAL = told?.trial?.on ? told.trial : null;
  NODE_KIND = String(told?.kind || "");
  if (NODE_NAME || NODE_VERSION || TRIAL) paintStrings();

  authConfig = await oidc.loadConfig(BASE).catch(() => null);

  // Coming BACK from the IdP is the first thing to check: the page is loading
  // with `?code=…` on it and there is nothing else to do until that is spent.
  if (authConfig && oidc.returningFromIdp()) {
    const result = await oidc.completeSignIn(authConfig);
    if (result.ok) adoptSession(result);
    // la prova silenziosa che non trova una sessione non è un errore: si
    // mostra la porta, e basta
    else if (!result.silent) say(t("session.incomplete", { error: result.error }), "bad");
  }

  let me = await whoami();
  if (me === undefined) return;                 // the API itself did not answer
  if (!me && authConfig?.enforcing && authConfig.authorization_endpoint
      && !oidc.returningFromIdp() && !sessionStorage.getItem(SILENT_KEY)) {
    // UNA PROVA SILENZIOSA PER SCHEDA: chi ha già firmato altrove su questo
    // nodo (StratiField, EMStudio web) entra senza vedere la porta
    sessionStorage.setItem(SILENT_KEY, "1");
    await oidc.signIn(authConfig, { silent: true });
    return;
  }
  if (!me) {
    // ASK THE REALM, not the person. The console has no login of its own — it
    // sends you to the node's own IdP and comes back with the same kind of token
    // everybody else carries. The paste box stays underneath it, for a dev stack
    // and for the day the realm is the thing that is broken.
    showSignIn();
    return;
  }
  await enter(me);
}

/**
 * Signed in — now, may you administer this node?
 *
 * The two questions stay separate, and that separation is the whole point of
 * signing in this way. WHO you are is the realm's answer; WHETHER you are an
 * operator is `/v1/admin/whoami`'s, decided server-side from a realm role or an
 * ORCID allow-list. A console that took the second question on itself would be a
 * console you could talk out of it with a devtools console.
 */
async function enter(me) {
  //: la barra segue la RISPOSTA del nodo, non la firma: «console» compare a chi
  //: la può aprire, e chi non può vede meno voci invece di una barra rotta
  void redrawBar(me.operator === true);
  whoEl.textContent = me.operator
    ? `operator${me.orcid ? " · " + me.orcid : " · dev mode"}`
    : (me.orcid || "logged in");
  isOperator = me.operator === true;
  document.body.classList.remove("porta");
  document.body.classList.add("casa");
  showSignOut();
  if (!me.operator && visible().length) {
    drawNav();
    await show(visible()[0]);
    return;
  }
  if (!me.operator) {
    panel.innerHTML = "";
    // The refusal a person can act on: the capability is not something they can
    // give themselves, so the page says who can. Note what this is NOT: a
    // failure. The sign-in worked; this identity simply does not run the node.
    say(t("console.notOperator", {
      who: me.orcid ? " as " + me.orcid : "", capability: me.capability }), "bad");
    if (authConfig?.end_session_endpoint) {
      const out = document.createElement("button");
      out.className = "ghost";
      out.textContent = t("action.signout");
      out.addEventListener("click", () => {
        token = "";
        refreshToken = "";
        window.clearTimeout(refreshTimer);
        // …of the REALM too, or the next Sign in walks straight back in on the
        // IdP's cookie — which is not what somebody signing out meant.
        window.location.assign(oidc.signOutUrl(authConfig));
      });
      panel.appendChild(out);
    }
    return;
  }
  drawNav();
  const there = asked();
  if (there) {
    writeAddress(there.module);
    await show(there.module, { alias: there.alias });
    return;
  }
  if (visible().length) await show(visible()[0]);
}

/** The signed-out screen: one button, and the fallback under it. */
function showSignIn() {
  // LA PORTA DEL NODO (31 ott 2026, scrivania «casa del nodo»): prima
  // dell'accesso una cosa sola da fare, entrare. Niente barra, niente moduli.
  document.body.classList.add("porta");
  whoEl.textContent = "";
  nav.innerHTML = "";
  panel.innerHTML = "";
  const box = document.createElement("section");
  box.className = "porta-box";
  const title = document.createElement("h1");
  title.textContent = t("porta.title");
  const why = document.createElement("p");
  why.className = "porta-why";
  why.textContent = t("porta.why");
  box.append(title, why);
  //: la via del realm quando scende in fondo (vedi DUE PULSANTI UGUALI)
  let realmLine = null;

  if (authConfig?.enforcing && authConfig.authorization_endpoint) {
    const ways = document.createElement("div");
    ways.className = "porta-ways";
    const orcidReady = authConfig.orcid_idp && authConfig.orcid_idp_ready !== false;
    // DUE PULSANTI UGUALI SULLA PORTA (1 gen 2027, E.D.: «non capisco che
    // differenza c'è tra Entra ed Accedi»). Senza ORCID la via del realm
    // ripiegava su «Accedi» nudo, `porta-main` come l'«Entra» del modulo col
    // nome: due pulsanti identici, due sinonimi, nessuna riga su dove
    // portassero. La via del realm è l'account del nodo (quello dei gestori) e
    // si dice così, sempre. Dove c'è il modulo col nome, «Entra» resta il solo
    // pulsante grosso e l'account del nodo scende in fondo, accanto al token,
    // dove stanno le cose da gestori (`realmLine`, sotto). Dove è l'unica via
    // resta grosso, con la parola sua. Con ORCID non cambia niente.
    const realmBelow = !orcidReady && authConfig.field_sign_in;
    const main = document.createElement("button");
    main.className = realmBelow ? "porta-account" : "porta-main";
    main.id = "porta-signin";
    main.innerHTML = orcidReady
      ? `<span class="porta-orcid" aria-hidden="true">iD</span><span>${escapeHtml(t("porta.orcid"))}</span>`
      : `<span>${escapeHtml(t("porta.account"))}</span>`;
    // RESTA COLLEGATO (1 gen 2027, MICRO-angolo-6, `app/stay_logged_in.py`).
    // Keycloak ricorda la sessione soltanto quando la casella arriva col
    // modulo della password; chi va dritto a ORCID la sua pagina non la vede.
    // La casella allora sta qui, PRIMA del passaggio, vuota, e viaggia come
    // `em_remember=1`: il nodo la offre solo quando il realm la porta
    // attraverso ORCID (`remember_param` in `/v1/auth-config`). Per la
    // password resta quella della pagina del realm.
    const remember = orcidReady && authConfig.remember_param && authConfig.remember_days
      ? rememberBox(authConfig.remember_days) : null;
    main.addEventListener("click", () => void oidc.signIn(authConfig,
      { hint: orcidReady ? authConfig.orcid_idp : "",
        remember: remember ? { param: authConfig.remember_param,
                               on: remember.querySelector("input").checked } : null }));
    if (realmBelow) realmLine = main;
    else ways.appendChild(main);
    if (remember && !realmBelow) ways.appendChild(remember);
    // LA SECONDA PORTA NON STA DOVUNQUE (19 dic 2026, E.D.). La password del
    // nodo esiste perché sul campo non c'è rete; un nodo istituzionale, che
    // vive per essere raggiungibile, non la offre e non la dà. La regola NON si
    // ricava qui dal tipo di nodo: la dice il server in `/v1/auth-config`
    // (`field_password`), perché «come si entra in questo nodo» è esattamente
    // la domanda a cui quella risposta serve, e una regola scritta due volte è
    // una regola che un giorno si contraddice. Assente il campo (nodo più
    // vecchio), si fa come prima.
    if (orcidReady && authConfig.field_password !== false) {
      // la password del nodo: la pagina del realm, che la offre accanto a ORCID
      const local = document.createElement("button");
      local.className = "porta-local";
      local.id = "porta-password";
      local.textContent = t("porta.password");
      local.addEventListener("click", () => void oidc.signIn(authConfig));
      ways.appendChild(local);
    }
    // senza pulsanti (l'account del nodo è sceso in fondo) il contenitore
    // vuoto non si mette: è solo un buco di 10px sotto «Entra»
    if (ways.childElementCount) box.appendChild(ways);
    if (authConfig.field_sign_in) box.insertBefore(nameForm(), ways.parentNode === box ? ways : null);
  } else {
    const line = document.createElement("p");
    line.className = "muted";
    // A "Sign in" that cannot work is worse than none: say which of the two
    // reasons it is, because they have different fixes.
    line.textContent = t(authConfig ? "console.signin.devMode"
                                    : "console.signin.silent");
    box.appendChild(line);
  }

  // SENZA ACCESSO: quello che il nodo offre a chiunque, dalle sue facce
  const quiet = document.createElement("nav");
  quiet.className = "porta-quiet";
  quiet.setAttribute("aria-label", t("porta.open"));
  const link = (href, text) => {
    const a = document.createElement("a");
    a.href = href; a.textContent = text;
    quiet.appendChild(a);
  };
  //: gli strumenti sono una PAGINA (11 novembre 2026): un'ancora, non un ramo
  //: di codice per chi non ha firmato — una pagina pubblica non ne ha bisogno
  link("../tools/", t("porta.tools"));
  void api.get("/node").then((node) => {
    const catalogue = (node?.offers || []).find((o) => /catalog/i.test(o.id || o.name || ""));
    if (catalogue?.url) quiet.prepend(Object.assign(document.createElement("a"),
      { href: catalogue.url, textContent: t("porta.catalog") }));
    if (DOCS) link(DOCS, t("porta.guide"));
  }).catch(() => {});
  box.appendChild(quiet);

  const foot = document.createElement("div");
  foot.className = "porta-foot";
  if (realmLine) foot.appendChild(realmLine);
  const advanced = document.createElement("details");
  advanced.className = "small porta-dev";
  const summary = document.createElement("summary");
  summary.textContent = t("console.token.pasteInstead");
  const paste = document.createElement("button");
  paste.className = "ghost";
  paste.textContent = t("console.token.paste");
  paste.addEventListener("click", () => void askForToken());
  advanced.append(summary, paste);
  foot.appendChild(advanced);
  box.appendChild(foot);
  panel.appendChild(box);
}

/** La casella «Resta collegato su questo computer», vuota di fabbrica, con
 *  la riga che dice dove spuntarla (E.D., 1 gen 2027). */
function rememberBox(days) {
  const wrap = document.createElement("div");
  wrap.className = "porta-remember";
  const label = document.createElement("label");
  const box = document.createElement("input");
  box.type = "checkbox";
  box.id = "porta-remember";
  box.checked = false;
  const words = document.createElement("span");
  words.textContent = t("porta.remember");
  label.append(box, words);
  const why = document.createElement("p");
  why.className = "porta-remember-why";
  why.textContent = t("porta.rememberWhy", { days });
  wrap.append(label, why);
  return wrap;
}

/** «Esci»: chiude la sessione del realm, non solo questa scheda. */
function showSignOut() {
  if (document.getElementById("casa-out")) return;
  const out = document.createElement("button");
  out.id = "casa-out";
  out.className = "ghost";
  out.textContent = t("casa.out");
  out.addEventListener("click", () => {
    token = ""; refreshToken = ""; window.clearTimeout(refreshTimer);
    sessionStorage.removeItem(SILENT_KEY);
    if (authConfig?.end_session_endpoint) window.location.assign(oidc.signOutUrl(authConfig));
    else window.location.reload();
  });
  whoEl.after(out);
}

/** Dove sta la guida del nodo: la documentazione pubblicata del server. */
const DOCS = "https://docs.stratigraph-eccch.eu/projects/node/";

/** The old way, kept: one dialog, memory only, and a re-check of `whoami`. */
async function askForToken() {
  dialog.showModal();
  await new Promise((resolve) =>
    dialog.addEventListener("close", resolve, { once: true }));
  token = document.getElementById("token-input").value.trim();
  document.getElementById("token-input").value = "";
  if (!token) return;
  const me = await whoami();
  if (!me) {
    say(t("console.token.refused"), "bad");
    return;
  }
  await enter(me);
}

//: GLI UTENTI DI COLLAUDO (E.D., 1 gen 2027, `app/trial.py`; prima il «modo
//: collaudo» di `EM_NODE_TRIAL`): un avviso fisso sotto la barra, su ogni
//: pannello, grosso e rosso, finché il registro ha utenti di collaudo
//: (`/v1/node` → `trial`, il numero). Non si chiude: si spegne togliendo le
//: persone o il loro segno (Persone). Le parole sono del nodo, in italiano e
//: in inglese: l'italiano a chi legge in italiano, l'inglese a tutti gli altri.
let TRIAL = null;
function paintTrial() {
  let note = document.getElementById("trial-users");
  if (!TRIAL) { note?.remove(); return; }
  if (!note) {
    note = document.createElement("div");
    note.id = "trial-users";
    note.className = "trial-users";
    note.setAttribute("role", "alert");
    document.getElementById("node-bar")?.after(note);
  }
  note.textContent = (LOCALE === "it" ? TRIAL.it : TRIAL.en) || TRIAL.en || "";
}

/** Dopo un segno messo o tolto (Persone): il nodo riconta, l'avviso segue. */
export async function refreshTrial() {
  factsOnce = null;
  const told = await nodeFacts();
  TRIAL = told?.trial?.on ? told.trial : null;
  paintTrial();
}

/** The chrome, repainted in the active language. */
function paintStrings() {
  paintTrial();
  const set = (id, text) => {
    const n = document.getElementById(id); if (n) n.textContent = text;
  };
  document.documentElement.lang = LOCALE;
  document.title = t("console.title");
  //: IL NOME DEL NODO accanto a «questo nodo», quando ce n'è uno
  //: (`EM_NODE_NAME`, 30 nov 2026): chi apre la casa di un nodo di staging
  //: deve vedere QUALE nodo sta aprendo, senza dedurlo dall'indirizzo.
  //: …e la versione dopo, non tradotta perché un numero non si traduce
  set("app-sub", (NODE_NAME
    ? t("console.sub.named", { name: NODE_NAME })
    : t("console.sub")) + (NODE_VERSION ? ` · ${NODE_VERSION}` : ""));
  set("token-title", t("console.token.title"));
  set("token-why", t("console.token.why"));
  set("token-ok", t("console.token.use"));
  const reload = document.getElementById("reload");
  if (reload) reload.title = t("console.reload");
  const input = document.getElementById("token-input");
  if (input) input.placeholder = t("console.token.paste");
}

/** CAMBIARE LINGUA RIDISEGNA ANCHE IL PANNELLO APERTO (9 novembre 2026).
 *
 *  Era `mountPicker(…, paintStrings)`, e la nota sopra lo diceva da sé: il
 *  guscio passava all'inglese e il pannello che stavi guardando restava nella
 *  lingua in cui era stato disegnato, finché non uscivi e rientravi. Adesso il
 *  modulo attivo si ridisegna — dal nodo, come ogni volta che lo si apre — e
 *  la porta, se è la porta che si sta guardando. */
function repaint() {
  paintStrings();
  if (active) {
    drawNav();
    void show(active);
  } else if (document.body.classList.contains("porta")) {
    showSignIn();
  }
}

document.documentElement.lang = LOCALE;
mountPicker(document.getElementById("lang"), repaint);
paintStrings();

document.getElementById("reload").addEventListener("click", () => {
  if (active) show(active);
});

/**
 * Start. Called by `boot.js` AFTER the modules have registered themselves.
 *
 * This file deliberately does not import them, and the reason is a bug this
 * console had for exactly one measurement: the shell imported the modules with a
 * top-level `await import(...)`, each module imports `register` from the shell,
 * and a circular import where one side is blocked on a top-level await **never
 * resolves**. The page loaded, said "Loading…", and printed no error — nothing
 * ran at all. Now the dependency points one way (module → shell) and a third file
 * does the ordering.
 */
export { boot };
