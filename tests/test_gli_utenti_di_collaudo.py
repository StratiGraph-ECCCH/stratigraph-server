"""Gli utenti di collaudo, al posto del modo collaudo (E.D., 1 gen 2027).

«Il modo collaudo potrebbe essere un'arma a doppio taglio. Francamente creerei
degli utenti di collaudo più che un modo collaudo, che questo forse è più
semplice da disabilitare.» Un modo è una configurazione: invisibile finché non
la si va a leggere, e il suo significato può cambiare sotto i piedi di chi l'ha
acceso (`EM_NODE_TRIAL` in tre giorni è passato da «nessuna regola cambiata» ad
«apre la porta della password su un istituzionale»). Un utente è una cosa: sta
in un elenco, si vede, si cancella, e cancellarlo è un gesto.

Misurato PRIMA di toccare (`/tmp/collaudo-misura/misura.py` sul codice di
869cce6), e tenuto qui come prova che i due casi ciechi non tornano:

1. un nodo da campo con `EM_ALLOW_TEST_PEOPLE=1` e `EM_NODE_TRIAL=1` e zero
   persone di prova gridava lo stesso («le password sono deboli per scelta»);
2. lo stesso nodo, con due persone di prova create e poi gli interruttori
   spenti, TACEVA: carta `{"on": false}`, nessun controllo, nessuna riga nel
   preflight — e le due persone restavano nel registro.

Ora il nodo CONTA gli utenti di collaudo nel suo registro e lo dice in quattro
posti: la carta, la console (i controlli), il preflight, `/v1/auth-config` e il
`host_info` della stanza. Nessuna password vera: le «password» qui sono finte.
"""

from __future__ import annotations

import pathlib

import pytest
from fastapi.testclient import TestClient

from app import field_entry, keycloak_admin, main as main_module, node_kind, people
from app import preflight, trial
from app import ws as ws_module
from tests.test_chi_ce_e_chi_non_ce_piu import (ELISA, ROOM, _drain_join,  # noqa: F401
                                                acls, relay)

REPO = pathlib.Path(__file__).resolve().parent.parent
AUTH = {"Authorization": "Bearer t"}

ED = "0000-0002-1825-0097"       # il gestore del Pi, che collauda
BEA = "0000-0001-5109-3700"      # una persona vera, non di collaudo
DEV = "0000-0003-1415-9269"      # l'operatore che segna
PROVA_1 = people.test_orcid(1)
PROVA_2 = people.test_orcid(2)
FINTA = "finta-lunga-abbastanza"
CORTA = "fin5"                   # quattro caratteri: il minimo del campo


@pytest.fixture()
def registro(monkeypatch):
    monkeypatch.setattr(people, "PEOPLE_STORE", people.InMemoryPeopleStore())
    monkeypatch.setattr(people, "_MEMORY_LOG", [])
    for name in ("EM_NODE_TRIAL", "EM_ALLOW_TEST_PEOPLE", "EM_PEOPLE_DIR", "EM_ACL_DIR",
                 "EM_SNAPSHOT_DIR"):
        monkeypatch.delenv(name, raising=False)
    return people.registry()


class KeycloakFinto:
    """Il realm, finto: tiene chi ha una password, e basta."""

    def __init__(self):
        self.password = {}          # iD → True
        self.tolte = []

    def configured(self):
        return True

    def describe(self):
        return "finto"

    def alive(self):
        return True, "answers"

    def user(self, orcid):
        return {"id": f"u-{orcid}", "username": orcid}

    def linked_to_orcid(self, user_id):
        return False

    def set_password(self, user_id, password, *, temporary=True):
        self.password[user_id[2:]] = True

    def remove_password(self, user_id):
        orcid = user_id[2:]
        self.tolte.append(orcid)
        return 1 if self.password.pop(orcid, None) else 0

    def facts(self, orcid):
        return {"exists": True, "enabled": True, "orcid_linked": False,
                "password": bool(self.password.get(orcid))}

    def ensure_user(self, orcid, name="", *, test=False):
        return {"id": f"u-{orcid}", "created": False}


