"""Le frasi dell'accesso sul nodo da campo (1 gennaio 2027, MICRO-angolo-2).

Dallo studio «chi sono e dove lavoro», domande C1 e C2, decise da E.D. il 1
gennaio (12:44 e 13:38). **Cambia una regola firmata il 29 dicembre**: «fuori
elenco» e «password sbagliata» avevano la stessa frase, lo stesso codice e lo
stesso tempo (`app/field_entry.py`, punto 2). Ora:

1. quattro esiti, quattro frasi in italiano e in inglese, e un codice per le
   macchine (`reason`): `not_listed` · `wrong_password` · `first_time` (con
   `card_code`) · `must_choose`; più `too_many` e `same_name`. Le chiavi e gli
   stati di prima restano (401, 409 con `must_choose`, 429);
2. la distinzione la fa il nodo sul suo registro; con due omonimi nessun nome
   e nessun iD a schermo;
3. l'istituzionale resta com'è;
4. dopo cinque password sbagliate l'attesa cresce, per persona: 30 s, 1, 2, 5
   minuti, e lì resta; la risposta dice i secondi; il gestore vede il nome nel
   pannello «Campo» e toglie l'attesa; una password giusta azzera; chi è dentro
   resta dentro. Mai la chiusura.

Tutti i valori sono FINTI: nessuna password vera, nessun token vero.
"""

from __future__ import annotations

import html
import json
import pathlib
import re

import pytest

from app import enrolment, field_entry, node_card
from app import main as main_module
from app import people as people_module
from tests.test_come_si_entra_in_un_nodo_da_campo import tre  # noqa: F401 — la fixture
from tests.test_entrare_col_telefono import (  # noqa: F401 — la fixture
    CARLA, MARIA, MARIO, _entra, _orcid, campo)

REPO = pathlib.Path(__file__).resolve().parent.parent
APP = REPO / "app"
NUOVO = _orcid(2001)          # in elenco, nessuna password qui
GESTORE = _orcid(2002)


class Orologio:
    """Il tempo dell'attesa, in mano alla prova."""

    def __init__(self):
        self.t = 1_800_000_000.0

    def time(self):
        return self.t


@pytest.fixture()
def ora(monkeypatch):
    o = Orologio()
    monkeypatch.setattr(field_entry, "time", o)
    field_entry.WAITS.reset()
    return o


def _nuovo(campo, orcid=NUOVO, name="Nadia Verdi"):
    with campo["campo"].attivo():
        people_module.registry().put(people_module.Person(orcid, name, "user"))


def _gestore(campo, monkeypatch):
    monkeypatch.setattr(main_module, "_require_operator", lambda request: GESTORE)


# ═══ 1 · quattro esiti, quattro frasi ═══════════════════════════════════════

def test_i_QUATTRO_ESITI_DANNO_QUATTRO_FRASI_IN_ITALIANO_E_IN_INGLESE(campo, ora):
    _nuovo(campo)
    campo["in"].temporanee.add(CARLA)
    fuori = _entra(campo, "Demetrescu", "finta-qualsiasi")
    sbagliata = _entra(campo, "mario rossi", "finta-sbagliata")
    prima = _entra(campo, "verdi", "finta-qualsiasi")
    provvisoria = _entra(campo, "bianchi", "finta-di-carla")
    got = [r.json() for r in (fuori, sbagliata, prima, provvisoria)]
    assert [g["reason"] for g in got] == ["not_listed", "wrong_password", "first_time",
                                          "must_choose"]
    assert [r.status_code for r in (fuori, sbagliata, prima, provvisoria)] == [401, 401, 401, 409]
    assert len({g["it"] for g in got}) == 4 and len({g["en"] for g in got}) == 4
    for g in got:
        assert g["it"] and g["en"] and g["it"] != g["en"]
        assert g["detail"] == g["en"], "i client di prima leggono detail"
    assert "«Demetrescu» manca dall'elenco" in got[0]["it"]
    assert "missing from this node's list" in got[0]["en"]
    assert "la password è un'altra" in got[1]["it"] and "a different one" in got[1]["en"]
    assert "prima volta su questo nodo" in got[2]["it"] and "First time" in got[2]["en"]
    assert "password provvisoria" in got[3]["it"] and "temporary password" in got[3]["en"]
    assert got[3]["must_choose"] is True and got[3]["min_length"] == 4, "le chiavi di prima"


