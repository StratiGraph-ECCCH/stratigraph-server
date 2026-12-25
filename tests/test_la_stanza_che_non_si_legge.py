"""La stanza che non si legge si fa sentire (MICRO-DTC6, E.D. 25 dic 2026).

**La prudenza resta**: con un documento illeggibile il nodo non serve i file che
non può sgomberare, perché non può escludere un embargo. **Ma chi gestisce il
nodo lo sa subito, con il nome della stanza da riparare.**

Che cosa si difende qui:

* il cancello non cambia: 503 e nessun byte, anche al proprietario, anche per un
  file di un'altra stanza;
* alla prima lettura fallita, UNA riga di log a livello errore, una voce in
  `/v1/health` (`degraded`, il numero, nessun nome) e in `/v1/admin/health` col
  nome, il titolo, da quando, l'errore, l'ultima revisione leggibile e che cosa
  fare — una volta per guasto, non a ogni file;
* quando la stanza torna leggibile l'avviso si chiude e resta nella storia;
* una revisione precedente che si legge si ripristina con un gesto
  dell'operatore, come revisione NUOVA: niente si cancella, niente parte da solo;
* chi chiede un file sente una frase comprensibile, senza il nome della stanza.
"""

from __future__ import annotations

import json
import logging
import uuid

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore
from app.main import app
from app.rooms import RoomRegistry
from app.store import DirectorySnapshotStore, InMemoryRoomStore
from tests.test_asset_rights import ANNA, BRUNO, CARLA, FREE, PIXELS, document

HEAD = {"Authorization": "Bearer t"}
ALTRO = b"un terzo file, del pozzo"


def _doc_pozzo(digest: str) -> dict:
    return {"header": {"format": "em.json", "version": "1.0",
                       "visibility": "restricted", "owner": ANNA},
            "graphs": {"pozzo": {"graph_id": "pozzo", "name": "pozzo",
                                 "nodes": [{"id": "r", "node_type": "resource",
                                            "name": "Sezione",
                                            "data": {"checksum": digest}}],
                                 "edges": []}},
            "active_graph_id": "pozzo"}


@pytest.fixture()
def whoever(monkeypatch):
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    # both names of the authenticator: a test elsewhere may have reloaded a
    # module, and then `ws.authenticator` and `main.authenticator` are two objects
    gates = {id(a): a for a in (ws_module.authenticator, main_module.authenticator)}
    for gate in gates.values():
        monkeypatch.setattr(gate, "settings", Enforcing())
    monkeypatch.setenv("EM_OPERATORS", ANNA)
    # the operator is ANNA by the allow-list alone: the node's register of
    # people is process-wide, and another test may have made somebody «super»
    from app import people as people_module
    monkeypatch.setattr(people_module, "registry_profile", lambda orcid: None)

    def be(orcid):
        for gate in gates.values():
            monkeypatch.setattr(gate, "verify",
                                lambda token: ({"orcid": orcid} if orcid else {}))
            monkeypatch.setattr(gate, "require_token",
                                lambda request: ({"orcid": orcid} if orcid else {}))
    return be


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def quick_health(monkeypatch):
    """`/v1/admin/health` without dialling the services around the node: here
    only its line on the rooms is measured."""
    monkeypatch.setattr(main_module, "node_health", lambda **_kw: {
        "verdict": "ok", "deadline_s": 0.1, "checks": [], "versions": {}})


def _letture(client) -> dict:
    """`room_reads` di `/v1/health`, senza la riga del giro all'accensione
    (MICRO-DTC7), che qui non parte."""
    said = dict(client.get("/v1/health").json()["room_reads"])
    said.pop("sweep", None)
    return said


def _node(monkeypatch, store, rooms_store=None):
    """A node over `store`: two rooms, `scavo` and `pozzo`, three files. A new
    registry is a node that has just started."""
    from app.assets import InMemoryAssetStore

    assets = InMemoryAssetStore()
    embargoed = assets.put(PIXELS, "image/png")["ref"]
    plain = assets.put(FREE, "text/plain")["ref"]
    altro = assets.put(ALTRO, "text/plain")["ref"]
    monkeypatch.setattr(main_module, "ASSET_STORE", assets)
    acls = InMemoryAclStore()
    for room in ("scavo", "pozzo"):
        acls.put(room, Acl(owner=ANNA, members={CARLA: "editor",
                                                BRUNO: "viewer"}).as_dict())
    registry = RoomRegistry(store, rooms_store or InMemoryRoomStore())
    registry.create("pozzo", title="Pozzo romano")
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    return {"embargoed": embargoed, "plain": plain, "altro": altro,
            "registry": registry}


