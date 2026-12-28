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
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import access, stamp_index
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

    def be(orcid):
        for auth in authenticators:
            monkeypatch.setattr(auth, "verify",
                                lambda token: ({"orcid": orcid} if orcid else {}))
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
