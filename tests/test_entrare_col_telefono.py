"""Entrare in un nodo da campo col telefono (E.D., 29 dicembre 2026).

Le cinque decisioni di E.D. e come il server le realizza (`app/field_entry.py`):

1. **la cartolina col QR** — un URL del nodo da campo con iD, nome e codice nel
   frammento; la console dell'istituzionale le stampa, con la scadenza in chiaro;
2. **si entra anche col cognome** — solo sul nodo da campo; due cognomi uguali
   si distinguono con la password. Fino al 1 gennaio 2027 un nome che non c'è
   rispondeva come una password sbagliata; dal 1 gennaio (E.D., 12:44) le due
   risposte sono distinte, e le prove qui sono riscritte con la data (le nuove
   stanno in `tests/test_le_frasi_dell_accesso.py`);
3. **quattro caratteri sul nodo da campo**, dichiarati sulla carta, nel
   preflight e nella ricevuta del gemellaggio;
4. **il reset dal telefono** — la stessa rotta, temporanea, da un pannello
   stretto;
5. **il gestore del campo emette un codice dichiarando l'iD** — la cifra di
   controllo si verifica e non si corregge; la persona è «non verificata»; la
   riconciliazione la porta al centro come proposta, e non le apre niente.

Tutti i valori sono FINTI e dichiarati tali: nessuna password vera, nessun hash,
nessun token veri. Le «password» si chiamano `finta-…` o sono quattro lettere
inventate per la prova del minimo.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import subprocess
import shutil

import pytest

from app import enrolment, field_entry, keycloak_admin, node_kind, preflight, twinning
from app import main as main_module
from app import people as people_module
from app.access import Acl
from tests.test_come_si_entra_in_un_nodo_da_campo import (  # noqa: F401 — la fixture
    FINTA, FintoKeycloak, _gemella, _iscrivi, tre)
from tests.test_il_biglietto_e_il_ritiro import ANNA, CARLA, FINE, STANZA

REPO = pathlib.Path(__file__).resolve().parent.parent
APP = REPO / "app"
CORTA = "zeta"            # quattro caratteri, finti: il minimo del campo


def _orcid(n: int, prefix: str = "0000-0001") -> str:
    """Un iD con la cifra di controllo giusta, fuori dall'intervallo di prova."""
    base = (prefix.replace("-", "") + f"{n:07d}")[:15]
    total = 0
    for ch in base:
        total = (total + int(ch)) * 2
    r = (12 - total % 11) % 11
    d = base + ("X" if r == 10 else str(r))
    return f"{d[0:4]}-{d[4:8]}-{d[8:12]}-{d[12:16]}"


MARIO, MARIA, NUOVA = _orcid(1001), _orcid(1002), _orcid(1003)
GESTORE = _orcid(1004)


class FintoIngresso:
    """La concessione diretta di Keycloak, finta: un dizionario iD → password
    finta, più quelle temporanee. Tiene i nomi utente provati (mai la password)."""

    def __init__(self):
        self.giuste: dict = {}
        self.temporanee: set = set()
        self.provati: list = []
        self.client_rifiutato = False

    def configured(self):
        return True

    def why_not(self):
        return "not configured (finto)"

    def grant(self, username, password):
        self.provati.append(username)
        if self.client_rifiutato:
            return 401, {"error": "unauthorized_client",
                         "error_description": "Client not allowed for direct access grants"}
        if self.giuste.get(username) == password:
            if username in self.temporanee:
                return 400, {"error": "invalid_grant",
                             "error_description": "Account is not fully set up"}
            return 200, {"access_token": f"finto-accesso-{username}",
                         "refresh_token": f"finto-rinnovo-{username}", "expires_in": 300}
        return 401, {"error": "invalid_grant", "error_description": "Invalid user credentials"}

    def refresh(self, rt):
        if str(rt).startswith("finto-rinnovo-"):
            return 200, {"access_token": "finto-accesso-nuovo", "refresh_token": rt,
                         "expires_in": 300}
        return 400, {"error": "invalid_grant"}


