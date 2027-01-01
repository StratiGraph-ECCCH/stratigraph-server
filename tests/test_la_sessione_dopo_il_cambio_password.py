"""La sessione che si rinnova anche dopo il cambio password (1 gen 2027, MICRO,
decisione di E.D. delle 18:11, risposta alla domanda 2 del referto di
MICRO-angolo-4).

Misurato prima, sul codice di b008e2c: `POST /v1/me/password` apre una
sessione nuova col client riservato del nodo su ogni nodo che dà password sue
(campo, personale, utente di collaudo su un istituzionale), ma mette
`refresh_at` nella risposta solo sul nodo da campo, e `POST
/v1/field-sign-in/refresh` risponde 409 («only a field node opens sessions by
name») su ogni nodo che non si dichiari da campo — la chiusura è del commit
dece948 (29 dic 2026), non di 85a96a3. La console, senza `refresh_at`, butta
via il gettone di rinnovo (`adoptTokens`): sul nodo personale e per l'utente di
collaudo la pagina restava dentro finché valeva il gettone, poi il prossimo
passo falliva col 401.

Adesso il rinnovo vale su ogni nodo che dà password sue, con la regola che
c'era (`node_kind.gives_field_passwords`, più gli utenti di collaudo); resta
chiuso dove il nodo password sue non ne dà.

Tutti i valori sono FINTI: nessuna password vera, nessun gettone vero.
"""

from __future__ import annotations

import json
import pathlib

import jwt
import pytest

from app import field_entry
from app import people as people_module
from tests.test_entrare_col_telefono import FintoIngresso, _orcid
from tests.test_il_mio_account_qui import GESTORE, MARIO, ORSOLA, _cambia, nodo  # noqa: F401

REPO = pathlib.Path(__file__).resolve().parent.parent
APP = REPO / "app"
RINNOVO = "/v1/field-sign-in/refresh"


def _gettone(orcid: str) -> str:
    """Un gettone finto nella forma di Keycloak: un JWT, firmato con una chiave
    qualunque (il nodo legge le pretese di quello che il realm gli ha appena
    dato, senza controllarne la firma)."""
    return jwt.encode({"orcid": orcid, "sub": f"id-{orcid}"}, "chiave-finta-di-prova-lunga-32b",
                      algorithm="HS256")


class IngressoConGettoni(FintoIngresso):
    """Come il finto di prima, ma i gettoni sono JWT che dicono di chi sono, e
    tiene conto di quante volte il nodo ha chiesto un rinnovo."""

    def __init__(self, base: FintoIngresso):
        super().__init__()
        self.giuste = base.giuste
        self.temporanee = base.temporanee
        self.rinnovi: list = []

    def grant(self, username, password):
        status, payload = super().grant(username, password)
        if status == 200:
            payload = {**payload, "access_token": _gettone(username),
                       "refresh_token": f"finto-rinnovo-{username}"}
        return status, payload

    def refresh(self, rt):
        self.rinnovi.append(rt)
        if str(rt).startswith("finto-rinnovo-"):
            orcid = str(rt)[len("finto-rinnovo-"):]
            return 200, {"access_token": _gettone(orcid), "refresh_token": rt,
                         "expires_in": 300}
        return 400, {"error": "invalid_grant"}


@pytest.fixture
def con_gettoni(nodo, monkeypatch):  # noqa: F811
    ingresso = IngressoConGettoni(nodo["in"])
    monkeypatch.setattr(field_entry, "signin", lambda environ=None: ingresso)
    nodo["kc"].ingresso = ingresso
    return {**nodo, "in": ingresso}


def _collaudo(orcid: str) -> None:
    person = people_module.registry().get(orcid)
    person.trial_at, person.trial_by, person.trial_why = ("2027-01-01T10:00:00+00:00", GESTORE,
                                                          "prova")
    people_module.registry().put(person)


def _rinnova(n, rt):
    return n["c"].post(RINNOVO, json={"refresh_token": rt})


# ═══ 1 · dove il nodo dà password sue, il rinnovo c'è ════════════════════════

