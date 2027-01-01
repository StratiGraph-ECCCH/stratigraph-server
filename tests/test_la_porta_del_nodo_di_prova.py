"""La porta di un nodo istituzionale senza ORCID, e le persone tolte (E.D., 1 gen 2027).

Dal collaudo del 29 dicembre: la consegna di Templu Mare dal Mac al Pi è
arrivata intera, ma sul Pi la stanza non la apriva nessuno. Tre cose, misurate
prima di toccarle e tenute qui:

1. **la porta del nodo di prova** — il Pi si dichiarava istituzionale, e un
   istituzionale non dà password da campo (regola del 19 dic); lì ORCID non c'è
   e non ci sarà. Prima decisione di E.D. (mattina): il Pi si dichiara NODO DI
   PROVA (`EM_NODE_TRIAL`). Seconda (stesso giorno): non un modo ma UTENTI DI
   COLLAUDO — la porta si apre per le persone segnate, e soltanto per loro, e
   il nodo le conta e lo dice (`app/trial.py`). Un istituzionale senza utenti
   di collaudo continua a rifiutarla, come prima;
2. **le assenze viaggiano** — misurato: togliere una persona sul campo non
   arrivava all'istituzionale, la fusione aggiungeva soltanto. Ora chi manda
   dice chi ha tolto (`acl.removed`), e chi riceve toglie solo chi gli era
   arrivato da quel nodo (`acl.arrived`) e nessuno qui ha toccato; chi
   l'istituzionale ha aggiunto per conto suo resta, e chi non si sa da dove
   venga resta e si dice;
3. **la console non mente** — `GET /v1/admin/rooms` dava `your_role: owner` su
   ogni stanza a ogni operatore: la scheda mostrava «il tuo ruolo:
   proprietario» e il pulsante «Aggiungi» a chi non era nemmeno membro.

Nessuna password e nessun gettone veri: gli iD sono quelli d'esempio di ORCID.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import delivery, field_entry, main as main_module, node_kind, people, preflight
from app import transfer, trial
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore
from app.rooms import RoomRegistry
from app.store import InMemoryRoomStore, InMemorySnapshotStore

from tests.test_il_guidatore_consegna import (  # noqa: F401 — la fixture si usa per nome
    STANZA, _documento, ricevente,
)

ED = "0000-0002-1825-0097"       # il proprietario
BEA = "0000-0001-5109-3700"      # aggiunta sul campo, poi tolta sul campo
LUCA = "0000-0002-1694-233X"     # aggiunto sull'istituzionale per conto suo
DEV = "0000-0003-1415-9269"      # l'operatore del Pi, che non è nella stanza
AUTH = {"Authorization": "Bearer t"}

ISTITUZIONALE = {"EM_NODE_KIND": "institutional"}
DI_PROVA = {"EM_NODE_KIND": "institutional", "EM_NODE_TRIAL": "1"}


# ══════════════════════════════════════════════════════════════════════════════
# 1 · LA PORTA DEL NODO DI PROVA
# ══════════════════════════════════════════════════════════════════════════════
#
# Riscritte il 1 gennaio 2027 con la seconda decisione del giorno (gli utenti di
# collaudo, `tests/test_gli_utenti_di_collaudo.py`): la porta non è più una
# proprietà del nodo dichiarata da `EM_NODE_TRIAL`, è un segno sulla persona.
# Quello che queste prove tenevano resta tenuto — la regola del 19 dicembre
# intatta, il proprietario del Pi che entra, le persone finte rifiutate — con
# la porta aperta dal segno e non dalla variabile.

@pytest.fixture()
def registro(monkeypatch):
    monkeypatch.setattr(people, "PEOPLE_STORE", people.InMemoryPeopleStore())
    return people.registry()


def _segna(reg, orcid, why="collaudo del Pi"):
    persona = reg.get(orcid) or people.Person(orcid, "E.D.", "user", added_by=DEV)
    persona.trial_at, persona.trial_by, persona.trial_why = people._now(), DEV, why
    reg.put(persona)


def test_un_istituzionale_senza_utenti_di_collaudo_rifiuta_la_password_come_prima(registro):
    """La regola del 19 dicembre, intatta."""
    assert node_kind.gives_field_passwords(ISTITUZIONALE) is False
    assert trial.door_open(ISTITUZIONALE) is False
    way, why = people.password_way(ED, environ=ISTITUZIONALE)
    assert way is None and "institutional node gives no field passwords" in why
    assert f"/v1/admin/people/{ED}/trial" in why
    carta = field_entry.declaration(ISTITUZIONALE)
    assert carta["regime"] == "orcid" and "trial" not in carta
    assert trial.card(ISTITUZIONALE) == {"on": False, "count": 0}
    assert not any(c["code"] == "trial-users" for c in node_kind.checks(ISTITUZIONALE))


@pytest.mark.parametrize("acceso", ["1", "yes", "forse"])
def test_em_node_trial_non_apre_piu_niente(registro, acceso):
    """Prima apriva la porta a chiunque; dal 1 gennaio 2027 non decide niente."""
    env = {**ISTITUZIONALE, "EM_NODE_TRIAL": acceso}
    assert node_kind.gives_field_passwords(env) is False
    assert field_entry.declaration(env)["regime"] == "orcid"
    assert people.password_way(ED, environ=env)[0] is None


def test_un_istituzionale_con_un_utente_di_collaudo_gli_da_la_password_e_lo_dice(registro):
    _segna(registro, ED)
    assert node_kind.gives_field_passwords(ISTITUZIONALE) is False   # per tutti gli altri
    assert trial.door_open(ISTITUZIONALE) is True
    assert people.password_way(ED, environ=ISTITUZIONALE) == ("trial", "")
    # …e chi non è segnato non passa per il solo fatto che un altro lo è
    registro.put(people.Person(BEA, "Bea", "user", unverified_at=people._now()))
    way, why = people.password_way(BEA, environ=ISTITUZIONALE)
    assert way is None and "institutional node gives no field passwords" in why
    # come si firma qui: detto, con la sua parola
    carta = field_entry.declaration(ISTITUZIONALE)
    assert carta["regime"] == "trial" and carta["trial"] is True and not carta["by_name"]
    assert carta["trial_users"] == 1 and carta["trial_min_length"] == field_entry.FIELD_MIN_LENGTH
    assert carta["min_length"] == field_entry.STANDARD_MIN_LENGTH
    card = trial.card(ISTITUZIONALE)
    assert card["on"] is True and card["count"] == 1 and card["password_door"] is True
    assert "soltanto quelle" in card["it"] and "only them" in card["en"]
    checks = {c["code"]: c for c in node_kind.checks(ISTITUZIONALE, trial_users=1)}
    assert checks["trial-users"]["level"] == "bad"
    assert any("only they, get the node's password door" in r
               for r in trial.preflight_lines(ISTITUZIONALE))


def test_un_nodo_da_campo_con_utenti_di_collaudo_resta_come_era(registro):
    """Sul campo la porta c'era già: il segno non apre niente di nuovo."""
    _segna(registro, ED)
    env = {"EM_NODE_KIND": "field"}
    assert trial.door_open(env) is False
    assert field_entry.declaration(env)["regime"] == "field"
    assert "password_door" not in trial.card(env)


