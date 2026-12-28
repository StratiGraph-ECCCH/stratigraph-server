"""I nomi dei membri di una stanza — `GET /v1/rooms/{id}/people`.

MICRO del 28 dicembre 2026, dalla chat «EMStudio · sviluppo» (E.D., 27 dic):
riaprendo una stanza giorni dopo, di chi era assente e non aveva un nodo autore
restava soltanto l'ORCID. Il nodo il nome lo conosce, e da oggi lo dice — ma
**soltanto a chi è membro della stanza**, e senza dire i ruoli, che restano
della lista degli accessi (`GET …/members`, owner e admin).

Le proprietà che un occhio non vedrebbe:

* un editor legge i nomi e **non** i ruoli né i gruppi;
* chi non è membro è rifiutato, anche se la stanza è pubblica e la legge;
* un iD che il registro non conosce torna **senza** il campo `name`;
* chi è uscito dalla stanza e ci ha lasciato timbri c'è, col suo nome, e
  `member: false`;
* un nome non verificato arriva marcato;
* la lettura non scrive niente.

Le quattro risposte di E.D. (28 dic 2026, MICRO «le quattro risposte sui nomi»):

* chi entra con ORCID lascia il suo nome nel registro delle persone (non nel
  grafo), e la rotta lo mostra; una correzione di chi amministra **sopravvive**
  all'ingresso dopo;
* gli autori delle operazioni del registro della stanza ci sono, `member:
  false` se non sono membri; una persona che compare da più parti è una voce;
* un iD corretto porta `corrected_to`.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app import access, stamp_index
from app import main as main_module
from app import oplog as oplog_module
from app import people as people_module
from app import ws as ws_module
from app.access import Acl, Group, Groups, InMemoryAclStore, InMemoryGroupStore
from app.main import app
from app.rooms import RoomRegistry
from app.store import InMemorySnapshotStore

ANNA = "0000-0002-1825-0097"     # proprietaria, nome verificato con ORCID
BRUNO = "0000-0001-5109-3700"    # editor, nome non verificato
CARLA = "0000-0003-1415-9265"    # editor che il registro non conosce
DARIO = "0000-0002-9079-593X"    # uscito dalla stanza, ha lasciato un timbro
ELENA = "0000-0001-8135-3489"    # nessun accesso
FRANCO = "0000-0002-1694-233X"   # nella squadra che ha un ruolo nella stanza
GINO = "0000-0002-7183-4569"     # mai membro, nessun timbro, ha solo operato
IRENE = "0000-0003-4521-3205"    # entra con ORCID e il registro non la conosce

AUTH = {"Authorization": "Bearer t"}


def _document(room_id: str, visibility: str) -> dict:
    return {"header": {"format": "em.json", "version": "1.0",
                       "visibility": visibility, "owner": ANNA},
            "graphs": {room_id: {"graph_id": room_id, "name": room_id,
                                 "nodes": [], "edges": []}},
            "active_graph_id": room_id}


def _stamp(digest: str) -> bytes:
    return (b'{"self":{"digest":"sha256:' + digest.encode()
            + b'"},"title":"una foto"}')


@pytest.fixture
def stanza(monkeypatch):
    store = InMemorySnapshotStore()
    store.put("scavo", _document("scavo", "restricted"))
    store.put("mostra", _document("mostra", "public"))
    acls = InMemoryAclStore()
    acls.put("scavo", Acl(owner=ANNA, members={BRUNO: "editor", CARLA: "editor"},
                          groups={"squadra": "viewer"}).as_dict())
    acls.put("mostra", Acl(owner=ANNA).as_dict())
    groups = InMemoryGroupStore()
    Groups(groups).put(Group("squadra", "Squadra", [FRANCO]))
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(store))
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    monkeypatch.setattr(ws_module, "GROUP_STORE", groups)

    people = people_module.InMemoryPeopleStore()
    people.save({"people": {
        ANNA: {"name": "Anna Scavi", "orcid_verified_at": "2026-12-01T10:00:00Z"},
        BRUNO: {"name": "Bruno Terra"},
        DARIO: {"name": "Dario Sezione", "orcid_verified_at": "2026-11-02T09:00:00Z"},
        FRANCO: {"name": "Franco Squadra", "orcid_verified_at": "2026-11-03T09:00:00Z"},
    }})
    monkeypatch.setattr(people_module, "PEOPLE_STORE", people)

    # Dario ha lasciato un timbro in questa stanza e poi ne è uscito
    stamp_index.dissolve(_stamp("a" * 64), room="scavo", who=DARIO, via="upload")
    # …e un timbro in un'ALTRA stanza non lo porta qui chi l'ha lasciato
    stamp_index.dissolve(_stamp("b" * 64), room="altrove", who=ELENA, via="upload")

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    # i due nomi dello stesso autenticatore, come nelle prove della collocazione:
    # una prova di prima può aver ricaricato un modulo e separato i due oggetti
    from app import main as main_module
    authenticators = {id(ws_module.authenticator): ws_module.authenticator,
                 id(main_module.authenticator): main_module.authenticator}.values()
    for auth in authenticators:
        monkeypatch.setattr(auth, "settings", Enforcing())

    def be(orcid, **claims):
        for auth in authenticators:
            monkeypatch.setattr(auth, "verify",
                                lambda token: ({"orcid": orcid, **claims} if orcid else {}))
    return {"be": be, "acls": acls, "people": people}


@pytest.fixture
def client():
    return TestClient(app)


def _per_id(corpo):
    return {p["orcid"]: p for p in corpo["people"]}


def test_un_editor_legge_i_nomi_e_non_i_ruoli(stanza, client):
    stanza["be"](BRUNO)
    risposta = client.get("/v1/rooms/scavo/people", headers=AUTH)
    assert risposta.status_code == 200, risposta.text
    corpo = risposta.json()
    assert set(corpo) == {"room", "people"}
    persone = _per_id(corpo)
    assert persone[ANNA] == {"orcid": ANNA, "name": "Anna Scavi",
                             "verification": "orcid", "member": True}
    for p in corpo["people"]:
        assert set(p) <= {"orcid", "name", "verification", "member"}
        assert "role" not in p and "groups" not in p
    # …e la lista degli accessi resta di owner e admin
    assert client.get("/v1/rooms/scavo/members", headers=AUTH).status_code == 403


def test_chi_e_in_un_gruppo_della_stanza_e_un_membro(stanza, client):
    stanza["be"](FRANCO)
    corpo = client.get("/v1/rooms/scavo/people", headers=AUTH).json()
    assert _per_id(corpo)[FRANCO] == {"orcid": FRANCO, "name": "Franco Squadra",
                                      "verification": "orcid", "member": True}


def test_un_non_membro_e_rifiutato(stanza, client):
    stanza["be"](ELENA)
    risposta = client.get("/v1/rooms/scavo/people", headers=AUTH)
    assert risposta.status_code == 403
    assert "members" in risposta.json()["detail"]


def test_una_stanza_pubblica_si_legge_ma_non_fa_membri(stanza, client):
    stanza["be"](ELENA)
    assert client.get("/v1/rooms/mostra/people", headers=AUTH).status_code == 403
    stanza["be"](ANNA)
    assert client.get("/v1/rooms/mostra/people", headers=AUTH).status_code == 200


def test_senza_token_non_si_legge(stanza, client):
    stanza["be"](BRUNO)
    assert client.get("/v1/rooms/scavo/people").status_code == 401


def test_un_id_senza_nome_nel_registro_torna_senza_il_campo(stanza, client):
    stanza["be"](BRUNO)
    carla = _per_id(client.get("/v1/rooms/scavo/people", headers=AUTH).json())[CARLA]
    assert carla == {"orcid": CARLA, "verification": "unknown", "member": True}


def test_un_nome_vuoto_nel_registro_e_un_nome_assente(stanza, client):
    stanza["people"].save({"people": {CARLA: {"name": ""}}})
    stanza["be"](BRUNO)
    carla = _per_id(client.get("/v1/rooms/scavo/people", headers=AUTH).json())[CARLA]
    assert "name" not in carla and carla["verification"] == "unverified"


def test_chi_e_uscito_ma_ha_lasciato_timbri_c_e_col_suo_nome(stanza, client):
    stanza["be"](BRUNO)
    persone = _per_id(client.get("/v1/rooms/scavo/people", headers=AUTH).json())
    assert persone[DARIO] == {"orcid": DARIO, "name": "Dario Sezione",
                              "verification": "orcid", "member": False}
    # i timbri di un'altra stanza non portano qui chi li ha lasciati
    assert ELENA not in persone


def test_un_membro_che_ha_anche_timbrato_resta_membro(stanza, client):
    stamp_index.dissolve(_stamp("c" * 64), room="scavo", who=BRUNO, via="upload")
    stanza["be"](BRUNO)
    corpo = client.get("/v1/rooms/scavo/people", headers=AUTH).json()
    assert [p["orcid"] for p in corpo["people"]].count(BRUNO) == 1
    assert _per_id(corpo)[BRUNO]["member"] is True


def test_un_nome_non_verificato_arriva_marcato(stanza, client):
    stanza["be"](ANNA)
    bruno = _per_id(client.get("/v1/rooms/scavo/people", headers=AUTH).json())[BRUNO]
    assert bruno == {"orcid": BRUNO, "name": "Bruno Terra",
                     "verification": "unverified", "member": True}


def test_la_lettura_non_scrive_niente(stanza, client):
    prima_acl = stanza["acls"].get("scavo")
    prima_persone = stanza["people"].load()
    prima_timbri = stamp_index.index().count()
    prima_doc = ws_module.SNAPSHOT_STORE.get("scavo")
    stanza["be"](BRUNO)
    assert client.get("/v1/rooms/scavo/people", headers=AUTH).status_code == 200
    assert stanza["acls"].get("scavo") == prima_acl
    assert stanza["people"].load() == prima_persone
    assert stamp_index.index().count() == prima_timbri
    assert ws_module.SNAPSHOT_STORE.get("scavo") == prima_doc


def test_un_indice_dei_timbri_illeggibile_si_dice(stanza, client, monkeypatch):
    def rotto(room):
        raise OSError("disco staccato")
    monkeypatch.setattr(stamp_index, "depositors", rotto)
    stanza["be"](BRUNO)
    corpo = client.get("/v1/rooms/scavo/people", headers=AUTH).json()
    assert "disco staccato" in corpo["stamps_unread"]
    assert DARIO not in _per_id(corpo) and ANNA in _per_id(corpo)


# ── le quattro risposte di E.D., 28 dicembre 2026 ────────────────────────────

def _entra_con_orcid(stanza, client, orcid, nome):
    stanza["be"](orcid, em_auth="orcid", name=nome)
    me = client.get("/v1/whoami", headers=AUTH)
    assert me.status_code == 200, me.text
    return me.json()


def test_chi_entra_con_orcid_lascia_il_nome_nel_registro(stanza, client):
    stanza["acls"].put("scavo", Acl(owner=ANNA, members={BRUNO: "editor", IRENE: "editor"}
                                    ).as_dict())
    me = _entra_con_orcid(stanza, client, IRENE, "Irene Rilievo")
    # l'ingresso che la scrive non la fa diventare accreditata
    assert me["verification"] == "orcid" and me["accredited"] is False
    irene = people_module.registry().get(IRENE)
    assert irene.name == "Irene Rilievo" and irene.name_from == "orcid"
    assert irene.orcid_verified_at and irene.added_at_sign_in and irene.profile == "user"
    assert any(e["kind"] == "person.added_at_orcid_sign_in" and e["orcid"] == IRENE
               for e in people_module.read_log())
    # …e nemmeno il prossimo ingresso
    assert _entra_con_orcid(stanza, client, IRENE, "Irene Rilievo")["accredited"] is False
    stanza["be"](BRUNO)
    persone = _per_id(client.get("/v1/rooms/scavo/people", headers=AUTH).json())
    assert persone[IRENE] == {"orcid": IRENE, "name": "Irene Rilievo",
                              "verification": "orcid", "member": True}
    # nel registro delle persone, non nel grafo
    assert ws_module.SNAPSHOT_STORE.get("scavo")["graphs"]["scavo"]["nodes"] == []


def test_un_nome_che_cambia_in_orcid_si_aggiorna_ma_una_correzione_resta(stanza, client,
                                                                         monkeypatch):
    _entra_con_orcid(stanza, client, IRENE, "Irene Rilievo")
    _entra_con_orcid(stanza, client, IRENE, "Irene Rilievo Sotterra")
    assert people_module.registry().get(IRENE).name == "Irene Rilievo Sotterra"
    # chi amministra corregge
    monkeypatch.setenv("EM_OPERATORS", ANNA)
    stanza["be"](ANNA)
    corretto = client.put(f"/v1/admin/people/{IRENE}", json={"name": "Irene Sotterra"},
                          headers=AUTH)
    assert corretto.status_code == 200, corretto.text
    assert corretto.json()["name_from"] == "hand"
    assert corretto.json()["added_at_sign_in"] is None
    # un ingresso dopo non la sovrascrive
    _entra_con_orcid(stanza, client, IRENE, "Irene Rilievo Sotterra")
    irene = people_module.registry().get(IRENE)
    assert irene.name == "Irene Sotterra" and irene.name_from == "hand"


def test_un_nome_di_prima_non_lo_sovrascrive_l_ingresso_uno_vuoto_si(stanza, client):
    # Anna è nel registro da prima del 28 dicembre, col nome scritto da qualcuno
    _entra_con_orcid(stanza, client, ANNA, "A. Scavi (ORCID)")
    assert people_module.registry().get(ANNA).name == "Anna Scavi"
    stanza["people"].save({"people": {CARLA: {"name": ""}}})
    _entra_con_orcid(stanza, client, CARLA, "Carla Strato")
    carla = people_module.registry().get(CARLA)
    assert carla.name == "Carla Strato" and carla.name_from == "orcid"
    assert not carla.added_at_sign_in   # c'era già: messa da una persona


def test_un_ingresso_con_la_password_del_nodo_non_scrive_nomi(stanza, client):
    stanza["be"](IRENE, em_auth="node_password", name="Irene Rilievo")
    client.get("/v1/whoami", headers=AUTH)
    assert people_module.registry().get(IRENE) is None


def test_un_autore_di_sole_operazioni_compare_non_membro(stanza, client):
    stanza["people"].save({"people": {**stanza["people"].load()["people"],
                                      GINO: {"name": "Gino Quota"}}})
    stanza_viva = asyncio.run(ws_module.ROOMS.get("scavo"))
    stanza_viva.oplog.append({"op": "update_field", "id": "US1", "author": GINO,
                              "ts": "2026-12-20T10:00:00Z"})
    stanza_viva.oplog.append({"op": "add_node", "ts": "2026-12-20T10:01:00Z",
                              "node": {"id": "US2", "data": {"created_by": ELENA}}})
    stanza_viva.oplog.append({"op": "update_field", "author": "anon",
                              "ts": "2026-12-20T10:02:00Z"})
    stanza["be"](BRUNO)
    persone = _per_id(client.get("/v1/rooms/scavo/people", headers=AUTH).json())
    assert persone[GINO] == {"orcid": GINO, "name": "Gino Quota",
                             "verification": "unverified", "member": False}
    # una nascita porta il suo autore
    assert persone[ELENA]["member"] is False
    # un autore che non è un iD non entra
    assert "anon" not in persone


def test_gli_autori_si_leggono_dal_registro_durevole(stanza, client, monkeypatch, tmp_path):
    registro = oplog_module.Journal(str(tmp_path / "scavo.oplog.jsonl"))
    registro.append({"op": "update_field", "id": "US1", "author": GINO,
                     "ts": "2026-12-01T10:00:00Z"}, at="2026-12-01T10:00:01Z")
    monkeypatch.setattr(main_module.oplog_module, "journal_for",
                        lambda store, room_id: registro if room_id == "scavo" else None)
    stanza["be"](BRUNO)
    persone = _per_id(client.get("/v1/rooms/scavo/people", headers=AUTH).json())
    assert persone[GINO] == {"orcid": GINO, "verification": "unknown", "member": False}


def test_chi_e_membro_ha_timbrato_e_operato_e_una_voce_sola(stanza, client):
    stamp_index.dissolve(_stamp("d" * 64), room="scavo", who=BRUNO, via="upload")
    stanza_viva = asyncio.run(ws_module.ROOMS.get("scavo"))
    stanza_viva.oplog.append({"op": "update_field", "id": "US1", "author": BRUNO,
                              "ts": "2026-12-20T10:00:00Z"})
    # e Dario, uscito, ha timbrato E operato: una voce, non membro
    stanza_viva.oplog.append({"op": "update_field", "id": "US1", "author": DARIO,
                              "ts": "2026-12-20T10:01:00Z"})
    stanza["be"](BRUNO)
    corpo = client.get("/v1/rooms/scavo/people", headers=AUTH).json()
    ids = [p["orcid"] for p in corpo["people"]]
    assert ids.count(BRUNO) == 1 and ids.count(DARIO) == 1
    assert _per_id(corpo)[BRUNO]["member"] is True
    assert _per_id(corpo)[DARIO]["member"] is False


def test_un_registro_delle_operazioni_illeggibile_si_dice(stanza, client, monkeypatch):
    def rotto(room_id):
        raise OSError("registro staccato")
    monkeypatch.setattr(main_module, "_operation_authors", rotto)
    stanza["be"](BRUNO)
    corpo = client.get("/v1/rooms/scavo/people", headers=AUTH).json()
    assert "registro staccato" in corpo["operations_unread"]
    assert DARIO in _per_id(corpo)      # i timbri ci sono ancora


def test_un_id_corretto_porta_l_id_giusto(stanza, client):
    stanza["people"].save({"people": {
        **stanza["people"].load()["people"],
        CARLA: {"name": "Carla", "corrected_to": IRENE},
        IRENE: {"name": "Carla", "orcid_verified_at": "2026-12-27T10:00:00Z"}}})
    stanza["be"](BRUNO)
    persone = _per_id(client.get("/v1/rooms/scavo/people", headers=AUTH).json())
    assert persone[CARLA] == {"orcid": CARLA, "name": "Carla", "verification": "corrected",
                              "corrected_to": IRENE, "member": True}
    # chi non è corretto non porta il campo
    assert "corrected_to" not in persone[ANNA]
