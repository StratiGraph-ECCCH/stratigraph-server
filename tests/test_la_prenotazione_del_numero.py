"""La prenotazione del numero (30 nov 2026).

Decisione di E.D.: il nodo da campo dà il prossimo numero libero e lo tiene da
parte, perché due persone che chiedono un numero nello stesso momento, da due
telefoni, non devono riceverne uno uguale. Quello che queste prove difendono:

* due `next` nello stesso istante danno **due numeri diversi** — è la ragione
  per cui la prenotazione esiste;
* il prossimo è **dopo il più alto**, contando le unità della stanza e le
  prenotazioni vive: i buchi restano buchi, perché di solito sono voluti;
* un `take` su un numero che è già un'unità risponde **con quell'unità**, non
  con un no;
* una prenotazione **sopravvive al riavvio** del server: un numero scritto su
  un sacchetto non si regala a un altro perché un processo è ripartito;
* **si consuma da sé** quando l'unità con quel numero nasce;
* un lettore **non prenota** e lo sa da una frase, in REST e sul filo;
* `release` con `force` è di chi amministra la stanza;
* la scadenza è a **24 ore**;
* e il server **non crea unità**: prenota numeri.
"""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("fastapi", reason="needs the [dev] extra")

from fastapi.testclient import TestClient                     # noqa: E402

from app import keeping                                       # noqa: E402
from app import main as main_module                           # noqa: E402
from app import numbers as numbers_module                     # noqa: E402
from app import ws as ws_module                               # noqa: E402
from app.access import Acl, InMemoryAclStore                  # noqa: E402
from app.numbers import (DirectoryNumbersStore, InMemoryNumbersStore,  # noqa: E402
                         Numbers)
from app.rooms import RoomRegistry                            # noqa: E402
from app.store import DirectorySnapshotStore                  # noqa: E402
from app.wire import WIRE                                     # noqa: E402

ROOM = "scavo-dei-numeri"
ANNA = "0000-0002-1825-0097"       # proprietaria
ELISA = "0000-0001-5109-3700"      # editor
CARLO = "0000-0003-1415-9265"      # editor
BRUNO = "0000-0002-9079-593X"      # viewer
HEAD = {"Authorization": "Bearer t"}


def _document(nodes=()):
    return {"header": {"format": "em.json", "version": "1.0", "owner": ANNA},
            "graphs": {ROOM: {"graph_id": ROOM, "name": ROOM,
                              "nodes": list(nodes), "edges": []}},
            "active_graph_id": ROOM}


@pytest.fixture
def stanza(monkeypatch, tmp_path):
    """Una stanza vera, con il suo documento e la sua lista di accessi."""
    store = DirectorySnapshotStore(str(tmp_path / "snapshots"))
    store.put(ROOM, _document([{"id": "u1", "name": "1.US2"},
                               {"id": "u2", "name": "1.US5"},
                               {"id": "u3", "name": "2.US9"}]))
    acls = InMemoryAclStore()
    acls.put(ROOM, Acl(owner=ANNA, members={ELISA: "editor", CARLO: "editor",
                                            BRUNO: "viewer"}).as_dict())
    registry = RoomRegistry(store)
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    monkeypatch.setattr(main_module, "ROOMS", registry, raising=False)
    monkeypatch.setattr(ws_module, "KEEPER", keeping.Keeper(
        ws_module._keep, after_ops=10_000, after_quiet=10_000))
    monkeypatch.setattr(numbers_module, "RESERVATIONS",
                        Numbers(InMemoryNumbersStore()))
    return store


@pytest.fixture
def chi(monkeypatch):
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    monkeypatch.setattr(ws_module.authenticator, "settings", Enforcing())
    monkeypatch.setattr(main_module.authenticator, "settings", Enforcing())

    def be(orcid):
        claims = {"orcid": orcid} if orcid else {}
        monkeypatch.setattr(ws_module.authenticator, "verify", lambda token: claims)
        for module in (ws_module, main_module):
            monkeypatch.setattr(module.authenticator, "require_token",
                                lambda request: claims)
    return be


@pytest.fixture
def client():
    return TestClient(main_module.app)


def _chiedi(client, **body):
    return client.post(f"/v1/rooms/{ROOM}/numbers", headers=HEAD, json=body)


# ── il prossimo libero ───────────────────────────────────────────────────────

def test_il_prossimo_viene_dopo_il_piu_alto_dell_area(client, stanza, chi):
    """Area 1 ha la 2 e la 5, area 2 ha la 9: il prossimo è 6 di qua e 10 di
    là. Il buco fra 2 e 5 resta un buco — di solito è voluto."""
    chi(ELISA)
    uno = _chiedi(client, action="next", kind="US", area="1")
    assert uno.status_code == 200, uno.text
    assert uno.json()["reservation"]["number"] == 6
    due = _chiedi(client, action="next", kind="US", area="2")
    assert due.json()["reservation"]["number"] == 10