@pytest.fixture()
def su_disco(tmp_path, monkeypatch):
    """The rooms as files on disk: breaking one is writing bytes that are not
    JSON in its place, as a disk or a hand can."""
    store = DirectorySnapshotStore(tmp_path / "docs")
    store.put("scavo", document("scavo", embargoed="", plain=""))
    node = _node(monkeypatch, store)
    store.put("scavo", document("scavo", embargoed=node["embargoed"], plain=node["plain"]))
    store.put("pozzo", _doc_pozzo(node["altro"]))
    node["store"] = store

    def rompi(room_id):
        store._path(room_id).write_bytes(b"{ questo non e' JSON")
        node["registry"].forget(room_id)

    def ripara(room_id, doc):
        store.put(room_id, doc)

    node["rompi"], node["ripara"] = rompi, ripara
    return node


def _errori(caplog):
    return [r for r in caplog.records
            if r.name == "stratigraph.rooms" and r.levelno >= logging.ERROR]


# ── 1 · il cancello non cambia ───────────────────────────────────────────────

def test_il_cancello_non_cambia_nessun_byte_neanche_al_proprietario(
        client, su_disco, whoever):
    whoever(ANNA)
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 200, "prima: si serve"
    su_disco["rompi"]("pozzo")
    for ref in (su_disco["plain"], su_disco["embargoed"], su_disco["altro"]):
        answer = client.get(f"/v1/rooms/scavo/asset/{ref}", headers=HEAD)
        assert answer.status_code == 503, "un embargo illeggibile non si ignora"
        assert answer.content not in (FREE, PIXELS, ALTRO)
    by_digest = client.get(f"/v1/assets/{su_disco['plain']}", headers=HEAD)
    assert by_digest.status_code == 503 and by_digest.content != FREE


# ── 2 · l'avviso, all'avvio e a nodo acceso ──────────────────────────────────

