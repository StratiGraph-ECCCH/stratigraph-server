"""Il biglietto d'ingresso: una volta sola, una stanza sola, un minuto.

PT30, punto 3 (E.D., 11 dicembre 2026). Chi guarda la pagina di una stanza è
già entrato con la sua identità: cliccare «Apri con EMStudio» e rifare il login
è attrito, e la scorciatoia tentatrice — il token nel link — finisce nella
cronologia, nei log del proxy e negli appunti di chi copia l'indirizzo.

Qui si misura il contratto che EMStudio (ramo 1.6) già si aspetta: emissione a
chi ha un ruolo, riscatto una volta sola, **410 e mai 404** per un biglietto
che non vale, 403 per la stanza sbagliata, e un token che apre QUELLA stanza e
nessun'altra.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import handoff_tickets as biglietti                # noqa: E402
from app import main as main_module                         # noqa: E402
from app import ws as ws_module                             # noqa: E402
from app.access import InMemoryAclStore                     # noqa: E402
from app.main import app                                    # noqa: E402
from app.rooms import RoomRegistry                          # noqa: E402
from app.store import InMemoryRoomStore, InMemorySnapshotStore  # noqa: E402

ANNA = "0000-0002-1825-0097"      # la proprietaria
BRUNO = "0000-0001-5109-3700"     # nessun ruolo qui
AUTH = {"Authorization": "Bearer t"}


@pytest.fixture(autouse=True)
def nodo(monkeypatch):
    store = InMemorySnapshotStore()
    registry = RoomRegistry(store, InMemoryRoomStore())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", InMemoryAclStore())
    monkeypatch.setattr(biglietti, "TICKETS", biglietti.Tickets())
    monkeypatch.setattr(biglietti, "SESSIONS", biglietti.Sessions())
    return registry


@pytest.fixture
def chi(monkeypatch):
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    for module in (ws_module, main_module):
        monkeypatch.setattr(module.authenticator, "settings", Enforcing())

    # il verificatore VERO, preso prima di sostituirlo: un token di sessione
    # deve passare dalla strada vera (`auth.Authenticator.verify`), altrimenti
    # queste prove misurerebbero il finto e non il nodo
    vero = ws_module.authenticator.verify

    def be(orcid, name=""):
        def verify(token):
            if str(token).startswith("emh_"):
                return vero(token)
            return {"orcid": orcid, "name": name}

        for module in (ws_module, main_module):
            monkeypatch.setattr(module.authenticator, "verify", verify)
    return be


@pytest.fixture
def client():
    return TestClient(app)


def _stanza(client, chi):
    chi(ANNA, "Anna")
    fatta = client.post("/v1/rooms", json={"room_id": "templu"}, headers=AUTH)
    assert fatta.status_code == 201, fatta.text


def test_lo_emette_chi_ha_un_ruolo_e_dura_un_minuto(client, chi):
    _stanza(client, chi)
    dato = client.post("/v1/rooms/templu/handoff-ticket", headers=AUTH)
    assert dato.status_code == 200, dato.text
    assert dato.json()["expires_in"] == 60
    assert len(dato.json()["ticket"]) >= 16


def test_chi_non_ha_un_ruolo_non_lo_ottiene(client, chi):
    _stanza(client, chi)
    chi(BRUNO)
    negato = client.post("/v1/rooms/templu/handoff-ticket", headers=AUTH)
    assert negato.status_code == 403, negato.text


def test_si_riscatta_una_volta_e_la_seconda_e_410(client, chi):
    _stanza(client, chi)
    biglietto = client.post("/v1/rooms/templu/handoff-ticket",
                            headers=AUTH).json()["ticket"]
    primo = client.post("/v1/handoff/redeem",
                        json={"ticket": biglietto, "room": "templu"})
    assert primo.status_code == 200, primo.text
    assert primo.json()["token_type"] == "Bearer"
    assert primo.json()["orcid"] == ANNA
    assert primo.json()["name"] == "Anna"

    secondo = client.post("/v1/handoff/redeem",
                          json={"ticket": biglietto, "room": "templu"})
    assert secondo.status_code == 410, secondo.text


def test_un_biglietto_sconosciuto_e_410_e_non_404(client, chi):
    """404/405/501 vogliono dire «questo nodo non conosce i biglietti», e
    EMStudio passa al login senza dire altro: per uno scaduto sarebbe una
    bugia."""
    _stanza(client, chi)
    risposta = client.post("/v1/handoff/redeem",
                           json={"ticket": "mai-esistito-ma-lungo-abbastanza",
                                 "room": "templu"})
    assert risposta.status_code == 410, risposta.text


def test_un_biglietto_scaduto_e_410(client, chi, monkeypatch):
    _stanza(client, chi)
    monkeypatch.setattr(biglietti.TICKETS, "ttl", -1)
    biglietto = client.post("/v1/rooms/templu/handoff-ticket",
                            headers=AUTH).json()["ticket"]
    risposta = client.post("/v1/handoff/redeem",
                           json={"ticket": biglietto, "room": "templu"})
    assert risposta.status_code == 410, risposta.text


def test_sulla_stanza_sbagliata_e_403_e_il_biglietto_resta_buono(client, chi):
    _stanza(client, chi)
    client.post("/v1/rooms", json={"room_id": "altra"}, headers=AUTH)
    biglietto = client.post("/v1/rooms/templu/handoff-ticket",
                            headers=AUTH).json()["ticket"]
    sbagliata = client.post("/v1/handoff/redeem",
                            json={"ticket": biglietto, "room": "altra"})
    assert sbagliata.status_code == 403, sbagliata.text
    # non è stato bruciato: l'errore era di chi lo spendeva
    giusta = client.post("/v1/handoff/redeem",
                         json={"ticket": biglietto, "room": "templu"})
    assert giusta.status_code == 200, giusta.text


def test_due_riscatti_insieme_uno_solo_vince(client, chi):
    """Il lucchetto, provato dove si può provare: sul registro, senza HTTP."""
    import threading
    biglietto = biglietti.TICKETS.mint("templu", ANNA, "Anna")
    esiti = []

    def spendi():
        try:
            biglietti.TICKETS.redeem(biglietto, "templu")
            esiti.append("vinto")
        except biglietti.TicketRefused:
            esiti.append("rifiutato")

    fili = [threading.Thread(target=spendi) for _ in range(8)]
    for f in fili:
        f.start()
    for f in fili:
        f.join()
    assert esiti.count("vinto") == 1, esiti


def test_il_token_apre_quella_stanza_e_non_un_altra(client, chi):
    _stanza(client, chi)
    client.post("/v1/rooms", json={"room_id": "altra"}, headers=AUTH)
    biglietto = client.post("/v1/rooms/templu/handoff-ticket",
                            headers=AUTH).json()["ticket"]
    token = client.post("/v1/handoff/redeem",
                        json={"ticket": biglietto,
                              "room": "templu"}).json()["access_token"]

    with client.websocket_connect(f"/v1/rooms/templu/ws?token={token}") as s:
        host = s.receive_json()
        assert host["type"] == "host_info"
        assert host["payload"]["author"] == ANNA
        assert host["payload"]["role"] == "owner"

    with pytest.raises(Exception):
        with client.websocket_connect(f"/v1/rooms/altra/ws?token={token}") as s:
            s.receive_json()


def test_whoami_dice_chi_sei_e_come_sei_entrato(client, chi):
    _stanza(client, chi)
    biglietto = client.post("/v1/rooms/templu/handoff-ticket",
                            headers=AUTH).json()["ticket"]
    token = client.post("/v1/handoff/redeem",
                        json={"ticket": biglietto,
                              "room": "templu"}).json()["access_token"]
    io = client.get("/v1/whoami", headers={"Authorization": f"Bearer {token}"})
    assert io.status_code == 200, io.text
    assert io.json()["orcid"] == ANNA
    assert io.json()["auth_mode"] == "handoff"