def test_le_persone_di_prova_restano_rifiutate_su_un_istituzionale():
    """La porta del collaudo è per persone vere segnate, non per le persone
    finte: quella regola dell'istituzionale non cambia."""
    env = {**ISTITUZIONALE, "EM_ALLOW_TEST_PEOPLE": "1"}
    assert people.test_people_allowed(env) is False
    assert people.valid_orcid(people.test_orcid(1), environ=env) is None


@pytest.fixture()
def nodo(monkeypatch):
    """Il nodo vero, con gli store in memoria e i gettoni che scegliamo noi."""
    snapshots = InMemorySnapshotStore()
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", snapshots)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(snapshots, InMemoryRoomStore()))
    monkeypatch.setattr(ws_module, "ACL_STORE", InMemoryAclStore())

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    for module in (ws_module, main_module):
        monkeypatch.setattr(module.authenticator, "settings", Enforcing())

    def be(orcid):
        for module in (ws_module, main_module):
            monkeypatch.setattr(module.authenticator, "verify", lambda token: {"orcid": orcid})
    return {"c": TestClient(main_module.app), "be": be}


def test_la_rotta_della_password_segue_il_segno(nodo, monkeypatch):
    monkeypatch.setattr(people, "PEOPLE_STORE", people.InMemoryPeopleStore())
    monkeypatch.setenv("EM_OPERATORS", DEV)
    nodo["be"](DEV)
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    monkeypatch.setenv("EM_NODE_TRIAL", "1")     # non conta più niente
    people.registry().put(people.Person(ED, "E.D.", "user", added_by=DEV))
    r = nodo["c"].post(f"/v1/admin/people/{ED}/password", headers=AUTH,
                       json={"password": "una-finta-lunga"})
    assert r.status_code == 409 and f"/v1/admin/people/{ED}/trial" in r.json()["detail"]
    carta = nodo["c"].get("/v1/node").json()
    assert carta["field_passwords"] is False and carta["sign_in"]["regime"] == "orcid"
    assert carta["trial"] == {"on": False, "count": 0}
    # segnato: la porta non rifiuta più per il tipo di nodo, per lui soltanto
    r = nodo["c"].post(f"/v1/admin/people/{ED}/trial", headers=AUTH,
                       json={"why": "il proprietario del Pi", "i_confirm_trial_user": True})
    assert r.status_code == 200, r.text
    r = nodo["c"].post(f"/v1/admin/people/{ED}/password", headers=AUTH,
                       json={"password": "una-finta-lunga"})
    assert r.status_code != 409 or "institutional" not in r.json()["detail"]
    carta = nodo["c"].get("/v1/node").json()
    assert carta["field_passwords"] is False
    assert carta["trial"]["on"] is True and carta["trial"]["password_door"] is True
    assert carta["sign_in"]["regime"] == "trial"
    assert nodo["c"].get("/v1/auth-config").json()["trial"]["count"] == 1