def test_una_stanza_rotta_all_avvio_si_dice_alla_prima_lettura(
        tmp_path, client, whoever, monkeypatch, caplog, quick_health):
    store = DirectorySnapshotStore(tmp_path / "docs")
    node = _node(monkeypatch, store)
    store.put("scavo", document("scavo", embargoed=node["embargoed"], plain=node["plain"]))
    store._path("pozzo").write_bytes(b"\x00\x01 rotto prima che il nodo partisse")
    # il nodo riparte: un registro nuovo sullo stesso disco
    registry = RoomRegistry(store, node["registry"].rooms_store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    assert registry.faults.count() == 0, "nessuno ha ancora letto"

    caplog.set_level(logging.WARNING, logger="stratigraph.rooms")
    whoever(BRUNO)
    for _ in range(5):                                  # cinque file, un guasto
        assert client.get(f"/v1/rooms/scavo/asset/{node['plain']}",
                          headers=HEAD).status_code == 503
    errori = _errori(caplog)
    assert len(errori) == 1, "una riga per guasto, non a ogni file"
    assert "pozzo" in errori[0].getMessage() and "Pozzo romano" in errori[0].getMessage()

    salute = _letture(client)
    assert salute == {"state": "degraded", "unreadable": 1, "held_files": 0}

    whoever(ANNA)
    report = client.get("/v1/admin/health", headers=HEAD).json()
    assert report["verdict"] == "degraded"
    [guasto] = report["room_faults"]["open"]
    assert guasto["room"] == "pozzo" and guasto["title"] == "Pozzo romano"
    assert guasto["since"] and guasto["failures"] >= 5
    assert guasto["error"].startswith(("JSONDecodeError", "UnicodeDecodeError", "ValueError"))
    assert "\n" not in guasto["error"], "l'errore in una frase"
    assert guasto["last_readable_revision"] is None, "una cartella non ha storia"
    assert "backup" in guasto["what_to_do"]


def test_una_stanza_che_si_rompe_a_nodo_acceso(client, su_disco, whoever, caplog,
                                                quick_health):
    whoever(ANNA)
    assert client.get(f"/v1/rooms/pozzo/asset/{su_disco['altro']}",
                      headers=HEAD).status_code == 200
    assert su_disco["registry"].faults.count() == 0
    caplog.set_level(logging.WARNING, logger="stratigraph.rooms")
    su_disco["rompi"]("pozzo")
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 503
    assert len(_errori(caplog)) == 1
    assert client.get("/v1/health").json()["room_reads"]["unreadable"] == 1
    open_ = client.get("/v1/admin/health", headers=HEAD).json()["room_faults"]["open"]
    assert [f["room"] for f in open_] == ["pozzo"]


def test_due_stanze_rotte_sono_due_guasti(client, su_disco, whoever, caplog,
                                          quick_health):
    caplog.set_level(logging.WARNING, logger="stratigraph.rooms")
    su_disco["rompi"]("pozzo")
    su_disco["rompi"]("scavo")
    whoever(ANNA)
    for _ in range(3):
        for ref in (su_disco["plain"], su_disco["altro"]):
            assert client.get(f"/v1/assets/{ref}", headers=HEAD).status_code == 503
    assert client.get("/v1/rooms/scavo/asset/" + su_disco["plain"],
                      headers=HEAD).status_code == 503
    assert sorted(r.getMessage().split("'")[1] for r in _errori(caplog)) == ["pozzo", "scavo"]
    assert _letture(client) == {
        "state": "degraded", "unreadable": 2, "held_files": 0}
    open_ = client.get("/v1/admin/health", headers=HEAD).json()["room_faults"]["open"]
    assert sorted(f["room"] for f in open_) == ["pozzo", "scavo"]


def test_il_guasto_che_rientra_si_chiude_e_resta_nella_storia(
        client, su_disco, whoever, caplog, quick_health):
    whoever(ANNA)
    su_disco["rompi"]("pozzo")
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 503
    caplog.set_level(logging.WARNING, logger="stratigraph.rooms")
    su_disco["ripara"]("pozzo", _doc_pozzo(su_disco["altro"]))
    served = client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}", headers=HEAD)
    assert served.status_code == 200 and served.content == FREE
    assert any("reads again" in r.getMessage() for r in caplog.records)
    assert _letture(client) == {"state": "ok", "unreadable": 0, "held_files": 0}
    report = client.get("/v1/admin/health", headers=HEAD).json()
    assert report["verdict"] == "ok"
    assert report["room_faults"]["open"] == []
    [storia] = report["room_faults"]["history"]
    assert storia["room"] == "pozzo" and storia["closed"] and storia["since"]
    # …e un guasto nuovo è un guasto nuovo: si riapre, e si dice di nuovo
    caplog.clear()
    su_disco["rompi"]("pozzo")
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 503
    assert len(_errori(caplog)) == 1


# ── 4 · le persone: una frase, nessun nome ───────────────────────────────────

def test_chi_non_e_operatore_non_sente_il_nome_della_stanza(client, su_disco,
                                                            whoever, quick_health):
    su_disco["rompi"]("pozzo")
    whoever(BRUNO)
    for path in (f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                 f"/v1/assets/{su_disco['plain']}",
                 f"/v1/rooms/pozzo/asset/{su_disco['altro']}"):
        answer = client.get(path, headers=HEAD)
        assert answer.status_code == 503
        detail = answer.json()["detail"]
        assert "repairing its data" in detail and "il file c'è" in detail
        assert "pozzo" not in detail.lower() and "Pozzo romano" not in detail
        assert answer.headers.get("Retry-After")
    salute = client.get("/v1/health")
    assert "pozzo" not in salute.text.lower()
    assert client.get("/v1/admin/health", headers=HEAD).status_code == 403, (
        client.get("/v1/admin/whoami", headers=HEAD).json())
    assert client.post("/v1/admin/rooms/pozzo/restore-revision", headers=HEAD,
                       json={"confirm_room_id": "pozzo"}).status_code == 403


def test_in_una_cartella_non_c_e_revisione_da_ripristinare(client, su_disco, whoever):
    su_disco["rompi"]("pozzo")
    whoever(ANNA)
    answer = client.post("/v1/admin/rooms/pozzo/restore-revision", headers=HEAD,
                         json={"confirm_room_id": "pozzo"})
    assert answer.status_code == 409 and "history" in answer.json()["detail"]


# ── 3 · riparare: una revisione precedente, con un gesto ─────────────────────