def test_le_parole_della_scrivania(campo, ora):
    """Le frasi sono quelle del disegno (scrivania dei quattro esiti)."""
    p = field_entry.phrase
    assert p("not_listed", "Demetrescu")["it"] == (
        "Su questo nodo «Demetrescu» manca dall'elenco. Chiedi a chi gestisce il nodo di "
        "aggiungerti.")
    assert p("wrong_password", "Demetrescu")["en"] == (
        "Demetrescu is on the list; the password is a different one. Try again, or ask "
        "whoever manages the node to reset it.")
    assert p("first_time", card_code=True)["it"] == (
        "È la prima volta su questo nodo: scegli ora la tua password e tienila a mente. Ti "
        "serve il codice della cartolina.")
    assert p("must_choose")["en"] == (
        "The manager gave you a temporary password: choosing your own is the next step, here.")
    assert p("wrong_password", "de luca")["it"].startswith("De Luca è in elenco"), \
        "scritto in minuscolo, si legge col nome maiuscolo"
    assert p("not_listed", "McRae")["en"].startswith("«McRae»"), "scritto con le maiuscole resta"
    assert set(field_entry.REASONS) == {"not_listed", "wrong_password", "first_time",
                                        "must_choose", "too_many", "same_name"}


def test_la_PRIMA_VOLTA_DICE_SE_SERVE_IL_CODICE_DELLA_CARTOLINA(campo, ora, monkeypatch):
    _nuovo(campo)
    senza = _entra(campo, "nadia", "finta-qualsiasi").json()
    assert senza["reason"] == "first_time" and senza["card_code"] is False
    assert "chi gestisce il nodo" in senza["it"] and "whoever manages" in senza["en"]
    monkeypatch.setattr(enrolment, "holds_open",
                        lambda orcid, now=None: {"from": "x"} if orcid == NUOVO else None)
    con = _entra(campo, "nadia", "finta-qualsiasi").json()
    assert con["reason"] == "first_time" and con["card_code"] is True
    assert "codice della cartolina" in con["it"] and "code on your card" in con["en"]


def test_FUORI_ELENCO_DICE_CHI_GESTISCE_IL_NODO_SE_LA_CARTA_LO_DICE(campo, ora):
    assert "Lo gestisce" not in _entra(campo, "Demetrescu", "x-finta").json()["it"]
    with campo["campo"].attivo():
        node_card.set_managed_by("Ufficio scavi, Simone", by=GESTORE)
    got = _entra(campo, "Demetrescu", "x-finta").json()
    assert got["it"].endswith("Lo gestisce: Ufficio scavi, Simone.")
    assert got["en"].endswith("It is managed by: Ufficio scavi, Simone.")


def test_un_iD_SCRITTO_PER_INTERO_E_FUORI_ELENCO_DICE_FUORI_ELENCO(campo, ora):
    altro = _orcid(2999)
    r = _entra(campo, altro, "finta-qualsiasi")
    assert r.status_code == 401 and r.json()["reason"] == "not_listed"
    assert _entra(campo, CARLA, "finta-di-carla").json()["orcid"] == CARLA, "l'iD vale come prima"


# ═══ 2 · due omonimi: nessun nome, nessun iD ═════════════════════════════════

def test_DUE_OMONIMI_NESSUN_ID_NESSUN_ELENCO(campo, ora):
    r = _entra(campo, "rossi", "finta-sbagliata")
    assert r.json()["reason"] == "wrong_password"
    assert MARIO not in r.text and MARIA not in r.text
    assert "Mario" not in r.text and "Maria" not in r.text, "solo le parole scritte"
    campo["in"].giuste[MARIA] = "finta-di-mario"
    r = _entra(campo, "rossi", "finta-di-mario")
    assert r.status_code == 409 and r.json()["reason"] == "same_name"
    assert "nome e cognome" in r.json()["it"] and "first name" in r.json()["detail"]