class KeycloakConAzioni(FintoKeycloak):
    def __init__(self, ingresso):
        super().__init__()
        self.ingresso = ingresso
        self.azioni_tolte: list = []

    def set_password(self, user_id, password, *, temporary=True):
        super().set_password(user_id, password, temporary=temporary)
        orcid = user_id.replace("id-", "", 1)
        self.ingresso.giuste[orcid] = password
        if not temporary:
            self.ingresso.temporanee.discard(orcid)

    def clear_update_password(self, user_id):
        self.azioni_tolte.append(user_id)

    def describe(self):
        return "finto"

    def facts(self, orcid):
        # ha una password qui chi ne ha una nell'ingresso finto (1 gen 2027: il
        # nodo distingue «prima volta» da «password sbagliata»)
        return {"exists": True, "enabled": True, "orcid_linked": False,
                "password": orcid in self.ingresso.giuste}


@pytest.fixture()
def campo(tre, monkeypatch):
    """I nodi della prova del codice, con il campo che si dichiara da campo,
    l'ingresso finto, e tre persone sul campo: Mario e Maria Rossi, e Carla."""
    monkeypatch.setenv("EM_NODE_KIND", "field")
    ingresso = FintoIngresso()
    monkeypatch.setattr(field_entry, "signin", lambda environ=None: ingresso)
    kc = KeycloakConAzioni(ingresso)
    monkeypatch.setattr(keycloak_admin, "admin", lambda environ=None: kc)
    field_entry.WAITS.reset()
    with tre["campo"].attivo():
        reg = people_module.registry()
        reg.put(people_module.Person(MARIO, "Mario Rossi", "user"))
        reg.put(people_module.Person(MARIA, "Maria Rossi", "user"))
        reg.put(people_module.Person(CARLA, "Carla Bianchi", "user"))
    ingresso.giuste.update({MARIO: "finta-di-mario", MARIA: "finta-di-maria",
                            CARLA: "finta-di-carla"})
    return {**tre, "kc": kc, "in": ingresso}


def _entra(campo, who, password, **extra):
    with campo["campo"].attivo():
        return campo["c"].post("/v1/field-sign-in", json={"who": who, "password": password,
                                                          **extra})


# ── 1 · la cartolina col QR ──────────────────────────────────────────────────

def test_il_qr_e_un_url_del_nodo_da_campo_coi_dati_nel_frammento():
    url = field_entry.card_url("https://192.168.8.10:8443/em/", CARLA, "Carla Bianchi",
                               "K7Q4M-2XWPN")
    assert url.startswith("https://192.168.8.10:8443/em/home/enrol.html#")
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    assert parts.query == "", "niente nella query: andrebbe al server e nei log"
    assert "K7Q4M-2XWPN" in parts.fragment and CARLA in parts.fragment
    assert field_entry.read_card_url(url) == {"v": "1", "orcid": CARLA,
                                              "name": "Carla Bianchi", "code": "K7Q4M-2XWPN"}
    # un nome con spazi e accenti torna com'era
    url = field_entry.card_url("http://x.local", CARLA, "Niccolò D'Àvila", "AAAAA-BBBBB")
    assert field_entry.read_card_url(url)["name"] == "Niccolò D'Àvila"


def test_la_pagina_della_cartolina_esiste_legge_il_frammento_e_lo_toglie(tre):
    html = (APP / "node_admin" / "enrol.html").read_text(encoding="utf-8")
    js = (APP / "node_admin" / "enrol.js").read_text(encoding="utf-8")
    assert 'src="./enrol.js"' in html and 'no-referrer' in html
    for said in ('q.get("id")', 'q.get("n")', 'q.get("c")', '"/enrol"', "history.replaceState",
                 "sign_in?.min_length"):
        assert said in js, said
    with tre["campo"].attivo():
        r = tre["c"].get("/home/enrol.html")
        assert r.status_code == 200 and "enrol.js" in r.text


