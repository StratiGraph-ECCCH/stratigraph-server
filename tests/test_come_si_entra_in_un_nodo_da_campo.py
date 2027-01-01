"""Come si entra in un nodo da campo (E.D., 29 dicembre 2026).

Il MICRO: un nodo da campo non può far entrare con ORCID, e reimpostare la
password a mano su ogni nodo è «complicato e non pensato». Due cose:

1. **il codice d'iscrizione usa-e-getta** — il biglietto porta la verifica di
   un codice monouso per ciascuna persona attestata; il codice si usa una volta,
   sul campo, per scegliersi la password, e poi non vale più; scaduto non vale;
   la guardia del biglietto continua a rifiutare password, hash e token;
2. **il modo collaudo** — dichiarato (`EM_NODE_TRIAL`) e visibile nei tre posti:
   la console, il preflight, la carta del nodo. Dal 1 gennaio 2027 non è più un
   modo: sono utenti di collaudo contati nel registro, visti negli stessi posti
   (`app/trial.py`).

Tutti i valori qui sono FINTI e dichiarati tali: nessuna password vera di
nessuno. Le «password» delle prove si chiamano `finta-…`.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib

import pytest

from app import enrolment, keycloak_admin, node_kind, preflight, transfer, trial, twinning
from app import people as people_module
from tests.test_il_biglietto_e_il_ritiro import (ANNA, CARLA, FINE, STANZA, Nodo, Rete,
                                                 _accetta, _emetti)
from app.access import Acl

REPO = pathlib.Path(__file__).resolve().parent.parent
FINTA = "finta-password-di-prova"      # valore finto, dichiarato tale
ALTRA_FINTA = "finta-password-due"


class NodoConIscrizioni(Nodo):
    """Il nodo delle prove del biglietto, con in più il suo registro dei codici."""

    _POSTI = Nodo._POSTI + ((enrolment, "_MEMORY", "iscrizioni"),)

    def __init__(self, nome: str):
        super().__init__(nome)
        self.iscrizioni: dict = {}


class FintoKeycloak:
    """Quanto basta di Keycloak per dare una password. Tiene che cosa è stato
    impostato (mai il valore: la prova guarda solo temporanea sì o no)."""

    def __init__(self):
        self.impostate: list = []
        self.rompi = False

    def configured(self):
        return True

    def user(self, orcid):
        return {"id": "id-" + orcid}

    def ensure_user(self, orcid, name, *, test=False):
        return {"created": False}

    def linked_to_orcid(self, user_id):
        return False

    def facts(self, orcid):
        return {"exists": True, "enabled": True, "orcid_linked": False, "password": False}

    def set_password(self, user_id, password, *, temporary=True):
        if self.rompi:
            raise keycloak_admin.KeycloakError("Keycloak refused the password (finto)", 400)
        self.impostate.append((user_id, temporary))


@pytest.fixture()
def tre(monkeypatch):
    """Un centro e due campi; Carla verificata al centro, Anna no."""
    from app import delivery
    monkeypatch.setattr(delivery, "_path", lambda: None)
    for name in ("EM_NODE_KEY_FILE", "EM_TWINNING_URL", "EM_TWINNING_CA_FILE", "EM_NODE_KIND",
                 trial.VAR):
        monkeypatch.delenv(name, raising=False)
    centro, campo, altro = (NodoConIscrizioni(n) for n in ("centro", "campo", "altro"))
    rete = Rete(monkeypatch, centro, campo, altro)
    with centro.attivo():
        people_module.registry().put(people_module.Person(
            CARLA, "Carla", "user", orcid_verified_at="2026-12-01T10:00:00+00:00"))
        people_module.registry().put(people_module.Person(ANNA, "Anna", "user"))
        centro.rooms.create(STANZA, title="Scavo nord", container_refs=[STANZA], created_by=ANNA)
        centro.acl.put(STANZA, Acl(owner=ANNA, members={CARLA: "editor"}).as_dict())
    kc = FintoKeycloak()
    monkeypatch.setattr(keycloak_admin, "admin", lambda environ=None: kc)
    return {"centro": centro, "campo": campo, "altro": altro, "rete": rete,
            "c": rete.client, "kc": kc}


def _gemella(tre):
    emesso = _emetti(tre)
    assert emesso.status_code == 200, emesso.text
    e = emesso.json()
    preso = _accetta(tre, e["ticket"], e["fingerprint_spoken"])
    assert preso.status_code == 200, preso.text
    return e, preso.json()


def _iscrivi(tre, nodo, orcid, code, password=FINTA):
    with tre[nodo].attivo():
        return tre["c"].post("/v1/enrol", json={"orcid": orcid, "code": code,
                                                "password": password})


def _codice(e, orcid):
    return next(r["code"] for r in e["enrolment_codes"] if r["orcid"] == orcid)


# ── 1 · il codice nel biglietto ──────────────────────────────────────────────

def test_il_biglietto_porta_la_verifica_del_codice_e_non_il_codice(tre):
    e, p = _gemella(tre)
    # un codice per chi il centro attesta, e nessuno per chi non lo è, detto
    assert [r["orcid"] for r in e["enrolment_codes"]] == [CARLA]
    assert [r["orcid"] for r in e["without_enrolment_code"]] == [ANNA]
    assert "not verified" in e["without_enrolment_code"][0]["why"]
    assert e["enrolment_valid_hours"] == enrolment.VALID_HOURS == 72
    code = _codice(e, CARLA)
    assert len(code) == 11 and code[5] == "-"
    t = e["ticket"]
    testo = json.dumps(t)
    assert code not in testo and enrolment.normalize(code) not in testo, \
        "il codice in chiaro non viaggia nel biglietto"
    assert "password" not in testo.lower(), "e il biglietto continua a non dire «password»"
    blocco = t[enrolment.BLOCK]
    assert enrolment.check_block(blocco) is None
    assert set(blocco["people"]) == {CARLA} and blocco["what"].startswith("one-time enrolment")
    # l'operatore del centro non rivede i codici nella lista dei campi…
    with tre["centro"].attivo():
        lista = tre["c"].get("/v1/admin/twinning").json()["fields"]
        assert code not in json.dumps(lista) and lista[0]["enrolment_codes"] == 1
        # …la persona sì, entrata con ORCID (qui la funzione: in dev non c'è nessuno)
        miei = twinning.my_codes(CARLA)
        assert [(m["field"], m["code"]) for m in miei] == [("campo", code)]
        assert twinning.my_codes(ANNA) == []
        r = tre["c"].get("/v1/me/enrolment-codes")
        assert r.status_code == 200 and r.json()["codes"] == []
    # il campo l'ha preso, e lo dice
    assert p["enrolment_codes"] == 1 and p["enrolment_valid_until"]
    assert any("POST /v1/enrol" in n for n in p["notes"])
    with tre["campo"].attivo():
        tenuto = json.dumps(enrolment._load())
        assert code not in tenuto and enrolment.normalize(code) not in tenuto, \
            "il campo non tiene il codice in chiaro"


# ── 2 · una volta sola ───────────────────────────────────────────────────────

def test_il_codice_vale_una_volta_e_la_seconda_no(tre):
    e, _ = _gemella(tre)
    code = _codice(e, CARLA)
    # scritto come lo scrive una persona: minuscole e spazi vanno bene
    primo = _iscrivi(tre, "campo", CARLA, code.lower().replace("-", " "))
    assert primo.status_code == 200, primo.text
    out = primo.json()
    assert out["enrolled"] is True and out["way"] == "attested"
    assert FINTA not in primo.text, "la password non torna mai indietro"
    assert tre["kc"].impostate == [("id-" + CARLA, False)], \
        "la password scelta dalla persona non è temporanea"
    secondo = _iscrivi(tre, "campo", CARLA, code, ALTRA_FINTA)
    assert secondo.status_code == 409
    assert "already used here on" in secondo.json()["detail"]
    assert "tell the manager" in secondo.json()["detail"]
    assert len(tre["kc"].impostate) == 1, "la seconda volta Keycloak non si tocca"


def test_il_codice_non_vale_su_un_altro_nodo(tre):
    e, _ = _gemella(tre)
    altrove = _iscrivi(tre, "altro", CARLA, _codice(e, CARLA))
    assert altrove.status_code == 404 and "holds no enrolment code" in altrove.json()["detail"]
    # e chi non è nel biglietto, sul campo giusto, si sente dire la stessa cosa
    anna = _iscrivi(tre, "campo", ANNA, _codice(e, CARLA))
    assert anna.status_code == 404 and "by hand" in anna.json()["detail"]


def test_un_rifiuto_di_keycloak_non_consuma_il_codice(tre):
    e, _ = _gemella(tre)
    tre["kc"].rompi = True
    caduto = _iscrivi(tre, "campo", CARLA, _codice(e, CARLA))
    assert caduto.status_code == 502 and "not spent" in caduto.json()["detail"]
    tre["kc"].rompi = False
    assert _iscrivi(tre, "campo", CARLA, _codice(e, CARLA)).status_code == 200


def test_una_password_troppo_corta_non_consuma_il_codice(tre):
    e, _ = _gemella(tre)
    corta = _iscrivi(tre, "campo", CARLA, _codice(e, CARLA), "finta")
    assert corta.status_code == 400 and "at least" in corta.json()["detail"]
    assert _iscrivi(tre, "campo", CARLA, _codice(e, CARLA)).status_code == 200


def test_cinque_codici_sbagliati_lo_chiudono(tre):
    e, _ = _gemella(tre)
    for i in range(enrolment.MAX_FAILURES):
        sbagliato = _iscrivi(tre, "campo", CARLA, "ZZZZZ-ZZZZZ")
        assert sbagliato.status_code == 403
    assert "now closed" in sbagliato.json()["detail"]
    giusto_ma_tardi = _iscrivi(tre, "campo", CARLA, _codice(e, CARLA))
    assert giusto_ma_tardi.status_code == 423
    assert tre["kc"].impostate == []


# ── 3 · scaduto ──────────────────────────────────────────────────────────────

def test_il_codice_scaduto_non_vale(tre, monkeypatch):
    e, p = _gemella(tre)
    vero = enrolment._utcnow
    monkeypatch.setattr(enrolment, "_utcnow", lambda: vero() + dt.timedelta(hours=73))
    tardi = _iscrivi(tre, "campo", CARLA, _codice(e, CARLA))
    assert tardi.status_code == 409
    d = tardi.json()["detail"]
    assert "expired" in d and "72 hours from the ticket's import" in d and "by hand" in d
    assert tre["kc"].impostate == []


def test_la_scadenza_e_72_ore_dall_import_mai_oltre_la_fine_campagna():
    ora = dt.datetime(2027, 3, 30, 12, 0, tzinfo=dt.timezone.utc)
    _, blocco = enrolment.make([CARLA])
    prima = enrolment._MEMORY.copy()
    try:
        lontano = enrolment.take(blocco, issuer="centro", nonce="n1", campaign_ends="2027-12-31",
                                 now=ora)
        assert lontano["valid_until"] == "2027-04-02T12:00:00+00:00"
        vicino = enrolment.take(blocco, issuer="centro", nonce="n2", campaign_ends=FINE, now=ora)
        assert vicino["valid_until"] == "2027-03-31T23:59:59+00:00", "la fine della campagna vince"
    finally:
        enrolment._MEMORY.clear()
        enrolment._MEMORY.update(prima)


# ── 4 · la guardia del biglietto resta in piedi ──────────────────────────────

def test_la_guardia_non_e_stata_toccata():
    assert twinning._SECRETS == ("password", "secret", "token", "hash")
    assert not any(s in enrolment.BLOCK for s in twinning._SECRETS)
    assert "password" not in enrolment.WHAT.lower()


@pytest.mark.parametrize("chiave", ["password", "password_hash", "pwd_hash", "access_token",
                                    "client_secret", "Hash"])
def test_la_guardia_rifiuta_password_hash_e_token_dovunque(tre, chiave):
    with tre["centro"].attivo():
        # nelle righe delle persone
        with pytest.raises(ValueError, match="carries no secret"):
            twinning.issue(sender="centro", field="campo", url="http://centro.invalid/em", ca="",
                           rooms=[STANZA], people={"people": [{"orcid": CARLA, chiave: "finto"}]},
                           policies={}, campaign_ends=FINE, by=None)
        # nelle politiche
        with pytest.raises(ValueError, match="carries no secret"):
            twinning.issue(sender="centro", field="campo", url="http://centro.invalid/em", ca="",
                           rooms=[STANZA], people={"people": []}, policies={chiave: "finto"},
                           campaign_ends=FINE, by=None)
        # dentro il blocco del codice: o la guardia o la forma chiusa lo fermano
        codes, blocco = enrolment.make([CARLA])
        blocco["people"][CARLA][chiave] = "finto"
        with pytest.raises(ValueError):
            twinning.issue(sender="centro", field="campo", url="http://centro.invalid/em", ca="",
                           rooms=[STANZA], people={"people": []}, policies={},
                           campaign_ends=FINE, by=None, enrolment_codes=(codes, blocco))


def test_il_blocco_ha_una_forma_chiusa():
    _, buono = enrolment.make([CARLA])
    assert enrolment.check_block(buono) is None
    # un «digest» che ha la forma di un hash di password (bcrypt) non entra
    finto = json.loads(json.dumps(buono))
    finto["people"][CARLA]["digest"] = "JDJiJDEyJGZpbnRvZmludG9maW50b2ZpbnRvZmludG9maW50b2ZpbnRvZmludG9maW50b2ZpbnRvZmlu"  # 60 byte finti, base64
    assert "32-byte" in enrolment.check_block(finto)
    altro = json.loads(json.dumps(buono))
    altro["scheme"] = "bcrypt"
    assert "scheme" in enrolment.check_block(altro)
    lungo = json.loads(json.dumps(buono))
    lungo["valid_hours"] = 24 * 365
    assert "valid_hours" in enrolment.check_block(lungo)
    in_piu = json.loads(json.dumps(buono))
    in_piu["note"] = "finta"
    assert "no place for" in enrolment.check_block(in_piu)


def test_il_campo_rifiuta_un_biglietto_con_un_blocco_che_non_ha_la_forma(tre):
    """Un biglietto firmato da un altro server, che nel blocco porta altro:
    il campo non lo accetta, e non scrive niente."""
    with tre["centro"].attivo():
        _, blocco = enrolment.make([CARLA])
        blocco["people"][CARLA]["digest"] = "AAAA"
        firmato = transfer.sealed(
            twinning.TICKET, "centro", to="campo", url="http://centro.invalid/em", ca="",
            rooms=[STANZA], people={}, operators=[], policies={}, nonce="finto-nonce",
            expires_at=(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).isoformat(),
            campaign_ends=FINE, made_by=None, **{enrolment.BLOCK: blocco})
        fp = transfer.fingerprint(transfer.public_b64())
    r = _accetta(tre, firmato, fp)
    assert r.status_code == 400 and "enrolment codes do not read" in r.json()["detail"]
    with tre["campo"].attivo():
        assert transfer.trusted() == {} and enrolment._load() == {}


# ── 5 · il collaudo, nei tre posti ───────────────────────────────────────────
#
# Riscritte il 1 gennaio 2027 (`tests/test_gli_utenti_di_collaudo.py`): il
# collaudo non è più un modo dichiarato da `EM_NODE_TRIAL`, sono utenti di
# collaudo contati nel registro. Si vede negli stessi posti, e per la stessa
# ragione: nessuno se lo deve dimenticare acceso.

def _un_utente_di_collaudo(orcid=CARLA):
    persona = people_module.registry().get(orcid) or people_module.Person(orcid, "Carla", "user")
    persona.trial_at, persona.trial_why = people_module._now(), "collaudo (finto)"
    people_module.registry().put(persona)


def test_gli_utenti_di_collaudo_si_vedono_sulla_carta_del_nodo(tre, monkeypatch):
    c = tre["c"]
    monkeypatch.setattr(people_module, "PEOPLE_STORE", people_module.InMemoryPeopleStore())
    assert c.get("/v1/node").json()["trial"] == {"on": False, "count": 0}
    monkeypatch.setenv(trial.VAR, "1")           # la variabile di prima non accende niente
    assert c.get("/v1/node").json()["trial"] == {"on": False, "count": 0}
    _un_utente_di_collaudo()
    carta = c.get("/v1/node").json()["trial"]
    assert carta["on"] is True and carta["count"] == 1 and carta["by"] == "register"
    assert "utente di collaudo" in carta["it"] and "non metterci dati veri" in carta["it"].lower()
    assert "debole per scelta" in carta["it"] and "trial user" in carta["en"]


@pytest.mark.parametrize("valore,acceso", [("", False), ("0", False), ("false", False),
                                           ("off", False), ("no", False), ("1", True),
                                           ("yes", True), ("forse", True)])
def test_la_variabile_di_prima_si_riconosce_per_dirla(valore, acceso):
    assert trial.retired_var_set({trial.VAR: valore}) is acceso


@pytest.fixture()
def silenzio_rimesso():
    """`preflight.main()` spegne i log di tutto il processo (è un processo a sé,
    nel pod): qui, dopo, li si riaccende, o le prove che leggono i log tacciono."""
    import logging
    yield
    logging.disable(logging.NOTSET)


def test_il_collaudo_si_vede_nel_preflight(monkeypatch, capsys, silenzio_rimesso):
    monkeypatch.setattr(people_module, "PEOPLE_STORE", people_module.InMemoryPeopleStore())
    assert preflight.declarations({}) == []
    detto = preflight.declarations({trial.VAR: "1"})
    assert len(detto) == 1 and "IS SET AND DOES NOTHING" in detto[0]
    _un_utente_di_collaudo()
    detto = preflight.declarations({})
    assert len(detto) == 1 and "TRIAL USERS: 1 active" in detto[0]
    monkeypatch.setattr(preflight, "problems", lambda environ=None: [])
    monkeypatch.delenv(trial.VAR, raising=False)
    for name in ("EM_PEOPLE_DIR", "EM_ACL_DIR", "EM_SNAPSHOT_DIR", "EM_NODE_KIND"):
        monkeypatch.delenv(name, raising=False)
    assert preflight.main() == 0
    err = capsys.readouterr().err
    assert "preflight: declared — TRIAL USERS" in err and "configuration complete" in err
    # …e anche quando il nodo non parte
    monkeypatch.setattr(preflight, "problems", lambda environ=None: ["manca qualcosa (finto)"])
    assert preflight.main() == 2
    assert "declared — TRIAL USERS" in capsys.readouterr().err


def test_il_collaudo_si_vede_nella_console():
    # fra i controlli del nodo che la console mostra, per ogni tipo di nodo
    for kind in ("field", "institutional", "personal", ""):
        env = {"EM_NODE_KIND": kind}
        codici = [c["code"] for c in node_kind.checks(env, trial_users=2)]
        assert codici[0] == "trial-users", kind
    assert "trial-users" not in [c["code"] for c in node_kind.checks({"EM_NODE_KIND": "field"})]
    # e l'avviso fisso: la console lo legge da /v1/node e lo mette sotto la barra
    js = (REPO / "app/node_admin/console.js").read_text(encoding="utf-8")
    assert "told?.trial?.on" in js and 'note.id = "trial-users"' in js
    assert 'getElementById("node-bar")?.after(note)' in js
    css = (REPO / "app/node_admin/console.css").read_text(encoding="utf-8")
    assert ".trial-users" in css


def test_l_iscrizione_in_collaudo_lo_ricorda(tre, monkeypatch):
    e, _ = _gemella(tre)
    with tre["campo"].attivo():
        _un_utente_di_collaudo(ANNA)
    r = _iscrivi(tre, "campo", CARLA, _codice(e, CARLA))
    assert r.status_code == 200 and r.json()["trial"]["on"] is True
