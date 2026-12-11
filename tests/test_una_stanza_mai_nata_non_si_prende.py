"""Entrare per nome è creare, e ha la stessa politica di `POST /v1/rooms`.

Misurato il 9 dicembre 2026 nella prova PT30 (E.D. con Simone Berto, stanza
TempluMare sul nodo di test). Il giro era questo: `POST /v1/rooms` rifiutato
dalla politica di creazione, e il socket aperto subito dopo sullo STESSO
`room_id` — mai nato — con il token di un'ALTRA persona, entrato con ruolo
`owner`.

Due pezzi facevano una falla sola. `ROOMS.get` costruisce una copia di lavoro
per qualunque nome (è il modo in cui nasce una stanza che scrive per la prima
volta), e `authorize` regala la stanza senza proprietario al primo autenticato
che bussa — un bootstrap nato per gli import più vecchi del registro, che non
nominano nessuno. Insieme: chiunque avesse un token valido del realm poteva
prendersi un id non ancora nato, compresi quelli che un altro stava per creare.

La stanza che nasce da chi entra per nome resta: è la decisione del 3 ottobre
(«una stanza in cui sei entrato la trovi fra «Le tue»»), e `test_rooms_register`
la tiene ferma. Quello che mancava è che questa porta non chiedeva la politica
di creazione del nodo, mentre `POST /v1/rooms` la chiede: due porte sulla
stessa stanza, una sola con la serratura. Adesso la domanda è una sola —
`people.may_create` —, e il bootstrap del proprietario vale solo per una
stanza che c'era già prima della bussata. Sul portatile senza OIDC non cambia
niente: `may_create` dice sì, perché non ci sono identità da distinguere.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main as main_module                      # noqa: E402
from app import ws as ws_module                          # noqa: E402
from app.access import InMemoryAclStore                  # noqa: E402
from app.main import app                                 # noqa: E402
from app.rooms import RoomRegistry                       # noqa: E402
from app.store import InMemoryRoomStore, InMemorySnapshotStore  # noqa: E402

PRIMA = "0000-0000-0000-001X"     # Prova Uno, chi voleva creare la stanza
DOPO = "0000-0000-0000-0028"      # Prova Due, chi bussa un attimo dopo
AUTH = {"Authorization": "Bearer t"}


def _documento(room_id: str, owner: str | None) -> dict:
    header = {"format": "em.json", "version": "1.0", "visibility": "restricted"}
    if owner:
        header["owner"] = owner
    return {"header": header,
            "graphs": {room_id: {"graph_id": room_id, "name": room_id,
                                 "nodes": [], "edges": []}},
            "active_graph_id": room_id}


@pytest.fixture(autouse=True)
def politica_di_oggi(monkeypatch):
    """`editors`, la politica di difetto del nodo dal 30 ottobre. Il conftest
    mette `anyone` per tutta la suite — le prove scritte prima misurano altro —
    e le prove della regola nuova se la rimettono da sé, come fa
    `tests/test_people.py`."""
    monkeypatch.setenv("EM_CREATE_POLICY", "editors")


@pytest.fixture
def puo_creare(monkeypatch):
    """Per il passo in cui qualcuno la stanza la crea davvero."""
    def si():
        monkeypatch.setenv("EM_CREATE_POLICY", "anyone")
    return si


@pytest.fixture(autouse=True)
def nodo(monkeypatch):
    store = InMemorySnapshotStore()
    # una stanza più VECCHIA del registro: c'è il contenitore, non la
    # dichiarazione, e il documento non nomina nessuno. È il caso per cui il
    # bootstrap del proprietario esiste, e deve continuare a funzionare.
    store.put("vecchia-senza-padrone", _documento("vecchia-senza-padrone", None))
    registry = RoomRegistry(store, InMemoryRoomStore())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", InMemoryAclStore())
    return registry


@pytest.fixture
def chi(monkeypatch):
    """I token si controllano, e scegliamo di chi sono."""
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    # su ENTRAMBI i moduli, come in `test_rooms_register`: se una prova di
    # un altro file ha sostituito l'oggetto `authenticator` di `main`, patchare
    # solo quello di `ws` lascia le rotte HTTP con un'altra identità — ed è il
    # footgun che questo repo documenta per il registro delle stanze.
    for module in (ws_module, main_module):
        monkeypatch.setattr(module.authenticator, "settings", Enforcing())

    def be(orcid):
        for module in (ws_module, main_module):
            monkeypatch.setattr(module.authenticator, "verify",
                                lambda token: {"orcid": orcid})
    return be


@pytest.fixture
def client():
    return TestClient(app)


def test_chi_non_puo_creare_non_prende_una_stanza_dal_socket(client, chi, nodo):
    """Profilo `user` e politica di difetto (`editors`): la porta si chiude."""
    chi(DOPO)
    with pytest.raises(Exception):
        with client.websocket_connect("/v1/rooms/templu-mare/ws?token=t") as s:
            s.receive_json()
    assert nodo.peek("templu-mare") is None, "la bussata ha aperto una copia"
    assert nodo.store.get("templu-mare") is None, "la bussata ha scritto"


def test_nessuno_si_prende_una_stanza_che_un_altro_sta_per_creare(
        client, chi, nodo, puo_creare):
    """Il giro della prova PT30, nell'ordine in cui è successo."""
    chi(DOPO)
    with pytest.raises(Exception):
        with client.websocket_connect("/v1/rooms/templu-mare/ws?token=t") as s:
            s.receive_json()
    # nessun proprietario è stato scritto da nessuna parte
    assert ws_module.load_acl("templu-mare").owner is None

    # e la stanza, quando nasce davvero, nasce di chi la crea
    chi(PRIMA)
    puo_creare()
    fatta = client.post("/v1/rooms", json={"room_id": "templu-mare",
                                           "title": "Templu Mare"},
                        headers=AUTH)
    assert fatta.status_code == 201, fatta.text
    assert ws_module.load_acl("templu-mare").owner == PRIMA

    # adesso l'altro bussa e trova una porta chiusa, non una stanza sua
    chi(DOPO)
    with pytest.raises(Exception):
        with client.websocket_connect("/v1/rooms/templu-mare/ws?token=t") as s:
            s.receive_json()
    assert ws_module.load_acl("templu-mare").owner == PRIMA


