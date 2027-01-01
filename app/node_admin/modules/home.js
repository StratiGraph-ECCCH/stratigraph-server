/**
 * MODULE · Le tue stanze — la casa del nodo, per CHIUNQUE abbia firmato
 * (scrivania «casa del nodo», 31 ottobre 2026).
 *
 * Una riga per stanza, e su ogni riga le sue porte: EMStudio, nel browser, sul
 * telefono (il QR), EMtools. Le porte NON si scrivono qui: le dice il nodo
 * (`GET /v1/rooms/{id}/open`). Accanto a ogni
 * porta che chiede un programma installato, la strada per installarlo.
 *
 * La stanza si apre qui dentro (persone, inviti, chi vede lo studio): `#room=…`,
 * o `?room=…` dei link vecchi. Gli strumenti da installare sono una pagina loro,
 * `../tools/` (11 novembre 2026).
 */
import { api, escapeHtml, nodeFacts, register, show } from "../console.js";
import { PROFILE_WORD, ROLE_WORD, button, head, toast } from "../kit.js";
import { LOCALE, LOCALE_NAMES, setLocale, t } from "../i18n.js";
import { openRoom } from "./rooms.js";

let home = null;    // questa sezione, per ridisegnarla quando la stanza si chiude
let operator = false;

/** La stanza nella casa: lo stesso pannello della console (persone, inviti,
 *  chi vede lo studio, ciclo di vita), con quello che il ruolo nella stanza
 *  permette — e la memoria solo all'operatore, che è chi la legge. */
function openHere(room) {
  openRoom(room, {}, null, { operator, onClose: () => { if (home) void show(home); } });
}

async function render(root) {
  const [rooms, me, op] = await Promise.all([
    api.get("/rooms"),
    api.get("/whoami").catch(() => ({})),
    api.get("/admin/whoami").catch(() => ({})),
  ]);
  operator = op?.operator === true;
  // UN INVITO (`?join=<token>`): si accetta qui, poi si apre la stanza. È il
  // link che i proprietari mandano; prima atterrava su una pagina che non lo
  // leggeva.
  const join = new URLSearchParams(location.search).get("join");
  if (join) {
    history.replaceState(null, "", location.pathname);
    try {
      const got = await api.post("/join", { token: join });
      toast(got.already_had
        ? t("home.join.already", { title: got.title })
        : t("home.join.done", { title: got.title, role: ROLE_WORD()[got.role] || got.role }));
      return render(root);
    } catch (error) { toast(error.message, "bad"); }
  }
  // UNA STANZA NELL'INDIRIZZO (`#room=…`, e i vecchi `?room=` della pagina
  // Lavorare): si apre il suo pannello, l'elenco resta sotto
  const asked = decodeURIComponent((location.hash.match(/room=([^&]+)/) || [])[1]
    || new URLSearchParams(location.search).get("room") || "");
  root.innerHTML = "";
  const actions = [];
  if (me.may_create) {
    actions.push(button(t("home.new"), () => void createRoom(root), "pri"));
  }
  head(root, t("home.title"),
    escapeHtml(t("home.lead")),
    actions);
  if (!me.may_create) {
    const p = document.createElement("p");
    p.className = "k-faint";
    p.textContent = t("home.askToCreate");
    root.appendChild(p);
  }

  //: CHIEDERE L'ACCESSO (1 gen 2027, MICRO-angolo-3): chi ORCID ha
  //: riconosciuto e il nodo non ha iscritto legge la frase del nodo e può
  //: lasciare una richiesta; chi ha chiesto ne legge lo stato, anche «accolta»
  if (me.enrolled === false || (await nodeFacts())?.kind === "institutional") {
    await accessBox(root);
  }

  const live = rooms.filter((r) => !r.archived_at);
  const gone = rooms.filter((r) => r.archived_at);
  const list = document.createElement("div");
  list.className = "h-rooms";
  root.appendChild(list);
  if (!live.length) {
    list.innerHTML = `<p class="k-faint">${escapeHtml(t("home.noRooms"))}</p>`;
  }
  for (const room of live) list.appendChild(card(room));
  const wanted = asked && rooms.find((r) => r.room_id === asked);
  if (asked) history.replaceState(null, "", location.pathname);   // una volta sola
  if (wanted) openHere(wanted);

  if (gone.length) {
    const more = document.createElement("details");
    more.className = "h-archived";
    more.innerHTML = `<summary>${escapeHtml(t("home.archived", { n: gone.length }))}</summary>
      <p>${gone.map((r) => escapeHtml(r.title || r.room_id)).join(" — ")}</p>`;
    root.appendChild(more);
  }

  //: IL MIO ACCOUNT QUI (1 gen 2027, MICRO-angolo-4): sotto le stanze, come
  //: nella scrivania — nome e profilo, lingua, immagine, password, esci
  if (me.orcid) await accountBox(root);
}

