"""Le versioni fissate di una stanza (MICRO-LF2, punto 1).

Fissare (nome obbligatorio, nota, chi e quando) è di chi può scrivere; si
elenca, si apre in sola lettura, si ripristina come revisione nuova; la elimina
solo chi gestisce la stanza o l'operatore. L'identità è quella di
`s3dgraphy.container.pin_version` (`content_digest`), e lo stesso contenuto
fissato due volte è la stessa versione.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import asset_homes
from app import main as main_module
from app import pinned
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore
from app.main import app
from app.rooms import RoomRegistry
from app.store import InMemoryRoomStore, InMemorySnapshotStore
from tests.test_asset_rights import ANNA, BRUNO, CARLA, FREE, PIXELS, document

HEAD = {"Authorization": "Bearer t"}
OPERA = "0000-0002-9079-593X"
DARIO = "0000-0001-2345-6789"      # admin della stanza


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def be(monkeypatch):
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

    def as_(orcid):
        for gate in gates.values():
            monkeypatch.setattr(gate, "verify", lambda token: {"orcid": orcid})
            monkeypatch.setattr(gate, "require_token",
                                lambda request: {"orcid": orcid})
    return as_


@pytest.fixture()
def stanza(monkeypatch):
    from app.assets import InMemoryAssetStore

    assets = InMemoryAssetStore()
    embargoed = assets.put(PIXELS, "image/png")["ref"]
    plain = assets.put(FREE, "text/plain")["ref"]
    monkeypatch.setattr(main_module, "ASSET_STORE", assets)
    monkeypatch.setattr(asset_homes, "ASSET_HOMES", asset_homes.InMemoryAssetHomes())
    store = InMemorySnapshotStore()
    store.put("scavo", document("scavo", embargoed=embargoed, plain=plain))
    acls = InMemoryAclStore()
    acls.put("scavo", Acl(owner=ANNA, members={CARLA: "editor", BRUNO: "viewer",
                                               DARIO: "admin"}).as_dict())
    registry = RoomRegistry(store, InMemoryRoomStore())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    old = pinned.set_pins(pinned.InMemoryPins())
    yield {"store": store, "registry": registry, "embargoed": embargoed,
           "plain": plain, "assets": assets}
    pinned.set_pins(old)


def _pin(client, name="Consegna di dicembre", note="per la relazione"):
    return client.post("/v1/rooms/scavo/versions", headers=HEAD,
                       json={"name": name, "note": note})


def test_un_editor_fissa_con_nome_nota_chi_e_quando(client, stanza, be):
    be(CARLA)
    said = _pin(client)
    assert said.status_code == 200, said.text
    body = said.json()
    assert body["name"] == "Consegna di dicembre" and body["note"] == "per la relazione"
    assert body["pinned_by"] == CARLA and body["pinned_at"].endswith("Z")
    assert body["already"] is False and body["files"] == 2
    from s3dgraphy.container import content_digest
    assert body["id"] == content_digest(stanza["store"].get("scavo")), \
        "l'identità è quella di pin_version: content_digest del documento"


def test_il_nome_e_obbligatorio(client, stanza, be):
    be(CARLA)
    said = _pin(client, name="   ")
    assert said.status_code == 422 and "name" in said.json()["detail"]


def test_un_viewer_non_fissa(client, stanza, be):
    be(BRUNO)
    assert _pin(client).status_code == 403
    be(OPERA[:-1] + "0")                         # nessuno
    assert _pin(client).status_code in (401, 403)


def test_lo_stesso_contenuto_e_la_stessa_versione(client, stanza, be):
    be(CARLA)
    first = _pin(client).json()
    again = _pin(client, name="Un altro nome").json()
    assert again["id"] == first["id"] and again["already"] is True
    assert again["name"] == "Consegna di dicembre"
    be(BRUNO)
    listed = client.get("/v1/rooms/scavo/versions", headers=HEAD).json()
    assert [v["id"] for v in listed["versions"]] == [first["id"]]
    assert listed["protect_days"] == 90


def test_si_apre_in_sola_lettura_con_i_suoi_byte(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    before = json.loads(json.dumps(stanza["store"].get("scavo")))
    be(BRUNO)
    opened = client.get(f"/v1/rooms/scavo/versions/{pin['id']}/document", headers=HEAD)
    assert opened.status_code == 200
    body = opened.json()
    assert body["read_only"] is True and body["version"]["id"] == pin["id"]
    assert body["doc"] == before
    one = client.get(f"/v1/rooms/scavo/versions/{pin['id']}", headers=HEAD).json()
    assert sorted(one["digests"]) == sorted([stanza["embargoed"], stanza["plain"]])


def test_la_elimina_solo_chi_gestisce(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    assert client.delete(f"/v1/rooms/scavo/versions/{pin['id']}",
                         headers=HEAD).status_code == 403
    be(DARIO)
    gone = client.delete(f"/v1/rooms/scavo/versions/{pin['id']}", headers=HEAD)
    assert gone.status_code == 200 and gone.json()["deleted"] is True
    assert client.get(f"/v1/rooms/scavo/versions/{pin['id']}",
                      headers=HEAD).status_code == 404


def test_l_operatore_elimina_anche_senza_ruolo(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    be(OPERA)
    assert client.delete(f"/v1/rooms/scavo/versions/{pin['id']}",
                         headers=HEAD).status_code == 200


def test_si_ripristina_come_revisione_nuova(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    changed = json.loads(json.dumps(stanza["store"].get("scavo")))
    changed["graphs"]["scavo"]["nodes"][1]["name"] = "Nota riscritta"
    stanza["store"].put("scavo", changed)
    stanza["registry"].forget("scavo")
    restored = client.post(f"/v1/rooms/scavo/versions/{pin['id']}/restore",
                           headers=HEAD, json={"confirm_room_id": "scavo"})
    assert restored.status_code == 403, "un editor fissa, non ripristina"
    be(ANNA)
    refused = client.post(f"/v1/rooms/scavo/versions/{pin['id']}/restore",
                          headers=HEAD, json={})
    assert refused.status_code == 400 and "confirm_room_id" in refused.json()["detail"]
    restored = client.post(f"/v1/rooms/scavo/versions/{pin['id']}/restore",
                           headers=HEAD, json={"confirm_room_id": "scavo"})
    assert restored.status_code == 200, restored.text
    names = [n["name"] for n in stanza["store"].get("scavo")["graphs"]["scavo"]["nodes"]]
    assert "Nota" in names and "Nota riscritta" not in names


def test_una_stanza_mai_creata_non_ha_versioni(client, stanza, be):
    be(CARLA)
    said = client.post("/v1/rooms/nessuna/versions", headers=HEAD, json={"name": "x"})
    assert said.status_code == 404


def test_la_cartella_tiene_le_versioni(tmp_path):
    store = pinned.DirectoryPins(tmp_path / "pins")
    doc = {"graphs": {"g": {"nodes": [{"id": "r", "data": {
        "checksum": "sha256:" + "c" * 64}}]}}, "active_graph_id": "g"}
    record, raw = pinned.make_record("scavo", doc, name="A", note="", by=None,
                                     at="2026-12-27T00:00:00Z", revision=None)
    assert store.put(record, raw)[1] is True
    assert store.put(record, raw)[1] is False
    again = pinned.DirectoryPins(tmp_path / "pins")
    assert again.get("scavo", record["id"])["name"] == "A"
    assert again.raw("scavo", record["id"]) == raw
    assert list(again.citing(["sha256:" + "c" * 64])) == ["sha256:" + "c" * 64]
    assert again.forget_room("scavo") == 1 and again.list("scavo") == []


def test_postgres_tiene_le_versioni(documents_dsn):
    from app import documents as docs
    pool = docs.open_pool(documents_dsn)
    try:
        store = pinned.PostgresPins(pool)
        doc = {"graphs": {"g": {"nodes": [{"id": "r", "data": {
            "checksum": "sha256:" + "d" * 64}}]}}, "active_graph_id": "g"}
        room = "pg-" + pinned.now_iso().replace(":", "")
        record, raw = pinned.make_record(room, doc, name="B", note="n", by=ANNA,
                                         at="2026-12-27T00:00:00Z", revision=3)
        assert store.put(record, raw)[1] is True
        assert store.put(record, raw)[1] is False
        assert store.get(room, record["id"])["revision"] == 3
        assert store.raw(room, record["id"]) == raw
        found = store.citing(["sha256:" + "d" * 64])
        assert any(p["room"] == room for p in found["sha256:" + "d" * 64])
        assert store.delete(room, record["id"]) is True
        assert store.list(room) == []
    finally:
        pool.close()