@pytest.fixture()
def nodo(monkeypatch, registro):
    """Il nodo vero, con l'autenticazione accesa e i gettoni che scegliamo noi."""
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    for module in (ws_module, main_module):
        monkeypatch.setattr(module.authenticator, "settings", Enforcing())
    kc = KeycloakFinto()
    monkeypatch.setattr(keycloak_admin, "admin", lambda environ=None: kc)
    monkeypatch.setenv("EM_OPERATORS", DEV)

    def be(orcid):
        for module in (ws_module, main_module):
            monkeypatch.setattr(module.authenticator, "verify",
                                lambda token: {"orcid": orcid, "exp": 4_000_000_000})
    be(DEV)
    registro.put(people.Person(ED, "Emanuel Prova", "super", added_by=DEV))
    registro.put(people.Person(BEA, "Bea Prova", "user", added_by=DEV,
                               unverified_at=people._now()))
    return {"c": TestClient(main_module.app), "be": be, "kc": kc, "reg": registro}


def _segna(c, orcid, **body):
    corpo = {"why": "collaudo del Pi, gennaio 2027", "i_confirm_trial_user": True, **body}
    return c.post(f"/v1/admin/people/{orcid}/trial", headers=AUTH, json=corpo)


def _i_quattro_posti(c, monkeypatch=None):
    """Quello che il nodo dice di sé nei quattro posti (più i controlli)."""
    return {"carta": c.get("/v1/node").json()["trial"],
            "auth": c.get("/v1/auth-config").json()["trial"],
            "preflight": preflight.declarations(),
            "controlli": [x["code"] for x in c.get("/v1/admin/node-kind", headers=AUTH)
                          .json()["checks"]]}


# ══════════════════════════════════════════════════════════════════════════════
# 1 · IL SEGNO È UNA COSA SULLA PERSONA
# ══════════════════════════════════════════════════════════════════════════════

def test_il_segno_vive_nel_registro_e_un_registro_di_prima_si_rilegge_uguale(registro):
    vecchio = people.Person(BEA, "Bea", "user", added_at="2026-12-01T10:00:00+00:00")
    prima = vecchio.as_dict()
    assert not any(k.startswith("trial") for k in prima)
    assert people.Person.from_dict(prima).as_dict() == prima
    segnato = people.Person(ED, "E.D.", "user", trial_at="2027-01-01T12:00:00+00:00",
                            trial_by=DEV, trial_why="collaudo del Pi")
    letto = people.Person.from_dict(segnato.as_dict())
    assert (letto.trial_at, letto.trial_by, letto.trial_why) == (
        "2027-01-01T12:00:00+00:00", DEV, "collaudo del Pi")
    assert people.is_trial_user(letto) and not people.is_trial_user(vecchio)
    # un iD di prova lo è per definizione, senza segno
    assert people.is_trial_user(people.Person(PROVA_1, "Prova Uno"))
    # un alias corretto non conta: la persona vive all'iD giusto
    letto.corrected_to = BEA
    assert not people.is_trial_user(letto)
    assert people.is_trial_user(None) is False


# ══════════════════════════════════════════════════════════════════════════════
# 2 · ZERO UTENTI DI COLLAUDO: IL NODO NON DICHIARA NIENTE
# ══════════════════════════════════════════════════════════════════════════════

def test_un_nodo_con_zero_utenti_di_collaudo_non_dichiara_niente(nodo, monkeypatch):
    """Il primo caso cieco misurato: prima, gli interruttori accesi e nessuna
    persona di prova bastavano per gridare. Ora l'interruttore delle persone di
    prova da solo non dice niente di collaudo: conta il registro."""
    monkeypatch.setenv("EM_NODE_KIND", "field")
    monkeypatch.setenv("EM_ALLOW_TEST_PEOPLE", "1")
    detto = _i_quattro_posti(nodo["c"])
    assert detto["carta"] == {"on": False, "count": 0}
    assert detto["auth"] == {"on": False, "count": 0}
    assert not any("TRIAL" in r for r in detto["preflight"])
    assert "trial-users" not in detto["controlli"]