@pytest.fixture()
def in_postgres(documents_dsn, monkeypatch):
    """The rooms in Postgres `documents` (append-only). The current revision of
    `pozzo` is made unreadable by its digest: the store answers for the others."""
    from app.store import PostgresSnapshotStore

    store = PostgresSnapshotStore(documents_dsn)
    suffix = uuid.uuid4().hex[:8]
    store_rooms = {"scavo": f"scavo-{suffix}", "pozzo": f"pozzo-{suffix}"}
    node = _node(monkeypatch, store)
    # the room ids of this test are unique: the database is shared by the run
    registry = node["registry"]
    for nome, vero in store_rooms.items():
        if nome == "pozzo":
            registry.create(vero, title="Pozzo romano")
        acl = ws_module.ACL_STORE.get(nome)
        ws_module.ACL_STORE.put(vero, acl)
    scavo, pozzo = store_rooms["scavo"], store_rooms["pozzo"]
    doc_s = document(scavo, embargoed=node["embargoed"], plain=node["plain"])
    store.put(scavo, doc_s)
    buona = _doc_pozzo(node["altro"])
    store.put(pozzo, buona)                                     # revisione 0
    seconda = json.loads(json.dumps(buona))
    seconda["graphs"]["pozzo"]["nodes"][0]["name"] = "Sezione, ridisegnata"
    store.put(pozzo, seconda)                                   # revisione 1
    terza = json.loads(json.dumps(seconda))
    terza["graphs"]["pozzo"]["nodes"][0]["name"] = "Sezione, rotta"
    store.put(pozzo, terza)                                     # revisione 2: «rotta»
    rotta = store.raw_at(pozzo)[2]
    real_get = store.get

    def get(room_id):
        if room_id == pozzo and store.raw_at(pozzo)[2] == rotta:
            raise ValueError("the current revision of this room will not read")
        return real_get(room_id)
    monkeypatch.setattr(store, "get", get)
    node.update(store=store, scavo=scavo, pozzo=pozzo, rotta=rotta, buona=seconda)
    return node


def test_la_pagina_propone_la_revisione_che_si_legge_e_il_gesto_la_ripristina(
        client, in_postgres, whoever, quick_health):
    n = in_postgres
    pozzo = n["pozzo"]
    whoever(ANNA)
    assert client.get(f"/v1/rooms/{n['scavo']}/asset/{n['plain']}",
                      headers=HEAD).status_code == 503
    [guasto] = [f for f in client.get("/v1/admin/health", headers=HEAD).json()
                ["room_faults"]["open"] if f["room"] == pozzo]
    assert guasto["last_readable_revision"] == 1, "la più recente prima di quella rotta"
    assert "restore-revision" in guasto["what_to_do"]
    prima = [r["revision"] for r in n["store"].revisions(pozzo)]
    assert prima == [0, 1, 2]
    assert n["store"].raw_at(pozzo)[2] == n["rotta"], "niente parte da solo"

    # il gesto vuole il nome della stanza
    assert client.post(f"/v1/admin/rooms/{pozzo}/restore-revision", headers=HEAD,
                       json={}).status_code == 400
    answer = client.post(f"/v1/admin/rooms/{pozzo}/restore-revision", headers=HEAD,
                         json={"confirm_room_id": pozzo})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["restored_from"] == 1 and body["revision"] == 3 and body["reads"] is True

    dopo = n["store"].revisions(pozzo)
    assert [r["revision"] for r in dopo] == [0, 1, 2, 3], "niente si cancella"
    assert dopo[3]["sha256"] == dopo[1]["sha256"], "gli stessi byte, di nuovo"
    assert dopo[2]["sha256"] == n["rotta"], "la rotta resta, come prova"

    served = client.get(f"/v1/rooms/{n['scavo']}/asset/{n['plain']}", headers=HEAD)
    assert served.status_code == 200 and served.content == FREE
    report = client.get("/v1/admin/health", headers=HEAD).json()
    assert pozzo not in [f["room"] for f in report["room_faults"]["open"]]
    assert pozzo in [f["room"] for f in report["room_faults"]["history"]]


def test_una_revisione_che_non_c_e_e_un_404(client, in_postgres, whoever):
    whoever(ANNA)
    pozzo = in_postgres["pozzo"]
    assert client.post(f"/v1/admin/rooms/{pozzo}/restore-revision", headers=HEAD,
                       json={"confirm_room_id": pozzo, "revision": 99}).status_code == 404