/** La frase del nodo nella lingua di chi legge. */
const said = (pair) => (pair ? (LOCALE === "it" ? pair.it : pair.en) || pair.en || "" : "");

/** Il riquadro della richiesta: la frase per il proprio stato, chi la legge e
 *  quanto si tiene, e il gesto che lo stato permette (chiedere, ritirare). */
async function accessBox(root) {
  let got;
  try { got = await api.get("/access-request"); } catch { return; }
  if (got.enrolled && !(got.request && got.request.state === "accepted")) return;
  const box = document.createElement("section");
  box.className = "k-card h-access";
  box.dataset.state = got.request?.state || (got.enrolled ? "enrolled" : "none");
  const r = got.request;
  box.innerHTML = `<h2 style="margin:0">${escapeHtml(t("access.title"))}</h2>
    <p data-sentence>${escapeHtml(said(got.sentence))}</p>
    ${r ? `<p class="k-faint">${escapeHtml(t("access.state", { state: said(r.state_words) }))}</p>` : ""}
    ${got.may_ask ? `<p class="k-faint">${escapeHtml(t("access.you", { name: got.request?.name || "", orcid: got.orcid }))}</p>
      <label class="k-form" style="display:grid;gap:6px">${escapeHtml(t("access.textLabel"))}
        <textarea data-text rows="3" maxlength="${Number(got.text_max) || 500}"></textarea></label>` : ""}
    <div data-acts></div>
    ${got.may_ask || (r && r.state === "pending") ? `<p class="k-faint" data-privacy>${escapeHtml(said(got.privacy))}</p>` : ""}`;
  const acts = box.querySelector("[data-acts]");
  const again = () => void show(home);
  if (got.may_ask) {
    acts.appendChild(button(t("access.ask"), async () => {
      try {
        await api.post("/access-request", { text: box.querySelector("[data-text]").value });
        toast(t("access.asked"));
        again();
      } catch (error) { toast(said(error.payload) || error.message, "bad"); }
    }, "pri"));
  }
  if (r && r.state === "pending") {
    acts.appendChild(button(t("access.withdraw"), async () => {
      try {
        await api.del("/access-request");
        toast(t("access.withdrawn"));
        again();
      } catch (error) { toast(said(error.payload) || error.message, "bad"); }
    }));
  }
  root.appendChild(box);
}

/** IL MIO ACCOUNT QUI (1 gen 2027, MICRO-angolo-4, `app/my_account.py`).
 *  Il nodo dice che cosa si può cambiare (`GET /v1/me/profile`): il nome si
 *  legge con la frase che dice da dove viene; lingua e immagine sono della
 *  persona; la password solo dove il nodo ne dà di sue (`password.here`). */