def test_un_OMONIMO_CON_PASSWORD_E_UNO_SENZA_E_PASSWORD_SBAGLIATA(campo, ora):
    _nuovo(campo, NUOVO, "Nadia Rossi")
    assert _entra(campo, "rossi", "finta-sbagliata").json()["reason"] == "wrong_password"
    _nuovo(campo, _orcid(2003), "Nadia Neri")
    _nuovo(campo, _orcid(2004), "Lia Neri")
    assert _entra(campo, "neri", "finta-sbagliata").json()["reason"] == "first_time", \
        "tutti e due senza password: prima volta"


def test_UN_NOME_TROPPO_COMUNE_CHIEDE_NOME_E_COGNOME(campo, ora):
    for n in range(field_entry.MAX_CANDIDATES + 1):
        _nuovo(campo, _orcid(2100 + n), f"Persona{n} Esposito")
    r = _entra(campo, "esposito", "finta-qualsiasi")
    assert r.status_code == 409 and r.json()["reason"] == "same_name"
    assert "molte persone" in r.json()["it"]


def test_l_ISTITUZIONALE_RESTA_COM_E(campo, ora, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    r = _entra(campo, "Demetrescu", "finta-qualsiasi")
    assert r.status_code == 409 and "ORCID" in r.json()["detail"] and "reason" not in r.json()


# ═══ 4 · l'attesa che cresce ════════════════════════════════════════════════

def test_l_ATTESA_CRESCE_30_60_120_300_E_LI_RESTA(campo, ora):
    seen = []
    for prova in range(1, 10):
        r = _entra(campo, "carla", "finta-sbagliata")
        assert r.status_code == 401 and r.json()["reason"] == "wrong_password", (prova, r.text)
        seen.append(r.json().get("retry_after", 0))
        if seen[-1]:
            # durante l'attesa: 429 coi secondi, anche con la password giusta,
            # e la password non si prova nemmeno
            ora.t += seen[-1] - 10
            campo["in"].provati.clear()
            w = _entra(campo, "carla", "finta-di-carla")
            assert w.status_code == 429 and w.json()["reason"] == "too_many"
            assert w.json()["retry_after"] == 10 and w.headers["Retry-After"] == "10"
            assert "10 secondi" in w.json()["it"] and "10 seconds" in w.json()["en"]
            assert CARLA not in campo["in"].provati
            ora.t += 10
    assert seen == [0, 0, 0, 0, 30, 60, 120, 300, 300]


def test_le_ULTIME_PROVE_LIBERE_SI_DICONO(campo, ora):
    frasi = [_entra(campo, "carla", "finta-sbagliata").json()["it"] for _ in range(5)]
    assert "aspettare" not in frasi[0] and "aspettare" not in frasi[1]
    assert "altre due prove" in frasi[2] and "un’altra prova" in frasi[3]
    assert "aspetta 30 secondi" in frasi[4]


def test_UNA_PASSWORD_GIUSTA_AZZERA(campo, ora):
    for _ in range(4):
        _entra(campo, "carla", "finta-sbagliata")
    assert _entra(campo, "carla", "finta-di-carla").status_code == 200
    for _ in range(4):
        assert "retry_after" not in _entra(campo, "carla", "finta-sbagliata").json()


def test_la_PRIMA_VOLTA_NON_CONTA_E_FUORI_ELENCO_NEMMENO(campo, ora):
    _nuovo(campo)
    for _ in range(12):
        assert _entra(campo, "nadia", "finta-qualsiasi").json()["reason"] == "first_time"
        assert _entra(campo, "Demetrescu", "x-finta").json()["reason"] == "not_listed"
    assert field_entry.WAITS.waiting() == []


def test_UN_ORA_SENZA_ERRORI_DIMENTICA_IL_CONTO(campo, ora):
    for _ in range(5):
        _entra(campo, "carla", "finta-sbagliata")
    ora.t += field_entry._Waits.FORGET + 1
    assert "retry_after" not in _entra(campo, "carla", "finta-sbagliata").json()


def test_CON_DUE_OMONIMI_LA_PROVA_SBAGLIATA_CONTA_PER_TUTTI_E_DUE(campo, ora):
    for _ in range(5):
        _entra(campo, "rossi", "finta-sbagliata")
    assert {w["orcid"] for w in field_entry.WAITS.waiting()} == {MARIO, MARIA}
    r = _entra(campo, "rossi", "finta-di-mario")
    assert r.status_code == 429 and MARIO not in r.text


def test_CHI_E_GIA_DENTRO_RESTA_DENTRO(campo, ora):
    ok = _entra(campo, "carla", "finta-di-carla").json()
    for _ in range(6):
        _entra(campo, "carla", "finta-sbagliata")
    assert field_entry.WAITS.left(CARLA) > 0
    with campo["campo"].attivo():
        r = campo["c"].post("/v1/field-sign-in/refresh",
                            json={"refresh_token": ok["refresh_token"]})
    assert r.status_code == 200, "il rinnovo non guarda l'attesa"


def test_il_GESTORE_VEDE_IL_NOME_E_TOGLIE_L_ATTESA(campo, ora, monkeypatch):
    _gestore(campo, monkeypatch)
    for _ in range(5):
        _entra(campo, "carla", "finta-sbagliata")
    with campo["campo"].attivo():
        got = campo["c"].get("/v1/admin/field/waits").json()
        assert got["field"] is True and got["steps"] == [30, 60, 120, 300]
        assert got["waits"] == [{"orcid": CARLA, "failures": 5, "seconds_left": 30,
                                 "name": "Carla Bianchi"}]
        r = campo["c"].delete(f"/v1/admin/field/waits/{CARLA}")
        assert r.status_code == 200 and r.json()["lifted"] is True
        assert campo["c"].delete(f"/v1/admin/field/waits/{CARLA}").status_code == 404
        assert campo["c"].get("/v1/admin/field/waits").json()["waits"] == []
        log = people_module.read_log()
    assert _entra(campo, "carla", "finta-di-carla").status_code == 200
    kinds = [(e["kind"], e.get("orcid"), e.get("by")) for e in log]
    assert ("person.field_wait_lifted", CARLA, GESTORE) in kinds
    assert ("person.field_wait", CARLA, None) in kinds
    assert not any("finta" in json.dumps(e) for e in log), "nessuna password nel registro"


def test_LE_ROTTE_DEL_GESTORE_SONO_DEGLI_OPERATORI(campo, ora, monkeypatch):
    from fastapi import HTTPException

    def _no(request):
        raise HTTPException(status_code=403, detail="operators only (finto)")
    monkeypatch.setattr(main_module, "_require_operator", _no)
    with campo["campo"].attivo():
        assert campo["c"].get("/v1/admin/field/waits").status_code == 403
        assert campo["c"].delete(f"/v1/admin/field/waits/{CARLA}").status_code == 403


# ═══ la console e i documenti ═══════════════════════════════════════════════

def test_la_CONSOLE_DICE_LA_FRASE_DEL_NODO_NELLA_SUA_LINGUA():
    js = (APP / "node_admin" / "console.js").read_text(encoding="utf-8")
    assert "got[LOCALE] || got.en || got.detail" in js
    assert "said.dataset.reason" in js
    i18n = (APP / "node_admin" / "i18n.js").read_text(encoding="utf-8")
    assert "porta.name.notRight" not in i18n, "la frase unica del 29 dicembre è uscita"


def test_il_PANNELLO_CAMPO_MOSTRA_CHI_ASPETTA():
    js = (APP / "node_admin" / "modules" / "campo.js").read_text(encoding="utf-8")
    assert '"/admin/field/waits"' in js and "api.del(`/admin/field/waits/" in js
    i18n = (APP / "node_admin" / "i18n.js").read_text(encoding="utf-8")
    for key in ("campo.waits.title", "campo.waits.why", "campo.waits.left",
                "campo.waits.over", "campo.waits.lift"):
        assert i18n.count(f'"{key}"') >= 2, f"{key} in italiano e in inglese"
    assert "Togli l'attesa" in i18n and "Lift the wait" in i18n


def test_i_DOCUMENTI_DICONO_I_CODICI_E_L_ATTESA():
    rest = (REPO / "docs" / "REST-API.md").read_text(encoding="utf-8")
    admin = (REPO / "docs" / "NODE-ADMIN-API.md").read_text(encoding="utf-8")
    log = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    for reason in field_entry.REASONS:
        assert f"`{reason}`" in rest, reason
    assert "Retry-After" in rest
    assert "/v1/admin/field/waits" in admin and "person.field_wait_lifted" in admin
    assert "MICRO-angolo-2" in log
    head = (APP / "field_entry.py").read_text(encoding="utf-8")[:9000]
    assert "Cambiato il 1 gennaio 2027" in head and "13:38" in head


# ═══ la pagina vera, in Chrome senza testa ══════════════════════════════════

from pagina_vera import dom, needs_chrome, server  # noqa: E402

_TOPPA = '''
import json as _json
from starlette.responses import JSONResponse as _J
from app import field_entry as _fe

_AUTH = {"issuer": "http://realm.invalid/realms/em", "client_id": "em-console",
         "redirect_uri": "", "authorization_endpoint": "http://realm.invalid/realms/em/protocol/openid-connect/auth",
         "token_endpoint": "", "end_session_endpoint": "", "scope": "openid", "enforcing": True,
         "orcid_idp": "", "orcid_idp_ready": False, "orcid_idp_why": "", "node_name": "",
         "native_client_id": "", "field_password": True, "field_sign_in": True,
         "password_min_length": 4}
_ESITI = {"demetrescu": (401, "not_listed", {}), "rossi": (401, "wrong_password", {}),
          "verdi": (401, "first_time", {"card_code": True}),
          "bianchi": (409, "must_choose", {})}

@m.app.middleware("http")
async def _porta_di_prova(request, call_next):
    p = request.url.path
    if p.endswith("/v1/auth-config"):
        return _J(_AUTH)
    if p.endswith("/v1/admin/whoami"):
        return _J({"detail": "no token"}, status_code=401)
    if p.endswith("/v1/field-sign-in"):
        who = (await request.json()).get("who", "")
        status, reason, extra = _ESITI[who.lower()]
        body = _fe.phrase(reason, who, **extra)
        if reason == "must_choose":
            body.update({"must_choose": True, "min_length": 4})
        return _J(body, status_code=status)
    return await call_next(request)
'''

_GUARDA = """<!doctype html><html><body><pre id="out">in attesa</pre>
<iframe id="f" style="width:420px;height:900px"></iframe>
<script>
const lang = location.hash.slice(1) || "it";
sessionStorage.setItem("sg.console.silent-tried", "1");
localStorage.setItem("sg.locale.v1", lang);
const f = document.getElementById("f"), out = document.getElementById("out");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
f.addEventListener("load", async () => {
  await wait(2000);
  const d = f.contentDocument, form = d.getElementById("porta-name"), seen = [];
  for (const who of ["Demetrescu", "Rossi", "Verdi", "Bianchi"]) {
    form.querySelector("[name=who]").value = who;
    form.querySelector("[name=password]").value = "finta";
    form.requestSubmit();
    await wait(700);
    const said = form.querySelector(".porta-name-said");
    seen.push({ who, text: said.textContent, reason: said.dataset.reason,
                newShown: !form.querySelector("[data-new]").hidden });
  }
  out.textContent = JSON.stringify(seen);
}, { once: true });
f.src = "/home/";
</script></body></html>"""


@pytest.fixture(scope="module")
def porta(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("frasi")
    with server(tmp, patch=_TOPPA, pages={"guarda.html": _GUARDA}) as base:
        yield base


def _guarda(base: str, lang: str) -> list:
    page = dom(f"{base}/__prova__/guarda.html#{lang}", budget_ms=14000)
    found = re.search(r'<pre id="out">(.*?)</pre>', page, re.S)
    assert found and found.group(1).startswith("["), page[:1500]
    return json.loads(html.unescape(found.group(1)))


@needs_chrome
@pytest.mark.parametrize("lang", ["it", "en"])
def test_DALLA_CONSOLE_QUATTRO_FRASI(porta, lang):
    seen = _guarda(porta, lang)
    assert [s["reason"] for s in seen] == ["not_listed", "wrong_password", "first_time",
                                           "must_choose"]
    texts = [s["text"] for s in seen]
    assert len(set(texts)) == 4
    want = [field_entry.phrase("not_listed", "Demetrescu")[lang],
            field_entry.phrase("wrong_password", "Rossi")[lang],
            field_entry.phrase("first_time", card_code=True)[lang],
            field_entry.phrase("must_choose")[lang]]
    assert texts == want
    assert seen[3]["newShown"] is True, "la provvisoria apre il campo della password nuova"