def test_le_cartoline_si_stampano_con_la_scadenza_piu_tarda_prima_della_ricevuta(tre):
    e, p = _gemella(tre)
    codice = next(r["code"] for r in e["enrolment_codes"] if r["orcid"] == CARLA)
    with tre["centro"].attivo():
        senza = tre["c"].get("/v1/admin/twinning/fields/campo/cards")
        assert senza.status_code == 422 and "field_url" in senza.json()["detail"]
        r = tre["c"].get("/v1/admin/twinning/fields/campo/cards",
                         params={"field_url": "https://10.0.0.5:8443/em"})
        assert r.status_code == 200, r.text
        got = r.json()
    assert got["valid_until_known"] is False
    massimo = (dt.datetime.fromisoformat(e["expires_at"]) + dt.timedelta(hours=72))
    fine = dt.datetime.fromisoformat(f"{FINE}T23:59:59+00:00")
    assert dt.datetime.fromisoformat(got["valid_until"]) == min(massimo, fine)
    [card] = got["cards"]
    assert card["orcid"] == CARLA and card["code"] == codice and card["name"] == "Carla"
    assert field_entry.read_card_url(card["url"])["code"] == codice
    assert card["url"].startswith("https://10.0.0.5:8443/em/home/enrol.html#")
    stampa = [x for x in tre["centro"].log if x.get("kind") == "twinning.cards"]
    assert stampa and stampa[-1]["cards"] == 1, "chi ha stampato resta nel registro"
    assert codice not in json.dumps(tre["centro"].log), "il codice no"


def test_dopo_la_ricevuta_la_cartolina_dice_la_data_vera(tre):
    e, p = _gemella(tre)
    assert p["receipt"]["enrolment_valid_until"] == p["enrolment_valid_until"]
    with tre["centro"].attivo():
        assert tre["c"].post("/v1/admin/twinning/receipt",
                             json={"receipt": p["receipt"]}).status_code == 200
        got = tre["c"].get("/v1/admin/twinning/fields/campo/cards",
                           params={"field_url": "https://10.0.0.5/em"}).json()
        nessuno = tre["c"].get("/v1/admin/twinning/fields/altro/cards",
                               params={"field_url": "https://10.0.0.5/em"})
    assert got["valid_until_known"] is True and got["valid_until"] == p["enrolment_valid_until"]
    assert nessuno.status_code == 404


def test_la_console_stampa_le_cartoline_con_la_scadenza_in_chiaro():
    js = (APP / "node_admin" / "modules" / "sincronizzazione.js").read_text(encoding="utf-8")
    i18n = (APP / "node_admin" / "i18n.js").read_text(encoding="utf-8")
    css = (APP / "node_admin" / "console.css").read_text(encoding="utf-8")
    assert "/cards?field_url=" in js and "window.print()" in js
    assert "cards.until" in js and "cards.atMost" in js
    assert '"cards.until": "Scade il {until}."' in i18n
    assert "@media print" in css and ".card-cut" in css


# ── 2 · si entra anche col cognome ───────────────────────────────────────────

def test_col_cognome_entra_chi_ha_la_password_giusta(campo):
    r = _entra(campo, "rossi", "finta-di-maria")
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["orcid"] == MARIA and got["access_token"] == f"finto-accesso-{MARIA}"
    assert MARIO not in r.text, "l'iD dell'omonimo non compare"
    r = _entra(campo, "Rossi", "finta-di-mario")
    assert r.json()["orcid"] == MARIO
    # anche il nome, anche senza accenti e maiuscole, anche nome e cognome
    assert _entra(campo, "carla", "finta-di-carla").json()["orcid"] == CARLA
    assert _entra(campo, "BIANCHI carla", "finta-di-carla").json()["orcid"] == CARLA
    # e l'iD, come prima
    assert _entra(campo, CARLA, "finta-di-carla").json()["orcid"] == CARLA