async function accountBox(root) {
  let me;
  try { me = await api.get("/me/profile"); } catch { return; }
  const box = document.createElement("section");
  box.className = "k-card h-account";
  box.id = "h-account";
  const profileWord = PROFILE_WORD()[me.profile] || me.profile;
  const initials = (me.name || me.orcid).split(/\s+/).filter(Boolean).slice(0, 2)
    .map((w) => w[0].toUpperCase()).join("");
  const langs = (me.languages || []).map((code) =>
    `<option value="${escapeHtml(code)}" ${code === me.lang ? "selected" : ""}>${escapeHtml(LOCALE_NAMES[code] || code)}</option>`).join("");
  const pw = me.password || {};
  box.innerHTML = `<h2 style="margin:0">${escapeHtml(t("account.title"))}</h2>
    <div class="h-account-who">
      <span class="h-account-face" data-face aria-hidden="true">${escapeHtml(initials)}</span>
      <div><strong data-name>${escapeHtml(me.name || me.orcid)}</strong> · <span data-profile>${escapeHtml(profileWord)}</span>
        <div class="k-faint">${escapeHtml(me.orcid)}</div>
        <div class="k-faint" data-name-words>${escapeHtml(said(me.name_words))}</div></div>
    </div>
    <label class="k-form h-account-row">${escapeHtml(t("account.lang"))}
      <select data-lang><option value="">${escapeHtml(t("account.lang.none"))}</option>${langs}</select></label>
    <p class="k-faint" data-lang-offer hidden></p>
    <div class="h-account-row" data-picture-row>
      <label class="k-form">${escapeHtml(t("account.picture"))}
        <input type="file" data-picture accept="image/png,image/jpeg,image/webp"></label>
      <p class="k-faint">${escapeHtml(t("account.picture.note", { side: me.picture?.side || 256 }))}</p>
      ${me.picture?.arriving ? `<p class="k-faint" data-picture-arriving>${escapeHtml(t("account.picture.arriving"))}</p>` : ""}
    </div>
    <form class="k-form h-account-pw" data-password ${pw.here ? "" : "hidden"}>
      <h3 style="margin:0">${escapeHtml(t("account.password"))}</h3>
      <label>${escapeHtml(t("account.password.current"))}<input name="current" type="password" autocomplete="current-password" required></label>
      <label>${escapeHtml(t("account.password.new", { min: pw.min_length || 8 }))}<input name="new" type="password" autocomplete="new-password" minlength="${Number(pw.min_length) || 8}" required></label>
      <div data-pw-acts></div>
      <p class="k-faint" role="status" data-pw-said></p>
    </form>
    <p class="k-faint" data-password-elsewhere ${pw.here ? "hidden" : ""}>${escapeHtml(said(pw))}</p>
    <div data-acts></div>`;
  const again = () => void show(home);
  const face = box.querySelector("[data-face]");
  if (me.picture?.set) {
    api.picture("/me/picture").then((url) => {
      if (!url) return;
      face.textContent = "";
      face.style.backgroundImage = `url("${url}")`;
      face.dataset.picture = "set";
    }).catch(() => {});
  }
  // la lingua: si salva sul nodo; se è diversa da quella della pagina, si
  // PROPONE — lo schermo è di questo computer, decide chi legge
  const offer = box.querySelector("[data-lang-offer]");
  const offerLang = (code) => {
    offer.hidden = !code || code === LOCALE;
    offer.innerHTML = "";
    if (offer.hidden) return;
    offer.append(t("account.lang.offer", { lang: LOCALE_NAMES[code] || code }) + " ");
    offer.appendChild(button(t("account.lang.use"), () => setLocale(code, () => window.location.reload())));
  };
  offerLang(me.lang);
  box.querySelector("[data-lang]").addEventListener("change", async (event) => {
    try {
      const got = await api.request("PATCH", "/me/profile", { lang: event.target.value || null });
      toast(t("account.lang.saved"));
      offerLang(got.lang);
    } catch (error) { toast(said(error.payload) || error.message, "bad"); }
  });
  box.querySelector("[data-picture]").addEventListener("change", async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      await api.sendFile("/me/picture", file);
      toast(t("account.picture.saved"));
      again();
    } catch (error) { toast(said(error.payload) || error.message, "bad"); }
  });
  const acts = box.querySelector("[data-acts]");
  if (me.picture?.set) {
    acts.appendChild(button(t("account.picture.remove"), async () => {
      try {
        await api.del("/me/picture");
        toast(t("account.picture.removed"));
        again();
      } catch (error) { toast(said(error.payload) || error.message, "bad"); }
    }));
  }
  if (!me.picture?.here) box.querySelector("[data-picture-row]").hidden = true;
  const out = document.getElementById("casa-out");
  if (out) acts.appendChild(button(t("account.signOut"), () => out.click()));
  const form = box.querySelector("[data-password]");
  const pwSaid = box.querySelector("[data-pw-said]");
  form.querySelector("[data-pw-acts]").appendChild(button(t("account.password.go"), () => form.requestSubmit(), "pri"));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    pwSaid.textContent = "";
    pwSaid.dataset.reason = "";
    const data = Object.fromEntries(new FormData(form));
    try {
      const got = await api.post("/me/password", { current: data.current, new: data.new });
      form.reset();
      pwSaid.dataset.reason = "changed";
      pwSaid.textContent = said(got);
      if (!api.adoptTokens(got) && out) {
        pwSaid.append(" ");
        pwSaid.appendChild(button(t("account.password.again"), () => out.click()));
      }
    } catch (error) {
      pwSaid.dataset.reason = error.payload?.reason || "";
      pwSaid.textContent = said(error.payload) || error.message;
    }
  });
  root.appendChild(box);
}

