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
    # LA VERSIONE FISSA LA COPIA VIVA, e da quando la stanza dà il verdetto
    # all'apertura (allineamento alla dev253) la copia viva ha nell'intestazione
    # `room_form`, che va nello store solo col prossimo salvataggio: si
    # confronta con lei, non con lo store
    before = json.loads(json.dumps(ws_module.ROOMS.peek("scavo").document))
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


# ══════════════════════════════════════════════════════════════════════════
# punto 2 · i file protetti
# ══════════════════════════════════════════════════════════════════════════

def _drop_plain(stanza):
    """La stanza smette di citare il file libero: solo la versione fissata lo
    nomina ancora."""
    doc = json.loads(json.dumps(stanza["store"].get("scavo")))
    doc["graphs"]["scavo"]["nodes"] = [
        n for n in doc["graphs"]["scavo"]["nodes"] if n["id"] != "libero"]
    stanza["store"].put("scavo", doc)
    stanza["registry"].forget("scavo")


def test_una_versione_fissata_protegge_dal_ritiro_e_dice_quale(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    _drop_plain(stanza)
    be(ANNA)
    refused = client.delete(f"/v1/rooms/scavo/asset/{stanza['plain']}", headers=HEAD)
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert "Consegna di dicembre" in detail and pin["id"] in detail


def test_una_versione_fissata_protegge_dall_operatore_anche_in_blocco(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    _drop_plain(stanza)
    be(OPERA)
    for bulk in ("false", "true"):
        refused = client.delete(f"/v1/admin/assets/{stanza['plain']}?bulk={bulk}",
                                headers=HEAD)
        assert refused.status_code == 409
        assert "Consegna di dicembre" in refused.json()["detail"]
    be(DARIO)
    client.delete(f"/v1/rooms/scavo/versions/{pin['id']}", headers=HEAD)
    be(OPERA)
    trashed = client.delete(f"/v1/admin/assets/{stanza['plain']}", headers=HEAD)
    assert trashed.status_code == 200 and trashed.json()["in_trash"] is True


def test_il_cestino_non_vuota_un_file_protetto(client, stanza, be):
    import asyncio
    homes = asset_homes.ASSET_HOMES
    _drop_plain(stanza)
    homes.trash(stanza["plain"], {"trashed_at": "2026-01-01T00:00:00Z",
                                  "trashed_by": None, "size": 1})
    doc = {"graphs": {"g": {"nodes": [{"id": "r", "data": {
        "checksum": stanza["plain"]}}]}}, "active_graph_id": "g"}
    record, raw = pinned.make_record("scavo", doc, name="Vecchia", note="", by=None,
                                     at="2026-01-02T00:00:00Z", revision=None)
    pinned.pins().put(record, raw)
    done = asyncio.run(main_module.empty_due_trash())
    assert stanza["plain"] not in done["assets"]
    assert stanza["assets"].head(stanza["plain"]) is not None
    assert not homes.in_trash(stanza["plain"]), "protetto: torna fuori dal cestino"


def test_fissare_toglie_dal_cestino_i_file_citati(client, stanza, be):
    asset_homes.ASSET_HOMES.trash(stanza["plain"], {"trashed_at": pinned.now_iso()})
    be(CARLA)
    pin = _pin(client).json()
    assert pin["untrashed"] == [stanza["plain"]]
    assert not asset_homes.ASSET_HOMES.in_trash(stanza["plain"])


def test_un_file_protetto_non_e_orfano(client, stanza, be):
    homes = asset_homes.ASSET_HOMES
    _drop_plain(stanza)
    homes.release_room(stanza["plain"], "scavo",
                       orphan={"orphaned_at": "2026-12-01T00:00:00Z",
                               "origin_room": "vecchia"},
                       successor=None, by=None, at="2026-12-01T00:00:00Z")
    be(OPERA)
    listed = client.get("/v1/admin/assets/orphans", headers=HEAD).json()
    assert stanza["plain"] in [o["ref"] for o in listed]
    doc = {"graphs": {"g": {"nodes": [{"id": "r", "data": {
        "checksum": stanza["plain"]}}]}}, "active_graph_id": "g"}
    record, raw = pinned.make_record("scavo", doc, name="V", note="", by=None,
                                     at="2026-12-02T00:00:00Z", revision=None)
    pinned.pins().put(record, raw)
    listed = client.get("/v1/admin/assets/orphans", headers=HEAD).json()
    assert stanza["plain"] not in [o["ref"] for o in listed]


@pytest.fixture()
def storia(documents_dsn, monkeypatch):
    """Una stanza su Postgres: la revisione 0 cita il file libero, la 1 no."""
    import uuid
    from app.assets import InMemoryAssetStore
    from app.store import PostgresSnapshotStore

    # byte SUOI: il database di prova è uno per tutto il giro, e una stanza
    # d'altre prove che cita gli stessi byte li proteggerebbe
    room = f"storia-{uuid.uuid4().hex[:8]}"
    assets = InMemoryAssetStore()
    embargoed = assets.put(PIXELS + room.encode(), "image/png")["ref"]
    plain = assets.put(FREE + room.encode(), "text/plain")["ref"]
    monkeypatch.setattr(main_module, "ASSET_STORE", assets)
    monkeypatch.setattr(asset_homes, "ASSET_HOMES", asset_homes.InMemoryAssetHomes())
    store = PostgresSnapshotStore(documents_dsn)
    prima = document(room, embargoed=embargoed, plain=plain)
    store.put(room, prima)
    dopo = json.loads(json.dumps(prima))
    dopo["graphs"][room]["nodes"] = [n for n in dopo["graphs"][room]["nodes"]
                                     if n["id"] != "libero"]
    store.put(room, dopo)
    acls = InMemoryAclStore()
    acls.put(room, Acl(owner=ANNA).as_dict())
    registry = RoomRegistry(store, InMemoryRoomStore())
    registry.create(room, title="Storia")
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    old = pinned.set_pins(pinned.InMemoryPins())
    yield {"room": room, "plain": plain, "store": store}
    pinned.set_pins(old)


def test_una_revisione_recente_protegge_e_dice_fino_a_quando(client, storia, be):
    be(OPERA)
    refused = client.delete(f"/v1/admin/assets/{storia['plain']}", headers=HEAD)
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert f"revision 0 of room {storia['room']}" in detail and "until" in detail
    found = pinned.history_citations(storia["store"], [storia["plain"]])
    assert found[storia["plain"]][0]["revision"] == 0


def test_la_finestra_si_regola(client, storia, be, monkeypatch):
    monkeypatch.setenv("EM_REVISION_PROTECT_DAYS", "0")
    be(OPERA)
    trashed = client.delete(f"/v1/admin/assets/{storia['plain']}", headers=HEAD)
    assert trashed.status_code == 200 and trashed.json()["in_trash"] is True


def test_una_storia_che_non_si_legge_protegge(client, stanza, be, monkeypatch):
    _drop_plain(stanza)

    def broken(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(pinned, "history_citations", broken)
    be(OPERA)
    refused = client.delete(f"/v1/admin/assets/{stanza['plain']}", headers=HEAD)
    assert refused.status_code == 409 and "did not read" in refused.json()["detail"]


# ══════════════════════════════════════════════════════════════════════════
# punto 3 · l'embargo è quello di oggi
# ══════════════════════════════════════════════════════════════════════════

def _now_doc(stanza, **kw):
    doc = document("scavo", embargoed=stanza["embargoed"], plain=stanza["plain"], **kw)
    stanza["store"].put("scavo", doc)
    stanza["registry"].forget("scavo")
    return doc


def test_aprire_una_versione_passata_non_apre_un_file_chiuso(client, stanza, be):
    _now_doc(stanza, until="2020-01-01")                 # embargo finito, allora
    be(CARLA)
    pin = _pin(client, name="Senza embargo").json()
    _now_doc(stanza, until="2099-01-01")                 # oggi: chiuso
    be(BRUNO)
    assert client.get(f"/v1/rooms/scavo/versions/{pin['id']}/document",
                      headers=HEAD).status_code == 200
    refused = client.get(f"/v1/rooms/scavo/asset/{stanza['embargoed']}", headers=HEAD)
    assert refused.status_code == 403 and "2099-01-01" in refused.json()["detail"]


def test_ripristinare_non_apre_un_file_chiuso_oggi(client, stanza, be, monkeypatch, tmp_path):
    from app import room_repair
    monkeypatch.setattr(main_module, "REPAIR_BOOK",
                        room_repair.RepairBook(tmp_path / "book.json"))
    _now_doc(stanza, until="2020-01-01")
    be(CARLA)
    pin = _pin(client, name="Senza embargo").json()
    _now_doc(stanza, until="2099-01-01")
    be(ANNA)
    restored = client.post(f"/v1/rooms/scavo/versions/{pin['id']}/restore",
                           headers=HEAD, json={"confirm_room_id": "scavo"})
    assert restored.status_code == 200, restored.text
    kept = restored.json()["kept_closed"]
    assert [k["digest"] for k in kept] == [stanza["embargoed"]]
    assert "today" in kept[0]["why"] and "Senza embargo" in kept[0]["why"]
    be(BRUNO)
    assert client.get(f"/v1/rooms/scavo/asset/{stanza['embargoed']}",
                      headers=HEAD).status_code == 503
    be(CARLA)
    assert client.get(f"/v1/rooms/scavo/asset/{stanza['embargoed']}",
                      headers=HEAD).status_code == 503, "chiuso per tutti, finché una persona decide"
    be(ANNA)
    released = client.post("/v1/rooms/scavo/repair/release", headers=HEAD,
                           json={"confirm_room_id": "scavo"})
    assert released.status_code == 200
    assert stanza["embargoed"].split(":")[1] in released.json()["released"]


def test_un_embargo_che_resta_non_tiene_chiuso_niente_in_piu(client, stanza, be, monkeypatch, tmp_path):
    from app import room_repair
    monkeypatch.setattr(main_module, "REPAIR_BOOK",
                        room_repair.RepairBook(tmp_path / "book.json"))
    be(CARLA)
    pin = _pin(client).json()                            # embargo 2099 anche allora
    doc = _now_doc(stanza, until="2099-01-01")
    doc["graphs"]["scavo"]["nodes"][1]["name"] = "Nota cambiata"
    stanza["store"].put("scavo", doc)
    be(ANNA)
    restored = client.post(f"/v1/rooms/scavo/versions/{pin['id']}/restore",
                           headers=HEAD, json={"confirm_room_id": "scavo"})
    assert restored.status_code == 200 and restored.json()["kept_closed"] == []


def test_ripristinare_non_toglie_l_embargo_dello_studio(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    doc = json.loads(json.dumps(stanza["store"].get("scavo")))
    doc["header"]["embargo"] = "2099-06-30"
    stanza["store"].put("scavo", doc)
    stanza["registry"].forget("scavo")
    be(ANNA)
    refused = client.post(f"/v1/rooms/scavo/versions/{pin['id']}/restore",
                          headers=HEAD, json={"confirm_room_id": "scavo"})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "embargo_would_lift"
    assert stanza["store"].get("scavo")["header"]["embargo"] == "2099-06-30"


# ══════════════════════════════════════════════════════════════════════════
# punto 4 · prima di ripristinare
# ══════════════════════════════════════════════════════════════════════════

def test_prima_di_ripristinare_presenti_nel_cestino_e_mancanti(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    asset_homes.ASSET_HOMES.trash(stanza["plain"], {"trashed_at": "2026-12-20T00:00:00Z"})
    stanza["assets"].delete(stanza["embargoed"])
    be(BRUNO)
    said = client.get(f"/v1/rooms/scavo/versions/{pin['id']}/before-restore",
                      headers=HEAD)
    assert said.status_code == 200, said.text
    files = said.json()["files"]
    assert files["counts"] == {"present": 0, "in_trash": 1, "missing": 1, "unread": 0}
    assert files["in_trash"][0]["ref"] == stanza["plain"]
    assert files["in_trash"][0]["purge_after"]
    assert files["missing"][0]["ref"] == stanza["embargoed"]
    assert said.json()["may_restore"] is True


def test_il_ripristino_riprende_dal_cestino_e_lo_dice(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    asset_homes.ASSET_HOMES.trash(stanza["plain"], {"trashed_at": "2026-12-20T00:00:00Z"})
    be(ANNA)
    restored = client.post(f"/v1/rooms/scavo/versions/{pin['id']}/restore",
                           headers=HEAD, json={"confirm_room_id": "scavo"}).json()
    assert restored["files"]["counts"]["in_trash"] == 1
    assert not asset_homes.ASSET_HOMES.in_trash(stanza["plain"])


def test_prima_di_ripristinare_dice_che_cosa_resterebbe_chiuso(client, stanza, be):
    _now_doc(stanza, until="2020-01-01")
    be(CARLA)
    pin = _pin(client, name="Senza embargo").json()
    _now_doc(stanza, until="2099-01-01")
    said = client.get(f"/v1/rooms/scavo/versions/{pin['id']}/before-restore",
                      headers=HEAD).json()
    assert [k["digest"] for k in said["kept_closed"]] == [stanza["embargoed"]]


# ══════════════════════════════════════════════════════════════════════════
# punto 6 · «quali di questi hai?»
# ══════════════════════════════════════════════════════════════════════════

def test_quali_di_questi_hai_con_il_cancello_di_sempre(client, stanza, be, monkeypatch):
    from app import store_check
    check = store_check.StoreCheck(store_check.MemoryRecords())
    check.records.put(stanza["plain"].split(":")[1],
                      {"ok": True, "verified_at": "2026-12-27T09:00:00Z"})
    monkeypatch.setattr(store_check, "CHECK", check)
    nowhere = "sha256:" + "9" * 64
    asked = [stanza["embargoed"], stanza["plain"], nowhere, "non-un-digest"]
    be(BRUNO)                                         # viewer
    said = client.post("/v1/assets/held", headers=HEAD, json={"refs": asked})
    assert said.status_code == 200, said.text
    body = said.json()
    assert [r["ref"] for r in body["held"]] == [stanza["plain"]]
    assert body["held"][0]["verified_at"] == "2026-12-27T09:00:00Z"
    assert body["held"][0]["size"] == len(FREE)
    assert body["refused"] == [stanza["embargoed"]], "sotto embargo: come il 403 di HEAD"
    assert body["missing"] == [nowhere] and body["invalid"] == ["non-un-digest"]
    assert body["asked"] == 4
    # lo stesso cancello: HEAD file per file dice le stesse cose
    assert client.head(f"/v1/assets/{stanza['plain']}", headers=HEAD).status_code == 200
    assert client.head(f"/v1/assets/{stanza['embargoed']}", headers=HEAD).status_code == 403
    be(CARLA)                                         # editor: l'embargo è suo
    body = client.post("/v1/assets/held", headers=HEAD, json={"refs": asked}).json()
    assert sorted(r["ref"] for r in body["held"]) == sorted(
        [stanza["plain"], stanza["embargoed"]])
    be("0000-0001-0000-0007")                         # nessuno
    body = client.post("/v1/assets/held", headers=HEAD, json={"refs": asked}).json()
    assert body["held"] == [] and sorted(body["refused"]) == sorted(
        [stanza["plain"], stanza["embargoed"]])


def test_nel_cestino_non_e_un_luogo(client, stanza, be):
    asset_homes.ASSET_HOMES.trash(stanza["plain"], {"trashed_at": pinned.now_iso()})
    be(BRUNO)
    body = client.post("/v1/assets/held", headers=HEAD,
                       json={"refs": [stanza["plain"]]}).json()
    assert body["missing"] == [stanza["plain"]]


def test_troppe_impronte_in_una_domanda(client, stanza, be):
    be(BRUNO)
    many = [f"sha256:{i:064x}" for i in range(2001)]
    assert client.post("/v1/assets/held", headers=HEAD,
                       json={"refs": many}).status_code == 413


# ══════════════════════════════════════════════════════════════════════════
# punto 7 · lo scarico di una stanza o di una versione, con ripresa
# ══════════════════════════════════════════════════════════════════════════

def test_lo_scarico_della_stanza_dice_che_cosa_si_puo_prendere(client, stanza, be):
    be(BRUNO)
    said = client.get("/v1/rooms/scavo/download", headers=HEAD)
    assert said.status_code == 200, said.text
    body = said.json()
    assert body["format"] == "em-room-download/1" and body["version"] is None
    rows = {f["ref"]: f for f in body["files"]}
    assert rows[stanza["plain"]]["state"] == "open"
    assert rows[stanza["plain"]]["url"] == f"/v1/rooms/scavo/asset/{stanza['plain']}"
    assert rows[stanza["embargoed"]]["state"] == "withheld"
    assert "url" not in rows[stanza["embargoed"]]
    assert "Prospetto nord" in rows[stanza["embargoed"]]["names"]
    assert body["totals"]["open"] == 1 and body["totals"]["withheld"] == 1


def test_lo_scarico_di_una_versione_e_la_ripresa(client, stanza, be):
    be(CARLA)
    pin = _pin(client).json()
    body = client.get(f"/v1/rooms/scavo/versions/{pin['id']}/download",
                      headers=HEAD).json()
    assert body["version"]["id"] == pin["id"]
    assert body["document"]["url"].endswith(f"/versions/{pin['id']}/document")
    row = next(f for f in body["files"] if f["ref"] == stanza["embargoed"])
    assert row["state"] == "open", "un editor prende anche i file sotto embargo"
    # la ripresa: metà del file, poi il resto con Range
    whole = client.get(row["url"], headers=HEAD).content
    half = len(whole) // 2
    rest = client.get(row["url"], headers={**HEAD, "Range": f"bytes={half}-"})
    assert rest.status_code == 206 and whole[:half] + rest.content == whole


def test_room_export_di_lf1_porta_una_versione_in_una_cartella(client, stanza, be, tmp_path):
    room_export = pytest.importorskip("s3dgraphy.places.room_export")
    doc = json.loads(json.dumps(stanza["store"].get("scavo")))
    for node in doc["graphs"]["scavo"]["nodes"]:
        ref = (node.get("data") or {}).get("checksum")
        if ref:      # l'indirizzo che room_import lascia: il deposito della stanza
            node["data"]["url"] = f"http://testserver/v1/rooms/scavo/asset/{ref}"
    stanza["store"].put("scavo", doc)
    stanza["registry"].forget("scavo")
    be(CARLA)
    pin = _pin(client).json()
    answer = client.get(f"/v1/rooms/scavo/versions/{pin['id']}/document",
                        headers=HEAD).json()

    def download(hexd, dest):
        got = client.get(f"/v1/rooms/scavo/asset/sha256:{hexd}", headers=HEAD)
        assert got.status_code == 200
        with open(dest, "wb") as out:
            out.write(got.content)

    report = room_export.room_export("http://testserver", "scavo",
                                     str(tmp_path / "Scavo"), mode="standalone",
                                     document=answer, download=download)
    assert report["files"]["failed"] == 0, report
    assert report["files"]["downloaded"] + report["files"]["renamed"] == 1, report
    assert [w["sha256"] for w in report["withheld"]] == [stanza["embargoed"]], \
        "l'embargo di oggi: room_export lo tiene fuori anche per un editor"