def test_la_stanza_non_dice_niente_senza_utenti_di_collaudo(relay, registro, monkeypatch):
    c = TestClient(main_module.app)
    with c.websocket_connect(f"/v1/rooms/{ROOM}/ws") as s:
        host = _drain_join(s)
    assert host["trial"] == {"on": False, "count": 0}


# ══════════════════════════════════════════════════════════════════════════════
# 3 · APPENA NE COMPARE UNO, LO DICE IN TUTTI E QUATTRO I POSTI
# ══════════════════════════════════════════════════════════════════════════════

def test_appena_compare_un_utente_di_collaudo_il_nodo_lo_dice_in_tutti_e_quattro_i_posti(
        nodo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "field")
    r = _segna(nodo["c"], ED)
    assert r.status_code == 200, r.text
    assert r.json()["marked"] is True and r.json()["node"]["count"] == 1
    detto = _i_quattro_posti(nodo["c"])
    for posto in ("carta", "auth"):
        assert detto[posto]["on"] is True and detto[posto]["count"] == 1, posto
        assert "1 utente di collaudo attivo" in detto[posto]["it"]
        assert "1 active trial user" in detto[posto]["en"]
        # il numero sì, i nomi no: la carta la legge chiunque
        testo = repr(detto[posto])
        assert ED not in testo and "Emanuel" not in testo
    assert any(r.startswith("TRIAL USERS: 1 active") for r in detto["preflight"])
    assert detto["controlli"][0] == "trial-users"
    # i nomi stanno dove stanno già le persone: nell'API dei gestori
    gente = nodo["c"].get("/v1/admin/people", headers=AUTH).json()
    assert gente["trial_users"] == 1
    ed = next(p for p in gente["people"] if p["orcid"] == ED)
    assert ed["trial_user"] is True and ed["trial"]["why"] == "collaudo del Pi, gennaio 2027"
    assert ed["trial"]["by"] == DEV and ed["password_min_length"] == field_entry.FIELD_MIN_LENGTH


def test_la_stanza_lo_dice_all_editor(relay, registro, monkeypatch):
    persona = people.Person(ELISA, "Elisa", "user", trial_at=people._now(),
                            trial_by=DEV, trial_why="collaudo")
    registro.put(persona)
    c = TestClient(main_module.app)
    with c.websocket_connect(f"/v1/rooms/{ROOM}/ws") as s:
        host = _drain_join(s)
    assert host["trial"]["on"] is True and host["trial"]["count"] == 1
    assert ELISA not in repr(host["trial"])


def test_il_secondo_caso_cieco_le_persone_di_prova_restano_e_il_nodo_non_tace(registro):
    """Misurato prima: create con gli interruttori accesi, poi spenti, il nodo
    taceva. Ora un iD di prova nel registro è un utente di collaudo per
    definizione, e il conteggio non chiede all'interruttore."""
    acceso = {"EM_NODE_KIND": "field", "EM_ALLOW_TEST_PEOPLE": "1"}
    for orcid in (PROVA_1, PROVA_2):
        assert people.valid_orcid(orcid, environ=acceso)
        registro.put(people.Person(orcid, "Prova", "user", test=True))
    spento = {"EM_NODE_KIND": "field"}
    card = trial.card(spento)
    assert card["on"] is True and card["count"] == 2
    checks = [c["code"] for c in node_kind.checks(spento, trial_users=trial.count(spento))]
    assert checks[0] == "trial-users"
    assert any("TRIAL USERS: 2 active" in r for r in trial.preflight_lines(spento))
    # e l'interruttore spento continua a non dare password agli iD finti
    assert people.password_way(PROVA_1, environ=spento)[0] is None