# ══════════════════════════════════════════════════════════════════════════════
# 2 · LE ASSENZE VIAGGIANO
# ══════════════════════════════════════════════════════════════════════════════

def _busta(acl: dict, sender: str = "nodo-mittente") -> dict:
    return transfer.sealed(delivery.ROOM, sender, room=STANZA, title="Scavo",
                           container_refs=[STANZA], created_by=None, acl=acl,
                           document=_documento(), absent=[])


def _consegna(acl: dict, sender: str = "nodo-mittente") -> dict:
    r = TestClient(main_module.app).post("/v1/sync/room", json=_busta(acl, sender))
    assert r.status_code == 200, r.text
    return r.json()


def test_misura_la_fusione_di_prima_aggiungeva_soltanto(ricevente):
    """La misura del guasto, tenuta: un mittente che non dice le assenze (un
    nodo di prima) non toglie nessuno — e non può, perché non lo sa nessuno."""
    _consegna({"owner": ED, "members": {BEA: "editor"}})
    _consegna({"owner": ED, "members": {}})
    assert ws_module.load_acl(STANZA).members.get(BEA) is not None


def test_chi_e_tolto_sul_campo_e_tolto_anche_sull_istituzionale(ricevente):
    primo = _consegna({"owner": ED, "members": {BEA: "editor"}})
    assert primo["people"]["added"] == [BEA]
    acl = ws_module.load_acl(STANZA)
    assert acl.arrived == {BEA: "nodo-mittente"}
    dopo = _consegna({"owner": ED, "members": {},
                      "removed": {BEA: {"at": "2027-01-01T09:00:00Z", "by": ED}}})
    assert dopo["people"]["taken_out"] == [BEA] and dopo["acl_filled"] is True
    acl = ws_module.load_acl(STANZA)
    assert BEA not in acl.members
    # l'assenza resta scritta anche qui, con da dove è venuta: se questa stanza
    # va avanti verso un terzo nodo, la porta con sé
    assert acl.removed[BEA]["via"] == "nodo-mittente" and acl.removed[BEA]["by"] == ED