def test_due_che_chiedono_insieme_ricevono_due_numeri(client, stanza, chi):
    """La ragione per cui questa cosa esiste. Due richieste nello stesso
    istante, dalla stessa stanza: due numeri."""
    chi(ELISA)
    esiti = []
    barriera = threading.Barrier(2)

    def chiedi():
        barriera.wait()
        esiti.append(numbers_module.RESERVATIONS.ask(
            ROOM, "next", kind="US", area="1", person=ELISA,
            document=_document([{"id": "u1", "name": "1.US2"}])))

    fili = [threading.Thread(target=chiedi) for _ in range(2)]
    for f in fili:
        f.start()
    for f in fili:
        f.join()
    numeri = sorted(e["reservation"]["number"] for e in esiti)
    assert numeri == [3, 4], f"due numeri diversi, non {numeri}"


def test_il_prossimo_conta_anche_le_prenotazioni_vive(client, stanza, chi):
    chi(ELISA)
    primo = _chiedi(client, action="next", kind="US", area="1").json()
    chi(CARLO)
    secondo = _chiedi(client, action="next", kind="US", area="1").json()
    assert secondo["reservation"]["number"] == primo["reservation"]["number"] + 1
    assert secondo["reservation"]["person"] == CARLO


# ── un numero detto dalla persona ────────────────────────────────────────────

def test_un_numero_che_e_gia_un_unita_risponde_con_quell_unita(client, stanza, chi):
    chi(ELISA)
    answer = _chiedi(client, action="take", kind="US", area="1", number=5)
    assert answer.status_code == 200, answer.text
    assert answer.json()["ok"] is False
    assert answer.json()["unit"] == "1.US5"
    assert "already a unit" in answer.json()["reason"]


def test_un_numero_tenuto_da_un_altro_dice_chi_lo_tiene(client, stanza, chi):
    chi(ELISA)
    assert _chiedi(client, action="take", kind="US", area="1", number=2050).json()["ok"]
    chi(CARLO)
    rifiuto = _chiedi(client, action="take", kind="US", area="1", number=2050).json()
    assert rifiuto["ok"] is False and rifiuto["holder"]["person"] == ELISA


def test_lo_stesso_numero_due_volte_dalla_stessa_persona_resta_suo(client, stanza, chi):
    chi(ELISA)
    primo = _chiedi(client, action="take", kind="US", area="1", number=2050).json()
    ancora = _chiedi(client, action="take", kind="US", area="1", number=2050).json()
    assert ancora["ok"] is True
    assert ancora["reservation"]["since"] == primo["reservation"]["since"]


# ── durevole, e si consuma da sé ─────────────────────────────────────────────

def test_una_prenotazione_sopravvive_al_riavvio(tmp_path):
    """Un numero scritto su un sacchetto non si regala a un altro perché un
    processo è ripartito: le prenotazioni stanno in uno store, non in RAM."""
    cartella = str(tmp_path / "numeri")
    prima = Numbers(DirectoryNumbersStore(cartella))
    got = prima.ask(ROOM, "take", kind="US", area="1", number=2042, person=ELISA)
    assert got["ok"]

    dopo = Numbers(DirectoryNumbersStore(cartella))      # un altro processo
    vive = dopo.alive(ROOM)
    assert [r["number"] for r in vive] == [2042]
    assert vive[0]["person"] == ELISA
    rifiuto = dopo.ask(ROOM, "take", kind="US", area="1", number=2042, person=CARLO)
    assert rifiuto["ok"] is False and rifiuto["holder"]["person"] == ELISA


def test_la_prenotazione_si_consuma_quando_l_unita_nasce(client, stanza, chi):
    chi(ELISA)
    preso = _chiedi(client, action="next", kind="US", area="1").json()["reservation"]
    assert [r["number"] for r in
            client.get(f"/v1/rooms/{ROOM}/numbers", headers=HEAD).json()["reservations"]
            ] == [preso["number"]]

    # l'unità nasce (qui la scrive il documento della stanza; nella vita la
    # scrive l'operazione firmata di chi scava) e la stanza si rilegge: il
    # registro delle stanze tiene una copia viva per istanza
    stanza.put(ROOM, _document([{"id": "u1", "name": "1.US2"},
                                {"id": "u2", "name": "1.US5"},
                                {"id": "u9", "name": f"1.US{preso['number']}"}]))
    ws_module.ROOMS._rooms.clear()
    restano = client.get(f"/v1/rooms/{ROOM}/numbers", headers=HEAD).json()["reservations"]
    assert restano == [], "nata l'unità, la prenotazione ha fatto il suo mestiere"