def test_il_preflight_conta_nel_registro_che_l_ambiente_nomina(tmp_path, registro):
    """Il preflight è un processo a sé, nel pod: legge il registro dove lo
    leggerebbe il server (`EM_PEOPLE_DIR`), non quello del processo."""
    store = people.DirectoryPeopleStore(tmp_path)
    people.People(store).put(people.Person(ED, "E.D.", "user", trial_at=people._now(),
                                           trial_by=DEV, trial_why="collaudo"))
    env = {"EM_PEOPLE_DIR": str(tmp_path), "EM_NODE_KIND": "institutional"}
    righe = preflight.declarations(env)
    assert any("TRIAL USERS: 1 active" in r and "password door" in r for r in righe)
    assert trial.count(env) == 1 and trial.count() == 0


# ══════════════════════════════════════════════════════════════════════════════
# 4 · L'ISTITUZIONALE APRE LA PORTA ALL'UTENTE DI COLLAUDO, E A NESSUN ALTRO
# ══════════════════════════════════════════════════════════════════════════════

def test_un_istituzionale_apre_la_porta_all_utente_di_collaudo_e_la_tiene_chiusa_agli_altri(
        nodo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    c = nodo["c"]
    # nessuno segnato: la regola del 19 dicembre, per tutti
    for orcid in (ED, BEA):
        r = c.post(f"/v1/admin/people/{orcid}/password", headers=AUTH, json={"password": FINTA})
        assert r.status_code == 409 and "institutional" in r.json()["detail"], orcid
    assert _segna(c, ED).status_code == 200
    # il segnato entra, con una password corta come quella del campo
    r = c.post(f"/v1/admin/people/{ED}/password", headers=AUTH, json={"password": CORTA})
    assert r.status_code == 200, r.text
    assert r.json()["way"] == "trial" and nodo["kc"].password == {ED: True}
    # Bea, aggiunta «senza rete» (dichiarata), resta fuori: su un istituzionale
    # le tre vie del campo non valgono, vale solo il segno
    r = c.post(f"/v1/admin/people/{BEA}/password", headers=AUTH, json={"password": FINTA})
    assert r.status_code == 409 and "institutional" in r.json()["detail"]
    assert BEA not in nodo["kc"].password
    carta = c.get("/v1/node").json()
    assert carta["field_passwords"] is False          # per tutti gli altri
    assert carta["trial"]["password_door"] is True
    assert carta["sign_in"]["regime"] == "trial" and carta["sign_in"]["trial_users"] == 1
    controlli = {x["code"]: x for x in c.get("/v1/admin/node-kind", headers=AUTH)
                 .json()["checks"]}
    assert controlli["trial-users"]["level"] == "bad"


def test_sul_pi_gli_utenti_di_collaudo_sono_persone_vere_e_non_id_finti(nodo, monkeypatch):
    """Un istituzionale continua a rifiutare gli iD finti, anche con
    l'interruttore acceso: l'utente di collaudo del Pi è una persona vera col
    suo iD, segnata. È la differenza che rende il Pi collaudabile."""
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    monkeypatch.setenv("EM_ALLOW_TEST_PEOPLE", "1")
    r = nodo["c"].put(f"/v1/admin/people/{PROVA_1}", headers=AUTH, json={"name": "Prova"})
    assert r.status_code == 400 and "EM_ALLOW_TEST_PEOPLE" in r.json()["detail"]
    assert _segna(nodo["c"], ED).status_code == 200
    assert people.password_way(ED)[0] == "trial"


# ══════════════════════════════════════════════════════════════════════════════
# 5 · IL SEGNO TOLTO RICHIUDE LA PORTA
# ══════════════════════════════════════════════════════════════════════════════

def test_il_segno_tolto_richiude_la_porta_nel_server_e_nel_realm(nodo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    c = nodo["c"]
    assert _segna(c, ED).status_code == 200
    assert c.post(f"/v1/admin/people/{ED}/password", headers=AUTH,
                  json={"password": CORTA}).status_code == 200
    r = c.delete(f"/v1/admin/people/{ED}/trial", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["unmarked"] is True and r.json()["node"] == {"on": False, "count": 0}
    # nel realm: la password già data non apre più la pagina di Keycloak
    assert nodo["kc"].tolte == [ED] and nodo["kc"].password == {}
    assert "password removed" in r.json()["keycloak"]
    # nel server: la porta non la ridà
    r = c.post(f"/v1/admin/people/{ED}/password", headers=AUTH, json={"password": FINTA})
    assert r.status_code == 409 and "institutional" in r.json()["detail"]
    assert c.get("/v1/node").json()["sign_in"]["regime"] == "orcid"
    assert not people.is_trial_user(nodo["reg"].get(ED))


def test_togliere_la_persona_chiude_tutto_lo_stesso(nodo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    c = nodo["c"]
    assert _segna(c, BEA).status_code == 200
    monkeypatch.setattr(nodo["kc"], "set_enabled", lambda orcid, enabled: True, raising=False)
    assert c.delete(f"/v1/admin/people/{BEA}", headers=AUTH).status_code == 200
    assert c.get("/v1/node").json()["trial"] == {"on": False, "count": 0}


def test_fuori_dall_istituzionale_il_segno_tolto_lascia_la_password_e_lo_dice(nodo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "personal")
    c = nodo["c"]
    assert _segna(c, BEA).status_code == 200
    assert c.post(f"/v1/admin/people/{BEA}/password", headers=AUTH,
                  json={"password": CORTA}).status_code == 200
    r = c.delete(f"/v1/admin/people/{BEA}/trial", headers=AUTH)
    assert r.status_code == 200 and nodo["kc"].tolte == []
    assert "may be shorter than this node's minimum" in r.json()["keycloak"]


# ══════════════════════════════════════════════════════════════════════════════
# 6 · LA CONFERMA CHE MANCA, E IL GESTO CHE SI RIFIUTA
# ══════════════════════════════════════════════════════════════════════════════

def test_senza_conferma_esplicita_il_gesto_si_rifiuta_e_niente_viene_segnato(nodo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    c = nodo["c"]
    r = _segna(c, ED, i_confirm_trial_user=False)
    assert r.status_code == 400 and "i_confirm_trial_user" in r.json()["detail"]
    assert "password door" in r.json()["detail"] and "Nothing was marked" in r.json()["detail"]
    r = c.post(f"/v1/admin/people/{ED}/trial", headers=AUTH, json={"why": "collaudo"})
    assert r.status_code == 400
    r = _segna(c, ED, why="   ")
    assert r.status_code == 400 and "why" in r.json()["detail"]
    assert not people.is_trial_user(nodo["reg"].get(ED))
    assert c.get("/v1/node").json()["trial"]["on"] is False
    assert not [e for e in people.read_log() if e["kind"].startswith("person.trial")]
    # una persona che il nodo non conosce non si segna
    r = _segna(c, "0000-0002-9079-593X")
    assert r.status_code == 404 and "add the person first" in r.json()["detail"]


def test_solo_un_operatore_segna(nodo, monkeypatch):
    nodo["be"](BEA)
    assert _segna(nodo["c"], BEA).status_code == 403


def test_il_gesto_lascia_traccia_nel_registro_degli_eventi(nodo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    c = nodo["c"]
    assert _segna(c, ED).status_code == 200
    assert c.delete(f"/v1/admin/people/{ED}/trial", headers=AUTH).status_code == 200
    eventi = [e for e in people.read_log() if e["kind"].startswith("person.trial")]
    assert [e["kind"] for e in eventi] == ["person.trial_marked", "person.trial_unmarked"]
    assert eventi[0]["by"] == DEV and eventi[0]["orcid"] == ED
    assert eventi[0]["why"] == "collaudo del Pi, gennaio 2027"
    assert eventi[0]["node_kind"] == "institutional"
    assert FINTA not in repr(eventi) and CORTA not in repr(eventi)


def test_un_id_di_prova_e_utente_di_collaudo_per_definizione(nodo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "field")
    monkeypatch.setenv("EM_ALLOW_TEST_PEOPLE", "1")
    c = nodo["c"]
    assert c.put(f"/v1/admin/people/{PROVA_1}", headers=AUTH,
                 json={"name": "Prova Uno"}).status_code == 200
    assert c.get("/v1/node").json()["trial"]["count"] == 1
    r = _segna(c, PROVA_1)
    assert r.status_code == 200 and "by definition" in r.json()["note"]
    assert nodo["reg"].get(PROVA_1).trial_at is None
    r = c.delete(f"/v1/admin/people/{PROVA_1}/trial", headers=AUTH)
    assert r.status_code == 409 and f"DELETE /v1/admin/people/{PROVA_1}" in r.json()["detail"]


# ══════════════════════════════════════════════════════════════════════════════
# 7 · LA PASSWORD DEBOLE È DELLA PERSONA, NON DEL NODO
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("kind", ["institutional", "personal", ""])
def test_la_password_corta_vale_per_l_utente_di_collaudo_e_per_nessun_altro(registro, kind):
    env = {"EM_NODE_KIND": kind}
    registro.put(people.Person(ED, "E.D.", "user", trial_at=people._now(), trial_by=DEV,
                               trial_why="collaudo"))
    registro.put(people.Person(BEA, "Bea", "user"))
    assert field_entry.min_length_for(ED, env) == field_entry.FIELD_MIN_LENGTH
    assert field_entry.min_length_for(BEA, env) == field_entry.STANDARD_MIN_LENGTH
    assert keycloak_admin.password_problem(CORTA, env, orcid=ED) is None
    assert keycloak_admin.password_problem(CORTA, env, orcid=BEA) is not None
    assert keycloak_admin.password_problem(CORTA, env) is not None


# ══════════════════════════════════════════════════════════════════════════════
# 8 · EM_NODE_TRIAL ACCESO NON APRE PIÙ NIENTE, E LO DICE
# ══════════════════════════════════════════════════════════════════════════════

def test_em_node_trial_acceso_non_apre_niente_e_lo_dice(nodo, monkeypatch):
    """Il nodo CNR, se qualcuno ce l'aveva accesa, torna da solo un
    istituzionale normale: nessuna porta, nessun avviso d'accensione — e una
    riga che dice di togliere la variabile."""
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    monkeypatch.setenv("EM_NODE_TRIAL", "1")
    c = nodo["c"]
    r = c.post(f"/v1/admin/people/{ED}/password", headers=AUTH, json={"password": FINTA})
    assert r.status_code == 409 and "institutional" in r.json()["detail"]
    assert people.password_way(ED)[0] is None
    detto = _i_quattro_posti(c)
    assert detto["carta"] == {"on": False, "count": 0}
    assert c.get("/v1/node").json()["sign_in"]["regime"] == "orcid"
    assert "trial-var-retired" in detto["controlli"] and "trial-users" not in detto["controlli"]
    assert any("EM_NODE_TRIAL IS SET AND DOES NOTHING" in r for r in detto["preflight"])
    avviso = {x["code"]: x for x in c.get("/v1/admin/node-kind", headers=AUTH)
              .json()["checks"]}["trial-var-retired"]
    assert "non fa più niente" in avviso["it"] and "does nothing" in avviso["en"]


# ══════════════════════════════════════════════════════════════════════════════
# 9 · LA CONSOLE
# ══════════════════════════════════════════════════════════════════════════════

def test_la_console_offre_il_gesto_e_dipinge_rosso():
    js = (REPO / "app/node_admin/modules/people.js").read_text(encoding="utf-8")
    assert "/trial`" in js and "i_confirm_trial_user: true" in js
    assert "tabTrial" in js and "refreshTrial" in js
    assert "!p.trial_user ? []" in js      # la linguetta della password per loro
    console = (REPO / "app/node_admin/console.js").read_text(encoding="utf-8")
    assert "export async function refreshTrial" in console
    css = (REPO / "app/node_admin/console.css").read_text(encoding="utf-8")
    blocco = css[css.index(".trial-users {"):css.index("}", css.index(".trial-users {"))]
    assert "var(--sg-warn)" in blocco and "font-size: 1.15rem" in blocco
    i18n = (REPO / "app/node_admin/i18n.js").read_text(encoding="utf-8")
    for chiave in ("people.tab.trial", "people.trial.confirm", "people.tag.trial"):
        assert i18n.count(f'"{chiave}"') == 2, chiave      # italiano e inglese


# ── nel browser vero: grosso e rosso, anche sulla porta ─────────────────────

_GUARDA = """<!doctype html><html><body><pre id="out">in attesa</pre>
<iframe id="f" style="width:900px;height:700px"></iframe>
<script>
sessionStorage.setItem("sg.console.silent-tried", "1");
localStorage.setItem("sg.locale.v1", "it");
const f = document.getElementById("f"), out = document.getElementById("out");
f.addEventListener("load", async () => {
  await new Promise((r) => setTimeout(r, 2500));
  const d = f.contentDocument, n = d.getElementById("trial-users");
  const bar = d.getElementById("node-bar");
  const cs = n ? getComputedStyle(n) : null;
  const body = getComputedStyle(d.body);
  out.textContent = JSON.stringify(n ? {
    text: n.textContent, role: n.getAttribute("role"),
    afterBar: bar ? bar.nextElementSibling === n : null,
    size: parseFloat(cs.fontSize), bodySize: parseFloat(body.fontSize),
    weight: cs.fontWeight, bg: cs.backgroundColor, color: cs.color,
    height: Math.round(n.getBoundingClientRect().height),
  } : { missing: true });
}, { once: true });
f.src = "/home/";
</script></body></html>"""


def _vedi(tmp_path, persone):
    import html
    import json
    import re
    from pagina_vera import dom, server
    store = people.DirectoryPeopleStore(tmp_path / "registro")
    for p in persone:
        people.People(store).put(p)
    with server(tmp_path, env={"EM_PEOPLE_DIR": str(tmp_path / "registro"),
                               "EM_NODE_KIND": "institutional"},
                pages={"guarda.html": _GUARDA}) as base:
        page = dom(f"{base}/__prova__/guarda.html", budget_ms=12000)
    found = re.search(r'<pre id="out">(.*?)</pre>', page, re.S)
    assert found and found.group(1).startswith("{"), page[:1500]
    return json.loads(html.unescape(found.group(1)))


def _needs_chrome(fn):
    from pagina_vera import needs_chrome
    return needs_chrome(fn)


@_needs_chrome
def test_NELLA_CONSOLE_VERA_L_AVVISO_E_GROSSO_E_ROSSO_SOTTO_LA_BARRA(tmp_path):
    seen = _vedi(tmp_path, [people.Person(ED, "E.D.", "user", trial_at=people._now(),
                                          trial_by=DEV, trial_why="collaudo del Pi")])
    assert not seen.get("missing"), seen
    assert seen["afterBar"] is True and seen["role"] == "alert", seen
    assert "1 utente di collaudo attivo" in seen["text"] and "soltanto quelle" in seen["text"]
    assert ED not in seen["text"]
    assert seen["size"] > seen["bodySize"] and int(seen["weight"]) >= 700, seen
    assert seen["bg"] == "rgb(166, 71, 36)", seen        # il rosso del tema (--sg-warn)


@_needs_chrome
def test_NELLA_CONSOLE_VERA_SENZA_UTENTI_DI_COLLAUDO_NESSUN_AVVISO(tmp_path):
    seen = _vedi(tmp_path, [people.Person(BEA, "Bea", "user")])
    assert seen == {"missing": True}