def test_sul_NODO_PERSONALE_LA_SESSIONE_DOPO_IL_CAMBIO_SI_RINNOVA(con_gettoni, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "personal")
    r = _cambia(con_gettoni, "finta-di-mario", "finta-nuova")
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["refresh_at"] == "POST /v1/field-sign-in/refresh", "la console tiene il rinnovo"
    ok = _rinnova(con_gettoni, got["refresh_token"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["access_token"] and ok.json()["refresh_token"] == got["refresh_token"]


def test_su_un_NODO_NON_DICHIARATO_COME_PRIMA_DA_PERSONALE(con_gettoni, monkeypatch):
    """Un nodo che non dichiara il suo tipo dà password sue (`gives_field_passwords`):
    il rinnovo c'è anche lì."""
    monkeypatch.delenv("EM_NODE_KIND", raising=False)
    monkeypatch.delenv("EM_NODE_PROFILE", raising=False)
    r = _cambia(con_gettoni, "finta-di-mario", "finta-nuova")
    assert r.status_code == 200 and r.json()["refresh_at"]
    assert _rinnova(con_gettoni, r.json()["refresh_token"]).status_code == 200


def test_sull_ISTITUZIONALE_L_UTENTE_DI_COLLAUDO_SI_RINNOVA(con_gettoni, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    _collaudo(MARIO)
    r = _cambia(con_gettoni, "finta-di-mario", "finta-nuova")
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["refresh_at"] == "POST /v1/field-sign-in/refresh"
    ok = _rinnova(con_gettoni, got["refresh_token"])
    assert ok.status_code == 200, ok.text
    assert field_entry.token_claims(ok.json())["orcid"] == MARIO


# ═══ 2 · dove non ne dà, resta chiuso ════════════════════════════════════════

def test_sull_ISTITUZIONALE_SENZA_UTENTI_DI_COLLAUDO_RESTA_CHIUSO_E_KEYCLOAK_NON_SI_SENTE(
        con_gettoni, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    r = _rinnova(con_gettoni, f"finto-rinnovo-{MARIO}")
    assert r.status_code == 409
    assert "gives no passwords of its own" in r.json()["detail"]
    assert con_gettoni["in"].rinnovi == [], "nessuna domanda al realm"


def test_sull_ISTITUZIONALE_CHI_NON_E_DI_COLLAUDO_RESTA_FUORI_ANCHE_SE_ALTRI_LO_SONO(
        con_gettoni, monkeypatch):
    """La persona si legge dal gettone che Keycloak ha appena dato al nodo, non da
    quello che manda chi chiede: Orsola non è di collaudo, Mario sì."""
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    _collaudo(MARIO)
    r = _rinnova(con_gettoni, f"finto-rinnovo-{ORSOLA}")
    assert r.status_code == 409, r.text
    assert "access_token" not in r.json(), "nessun gettone esce"
    assert con_gettoni["in"].rinnovi == [f"finto-rinnovo-{ORSOLA}"]
    assert _rinnova(con_gettoni, f"finto-rinnovo-{MARIO}").status_code == 200


def test_sull_ISTITUZIONALE_UN_GETTONE_CHE_NON_SI_LEGGE_RESTA_FUORI(con_gettoni, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    _collaudo(MARIO)
    monkeypatch.setattr(con_gettoni["in"], "refresh",
                        lambda rt: (200, {"access_token": "non-un-jwt", "refresh_token": rt}))
    assert _rinnova(con_gettoni, f"finto-rinnovo-{MARIO}").status_code == 409


def test_sull_ISTITUZIONALE_UN_UTENTE_DI_COLLAUDO_TOLTO_NON_SI_RINNOVA_PIU(con_gettoni,
                                                                         monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    _collaudo(MARIO)
    _collaudo(ORSOLA)
    assert _rinnova(con_gettoni, f"finto-rinnovo-{MARIO}").status_code == 200
    person = people_module.registry().get(MARIO)
    person.trial_at = ""
    people_module.registry().put(person)
    assert _rinnova(con_gettoni, f"finto-rinnovo-{MARIO}").status_code == 409


# ═══ 3 · il nodo da campo non cambia ═════════════════════════════════════════

def test_il_NODO_DA_CAMPO_NON_CAMBIA(con_gettoni):
    r = _cambia(con_gettoni, "finta-di-mario", "finta-nuova")
    assert r.status_code == 200 and r.json()["refresh_at"] == "POST /v1/field-sign-in/refresh"
    assert _rinnova(con_gettoni, f"finto-rinnovo-{MARIO}").status_code == 200
    no = _rinnova(con_gettoni, "altro")
    assert no.status_code == 401 and no.json()["detail"] == "the session ended: log in again"
    entra = con_gettoni["c"].post("/v1/field-sign-in",
                                  json={"who": "rossi", "password": "finta-nuova"})
    assert entra.status_code == 200 and entra.json()["refresh_at"]


def test_l_INGRESSO_COL_NOME_RESTA_DEL_SOLO_CAMPO(con_gettoni, monkeypatch):
    """Il rinnovo si apre; l'ingresso col nome no: è un'altra decisione."""
    monkeypatch.setenv("EM_NODE_KIND", "personal")
    r = con_gettoni["c"].post("/v1/field-sign-in", json={"who": "rossi",
                                                         "password": "finta-di-mario"})
    assert r.status_code == 409


# ═══ 4 · una regola sola, e il gettone letto solo se viene dal realm ═════════

def test_la_REGOLA_E_QUELLA_CHE_C_ERA():
    main = (APP / "main.py").read_text(encoding="utf-8")
    route = main.split('@v1_public.post("/field-sign-in/refresh"', 1)[1].split("\nclass ", 1)[0]
    assert "node_kind_module.gives_field_passwords()" in route
    assert "people_module.is_trial_user(" in route
    assert "trial_module.count()" in route
    assert "is_field()" not in route, "la chiusura del 29 dicembre è tolta"
    # la risposta del cambio password dice sempre dove si rinnova
    me = main.split('@v1.post("/me/password"', 1)[1].split("\n@v1", 1)[0]
    assert 'out["refresh_at"] = "POST /v1/field-sign-in/refresh"' in me
    assert "is_field()" not in me


def test_le_PRETESE_SI_LEGGONO_SOLO_DAL_GETTONE_CHE_IL_REALM_DA_AL_NODO():
    assert field_entry.token_claims({"access_token": _gettone(MARIO)})["orcid"] == MARIO
    assert field_entry.token_claims({"access_token": "finto"}) == {}
    assert field_entry.token_claims({}) == {}
    main = (APP / "main.py").read_text(encoding="utf-8")
    route = main.split('@v1_public.post("/field-sign-in/refresh"', 1)[1].split("\nclass ", 1)[0]
    assert "token_claims(payload)" in route, "il gettone che Keycloak ha appena dato"
    assert "token_claims(body" not in route, "mai quello che manda chi chiede"


def test_la_CONSOLE_TIENE_IL_RINNOVO_QUANDO_IL_NODO_LO_DICE():
    js = (APP / "node_admin" / "console.js").read_text(encoding="utf-8")
    body = js.split("adoptTokens(got)", 1)[1].split("},", 1)[0]
    assert "if (got.refresh_at) fieldSession = true;" in body
    assert "refresh_token: got.refresh_at ? got.refresh_token" in body


def test_i_DOCUMENTI_LO_DICONO():
    rest = (REPO / "docs" / "REST-API.md").read_text(encoding="utf-8")
    assert "on every node that gives passwords of its own" in rest
    assert "Only on a declared field node: an\ninstitutional node stays ORCID alone (409)" \
        not in rest
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "La sessione che si rinnova anche dopo il cambio password" in changelog


# ═══ 5 · la pagina vera: dopo il cambio resta dentro oltre il gettone ════════

_TOPPA = f'''
import time as _time
from fastapi import HTTPException as _H
from app import ws as _ws, field_entry as _fe, keycloak_admin as _kc

class _Chiuso:
    enforcing = True
    def describe(self):
        return "keycloak"

#: il gettone dato dopo il cambio vale VENTI secondi; quelli rinnovati cinque minuti
_DURA = 20
_DATI = {{}}
_RINNOVI = []

def _verify(token):
    if token == "tok-mario":
        return {{"orcid": "{MARIO}", "name": "Mario Rossi", "em_auth": "node_password"}}
    if token in _DATI and _time.monotonic() < _DATI[token]:
        return {{"orcid": "{MARIO}", "name": "Mario Rossi", "em_auth": "node_password"}}
    raise _H(status_code=401, detail="the token has expired")

for _a in {{id(m.authenticator): m.authenticator, id(_ws.authenticator): _ws.authenticator}}.values():
    _a.settings = _Chiuso()
    _a.verify = _verify

class _Ingresso:
    giuste = {{"{MARIO}": "finta-di-mario"}}
    def configured(self):
        return True
    def why_not(self):
        return ""
    def grant(self, username, password):
        if self.giuste.get(username) == password:
            tok = "finto-dopo-il-cambio"
            _DATI[tok] = _time.monotonic() + _DURA
            return 200, {{"access_token": tok, "refresh_token": "finto-rinnovo-" + username,
                          "expires_in": _DURA}}
        return 401, {{"error": "invalid_grant", "error_description": "Invalid user credentials"}}
    def refresh(self, rt):
        _RINNOVI.append(rt)
        tok = "finto-rinnovato-%d" % len(_RINNOVI)
        _DATI[tok] = _time.monotonic() + 300
        return 200, {{"access_token": tok, "refresh_token": rt, "expires_in": 300}}

_IN = _Ingresso()

class _Kc:
    def configured(self):
        return True
    def describe(self):
        return "finto"
    def user(self, orcid):
        return {{"id": "id-" + orcid}}
    def facts(self, orcid):
        return {{"exists": True, "enabled": True, "orcid_linked": False,
                 "password": orcid in _IN.giuste}}
    def set_password(self, user_id, password, *, temporary=True):
        _IN.giuste[user_id[3:]] = password
    def clear_update_password(self, user_id):
        pass

_fe.signin = lambda environ=None: _IN
_kc.admin = lambda environ=None: _Kc()

@m.app.get("/__rinnovi__")
def _quanti():
    return {{"rinnovi": len(_RINNOVI)}}

from app import people as _people
_people.registry().put(_people.Person("{MARIO}", "Mario Rossi", "user", name_from="hand"))
'''

_CAMMINO = """<!doctype html><html><body><pre id="out">in attesa</pre>
<iframe id="f" style="width:1100px;height:1400px"></iframe>
<script>
const lang = location.hash.slice(1) || "it";
sessionStorage.setItem("sg.console.silent-tried", "1");
localStorage.setItem("sg.locale.v1", lang);
const f = document.getElementById("f"), out = document.getElementById("out");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const seen = {};
async function until(test, tries = 100) {
  for (let i = 0; i < tries; i++) {
    const got = test();
    if (got) return got;
    await wait(100);
  }
  return null;
}
(async () => {
  try {
    await new Promise((ok) => { f.addEventListener("load", ok, { once: true }); f.src = "/home/"; });
    const d = f.contentDocument;
    (await until(() => d.querySelector(".porta-dev button"))).click();
    await wait(100);
    d.getElementById("token-input").value = "tok-mario";
    d.getElementById("token-ok").click();
    let box = await until(() => d.getElementById("h-account"));
    await wait(300);
    const form = box.querySelector("[data-password]");
    form.querySelector("[name=current]").value = "finta-di-mario";
    form.querySelector("[name=new]").value = "finta-nuova";
    form.querySelector("[data-pw-acts] button").click();
    await until(() => form.querySelector("[data-pw-said]").dataset.reason);
    seen.pwReason = form.querySelector("[data-pw-said]").dataset.reason;
    // il gettone della sessione nuova vale 20 s: si aspetta oltre
    await wait(25000);
    seen.rinnovi = (await (await fetch("/__rinnovi__")).json()).rinnovi;
    seen.lapsed = Boolean(d.querySelector(".lapsed"));
    box = d.getElementById("h-account");
    const sel = box.querySelector("[data-lang]");
    sel.value = lang === "it" ? "en" : "it";
    sel.dispatchEvent(new Event("change"));
    await until(() => !box.querySelector("[data-lang-offer]").hidden, 50);
    const p = await (await fetch("/v1/me/profile", { headers: { Authorization: "Bearer tok-mario" } })).json();
    seen.lang = p.lang;
  } catch (e) { seen.error = String(e && e.stack || e); seen.at = f.contentDocument?.body?.innerText?.slice(0, 600); }
  out.textContent = JSON.stringify(seen);
})();
</script></body></html>"""


def _needs_chrome(fn):
    from pagina_vera import needs_chrome
    return needs_chrome(fn)


@pytest.fixture
def console_personale(tmp_path_factory):
    from pagina_vera import server
    tmp = tmp_path_factory.mktemp("sessione")
    with server(tmp, patch=_TOPPA, pages={"cammino.html": _CAMMINO},
                env={"EM_NODE_KIND": "personal", "EM_PEOPLE_DIR": str(tmp / "registro")}) as base:
        yield base


@_needs_chrome
def test_DALLA_PAGINA_SUL_PERSONALE_DOPO_IL_CAMBIO_RESTA_DENTRO_OLTRE_IL_GETTONE(
        console_personale):
    from tests.test_chiedere_l_accesso import _cammina
    seen = _cammina(console_personale, "it")
    assert "error" not in seen, seen
    assert seen["pwReason"] == "changed"
    assert seen["rinnovi"] >= 1, f"la pagina non ha rinnovato dal nodo: {json.dumps(seen)}"
    assert seen["lapsed"] is False
    assert seen["lang"] == "en", "il passo dopo la scadenza del primo gettone è passato"


def test_un_ORCID_DI_PROVA_NON_SERVE():
    """Gli iD di queste prove sono finti e non di prova (0000-0000-…): così un
    utente di collaudo lo è per il segno del gestore, non per definizione."""
    assert not people_module.is_test_orcid(MARIO) and not people_module.is_test_orcid(ORSOLA)
    assert _orcid(4001) == MARIO
