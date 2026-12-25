"""`GET /v1/assets/sha256:<hex>` — the public address of an asset (MICRO-DTC3).

The node's address, not the store's: no room in the path. What these hold is
that it is **the same gate as the room route**, Range included:

* the participants of the room the bytes live in read them; a stranger does not;
* an embargo in a room that cites the file refuses a viewer there and lets an
  editor through; a licence publishes the bytes to any token, and travels in
  the header;
* HEAD, one Range (206), out of range (416), If-Range: as the room route;
* no token → 401; an unknown digest → 404; not a digest → 400;
* bytes with no home and cited by nobody: there is no door here to be their
  home, so only who brought them (or a licence) opens them — stricter than the
  room route, never looser.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import asset_homes
from app import main as main_module
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore
from app.asset_homes import InMemoryAssetHomes
from app.assets import InMemoryAssetStore
from app.main import app
from app.rooms import RoomRegistry
from app.store import InMemorySnapshotStore

ANNA = "0000-0002-1825-0097"     # owner of `scavo`
BRUNO = "0000-0001-5109-3700"    # viewer in `scavo`
ELENA = "0000-0002-9079-593X"    # editor in `scavo`
DARIO = "0000-0003-1415-9265"    # nobody anywhere

PHOTO = bytes(range(256)) * 4    # 1024 bytes, every value once a block
AUTH = {"Authorization": "Bearer t"}


def container(room_id, nodes=(), edges=(), *, owner=ANNA):
    return {"header": {"format": "em.json", "version": "1.0",
                       "visibility": "restricted", "owner": owner},
            "graphs": {room_id: {"graph_id": room_id, "name": room_id,
                                 "nodes": list(nodes), "edges": list(edges)}},
            "active_graph_id": room_id}


@pytest.fixture()
def node(monkeypatch):
    assets = InMemoryAssetStore()
    monkeypatch.setattr(main_module, "ASSET_STORE", assets)
    monkeypatch.setattr(asset_homes, "ASSET_HOMES", InMemoryAssetHomes())
    store = InMemorySnapshotStore()
    acls = InMemoryAclStore()
    acls.put("scavo", Acl(owner=ANNA, members={BRUNO: "viewer",
                                               ELENA: "editor"}).as_dict())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(store))
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    store.put("scavo", container("scavo"))
    return {"assets": assets, "store": store}


@pytest.fixture()
def be(monkeypatch):
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    for module in (ws_module, main_module):
        monkeypatch.setattr(module.authenticator, "settings", Enforcing())

    def as_(orcid):
        for module in (ws_module, main_module):
            monkeypatch.setattr(module.authenticator, "verify",
                                lambda token: ({"orcid": orcid} if orcid else {}))
    return as_


@pytest.fixture()
def client():
    return TestClient(app)


def _upload(client, be, who="ANNA", room="scavo"):
    be(ANNA if who == "ANNA" else who)
    got = client.put(f"/v1/rooms/{room}/asset?media_type=image/jpeg",
                     content=PHOTO, headers=AUTH)
    assert got.status_code == 200, got.text
    return got.json()["ref"]


def _both(client, be, who, ref, method="GET", headers=None):
    """The same question through the room and through no room."""
    be(who)
    h = {**AUTH, **(headers or {})}
    by_room = client.request(method, f"/v1/rooms/scavo/asset/{ref}", headers=h)
    by_digest = client.request(method, f"/v1/assets/{ref}", headers=h)
    return by_room, by_digest


def _cite(node, ref, *, embargo=None, licence=None):
    nodes = [{"id": "foto", "node_type": "resource", "name": "Foto",
              "data": {"checksum": ref, "media_type": "image/jpeg"}}]
    edges = []
    if embargo:
        nodes.append({"id": "emb", "node_type": "embargo", "name": embargo,
                      "data": {"embargo_end": embargo}})
        edges.append({"id": "e1", "source": "foto", "target": "emb",
                      "edge_type": "has_embargo"})
    if licence:
        nodes.append({"id": "lic", "node_type": "license", "name": licence,
                      "data": {"license_type": licence}})
        edges.append({"id": "e2", "source": "foto", "target": "lic",
                      "edge_type": "has_license"})
    node["store"].put("scavo", container("scavo", nodes, edges))
    ws_module.ROOMS.forget("scavo")


def test_the_room_reads_it_and_a_stranger_does_not(client, node, be):
    ref = _upload(client, be)
    for who, status in ((BRUNO, 200), (ANNA, 200), (DARIO, 403)):
        by_room, by_digest = _both(client, be, who, ref)
        assert by_room.status_code == by_digest.status_code == status, who
    by_room, by_digest = _both(client, be, BRUNO, ref)
    assert by_digest.content == PHOTO
    assert by_digest.headers["X-EM-Home-Room"] == "scavo"
    assert by_digest.headers["ETag"] == by_room.headers["ETag"]


def test_an_embargo_refuses_a_viewer_and_lets_an_editor_through(client, node, be):
    ref = _upload(client, be)
    _cite(node, ref, embargo="2099-01-01")
    for who, status in ((BRUNO, 403), (ELENA, 200), (DARIO, 403)):
        by_room, by_digest = _both(client, be, who, ref)
        assert by_room.status_code == by_digest.status_code == status, who
    _, by_digest = _both(client, be, ELENA, ref)
    assert by_digest.headers["X-EM-Embargo"] == "2099-01-01"


def test_a_licence_publishes_and_travels_in_the_header(client, node, be):
    ref = _upload(client, be)
    _cite(node, ref, licence="CC-BY-4.0")
    by_room, by_digest = _both(client, be, DARIO, ref)
    assert by_room.status_code == by_digest.status_code == 200
    assert by_digest.headers["X-EM-License"] == "CC-BY-4.0"


def test_head_and_range_as_the_room_route(client, node, be):
    ref = _upload(client, be)
    by_room, by_digest = _both(client, be, BRUNO, ref, method="HEAD")
    assert by_digest.status_code == 200 and by_digest.content == b""
    assert by_digest.headers["Content-Length"] == str(len(PHOTO))
    assert by_digest.headers["Accept-Ranges"] == "bytes"
    by_room, by_digest = _both(client, be, BRUNO, ref, headers={"Range": "bytes=10-19"})
    assert by_digest.status_code == 206 and by_digest.content == PHOTO[10:20]
    assert by_digest.headers["Content-Range"] == f"bytes 10-19/{len(PHOTO)}"
    _, tail = _both(client, be, BRUNO, ref, headers={"Range": "bytes=-5"})
    assert tail.status_code == 206 and tail.content == PHOTO[-5:]
    _, out = _both(client, be, BRUNO, ref, headers={"Range": "bytes=5000-"})
    assert out.status_code == 416 and out.headers["Content-Range"] == f"bytes */{len(PHOTO)}"
    _, changed = _both(client, be, BRUNO, ref,
                       headers={"Range": "bytes=0-1", "If-Range": '"other"'})
    assert changed.status_code == 200 and changed.content == PHOTO


def test_the_range_is_looked_at_after_the_gate(client, node, be):
    ref = _upload(client, be)
    _, by_digest = _both(client, be, DARIO, ref, headers={"Range": "bytes=0-9"})
    assert by_digest.status_code == 403


def test_no_token_unknown_and_malformed(client, node, be):
    ref = _upload(client, be)
    be(None)
    assert client.get(f"/v1/assets/{ref}").status_code == 401
    be(BRUNO)
    assert client.get(f"/v1/assets/sha256:{'0' * 64}", headers=AUTH).status_code == 404
    assert client.get("/v1/assets/not-a-digest", headers=AUTH).status_code == 400


def test_bytes_with_no_home_open_only_to_who_brought_them(client, node, be):
    """Before the register existed and cited by nobody: the room route lets the
    door's participants in, because the door is the only home anybody can name.
    Here no door is named — so only a licence, an author or the depositor."""
    ref = node["assets"].put(b"old bytes", "application/octet-stream")["ref"]
    by_room, by_digest = _both(client, be, BRUNO, ref)
    assert by_room.status_code == 200
    assert by_digest.status_code == 403
