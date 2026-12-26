"""Ripristinare con persone dentro (MICRO-DTC8, punto 2).

`restore-revision` (DTC6) rifiutava con 409 una stanza con persone collegate.
Ora si comporta come la riparazione (RIP2): la copia di lavoro è congedata e non
salva più, chi è dentro sente `room_repaired` e viene chiuso fuori con 4409, chi
rientra riceve la revisione ripristinata, e una storia di prima non si rigioca.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import main as main_module
from app import room_repair
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore
from app.main import app
from app.rooms import RoomRegistry
from app.store import InMemoryRoomStore, PostgresSnapshotStore
from app.wire import WIRE
from tests.test_asset_rights import ANNA, CARLA, document

HEAD = {"Authorization": "Bearer t"}
OPERA = "0000-0002-9079-593X"
T = "2026-12-26T09:00:00Z"


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def who(monkeypatch):
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    gates = {id(a): a for a in (ws_module.authenticator, main_module.authenticator)}
    for gate in gates.values():
        monkeypatch.setattr(gate, "settings", Enforcing())
    monkeypatch.setenv("EM_OPERATORS", OPERA)
    from app import people as people_module
    monkeypatch.setattr(people_module, "registry_profile", lambda orcid: None)
    fixed = {"tA": CARLA, "tB": ANNA}

    def claims(token):
        orcid = fixed.get(str(token), OPERA)
        return {"orcid": orcid}

    for gate in gates.values():
        monkeypatch.setattr(gate, "verify", claims)
        monkeypatch.setattr(gate, "require_token", lambda request: claims("t"))


@pytest.fixture()
def stanza(documents_dsn, monkeypatch, tmp_path):
    from app.assets import InMemoryAssetStore

    monkeypatch.setattr(main_module, "REPAIR_BOOK",
                        room_repair.RepairBook(tmp_path / "book.json"))
    assets = InMemoryAssetStore()
    monkeypatch.setattr(main_module, "ASSET_STORE", assets)
    store = PostgresSnapshotStore(documents_dsn)
    room = f"scavo-{uuid.uuid4().hex[:8]}"
    registry = RoomRegistry(store, InMemoryRoomStore())
    registry.create(room, title="Scavo del foro")
    acls = InMemoryAclStore()
    acls.put(room, Acl(owner=ANNA, members={CARLA: "editor"}).as_dict())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    monkeypatch.setattr(ws_module.KEEPER, "after_quiet", 3600)
    prima = document(room, embargoed="sha256:" + "a" * 64, plain="sha256:" + "b" * 64)
    store.put(room, prima)                                       # revisione 0
    dopo = json.loads(json.dumps(prima))
    dopo["graphs"][room]["nodes"][1]["name"] = "Nota, riscritta"
    store.put(room, dopo)                                        # revisione 1
    return {"store": store, "registry": registry, "room": room}


def _op(node_id):
    return {"v": WIRE, "type": "op", "source": "test",
            "payload": {"op": "add_node", "id": node_id, "ts": T,
                        "node": {"id": node_id, "node_type": "US", "name": node_id}}}


def _join(socket):
    frames = [socket.receive_json() for _ in range(3)]
    assert [f["type"] for f in frames] == ["host_info", "snapshot", "presence"]
    return frames


def _until(socket, kind, limit=12):
    for _ in range(limit):
        frame = socket.receive_json()
        if frame["type"] == kind:
            return frame
    raise AssertionError(f"no {kind} frame")


def _closed_with(socket, limit=12):
    try:
        for _ in range(limit):
            socket.receive_json()
    except WebSocketDisconnect as exc:
        return exc.code
    raise AssertionError("the socket was not closed")


def _names(store, room):
    raw = store.raw_at(room)[0]
    return [n.get("name") for n in json.loads(bytes(raw))["graphs"][room]["nodes"]]


def test_il_ripristino_con_due_persone_dentro_le_chiude_fuori_e_la_copia_non_riscrive(
        client, stanza, who):
    room, store, registry = stanza["room"], stanza["store"], stanza["registry"]
    with client.websocket_connect(f"/v1/rooms/{room}/ws?token=tA") as carla, \
            client.websocket_connect(f"/v1/rooms/{room}/ws?token=tB") as anna:
        _join(carla)
        _join(anna)
        carla.send_json(_op("US-prima"))
        _until(carla, "op_result")
        old = registry.peek(room)
        answer = client.post(f"/v1/admin/rooms/{room}/restore-revision", headers=HEAD,
                             json={"confirm_room_id": room, "revision": 0})
        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert body["retired_members"] == 2 and body["restored_from"] == 0
        assert body["reads"] is True
        restored = store.raw_at(room)
        assert "Nota" in _names(store, room), "la revisione 0, scritta di nuovo"

        for socket in (carla, anna):
            told = _until(socket, "room_repaired")
            assert told["payload"]["method"] == "restore"
            assert "earlier revision" in told["payload"]["detail"]
        carla.send_json(_op("US-dopo"))        # chi scrive ancora sulla copia vecchia
        assert _closed_with(carla) == ws_module.REPAIRED_CLOSE
        assert _closed_with(anna) == ws_module.REPAIRED_CLOSE

    # la copia vecchia non scrive: né il salvataggio chiesto, né l'uscita
    assert old.retired is not None and old.retired["method"] == "restore"
    assert old.snapshot(store)["retired"]
    assert store.raw_at(room)[1] == restored[1], "nessuna revisione dopo il ripristino"
    assert "US-dopo" not in _names(store, room)
    assert "US-prima" not in _names(store, room)

    # rientrando: la revisione ripristinata, e la storia di prima non si rigioca
    with client.websocket_connect(
            f"/v1/rooms/{room}/ws?token=tA&since=2026-12-25T00:00:00Z") as carla:
        host, snapshot, _ = _join(carla)
        assert host["payload"]["replay"]["granted"] is False
        names = [n["name"] for n in snapshot["payload"]["doc"]["graphs"][room]["nodes"]]
        assert "Nota" in names and "US-prima" not in names


def test_il_ripristino_a_stanza_vuota_resta_com_era(client, stanza, who):
    room, store = stanza["room"], stanza["store"]
    answer = client.post(f"/v1/admin/rooms/{room}/restore-revision", headers=HEAD,
                         json={"confirm_room_id": room, "revision": 0})
    assert answer.status_code == 200, answer.text
    assert answer.json()["retired_members"] == 0
    assert [r["revision"] for r in store.revisions(room)] == [0, 1, 2]