def test_chi_l_istituzionale_ha_aggiunto_per_conto_suo_resta(ricevente):
    """Una persona mai vista dal campo non è nominata dal campo: resta. E una
    nominata come tolta ma col ruolo dato QUI resta anche lei, e si dice."""
    _consegna({"owner": ED, "members": {BEA: "editor"}})
    acl = ws_module.load_acl(STANZA)
    acl.members[LUCA] = acl.members[BEA]
    acl.granted_here(LUCA)
    ws_module.save_acl(STANZA, acl)
    dopo = _consegna({"owner": ED, "members": {},
                      "removed": {BEA: {"at": "2027-01-01T09:00:00Z"},
                                  LUCA: {"at": "2027-01-01T09:00:00Z"}}})
    acl = ws_module.load_acl(STANZA)
    assert BEA not in acl.members and LUCA in acl.members
    kept = {k["orcid"]: k["why"] for k in dopo["people"]["kept"]}
    assert set(kept) == {LUCA} and "does not know where their role came from" in kept[LUCA]


def test_un_ruolo_toccato_qui_non_segue_piu_il_campo(ricevente):
    """Arrivata dal campo, poi promossa qui: il ruolo è diventato di questo nodo."""
    _consegna({"owner": ED, "members": {BEA: "viewer"}})
    acl = ws_module.load_acl(STANZA)
    acl.members[BEA] = acl.members[BEA].__class__("editor")
    acl.granted_here(BEA)
    ws_module.save_acl(STANZA, acl)
    dopo = _consegna({"owner": ED, "members": {}, "removed": {BEA: {}}})
    assert BEA in ws_module.load_acl(STANZA).members
    assert [k["orcid"] for k in dopo["people"]["kept"]] == [BEA]


def test_la_rimozione_di_un_altro_nodo_non_tocca_chi_e_arrivato_da_un_terzo(ricevente):
    transfer.trust("altro-campo", transfer.public_b64(), by="prova")
    _consegna({"owner": ED, "members": {BEA: "editor"}}, sender="nodo-mittente")
    dopo = _consegna({"owner": ED, "members": {}, "removed": {BEA: {}}}, sender="altro-campo")
    assert BEA in ws_module.load_acl(STANZA).members
    assert "nodo-mittente" in dopo["people"]["kept"][0]["why"]


def test_un_membro_di_prima_del_primo_gennaio_resta_e_si_dice(ricevente):
    """Il limite, dichiarato: un membro scritto prima di oggi non ha la
    provenienza, e il dato per distinguere «arrivato dal campo» da «aggiunto
    qui» non c'è. Resta, e la risposta lo nomina."""
    ws_module.save_acl(STANZA, Acl(owner=ED, members={BEA: "editor"}))
    dopo = _consegna({"owner": ED, "members": {}, "removed": {BEA: {}}})
    assert BEA in ws_module.load_acl(STANZA).members
    assert dopo["people"]["kept"][0]["orcid"] == BEA


def test_chi_e_tolto_qui_non_torna_con_la_consegna(ricevente):
    """Il verso opposto: l'istituzionale toglie, il campo (che non lo sa) manda
    ancora la persona fra i membri. Chi gestisce la stanza qui decide chi entra qui."""
    _consegna({"owner": ED, "members": {BEA: "editor"}})
    acl = ws_module.load_acl(STANZA)
    acl.take_out(BEA, by=ED)
    ws_module.save_acl(STANZA, acl)
    dopo = _consegna({"owner": ED, "members": {BEA: "editor"}})
    assert BEA not in ws_module.load_acl(STANZA).members
    assert dopo["people"]["not_readded"] == [BEA]