def test_un_nome_che_non_c_e_e_una_password_sbagliata_rispondono_diversi(campo):
    """Riscritta il 1 gennaio 2027 (E.D., 12:44; era «un nome che non c'è
    risponde come una password sbagliata»): sul nodo da campo il nodo dice se
    manchi dall'elenco o se la password è un'altra. Lo stato resta 401."""
    sbagliata = _entra(campo, "rossi", "finta-di-nessuno")
    nessuno = _entra(campo, "verdi", "finta-di-carla")
    pezzo = _entra(campo, "ross", "finta-di-mario")
    iD_altro = _entra(campo, ANNA, "finta-di-carla")
    for r in (sbagliata, nessuno, pezzo, iD_altro):
        assert r.status_code == 401
    assert sbagliata.json()["reason"] == "wrong_password"
    for r in (nessuno, pezzo, iD_altro):
        assert r.json()["reason"] == "not_listed", r.text
    # la prova a vuoto non serve più: chi non c'è non costa una domanda a Keycloak
    assert "~nobody-by-this-name~" not in campo["in"].provati


def test_due_omonimi_con_la_stessa_password_si_chiede_anche_il_nome(campo):
    campo["in"].giuste[MARIA] = "finta-di-mario"
    r = _entra(campo, "rossi", "finta-di-mario")
    assert r.status_code == 409 and "first name" in r.json()["detail"]
    assert MARIO not in r.text and MARIA not in r.text
    assert _entra(campo, "mario rossi", "finta-di-mario").json()["orcid"] == MARIO