def test_una_scrittura_rest_su_una_stanza_mai_nata_chiede_il_profilo(
        client, chi, nodo):
    chi(DOPO)
    risposta = client.put(f"/v1/rooms/mai-nata/members/{DOPO}",
                          json={"role": "editor"}, headers=AUTH)
    assert risposta.status_code == 403, risposta.text
    assert "editor profile" in risposta.json()["detail"]
    assert nodo.peek("mai-nata") is None


def test_il_bootstrap_resta_per_una_stanza_piu_vecchia_del_registro(
        client, chi, nodo):
    """Il caso per cui il bootstrap è stato scritto: il contenitore c'è, il
    documento non nomina nessuno, e il primo che entra ne diventa proprietario
    — perché una stanza senza proprietario è una stanza che nessuno può dare."""
    chi(DOPO)
    with client.websocket_connect(
            "/v1/rooms/vecchia-senza-padrone/ws?token=t") as s:
        host = s.receive_json()
        assert host["type"] == "host_info"
        assert host["payload"]["role"] == "owner"
    assert ws_module.load_acl("vecchia-senza-padrone").owner == DOPO


def test_open_dice_prima_di_no_e_poi_del_link(client, chi, nodo, puo_creare):
    """La porta risponde «non puoi» prima di provare a scrivere il link.

    Il referto PT30 dava `GET …/open` a 503 («Set EM_PUBLIC_BASE») anche a chi
    non ha accesso. Misurato qui: a un non membro risponde 403 anche senza
    indirizzo pubblico — l'ordine è già giusto, e il 503 che si vedeva era un
    effetto della falla qui sopra (chi bussava DIVENTAVA proprietario, quindi
    passava il controllo del ruolo e arrivava alla costruzione del link).
    Questa prova tiene fermo l'ordine, così resta vero.
    """
    chi(PRIMA)
    puo_creare()
    fatta = client.post("/v1/rooms", json={"room_id": "con-padrone"},
                        headers=AUTH)
    assert fatta.status_code == 201, fatta.text

    chi(DOPO)
    risposta = client.get("/v1/rooms/con-padrone/open", headers=AUTH)
    assert risposta.status_code == 403, risposta.text