def test_tolta_sul_campo_e_poi_rimessa_sul_campo_torna(ricevente):
    _consegna({"owner": ED, "members": {BEA: "editor"}})
    _consegna({"owner": ED, "members": {}, "removed": {BEA: {}}})
    dopo = _consegna({"owner": ED, "members": {BEA: "viewer"}})
    acl = ws_module.load_acl(STANZA)
    assert acl.members[BEA].value == "viewer" and BEA not in acl.removed
    assert dopo["people"]["added"] == [BEA]


def test_il_proprietario_non_si_toglie_con_una_consegna(ricevente):
    _consegna({"owner": ED, "members": {}})
    _consegna({"owner": ED, "members": {}, "removed": {ED: {}}})
    assert ws_module.load_acl(STANZA).owner == ED


def test_chi_manda_dice_le_assenze_e_mai_chi_e_dentro(nodo, monkeypatch):
    """Il lato di chi manda: togliere dalla stanza (la rotta vera) scrive
    l'assenza, la consegna la porta; ridare il ruolo la cancella."""
    nodo["be"](ED)
    c = nodo["c"]
    assert c.post("/v1/rooms", headers=AUTH, json={"room_id": "scavo"}).status_code in (200, 201)
    assert c.put(f"/v1/rooms/scavo/members/{BEA}", headers=AUTH,
                 json={"role": "editor"}).status_code == 200
    assert c.delete(f"/v1/rooms/scavo/members/{BEA}", headers=AUTH).status_code == 200
    acl = ws_module.load_acl("scavo")
    assert BEA in acl.removed and acl.removed[BEA]["by"] == ED
    record = main_module._LocalSource("scavo", {}).room_record()
    assert record["acl"]["removed"] == {BEA: {"at": acl.removed[BEA]["at"], "by": ED}}
    assert record["acl"]["members"] == {}
    assert c.put(f"/v1/rooms/scavo/members/{BEA}", headers=AUTH,
                 json={"role": "viewer"}).status_code == 200
    record = main_module._LocalSource("scavo", {}).room_record()
    assert record["acl"]["removed"] == {} and record["acl"]["members"] == {BEA: "viewer"}


def test_un_acl_di_prima_si_rilegge_e_si_riscrive_uguale():
    vecchio = {"owner": ED, "members": {BEA: "editor"}, "groups": {}}
    assert Acl.from_dict(vecchio).as_dict() == vecchio


# ══════════════════════════════════════════════════════════════════════════════
# 3 · LA CONSOLE NON MENTE
# ══════════════════════════════════════════════════════════════════════════════

def test_l_operatore_vede_ogni_stanza_col_suo_ruolo_vero(nodo, monkeypatch):
    """Misurato prima: `your_role` era `owner` su ogni stanza per ogni operatore."""
    monkeypatch.setenv("EM_OPERATORS", DEV)
    nodo["be"](ED)
    c = nodo["c"]
    c.post("/v1/rooms", headers=AUTH, json={"room_id": "templu"})
    c.post("/v1/rooms", headers=AUTH, json={"room_id": "condivisa"})
    c.put(f"/v1/rooms/condivisa/members/{DEV}", headers=AUTH, json={"role": "viewer"})
    nodo["be"](DEV)
    seen = {r["room_id"]: r for r in c.get("/v1/admin/rooms", headers=AUTH).json()}
    assert seen["templu"]["your_role"] is None, "non è membro: nessun ruolo, nessun «Aggiungi»"
    assert seen["templu"]["owner"] == ED, "il proprietario vero si vede ancora"
    assert seen["condivisa"]["your_role"] == "viewer"
    # quello che la console avrebbe offerto, la stanza lo rifiuta: ora coincidono
    r = c.put(f"/v1/rooms/templu/members/{DEV}", headers=AUTH, json={"role": "editor"})
    assert r.status_code == 403
