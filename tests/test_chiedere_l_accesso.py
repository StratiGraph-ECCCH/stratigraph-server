"""Chiedere l'accesso a un nodo istituzionale (1 gen 2027, MICRO-angolo-3, dallo
studio «chi sono e dove lavoro»; E.D., 1 gen 2027, 12:44: dentro lo scope del
21 gennaio).

Misurato prima, sul codice di e955d34:

* sul realm che il nodo spedisce (`dev-stack/keycloak/realm-em-dev.json`, flusso
  `em accredited first login`: «detect existing user» + «automatically link»,
  nessun «create user») un iD senza account in Keycloak NON riceve gettoni:
  Keycloak lo ferma con la frase del realm («The ORCID iD … is not accredited on
  this node…»). Il server non lo vede mai;
* un iD CON account in Keycloak e fuori dal registro del nodo (un account fatto da
  `accredit.sh` o a mano, un registro rifatto) entra: `/v1/whoami` lo scrive nel
  registro (`note_orcid_sign_in`, `added_at_sign_in`), risponde `accredited:
  false`, e la persona ha un gettone valido e nessuna stanza. Niente le diceva
  che cosa fare, e nessuna procedura la portava al gestore.

Adesso: `whoami` dice `enrolled`; chi non è iscritto, entrato con ORCID, lascia
UNA richiesta (`/v1/access-request`); il gestore la trova in Persone e la
accoglie scegliendo il profilo o la chiude con una riga; la persona legge lo stato
e può ritirarla; il nodo cancella da sé (90 giorni in attesa, 30 dopo l'esito);
ogni atto va nel registro degli eventi, senza testo.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from app import access_requests as ar
from app import main as main_module
from app import people as people_module
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore, InMemoryGroupStore
from app.main import app
from app.rooms import RoomRegistry
from app.store import InMemorySnapshotStore

REPO = pathlib.Path(__file__).resolve().parent.parent
AUTH = {"Authorization": "Bearer finto"}

ANNA = "0000-0002-1825-0097"      # la gestrice (operatrice)
IRENE = "0000-0001-5109-3700"     # chi chiede: entra con ORCID, fuori dal registro
BRUNO = "0000-0002-1694-233X"     # iscritto dal gestore


def _document(room_id: str) -> dict:
    return {"schema": "em-doc/0", "room": room_id, "visibility": "restricted",
            "graphs": {room_id: {"nodes": [], "edges": []}}}


@pytest.fixture
def nodo(monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    monkeypatch.setenv("EM_OPERATORS", ANNA)
    monkeypatch.setenv("EM_ALLOW_TEST_PEOPLE", "1")
    store = InMemorySnapshotStore()
    store.put("scavo", _document("scavo"))
    acls = InMemoryAclStore()
    acls.put("scavo", Acl(owner=ANNA).as_dict())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(store))
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    monkeypatch.setattr(ws_module, "GROUP_STORE", InMemoryGroupStore())
    people_module.People(people_module.PEOPLE_STORE).put(
        people_module.Person(BRUNO, "Bruno Terra", "user", added_by=ANNA))

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    auths = {id(ws_module.authenticator): ws_module.authenticator,
             id(main_module.authenticator): main_module.authenticator}.values()
    for auth in auths:
        monkeypatch.setattr(auth, "settings", Enforcing())

    def be(orcid, **claims):
        for auth in auths:
            monkeypatch.setattr(auth, "verify",
                                lambda token: ({"orcid": orcid, **claims} if orcid else {}))
    return {"be": be, "acls": acls}


@pytest.fixture
def c():
    return TestClient(app)


def _irene_con_orcid(nodo):
    nodo["be"](IRENE, em_auth="orcid", name="Irene Rilievo")


def _anna(nodo):
    nodo["be"](ANNA, em_auth="orcid", name="Anna Scavi")


def _accendi(nodo, c):
    _anna(nodo)
    r = c.put("/v1/admin/access-requests", json={"on": True}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["receives"] is True


def _chiedi(nodo, c, testo="Sono Irene, rilievo del saggio 3 con Anna."):
    _irene_con_orcid(nodo)
    return c.post("/v1/access-request", json={"text": testo}, headers=AUTH)


# ═══ 1 · la misura di prima, e whoami ═════════════════════════════════════════

def test_IL_REALM_SPEDITO_FERMA_CHI_NON_HA_UN_ACCOUNT():
    """Il fatto che cambia la premessa del MICRO, letto nel realm: chi non ha un
    account in Keycloak non riceve gettoni, e la richiesta non lo raggiunge."""
    realm = json.loads((REPO / "dev-stack/keycloak/realm-em-dev.json").read_text())
    orcid = next(i for i in realm["identityProviders"] if i["alias"] == "orcid")
    assert orcid["firstBrokerLoginFlowAlias"] == "em accredited first login"
    flow = next(f for f in realm["authenticationFlows"]
                if f["alias"] == "em accredited first login")
    passi = [e["authenticator"] for e in flow["authenticationExecutions"]]
    assert passi == ["idp-detect-existing-broker-user", "idp-auto-link"]
    assert "idp-create-user-if-unique" not in passi


def test_CHI_ENTRA_CON_ORCID_FUORI_REGISTRO_NON_E_ISCRITTO(nodo, c):
    _irene_con_orcid(nodo)
    me = c.get("/v1/whoami", headers=AUTH).json()
    assert me["enrolled"] is False and me["accredited"] is False
    assert people_module.registry().get(IRENE).added_at_sign_in
    assert c.get("/v1/rooms", headers=AUTH).json() == []


def test_CHI_IL_GESTORE_HA_MESSO_E_ISCRITTO_E_L_OPERATORE_PURE(nodo, c):
    nodo["be"](BRUNO, em_auth="orcid", name="Bruno Terra")
    assert c.get("/v1/whoami", headers=AUTH).json()["enrolled"] is True
    _anna(nodo)
    assert c.get("/v1/whoami", headers=AUTH).json()["enrolled"] is True


# ═══ 2 · la carta e l'interruttore ════════════════════════════════════════════

def test_SPENTA_DI_FABBRICA_E_LA_CARTA_LO_DICE(nodo, c):
    assert c.get("/v1/node").json()["access_requests"] == {"on": False}
    _irene_con_orcid(nodo)
    vista = c.get("/v1/access-request", headers=AUTH).json()
    assert vista["on"] is False and vista["may_ask"] is False
    assert "serve l'iscrizione" in vista["sentence"]["it"]
    assert "needs you to be enrolled" in vista["sentence"]["en"]
    r = c.post("/v1/access-request", json={"text": "ciao"}, headers=AUTH)
    assert r.status_code == 409 and r.json()["reason"] == "off"


def test_ACCESA_LA_CARTA_LO_DICE_IN_DUE_LINGUE(nodo, c):
    _accendi(nodo, c)
    carta = c.get("/v1/node").json()["access_requests"]
    assert carta["on"] is True and "richieste d'accesso" in carta["it"]
    assert "access requests" in carta["en"]
    assert set(carta) == {"on", "it", "en"}     # nessun numero sulla vetrina
    assert any(e["kind"] == "access_requests.switched" and e["on"] is True
               for e in people_module.read_log())


def test_SOLO_GLI_ISTITUZIONALI_LE_RICEVONO(nodo, c, monkeypatch):
    _accendi(nodo, c)
    monkeypatch.setenv("EM_NODE_KIND", "field")
    assert c.get("/v1/node").json()["access_requests"] == {"on": False}
    r = _chiedi(nodo, c)
    assert r.status_code == 409 and r.json()["reason"] == "off"


# ═══ 3 · «Chiuso quando»: chiede, il gestore accoglie, vede le sue stanze ═════

def test_CHIEDE_IL_GESTORE_ACCOGLIE_E_LEI_PUO_AVERE_UNA_STANZA(nodo, c):
    _accendi(nodo, c)
    r = _chiedi(nodo, c)
    assert r.status_code == 200, r.text
    vista = r.json()
    assert vista["request"]["state"] == "pending"
    assert vista["request"]["state_words"] == {"it": "in attesa", "en": "waiting"}
    assert vista["request"]["name"] == "Irene Rilievo"          # il nome di ORCID
    assert vista["may_ask"] is False
    assert "in attesa" in vista["sentence"]["it"]

    # il gestore la trova, in cima
    _anna(nodo)
    elenco = c.get("/v1/admin/access-requests", headers=AUTH).json()
    assert elenco["waiting"] == 1
    prima = elenco["requests"][0]
    assert prima["orcid"] == IRENE and prima["name"] == "Irene Rilievo"
    assert prima["text"].startswith("Sono Irene") and prima["delete_after"]

    r = c.post(f"/v1/admin/access-requests/{IRENE}/accept", json={"profile": "user"},
               headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["person"]["profile"] == "user"
    assert r.json()["person"]["added_at_sign_in"] is None
    assert r.json()["waiting"] == 0

    # lei: iscritta, le sue stanze (vuote), la frase dell'esito
    _irene_con_orcid(nodo)
    assert c.get("/v1/whoami", headers=AUTH).json()["enrolled"] is True
    assert c.get("/v1/rooms", headers=AUTH).json() == []
    vista = c.get("/v1/access-request", headers=AUTH).json()
    assert vista["request"]["state"] == "accepted" and vista["enrolled"] is True
    assert "accolta" in vista["sentence"]["it"] and "accepted" in vista["sentence"]["en"]

    # …e può farsene dare una: la proprietaria le dà un ruolo
    _anna(nodo)
    r = c.put(f"/v1/rooms/scavo/members/{IRENE}", json={"role": "editor"}, headers=AUTH)
    assert r.status_code == 200, r.text
    _irene_con_orcid(nodo)
    stanze = c.get("/v1/rooms", headers=AUTH).json()
    assert [s["room_id"] for s in stanze] == ["scavo"]


def test_ACCOGLIERE_SCEGLIE_IL_PROFILO(nodo, c):
    _accendi(nodo, c)
    _chiedi(nodo, c)
    _anna(nodo)
    r = c.post(f"/v1/admin/access-requests/{IRENE}/accept", json={"profile": "creator"},
               headers=AUTH)
    assert r.status_code == 200, r.text
    _irene_con_orcid(nodo)
    me = c.get("/v1/whoami", headers=AUTH).json()
    assert me["profile"] == "creator" and me["may_create"] is True
    _anna(nodo)
    r = c.post(f"/v1/admin/access-requests/{IRENE}/accept", json={"profile": "nessuno"},
               headers=AUTH)
    assert r.status_code == 400


def test_IL_PROFILO_E_OBBLIGATORIO(nodo, c):
    _accendi(nodo, c)
    _chiedi(nodo, c)
    _anna(nodo)
    r = c.post(f"/v1/admin/access-requests/{IRENE}/accept", json={}, headers=AUTH)
    assert r.status_code == 422
    assert people_module.known_by_a_person(people_module.registry().get(IRENE)) is False


# ═══ 4 · chiusa, ritirata, una per persona ════════════════════════════════════

def test_CHIUSA_CON_UNA_RIGA_CHE_LEI_LEGGE(nodo, c):
    _accendi(nodo, c)
    _chiedi(nodo, c)
    _anna(nodo)
    r = c.post(f"/v1/admin/access-requests/{IRENE}/close",
               json={"note": "Scrivimi dall'indirizzo del CNR"}, headers=AUTH)
    assert r.status_code == 200, r.text
    _irene_con_orcid(nodo)
    vista = c.get("/v1/access-request", headers=AUTH).json()
    assert vista["request"]["state"] == "closed"
    assert "Scrivimi dall'indirizzo del CNR" in vista["sentence"]["it"]
    assert vista["may_ask"] is False
    r = _chiedi(nodo, c)
    assert r.status_code == 409 and r.json()["reason"] == "closed_recently"
    assert "potrai farne un'altra dal" in r.json()["it"]
    # nessuno è entrato nel registro
    assert people_module.known_by_a_person(people_module.registry().get(IRENE)) is False


def test_RITIRATA_SI_PUO_CHIEDERE_DI_NUOVO(nodo, c):
    _accendi(nodo, c)
    _chiedi(nodo, c)
    r = c.delete("/v1/access-request", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["request"]["state"] == "withdrawn" and r.json()["may_ask"] is True
    assert "ritirato" in r.json()["sentence"]["it"]
    r = c.delete("/v1/access-request", headers=AUTH)
    assert r.status_code == 409 and r.json()["reason"] == "nothing_waiting"
    assert _chiedi(nodo, c).status_code == 200
    _anna(nodo)
    r = c.post(f"/v1/admin/access-requests/{IRENE}/close", json={}, headers=AUTH)
    assert r.status_code == 200


def test_UNA_PER_PERSONA(nodo, c):
    _accendi(nodo, c)
    assert _chiedi(nodo, c).status_code == 200
    r = _chiedi(nodo, c, "di nuovo")
    assert r.status_code == 409 and r.json()["reason"] == "already_waiting"
    assert ar.get(IRENE)["text"].startswith("Sono Irene")


def test_UN_TETTO_ALLE_RICHIESTE_IN_ATTESA(nodo, c, monkeypatch):
    monkeypatch.setattr(ar, "OPEN_MAX", 1)
    _accendi(nodo, c)
    assert _chiedi(nodo, c).status_code == 200
    nodo["be"]("0000-0003-1415-9269", em_auth="orcid", name="Altra Persona")
    r = c.post("/v1/access-request", json={"text": "anche io"}, headers=AUTH)
    assert r.status_code == 429 and r.json()["reason"] == "full"
    assert "richieste in attesa" in r.json()["it"]


def test_DUE_RIGHE_AL_MASSIMO_500_CARATTERI(nodo, c):
    _accendi(nodo, c)
    r = _chiedi(nodo, c, "x" * 501)
    assert r.status_code == 422 and r.json()["reason"] == "text"
    r = _chiedi(nodo, c, "   ")
    assert r.status_code == 422
    assert _chiedi(nodo, c, "y" * 500).status_code == 200


# ═══ 5 · mai anonima, mai da chi è già dentro ═════════════════════════════════

def test_SERVE_UN_ACCESSO_CON_ORCID(nodo, c):
    _accendi(nodo, c)
    nodo["be"](IRENE, em_auth="node_password", name="Irene Rilievo")
    r = c.post("/v1/access-request", json={"text": "ciao"}, headers=AUTH)
    assert r.status_code == 403 and r.json()["reason"] == "not_orcid"
    r = TestClient(app).post("/v1/access-request", json={"text": "ciao"})
    assert r.status_code == 401


def test_CHI_E_ISCRITTO_NON_CHIEDE(nodo, c):
    _accendi(nodo, c)
    nodo["be"](BRUNO, em_auth="orcid", name="Bruno Terra")
    r = c.post("/v1/access-request", json={"text": "ciao"}, headers=AUTH)
    assert r.status_code == 409 and r.json()["reason"] == "enrolled"


def test_IN_MODO_SVILUPPO_NESSUNA_RICHIESTA(monkeypatch, c):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")

    class Aperto:
        enforcing = False

        def describe(self):
            return "dev"
    monkeypatch.setattr(main_module.authenticator, "settings", Aperto())
    r = c.post("/v1/access-request", json={"text": "ciao"})
    assert r.status_code == 409 and r.json()["reason"] == "no_identity"


def test_LE_ROTTE_DEL_GESTORE_SONO_DEGLI_OPERATORI(nodo, c):
    _accendi(nodo, c)
    _chiedi(nodo, c)
    for metodo, via, corpo in (("get", "/v1/admin/access-requests", None),
                               ("put", "/v1/admin/access-requests", {"on": False}),
                               ("post", f"/v1/admin/access-requests/{IRENE}/accept",
                                {"profile": "user"}),
                               ("post", f"/v1/admin/access-requests/{IRENE}/close", {})):
        kw = {"json": corpo} if corpo is not None else {}
        assert getattr(c, metodo)(via, headers=AUTH, **kw).status_code == 403, via


# ═══ 6 · dati personali: chi legge, quanto si tiene, il registro ═════════════

def test_LA_PAGINA_DICE_CHI_LEGGE_E_QUANTO_SI_TIENE(nodo, c):
    _accendi(nodo, c)
    _irene_con_orcid(nodo)
    vista = c.get("/v1/access-request", headers=AUTH).json()
    assert "gestiscono questo nodo" in vista["privacy"]["it"]
    assert "90 giorni" in vista["privacy"]["it"] and "30" in vista["privacy"]["it"]
    assert "read by the people who manage this node" in vista["privacy"]["en"]


def _avanti(monkeypatch, giorni):
    dopo = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=giorni)
    monkeypatch.setattr(ar, "_now", lambda: dopo)


def test_IN_ATTESA_SI_CANCELLA_DOPO_90_GIORNI(nodo, c, monkeypatch):
    _accendi(nodo, c)
    _chiedi(nodo, c)
    _avanti(monkeypatch, 89)
    assert ar.get(IRENE) is not None
    _avanti(monkeypatch, 91)
    assert ar.get(IRENE) is None
    assert any(e["kind"] == "access_request.deleted" and e["state"] == "pending"
               and e["kept_days"] == 90 for e in people_module.read_log())


def test_CHIUSA_SI_CANCELLA_DOPO_30_GIORNI_E_SI_PUO_RICHIEDERE(nodo, c, monkeypatch):
    _accendi(nodo, c)
    _chiedi(nodo, c)
    _anna(nodo)
    c.post(f"/v1/admin/access-requests/{IRENE}/close", json={"note": "no"}, headers=AUTH)
    _avanti(monkeypatch, 31)
    _anna(nodo)
    assert c.get("/v1/admin/access-requests", headers=AUTH).json()["requests"] == []
    assert _chiedi(nodo, c).status_code == 200


def test_NEL_REGISTRO_GLI_ATTI_MAI_IL_TESTO(nodo, c):
    _accendi(nodo, c)
    _chiedi(nodo, c, "Testo privato di Irene")
    _anna(nodo)
    c.post(f"/v1/admin/access-requests/{IRENE}/close", json={"note": "Riga privata"},
           headers=AUTH)
    registro = people_module.read_log()
    tipi = [e["kind"] for e in registro]
    assert "access_request.asked" in tipi and "access_request.closed" in tipi
    testo = json.dumps(registro, ensure_ascii=False)
    assert "Testo privato" not in testo and "Riga privata" not in testo


def test_SU_DISCO_SOLO_PER_IL_PROCESSO_DEL_NODO(tmp_path, monkeypatch):
    monkeypatch.setattr(people_module, "PEOPLE_STORE",
                        people_module.DirectoryPeopleStore(tmp_path))
    ar.ask(IRENE, "Irene", "ciao")
    f = tmp_path / "access-requests.json"
    assert f.is_file() and (f.stat().st_mode & 0o777) == 0o600
    assert json.loads(f.read_text())["requests"][IRENE]["state"] == "pending"


# ═══ 7 · la console e i documenti ═════════════════════════════════════════════

def test_LA_CONSOLE_OFFRE_I_GESTI():
    persone = (REPO / "app/node_admin/modules/people.js").read_text(encoding="utf-8")
    assert "/admin/access-requests" in persone and "/accept`" in persone
    assert "/close`" in persone
    casa = (REPO / "app/node_admin/modules/home.js").read_text(encoding="utf-8")
    assert '"/access-request"' in casa and "api.del" in casa
    i18n = (REPO / "app/node_admin/i18n.js").read_text(encoding="utf-8")
    for chiave in ("access.ask", "access.withdraw", "access.title", "people.access.title",
                   "people.access.accept", "people.access.close", "people.access.switchOn"):
        assert i18n.count(f'"{chiave}"') == 2, chiave     # italiano e inglese
    assert '"access.ask": "Chiedi l\'accesso"' in i18n
    assert '"people.access.accept": "Accogli"' in i18n


def test_I_DOCUMENTI_DICONO_LE_ROTTE():
    rest = (REPO / "docs/REST-API.md").read_text(encoding="utf-8")
    admin = (REPO / "docs/NODE-ADMIN-API.md").read_text(encoding="utf-8")
    assert "/v1/access-request" in rest and "enrolled" in rest
    assert "/v1/admin/access-requests" in admin


# ═══ 8 · la console vera, in Chrome senza testa: il «Chiuso quando» ═══════════

_TOPPA = f'''
from fastapi import HTTPException as _H
from starlette.responses import JSONResponse as _J
from app import ws as _ws

class _Chiuso:
    enforcing = True
    def describe(self):
        return "keycloak"

_TOK = {{"tok-irene": {{"orcid": "{IRENE}", "em_auth": "orcid", "name": "Irene Rilievo"}},
        "tok-anna": {{"orcid": "{ANNA}", "em_auth": "orcid", "name": "Anna Scavi"}}}}

def _verify(token):
    if token in _TOK:
        return dict(_TOK[token])
    raise _H(status_code=401, detail="unknown token")

for _a in {{id(m.authenticator): m.authenticator, id(_ws.authenticator): _ws.authenticator}}.values():
    _a.settings = _Chiuso()
    _a.verify = _verify

_AUTH = {{"issuer": "http://realm.invalid/realms/em", "client_id": "em-console",
         "redirect_uri": "", "authorization_endpoint": "", "token_endpoint": "",
         "end_session_endpoint": "", "scope": "openid", "enforcing": True,
         "orcid_idp": "orcid", "orcid_idp_ready": True, "orcid_idp_why": "", "node_name": "",
         "native_client_id": "", "field_password": False, "field_sign_in": False,
         "password_min_length": 8}}

@m.app.middleware("http")
async def _porta_di_prova(request, call_next):
    if request.url.path.endswith("/v1/auth-config"):
        return _J(_AUTH)
    return await call_next(request)
'''

_CAMMINO = """<!doctype html><html><body><pre id="out">in attesa</pre>
<iframe id="f" style="width:1100px;height:900px"></iframe>
<script>
const lang = location.hash.slice(1) || "it";
sessionStorage.setItem("sg.console.silent-tried", "1");
localStorage.setItem("sg.locale.v1", lang);
const f = document.getElementById("f"), out = document.getElementById("out");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const seen = {};
let giro = 0;
function load(src) {
  // una query nuova a ogni giro: da /home/ a /home/#people cambierebbe solo il
  // frammento, e l'iframe non si ricaricherebbe
  const [path, hash] = src.split("#");
  giro += 1;
  return new Promise((resolve) => {
    f.addEventListener("load", () => resolve(), { once: true });
    f.src = `${path}?giro=${giro}${hash ? "#" + hash : ""}`;
  });
}
async function until(test, tries = 100) {
  for (let i = 0; i < tries; i++) {
    const got = test();
    if (got) return got;
    await wait(100);
  }
  return null;
}
async function signIn(tok, ready) {
  const d = f.contentDocument;
  const paste = await until(() => d.querySelector(".porta-dev button"));
  paste.click();
  await wait(100);
  d.getElementById("token-input").value = tok;
  d.getElementById("token-ok").click();
  await until(() => d.querySelector(ready));
  await wait(300);
  return d;
}
const click = (el) => el && el.click();
(async () => {
  try {
    // 0 · Anna accende le richieste da Persone
    await load("/home/#people");
    let d = await signIn("tok-anna", "[data-access] [data-switch] button");
    const sw = d.querySelector("[data-access] [data-switch] button");
    seen.switchLabel = sw ? sw.textContent : null;
    click(sw);
    await until(() => /Smetti|Stop/.test(d.querySelector("[data-access] [data-switch] button")?.textContent || ""));
    // 1 · Irene entra con ORCID e chiede
    await load("/home/");
    d = await signIn("tok-irene", ".h-access");
    let box = d.querySelector(".h-access");
    seen.before = box ? box.querySelector("[data-sentence]").textContent : null;
    seen.privacy = box && box.querySelector("[data-privacy]") ? box.querySelector("[data-privacy]").textContent : null;
    box.querySelector("[data-text]").value = "Sono Irene, rilievo del saggio 3.";
    click([...box.querySelectorAll("button")].find((b) => b.classList.contains("pri")));
    box = await until(() => d.querySelector('.h-access[data-state="pending"]'));
    seen.pending = box ? { state: box.dataset.state, sentence: box.querySelector("[data-sentence]").textContent,
                           buttons: [...box.querySelectorAll("button")].map((b) => b.textContent) } : null;
    // 2 · Anna la trova in Persone e la accoglie
    await load("/home/#people");
    d = await signIn("tok-anna", "[data-access] .k-li[data-orcid]");
    const row = d.querySelector("[data-access] .k-li[data-orcid]");
    seen.row = row ? row.textContent.replace(/\\s+/g, " ") : null;
    row.querySelector("[data-profile]").value = "user";
    click([...row.querySelectorAll("button")].find((b) => b.classList.contains("pri")));
    await until(() => / · 0$/.test(d.querySelector("[data-access] h2")?.textContent || ""));
    seen.afterAccept = d.querySelector("[data-access] h2").textContent;
    // …e le dà una stanza, dalla stanza (qui con l'API, come farebbe la proprietaria)
    const h = { "Authorization": "Bearer tok-anna", "Content-Type": "application/json" };
    await fetch("/v1/rooms", { method: "POST", headers: h, body: JSON.stringify({ room_id: "saggio-3", title: "Saggio 3" }) });
    const given = await fetch("/v1/rooms/saggio-3/members/""" + IRENE + """", { method: "PUT", headers: h, body: JSON.stringify({ role: "editor" }) });
    seen.given = given.status;
    // 3 · Irene vede l'esito e le sue stanze
    await load("/home/");
    d = await signIn("tok-irene", ".h-room");
    box = d.querySelector(".h-access");
    seen.after = box ? { state: box.dataset.state, sentence: box.querySelector("[data-sentence]").textContent } : null;
    seen.rooms = [...d.querySelectorAll(".h-room")].map((r) => r.dataset.room);
  } catch (e) { seen.error = String(e && e.stack || e); seen.at = f.contentDocument?.body?.innerText?.slice(0, 600); }
  out.textContent = JSON.stringify(seen);
})();
</script></body></html>"""


@pytest.fixture
def console_vera(tmp_path_factory):
    from pagina_vera import server
    tmp = tmp_path_factory.mktemp("accesso")
    with server(tmp, patch=_TOPPA, pages={"cammino.html": _CAMMINO},
                env={"EM_NODE_KIND": "institutional", "EM_OPERATORS": ANNA,
                     "EM_PEOPLE_DIR": str(tmp / "registro")}) as base:
        yield base


def _cammina(base: str, lang: str) -> dict:
    """Il cammino in un Chrome senza testa guidato in tempo VERO (protocollo
    DevTools): con `--virtual-time-budget` le attese della pagina passano in
    un attimo e la console, che parla col nodo in tempo vero, resta indietro."""
    import asyncio
    import subprocess
    import tempfile
    import time
    import urllib.request

    import websockets
    from pagina_vera import CHROME, _free_port

    port = _free_port()
    with tempfile.TemporaryDirectory() as profile:
        chrome = subprocess.Popen(
            [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
             "--no-default-browser-check", f"--user-data-dir={profile}",
             f"--remote-debugging-port={port}", "--lang=en-US", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    pages = json.loads(urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/json/list", timeout=1).read())
                    ws = next(p["webSocketDebuggerUrl"] for p in pages if p["type"] == "page")
                    break
                except Exception:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Chrome non risponde al protocollo DevTools")

            async def guida() -> str:
                async with websockets.connect(ws, max_size=None) as conn:
                    n = 0

                    async def call(method, **params):
                        nonlocal n
                        n += 1
                        await conn.send(json.dumps({"id": n, "method": method, "params": params}))
                        while True:
                            got = json.loads(await conn.recv())
                            if got.get("id") == n:
                                return got.get("result", {})
                    await call("Page.navigate", url=f"{base}/__prova__/cammino.html#{lang}")
                    fine = time.monotonic() + 90
                    while time.monotonic() < fine:
                        await asyncio.sleep(0.5)
                        r = await call("Runtime.evaluate", returnByValue=True, expression=(
                            "(document.getElementById('out')||{}).textContent||''"))
                        text = r.get("result", {}).get("value", "")
                        if text.startswith("{"):
                            return text
                    return text

            text = asyncio.run(guida())
        finally:
            chrome.terminate()
            try:
                chrome.wait(timeout=10)
            except subprocess.TimeoutExpired:
                chrome.kill()
    assert text.startswith("{"), text[:2000]
    return json.loads(text)


def _needs_chrome(fn):
    from pagina_vera import needs_chrome
    return needs_chrome(fn)


_PAROLE = {
    "it": {"switch": "Ricevi le richieste",
           "before": "ORCID ti ha riconosciuto; per questo nodo serve l'iscrizione",
           "privacy": "90 giorni", "pending": "in attesa", "withdraw": "Ritira la richiesta",
           "after": "accolta"},
    "en": {"switch": "Receive requests",
           "before": "ORCID recognised you; this node needs you to be enrolled",
           "privacy": "90 days", "pending": "waiting", "withdraw": "Withdraw the request",
           "after": "accepted"},
}


@_needs_chrome
@pytest.mark.parametrize("lang", ["it", "en"])
def test_DALLA_CONSOLE_CHIEDE_IL_GESTORE_ACCOGLIE_LEI_VEDE_LE_SUE_STANZE(console_vera, lang):
    seen = _cammina(console_vera, lang)
    w = _PAROLE[lang]
    assert "error" not in seen, seen
    assert seen["switchLabel"] == w["switch"]
    assert seen["before"].startswith(w["before"]), seen["before"]
    assert w["privacy"] in seen["privacy"]
    assert seen["pending"]["state"] == "pending"
    assert w["pending"] in seen["pending"]["sentence"]
    assert seen["pending"]["buttons"] == [w["withdraw"]]
    assert "Irene Rilievo" in seen["row"] and "Sono Irene, rilievo del saggio 3." in seen["row"]
    assert seen["afterAccept"].endswith("· 0")
    assert seen["given"] == 200
    assert seen["after"]["state"] == "accepted"
    assert w["after"] in seen["after"]["sentence"]
    assert seen["rooms"] == ["saggio-3"]