def test_l_istituzionale_resta_orcid_e_basta(campo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    r = _entra(campo, "rossi", "finta-di-mario")
    assert r.status_code == 409 and "ORCID" in r.json()["detail"]
    monkeypatch.delenv("EM_NODE_KIND")
    assert _entra(campo, "rossi", "finta-di-mario").status_code == 409, \
        "nemmeno un nodo che non si dichiara: solo il nodo da campo"


def test_senza_il_client_del_nodo_lo_dice(campo, monkeypatch):
    monkeypatch.setattr(field_entry, "signin", lambda environ=None: field_entry.SignIn({}))
    r = _entra(campo, "rossi", "finta-di-mario")
    assert r.status_code == 503 and "EM_FIELD_SIGNIN_CLIENT_ID" in r.json()["detail"]
    campo["in"].client_rifiutato = True
    monkeypatch.setattr(field_entry, "signin", lambda environ=None: campo["in"])
    r = _entra(campo, "rossi", "finta-di-mario")
    assert r.status_code == 503 and "direct access grants" in r.json()["detail"]


def test_la_password_temporanea_del_gestore_si_sostituisce_li(campo):
    campo["in"].temporanee.add(MARIO)
    r = _entra(campo, "mario", "finta-di-mario")
    assert r.status_code == 409 and r.json()["must_choose"] is True
    assert r.json()["min_length"] == 4
    assert _entra(campo, "mario", "finta-di-mario", new_password="abc").status_code == 400
    r = _entra(campo, "mario", "finta-di-mario", new_password="finta-nuova")
    assert r.status_code == 200, r.text
    assert r.json()["orcid"] == MARIO
    assert (f"id-{MARIO}", False) in campo["kc"].impostate, "la sua, non temporanea"
    assert campo["kc"].azioni_tolte == [f"id-{MARIO}"]
    assert _entra(campo, "mario", "finta-nuova").status_code == 200


def test_cinque_password_sbagliate_fanno_aspettare_la_persona(campo):
    """Riscritta il 1 gennaio 2027 (E.D., 13:38; era «dieci ingressi sbagliati
    fermano quelle parole»): l'attesa è per persona, dalla quinta prova."""
    for _ in range(field_entry._Waits.FREE):
        assert _entra(campo, "bianchi", "finta-sbagliata").status_code == 401
    quinta = _entra(campo, "carla", "finta-sbagliata")
    assert quinta.status_code == 401 and quinta.json()["retry_after"] == 30
    r = _entra(campo, "carla bianchi", "finta-di-carla")
    assert r.status_code == 429 and r.json()["reason"] == "too_many"
    assert _entra(campo, "mario rossi", "finta-di-mario").status_code == 200, "altre persone sì"


def test_il_rinnovo_passa_dal_nodo(campo):
    with campo["campo"].attivo():
        ok = campo["c"].post("/v1/field-sign-in/refresh",
                             json={"refresh_token": f"finto-rinnovo-{MARIO}"})
        no = campo["c"].post("/v1/field-sign-in/refresh", json={"refresh_token": "altro"})
    assert ok.status_code == 200 and ok.json()["access_token"] == "finto-accesso-nuovo"
    assert no.status_code == 401


def test_la_porta_del_campo_offre_il_nome_e_la_console_rinnova_dal_nodo():
    js = (APP / "node_admin" / "console.js").read_text(encoding="utf-8")
    assert "authConfig.field_sign_in" in js and '"/field-sign-in"' in js
    assert '"/field-sign-in/refresh"' in js and "fieldSession" in js
    assert "must_choose" in js


def test_le_parole_si_confrontano_intere_senza_accenti():
    assert field_entry.matches("rossi", "Mario Rossi")
    assert field_entry.matches("ROSSI mario", "Mario Rossi")
    assert field_entry.matches("nicolo", "Nicolò Bàrbaro")
    assert not field_entry.matches("ross", "Mario Rossi")
    assert not field_entry.matches("", "Mario Rossi")


# ── 3 · quattro caratteri sul campo, dichiarati ──────────────────────────────

def test_il_minimo_e_quattro_sul_campo_e_otto_altrove():
    assert keycloak_admin.password_problem(CORTA, {"EM_NODE_KIND": "field"}) is None
    assert "4" in keycloak_admin.password_problem("zet", {"EM_NODE_KIND": "field"})
    for env in ({}, {"EM_NODE_KIND": "institutional"}, {"EM_NODE_KIND": "personal"}):
        assert "8" in keycloak_admin.password_problem(CORTA, env)
    assert keycloak_admin.MIN_PASSWORD == 8


def test_la_carta_l_auth_config_e_il_preflight_dichiarano_il_regime(campo, monkeypatch):
    with campo["campo"].attivo():
        carta = campo["c"].get("/v1/node").json()["sign_in"]
        auth = campo["c"].get("/v1/auth-config").json()
    assert carta["regime"] == "field" and carta["min_length"] == 4 and carta["by_name"] is True
    assert "4" in carta["it"] and "4" in carta["en"]
    assert carta["choose_password_url"] == "/home/enrol.html"
    assert campo["c"].get(carta["choose_password_url"]).status_code == 200
    assert auth["password_min_length"] == 4 and auth["field_sign_in"] is True
    righe = preflight.declarations({"EM_NODE_KIND": "field"})
    assert any(r.startswith("FIELD SIGN-IN") and "at least 4" in r for r in righe)
    assert not any("FIELD SIGN-IN" in r for r in preflight.declarations({}))
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    with campo["campo"].attivo():
        carta = campo["c"].get("/v1/node").json()["sign_in"]
        auth = campo["c"].get("/v1/auth-config").json()
    assert carta["regime"] == "orcid" and carta["min_length"] == 8 and not carta["by_name"]
    assert "choose_password_url" not in carta
    assert auth["password_min_length"] == 8 and auth["field_sign_in"] is False


def test_la_ricevuta_porta_il_regime_e_l_istituzionale_lo_tiene(campo):
    e, p = _gemella(campo)
    assert p["receipt"]["sign_in"]["regime"] == "field"
    assert p["receipt"]["sign_in"]["min_length"] == 4
    with campo["centro"].attivo():
        assert campo["c"].post("/v1/admin/twinning/receipt",
                               json={"receipt": p["receipt"]}).status_code == 200
        [f] = campo["c"].get("/v1/admin/twinning").json()["fields"]
    assert f["field_sign_in"]["min_length"] == 4 and f["field_sign_in"]["by_name"] is True


def test_sul_campo_una_password_di_quattro_si_imposta(campo):
    e, p = _gemella(campo)
    codice = next(r["code"] for r in e["enrolment_codes"] if r["orcid"] == CARLA)
    r = _iscrivi(campo, "campo", CARLA, codice, password=CORTA)
    assert r.status_code == 200, r.text
    with campo["campo"].attivo():
        r = campo["c"].post(f"/v1/admin/people/{CARLA}/password", json={"password": CORTA})
    assert r.status_code == 200, r.text


# ── 4 · il reset dal telefono ────────────────────────────────────────────────

def test_il_pannello_campo_rimette_la_password_temporanea_ed_e_solo_del_campo():
    js = (APP / "node_admin" / "modules" / "campo.js").read_text(encoding="utf-8")
    boot = (APP / "node_admin" / "boot.js").read_text(encoding="utf-8")
    console = (APP / "node_admin" / "console.js").read_text(encoding="utf-8")
    assert 'import "./modules/campo.js";' in boot
    assert "fieldOnly: true" in js and "!m.fieldOnly || NODE_KIND === \"field\"" in console
    assert "/password`" in js and "temporary: true" in js
    assert "/admin/people" in js


# ── 5 · il gestore del campo emette un codice, e dichiara l'iD ───────────────

def _emetti_qui(campo, monkeypatch, orcid, name="Nuova Persona", answer=True, chi=GESTORE):
    monkeypatch.setattr(main_module, "_require_operator", lambda request: chi)
    with campo["campo"].attivo():
        return campo["c"].post("/v1/admin/field/enrolment-code",
                               json={"orcid": orcid, "name": name,
                                     "i_answer_for_this_id": answer})


def test_la_cifra_di_controllo_si_verifica_e_non_si_corregge(campo, monkeypatch):
    sbagliato = NUOVA[:-1] + ("0" if NUOVA[-1] != "0" else "1")
    r = _emetti_qui(campo, monkeypatch, sbagliato)
    assert r.status_code == 400
    detto = r.json()["detail"]
    assert "check digit" in detto and "will not guess" in detto
    assert NUOVA not in detto, "nessuna correzione proposta"
    assert field_entry.RISK_EN in detto
    r = _emetti_qui(campo, monkeypatch, "1234-5678")
    assert r.status_code == 400 and "not shaped like" in r.json()["detail"]
    with campo["campo"].attivo():
        assert people_module.registry().get(sbagliato) is None, "niente scritto"


def test_senza_dichiarare_l_id_non_si_emette(campo, monkeypatch):
    r = _emetti_qui(campo, monkeypatch, NUOVA, answer=False)
    assert r.status_code == 400 and "i_answer_for_this_id" in r.json()["detail"]
    assert field_entry.RISK_EN in r.json()["detail"]
    with campo["campo"].attivo():
        assert enrolment.view(NUOVA) is None


def test_solo_il_nodo_da_campo_emette(campo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    assert _emetti_qui(campo, monkeypatch, NUOVA).status_code == 409


def test_il_codice_del_campo_ha_la_forma_e_la_vita_di_quello_del_centro(campo, monkeypatch):
    r = _emetti_qui(campo, monkeypatch, NUOVA)
    assert r.status_code == 200, r.text
    got = r.json()
    assert len(got["code"]) == 11 and got["code"][5] == "-"
    assert got["verification"] == "unverified" and got["issued_by"] == GESTORE
    assert got["risk"]["it"] == field_entry.RISK_IT and got["access"]["en"] == field_entry.ACCESS_EN
    assert "nessun progetto" in got["access"]["it"]
    preso = dt.datetime.fromisoformat(got["issued_at"])
    assert dt.datetime.fromisoformat(got["valid_until"]) - preso == dt.timedelta(hours=72)
    with campo["campo"].attivo():
        persona = people_module.registry().get(NUOVA)
        assert persona.name == "Nuova Persona" and persona.unverified_by == GESTORE
        assert enrolment.issued_here(NUOVA)["issued_by"] == GESTORE
    evento = [x for x in campo["campo"].log if x.get("kind") == "person.field_code"][-1]
    assert evento["by"] == GESTORE and evento["orcid"] == NUOVA and evento["valid_until"]
    assert got["code"] not in json.dumps(campo["campo"].log), "il codice non va nel registro"
    # una volta, e con quattro caratteri
    assert _iscrivi(campo, "campo", NUOVA, got["code"], password=CORTA).status_code == 200
    assert _iscrivi(campo, "campo", NUOVA, got["code"], password=CORTA).status_code == 409
    # un secondo codice mentre il primo vale non si emette
    r2 = _emetti_qui(campo, monkeypatch, MARIO, name="Mario Rossi")
    assert r2.status_code == 200
    assert _emetti_qui(campo, monkeypatch, MARIO, name="Mario Rossi").status_code == 409


def test_il_codice_del_campo_non_va_oltre_la_fine_della_campagna(campo, monkeypatch):
    _gemella(campo)
    vero = enrolment._utcnow
    alla_fine = dt.datetime.fromisoformat(f"{FINE}T12:00:00+00:00")
    monkeypatch.setattr(enrolment, "_utcnow", lambda: alla_fine)
    got = _emetti_qui(campo, monkeypatch, NUOVA).json()
    assert got["valid_until"] == f"{FINE}T23:59:59+00:00"
    monkeypatch.setattr(enrolment, "_utcnow", vero)


def test_emettere_un_codice_non_apre_nessuna_stanza(campo, monkeypatch):
    with campo["campo"].attivo():
        campo["campo"].acl.put("altra", Acl(owner=ANNA, members={CARLA: "editor"}).as_dict())
    assert _emetti_qui(campo, monkeypatch, NUOVA).status_code == 200
    with campo["campo"].attivo():
        [vista] = [p for p in campo["c"].get("/v1/admin/people").json()["people"]
                   if p["orcid"] == NUOVA]
    assert vista["rooms"] == 0 and vista["groups"] == []


# ── la riconciliazione esiste, e non dà più di quanto dice ───────────────────

def test_la_persona_del_campo_arriva_al_centro_come_proposta_e_il_clic_non_le_apre_niente(
        campo, monkeypatch):
    e, p = _gemella(campo)
    with campo["centro"].attivo():
        assert campo["c"].post("/v1/admin/twinning/receipt",
                               json={"receipt": p["receipt"]}).status_code == 200
    assert _emetti_qui(campo, monkeypatch, NUOVA).status_code == 200
    with campo["campo"].attivo():
        r = campo["c"].post("/v1/admin/people/reconcile", json={"peer": "centro",
                                                                "people": [NUOVA]})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["reached"] is True and got["presented"] == [NUOVA]
    [attesa] = got["waiting"]
    assert field_entry.ACCESS_EN in attesa["why"]
    with campo["centro"].attivo():
        persona = people_module.registry().get(NUOVA)
        assert persona.presented_by and persona.presented_how == "field_code"
        assert persona.presented_declared_by == GESTORE and persona.presented_declared_at
        [vista] = [x for x in campo["c"].get("/v1/admin/people").json()["people"]
                   if x["orcid"] == NUOVA]
        assert vista["presented_how"] == "field_code" and vista["verification"] == "unverified"
        # il passo umano: il clic del pannello (27 dic) — crea la persona, e basta
        monkeypatch.setattr(main_module, "_require_operator", lambda request: ANNA)
        assert campo["c"].put(f"/v1/admin/people/{NUOVA}",
                              json={"name": "Nuova Persona"}).status_code == 200
        [vista] = [x for x in campo["c"].get("/v1/admin/people").json()["people"]
                   if x["orcid"] == NUOVA]
        assert vista["rooms"] == 0 and vista["groups"] == [], "nessuna stanza si apre"
        assert NUOVA not in json.dumps(campo["centro"].acl._data), "in nessuna stanza"
        # e il prossimo biglietto la porta solo se è in una delle sue stanze
        pacco = main_module._people_package([STANZA], [], None)
        assert NUOVA not in json.dumps(pacco)
    with campo["campo"].attivo():
        [vista] = [x for x in campo["c"].get("/v1/admin/people").json()["people"]
                   if x["orcid"] == NUOVA]
        assert vista["rooms"] == 0


def test_il_pannello_del_centro_dice_chi_ha_dichiarato_e_che_cosa_non_si_apre():
    js = (APP / "node_admin" / "modules" / "sincronizzazione.js").read_text(encoding="utf-8")
    i18n = (APP / "node_admin" / "i18n.js").read_text(encoding="utf-8")
    assert 'p.presented_how === "field_code"' in js and 't("access.only")' in js
    assert '"access.only": "Da riconciliata: i nodi da campo e le stanze in cui è stata aggiunta, niente altro."' in i18n


def test_il_pannello_campo_dice_il_rischio_e_l_accesso_dove_si_scrive_l_id():
    js = (APP / "node_admin" / "modules" / "campo.js").read_text(encoding="utf-8")
    i18n = (APP / "node_admin" / "i18n.js").read_text(encoding="utf-8")
    assert 't("campo.code.risk")' in js and 't("campo.code.access")' in js
    assert '"i_answer_for_this_id"' not in js and "i_answer_for_this_id:" in js
    assert field_entry.RISK_IT in i18n and field_entry.ACCESS_IT in i18n
    assert field_entry.RISK_EN in i18n and field_entry.ACCESS_EN in i18n


@pytest.mark.skipif(shutil.which("node") is None, reason="node non c'è")
def test_la_cifra_di_controllo_della_console_e_quella_del_server(tmp_path):
    ids = [CARLA, ANNA, MARIO, NUOVA[:-1] + ("0" if NUOVA[-1] != "0" else "1"), "1234",
           "0000-0002-1694-233X"]
    src = (APP / "node_admin" / "modules" / "campo.js").read_text(encoding="utf-8")
    start = src.index("export function orcidCheck")
    end = src.index("\n}\n", start) + 3
    card_start = src.index("export function cardUrl")
    card_end = src.index("\n}\n", card_start) + 3
    script = tmp_path / "check.mjs"
    script.write_text(src[start:end] + src[card_start:card_end]
                      + f"console.log(JSON.stringify({{checks: {json.dumps(ids)}.map(orcidCheck),"
                      f" url: cardUrl('http://n.local/em/', '{CARLA}', 'Carla Bianchi', 'AAAAA-BBBBB')}}));",
                      encoding="utf-8")
    out = json.loads(subprocess.run(["node", str(script)], capture_output=True, text=True,
                                    check=True).stdout)
    attesi = [None if field_entry.orcid_problem(i) and "not shaped" in
              field_entry.orcid_problem(i) else field_entry.orcid_problem(i) is None for i in ids]
    assert out["checks"] == attesi
    assert out["url"] == field_entry.card_url("http://n.local/em/", CARLA, "Carla Bianchi",
                                              "AAAAA-BBBBB")


# ── quello che non si tocca ──────────────────────────────────────────────────

def test_la_guardia_del_biglietto_e_la_stessa_e_il_biglietto_non_dice_password(tre):
    assert twinning._SECRETS == ("password", "secret", "token", "hash")
    e, _ = _gemella(tre)
    assert "password" not in json.dumps(e["ticket"]).lower()


def test_i_documenti_dicono_le_rotte_e_la_frase_dell_accesso():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    rest = (REPO / "docs" / "REST-API.md").read_text(encoding="utf-8")
    admin = (REPO / "docs" / "NODE-ADMIN-API.md").read_text(encoding="utf-8")
    deploy = (REPO / "deploy" / "openshift" / "README.md").read_text(encoding="utf-8")
    for doc in (readme, rest, admin):
        assert "/v1/field-sign-in" in doc and "/v1/admin/field/enrolment-code" in doc
    assert "/cards" in admin and "sign_in" in rest
    assert "to the rooms they were added to, and to nothing else" in " ".join(admin.split())
    assert "EM_FIELD_SIGNIN_CLIENT_ID" in deploy and "EM_FIELD_SIGNIN_CLIENT_SECRET" in deploy


def test_il_modo_collaudo_resta_spento_di_fabbrica_e_lo_script_non_lo_scrive():
    setup = (REPO / "dev-stack" / "fcn-field-setup.sh").read_text(encoding="utf-8")
    py = (REPO / "dev-stack" / "field_setup.py").read_text(encoding="utf-8")
    assert "EM_NODE_TRIAL=" not in setup and "EM_NODE_TRIAL=" not in py
    assert node_kind.kind({}) == "node"