function card(room) {
  const box = document.createElement("article");
  box.className = "h-room";
  box.dataset.room = room.room_id;
  const people = (room.members || []).length + (room.owner ? 1 : 0);
  // le persone le conosce chi governa la stanza: agli altri il nodo non le
  // elenca, e «1 persona» sarebbe falso
  const knows = ["owner", "admin"].includes(room.your_role);
  box.innerHTML = `<div class="h-room-head">
      <div><a class="h-room-title" href="#room=${encodeURIComponent(room.room_id)}">${escapeHtml(room.title || room.room_id)}</a>
      <span class="h-room-line">${knows ? escapeHtml(t(people === 1 ? "home.people.one" : "home.people.many", { n: people })) : ""}${room.implicit ? " · " + escapeHtml(t("home.untitled")) : ""}</span></div>
      <span class="h-role">${escapeHtml(ROLE_WORD()[room.your_role] || room.your_role || "")}</span>
    </div>
    <div class="h-doors"><span class="h-doors-lab">${escapeHtml(t("home.openIn"))}</span></div>
    <div class="h-said" role="status"></div>`;
  void addDoors(room, box);
  box.querySelector(".h-room-title").addEventListener("click", (e) => { e.preventDefault(); openHere(room); });
  return box;
}

async function addDoors(room, box) {
  const row = box.querySelector(".h-doors");
  const said = box.querySelector(".h-said");
  let doors;
  try { doors = await api.get(`/rooms/${encodeURIComponent(room.room_id)}/open`); }
  catch { said.textContent = t("home.doors.silent"); return; }
  const t = doors.tools || {};
  const ems = t.emstudio || {};
  const blend = t.blender || {};
  const field = t.chatbot || {};
  if (ems.scheme) row.appendChild(button("EMStudio", () => openApp(ems.scheme, said)));
  if (ems.browser) row.appendChild(button(t("home.door.browser"),
    () => window.open(new URL(ems.browser, location.href).href, "_blank", "noopener")));
  //: StratiField col suo nome (20 dic 2026): si chiamava «sul telefono», che
  //: dice il gesto e non la cosa, e chi guardava la riga non trovava lo
  //: strumento che cercava. Il nome lo porta il contratto, `label`.
  if (field.browser) row.appendChild(button(field.label || "StratiField",
    () => void showQr(box, new URL(field.browser, location.href).href)));
  if (blend.paste) row.appendChild(button("EMtools", () => void copyForBlender(blend.paste, said)));
  const spacer = document.createElement("span");
  spacer.className = "h-grow";
  row.appendChild(spacer);
  const share = document.createElement("a");
  share.href = `#room=${encodeURIComponent(room.room_id)}`;
  share.textContent = t("home.share");
  share.addEventListener("click", (e) => { e.preventDefault(); openHere(room); });
  row.appendChild(share);
}