def test_la_scadenza_e_a_ventiquattro_ore():
    assert numbers_module.TTL_SECONDS == 24 * 60 * 60
    adesso = [1_000_000.0]
    prenotazioni = Numbers(InMemoryNumbersStore(), wall=lambda: adesso[0])
    prenotazioni.ask(ROOM, "take", kind="US", area="", number=7, person=ELISA)
    adesso[0] += numbers_module.TTL_SECONDS - 60
    assert [r["number"] for r in prenotazioni.alive(ROOM)] == [7]
    adesso[0] += 120
    assert prenotazioni.alive(ROOM) == [], "scaduta, il numero torna libero"


# ── chi può ──────────────────────────────────────────────────────────────────

def test_un_lettore_vede_e_non_prenota(client, stanza, chi):
    chi(BRUNO)
    rifiuto = _chiedi(client, action="next", kind="US", area="1")
    assert rifiuto.status_code == 403
    assert "editor" in rifiuto.json()["detail"]
    assert client.get(f"/v1/rooms/{ROOM}/numbers", headers=HEAD).status_code == 200


def test_release_con_force_e_di_chi_amministra(client, stanza, chi):
    chi(ELISA)
    _chiedi(client, action="take", kind="US", area="1", number=2050)
    chi(CARLO)
    assert _chiedi(client, action="release", kind="US", area="1",
                   number=2050).json()["ok"] is False
    assert _chiedi(client, action="release", kind="US", area="1", number=2050,
                   force=True).json()["ok"] is False, "un editor non forza"
    chi(ANNA)
    forzato = _chiedi(client, action="release", kind="US", area="1", number=2050,
                      force=True).json()
    assert forzato["ok"] is True and forzato["changed"] is True


def test_chi_lo_tiene_lo_lascia_senza_forzare(client, stanza, chi):
    chi(ELISA)
    _chiedi(client, action="take", kind="US", area="1", number=2050)
    assert _chiedi(client, action="release", kind="US", area="1",
                   number=2050).json()["ok"] is True


# ── il filo ──────────────────────────────────────────────────────────────────

def _entra(client, chi, orcid):
    chi(orcid)
    socket = client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token=t")
    ws = socket.__enter__()
    host = ws.receive_json()
    ws.receive_json()                                   # snapshot
    ws.receive_json()                                   # presence
    return socket, ws, host["payload"]


def _fino_a(ws, tipo, limite=10):
    for _ in range(limite):
        frame = ws.receive_json()
        if frame.get("type") == tipo:
            return frame
    raise AssertionError(f"nessun frame «{tipo}»")


def test_sul_filo_il_numero_arriva_a_chi_chiede_e_la_lista_a_tutti(client, stanza, chi):
    socket, ws, host = _entra(client, chi, ELISA)
    try:
        assert host.get("numbers") is True
        assert host.get("numbers_ttl_seconds") == numbers_module.TTL_SECONDS
        ws.send_json({"v": WIRE, "type": "number", "source": "test",
                      "payload": {"action": "next", "kind": "US", "area": "1"}})
        mio = _fino_a(ws, "number")
        assert mio["payload"]["reservation"]["number"] == 6
        lista = _fino_a(ws, "numbers")
        assert [r["number"] for r in lista["payload"]["numbers"]] == [6]
    finally:
        socket.__exit__(None, None, None)


def test_sul_filo_un_lettore_riceve_una_frase(client, stanza, chi):
    socket, ws, _host = _entra(client, chi, BRUNO)
    try:
        ws.send_json({"v": WIRE, "type": "number", "source": "test",
                      "payload": {"action": "next", "kind": "US", "area": "1"}})
        rifiuto = _fino_a(ws, "number_refused")
        assert "read-only" in rifiuto["payload"]["reason"]
    finally:
        socket.__exit__(None, None, None)


# ── quello che il server NON fa ──────────────────────────────────────────────

def test_il_server_prenota_e_non_crea_unita(client, stanza, chi):
    """Regola del 12 novembre: nessun numero si assegna in silenzio. Il nome lo
    scrive l'operazione firmata di chi scava."""
    chi(ELISA)
    prima = client.get(f"/v1/rooms/{ROOM}/document", headers=HEAD).json()
    _chiedi(client, action="next", kind="US", area="1")
    dopo = client.get(f"/v1/rooms/{ROOM}/document", headers=HEAD).json()
    # `taken_at` dice l'ora in cui la lettura e' stata fatta, non una cosa
    # dello studio: due letture a cavallo di un secondo la scrivono diversa, e
    # la prova fallirebbe per il tempo invece che per la prenotazione.
    prima.pop("taken_at", None)
    dopo.pop("taken_at", None)
    assert prima == dopo, "una prenotazione non tocca lo studio"


def test_la_capacita_e_annunciata(client, stanza, chi):
    assert client.get("/v1/health").json()["capabilities"]["room_numbers"] is True