/** L'app installata, e se non si apre niente la strada per installarla.
 *  Una pagina non può sapere se EMStudio c'è: lo capisce dal fatto che la
 *  finestra non ha perso il fuoco entro due secondi. */
function openApp(scheme, said) {
  let left = false;
  const away = () => { left = true; };
  window.addEventListener("blur", away, { once: true });
  window.location.href = scheme;
  window.setTimeout(() => {
    window.removeEventListener("blur", away);
    if (left) return;
    said.innerHTML = "";
    said.append(t("home.app.nothing") + " ");
    said.appendChild(installLink(t("home.install.emstudio")));
  }, 2000);
}

async function copyForBlender(link, said) {
  said.innerHTML = "";
  try {
    await navigator.clipboard.writeText(link);
    said.append(t("home.blender.copied") + " ");
  } catch {
    said.append(t("home.blender.copy") + " ", link, " ");
  }
  said.appendChild(installLink(t("home.install.blender")));
}

/** La strada per installare: la pagina degli strumenti, per indirizzo. Da
 *  `/em/home/` è `/em/tools/` — relativo, perché il prefisso è del proxy. */
function installLink(text) {
  const a = document.createElement("a");
  a.href = "../tools/";
  a.textContent = text;
  return a;
}

let qrLoading = null;
function loadQr() {
  if (window.qrcode) return Promise.resolve(window.qrcode);
  qrLoading = qrLoading || new Promise((ok, no) => {
    const s = document.createElement("script");
    //: `app/vendor/`, montata su `/vendor` (11 novembre 2026): da
    //: `/em/home/modules/home.js` sono due cartelle in su
    s.src = new URL("../../vendor/qrcode-generator-1.4.4.js", import.meta.url).href;
    s.onload = () => ok(window.qrcode);
    s.onerror = () => { qrLoading = null; no(new Error("qr")); };
    document.head.append(s);
  });
  return qrLoading;
}

async function showQr(box, url) {
  const old = box.querySelector(".qr-box");
  if (old) { old.remove(); return; }
  const holder = document.createElement("div");
  holder.className = "qr-box";
  try {
    const make = await loadQr();
    const qr = make(0, "M"); qr.addData(url, "Byte"); qr.make();
    const img = document.createElement("div");
    img.className = "qr";
    img.innerHTML = qr.createSvgTag({ cellSize: 5, margin: 3, scalable: true });
    img.querySelector("svg")?.setAttribute("aria-label", t("home.qr.label"));
    holder.appendChild(img);
  } catch { /* senza QR resta il link */ }
  const p = document.createElement("p");
  p.className = "k-faint";
  p.textContent = t("home.qr.how");
  const code = document.createElement("code");
  code.textContent = url;
  holder.append(p, code);
  box.appendChild(holder);
}

async function createRoom(root) {
  const title = (window.prompt(t("home.new.prompt")) || "").trim();
  if (!title) return;
  const room_id = title.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60) || `room-${Date.now().toString(36)}`;
  try { await api.post("/rooms", { room_id, title }); }
  catch (error) { toast(error.message, "bad"); return; }
  toast(t("home.new.done", { title }));
  await render(root);
}

home = register({ id: "home", title: () => t("home.title"), render, everyone: true, order: 0 });
