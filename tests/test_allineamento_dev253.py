"""L'allineamento del server a s3Dgraphy 1.6.0.dev253 (E.D., 29 dic 2026, MICRO).

Le cose della nota della dev252 e della dev253 che riguardano il server, una
prova per ciascuna:

1. le contraddizioni nel tempo: `POST /v1/validate` porta `records`, e un file
   contraddittorio entra in una stanza, si apre e si lavora — con il verdetto
   calcolato una volta all'ingresso e detto a chi apre;
2. `layout.groups`: il server, dove riscrive un layout, non lo butta via;
3. l'RDF: il Turtle di `/v1/export-ttl` dice in testa con quale versione è
   stato scritto e da quale si legge bene; dopo il commento, le triple della
   libreria byte per byte;
4. i dati non dichiarati: nessuno chiama `remove_undeclared` nel server;
5. la stanza converte il documento quando lo apre (decisione di E.D. del 29
   dicembre, sera): una volta, per operazioni, dichiarato in `header.room_form`
   e in `host_info.room_form`, innocua su un documento già convertito;
6. la descrizione accanto a un valore («1400 — Data messa d'ufficio…») arriva
   da un capo all'altro di una stanza.
"""

from __future__ import annotations

import asyncio
import copy
import pathlib
import re

import pytest

pytest.importorskip("fastapi", reason="needs the [dev] extra")
pytest.importorskip("s3dgraphy", reason="s3dgraphy not importable")

from fastapi.testclient import TestClient  # noqa: E402
from s3dgraphy import api as em  # noqa: E402

from app import room_form  # noqa: E402
from app import ws as ws_module  # noqa: E402
from app.main import app  # noqa: E402
from app.rooms import RoomRegistry  # noqa: E402
from app.store import InMemoryRoomStore, InMemorySnapshotStore  # noqa: E402

_REPO = pathlib.Path(__file__).resolve().parent.parent

try:
    from s3dgraphy import data_to_nodes as D  # noqa: E402
except Exception:  # pragma: no cover — a pin before dev253
    D = None

dev253 = pytest.mark.skipif(D is None or not hasattr(D, "migrate"),
                            reason="s3Dgraphy senza data_to_nodes (dev253)")

client = TestClient(app)


def _container(nodes, edges=(), header=None):
    return {"header": {"format": "em.json", "version": "1.0", "schema_version": 2,
                       "active_graph": "g1", **(header or {})},
            "graphs": {"g1": {"graph_id": "g1", "name": "g1",
                              "nodes": copy.deepcopy(list(nodes)),
                              "edges": copy.deepcopy(list(edges))}}}


#: la forma VECCHIA: l'autore e la data di un documento dentro `data`
OLD = [{"id": "D.1", "name": "D.1 Rilievo", "node_type": "document",
        "description": "Rilievo", "data": {"author": "A. Maiuri", "date": "1931"}},
       {"id": "US.1", "name": "US1", "node_type": "US", "description": "muro"}]

#: un ciclo stratigrafico: dalla dev252 è un ERRORE di `api.validate`
CYCLE = [{"id": "US.1", "name": "US1", "node_type": "US"},
         {"id": "US.2", "name": "US2", "node_type": "US"}]
CYCLE_EDGES = [{"id": "e1", "source": "US.1", "target": "US.2", "edge_type": "is_after"},
               {"id": "e2", "source": "US.2", "target": "US.1", "edge_type": "is_after"}]


def _open(store, room_id="r1"):
    return asyncio.run(RoomRegistry(store, InMemoryRoomStore()).get(room_id))


def _read(room, gid="g1"):
    graph, _ = em.load_emjson({"header": room.document["header"],
                               "graph": room.document["graphs"][gid]})
    return graph


# ── 1 · le contraddizioni nel tempo ──────────────────────────────────────────

def test_validate_porta_records_e_un_ciclo_e_un_errore_ma_la_risposta_e_200():
    doc = {"header": {"format": "em.json", "version": "1.0"},
           "graph": {"graph_id": "g1", "name": "g1", "nodes": CYCLE, "edges": CYCLE_EDGES}}
    r = client.post("/v1/validate", json=doc)
    assert r.status_code == 200
    report = r.json()["report"]
    assert "records" in report, "la chiave nuova di api.validate (dev252) non arriva"
    codes = {x["code"] for x in report["records"]}
    assert "time.order_cycle" in codes
    assert report["ok"] is False


@dev253
def test_un_file_contraddittorio_entra_si_apre_si_lavora_e_il_verdetto_si_vede():
    store = InMemorySnapshotStore()
    store.put("r1", _container(CYCLE, CYCLE_EDGES))
    room = _open(store)
    verdict = room.document["header"][room_form.HEADER_KEY]["verdict"]
    assert verdict["ok"] is False
    assert verdict["library"].startswith("s3dgraphy ")
    assert [r["code"] for r in verdict["graphs"]["g1"]["records"]] == ["time.order_cycle"]
    # non blocca niente: un'operazione si applica come sempre
    out = room.apply({"op": "add_node", "id": "US.3", "ts": "2026-12-29T21:00:00Z",
                      "node": {"id": "US.3", "node_type": "US", "name": "US3"}}, "g1")
    assert out["applied"] is True
    # …ed è detto alla porta, in breve
    said = room_form.said(room.document)
    assert said["verdict"]["ok"] is False and said["verdict"]["time_records"] == 1
    assert said["verdict"]["graphs_not_ok"] == ["g1"]


@dev253
def test_il_verdetto_si_calcola_una_volta_e_non_a_ogni_apertura(monkeypatch):
    store = InMemorySnapshotStore()
    store.put("r1", _container(CYCLE, CYCLE_EDGES))
    writes = []
    real = store.put
    store.put = lambda rid, doc: (writes.append(rid), real(rid, doc))[1]
    first = _open(store)
    # il verdetto da solo non è un salvataggio: nessuna scrittura all'apertura
    assert writes == []
    at = first.document["header"][room_form.HEADER_KEY]["verdict"]["at"]
    # …va nello store col prossimo salvataggio della stanza
    real("r1", first.document)
    calls = []
    monkeypatch.setattr(room_form, "one_pass",
                        lambda *a, **k: calls.append(1) or {})
    again = _open(store)
    assert calls == [], "riaprire una stanza che ha già il verdetto lo ricalcolava"
    assert again.form is None
    assert again.document["header"][room_form.HEADER_KEY]["verdict"]["at"] == at


def test_una_stanza_vuota_non_scrive_niente_al_suo_posto():
    store = InMemorySnapshotStore()
    store.put("r1", _container([]))
    room = _open(store)
    assert room_form.HEADER_KEY not in room.document["header"]
    assert room.form is None


# ── 2 · i gruppi di layout ───────────────────────────────────────────────────

@pytest.mark.parametrize("whole", [False, True])
def test_riscrivere_le_posizioni_non_butta_via_layout_groups(whole):
    store = InMemorySnapshotStore()
    doc = _container(CYCLE)
    groups = [{"id": "LG.1", "name": "Muri", "members": ["US.1", "US.2"]}]
    doc["graphs"]["g1"]["layout"] = {"positions": {"US.1": {"x": 0, "y": 0, "w": 10, "h": 10}},
                                     "groups": copy.deepcopy(groups),
                                     "una_voce_che_non_conosco": {"k": 1}}
    store.put("r1", doc)
    room = _open(store)
    out = room.apply_layout("g1", "", {"US.2": {"x": 5, "y": 5, "w": 10, "h": 10}},
                            whole=whole)
    assert out["applied"] is True
    layout = room.document["graphs"]["g1"]["layout"]
    assert layout["groups"] == groups
    assert layout["una_voce_che_non_conosco"] == {"k": 1}


# ── 3 · il Turtle dice con quale versione è stato scritto ────────────────────

def _has(module: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(module) is not None


@pytest.mark.skipif(not _has("rdflib"), reason="rdflib not installed")
def test_il_turtle_dice_in_testa_chi_l_ha_scritto_e_da_quale_versione_si_legge():
    import s3dgraphy
    doc = {"header": {"format": "em.json", "version": "1.0"},
           "graph": {"graph_id": "g1", "name": "g1", "nodes": CYCLE[:1], "edges": []}}
    r = client.post("/v1/export-ttl", json=doc)
    assert r.status_code == 200
    head = r.text.split("@prefix", 1)[0]
    assert f"s3dgraphy {s3dgraphy.__version__}" in head
    assert "1.6.0.dev252 or later" in head
    assert all(line.startswith("#") for line in head.splitlines() if line)
    assert r.headers["x-s3dgraphy-version"] == s3dgraphy.__version__
    # dopo il commento, le triple sono quelle della libreria, byte per byte
    graph, _ = em.load_emjson(doc)
    assert r.text[len(head):] == em.project_ttl(graph)
    import rdflib
    assert len(rdflib.Graph().parse(data=r.text, format="turtle")) > 0


# ── 4 · i dati non dichiarati non si tolgono alla cieca ──────────────────────

def test_nessuno_nel_server_chiama_remove_undeclared():
    """44 chiavi «non dichiarate» sono dati veri — autori, date, licenze (nota
    della dev252). Misurato il 29 dic 2026: il server non la chiama in nessun
    punto. Questa prova impedisce di aggiungerla senza accorgersene: chi la
    vuole deve passare di qui, e dire perché."""
    hits = [f"{p.relative_to(_REPO)}:{n}"
            for p in sorted((_REPO / "app").rglob("*.py"))
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if re.search(r"remove_undeclared", line)]
    assert hits == []


# ── 5 · la stanza converte quando apre ───────────────────────────────────────

@dev253
def test_la_stanza_converte_il_documento_quando_lo_apre_e_lo_dice():
    store = InMemorySnapshotStore()
    store.put("r1", _container(OLD))
    room = _open(store)
    d1 = next(n for n in room.document["graphs"]["g1"]["nodes"] if n["id"] == "D.1")
    assert "author" not in (d1.get("data") or {}) and "date" not in (d1.get("data") or {})
    graph = _read(room)
    node = graph.find_node_by_id("D.1")
    assert D.author_name(graph, node) == "A. Maiuri"
    assert str(D.date_of(graph, node)) == "1931"
    # dichiarato: con quale libreria, quando, che cosa
    import s3dgraphy
    form = room.document["header"][room_form.HEADER_KEY]
    [conversion] = form["conversions"]
    assert conversion["what"] == "data_to_nodes"
    assert conversion["library"] == f"s3dgraphy {s3dgraphy.__version__}"
    assert conversion["at"] and conversion["refused"] == 0
    assert conversion["graphs"]["g1"]["keys"] == ["document.author", "document.date"]
    said = room_form.said(room.document)
    assert said["converted"] is True
    assert said["last_conversion"]["library"] == conversion["library"]
    # tenuto: lo store ha la forma nuova e la dichiarazione
    kept = store.get("r1")
    assert room_form.HEADER_KEY in kept["header"]
    assert not any("author" in (n.get("data") or {}) for n in kept["graphs"]["g1"]["nodes"])


@dev253
def test_la_conversione_viaggia_per_operazioni_e_il_replay_la_restituisce():
    """Un client che torna con la copia vecchia e un `since` riceve la
    conversione come il lavoro degli altri: le operazioni sono nel registro, e
    applicate a una copia vecchia la portano alla stessa forma."""
    store = InMemorySnapshotStore()
    store.put("r1", _container(OLD))
    room = _open(store)
    ops = room.replay_since("2000-01-01T00:00:00Z")
    assert ops and {o["op"] for o in ops} >= {"add_node", "add_edge", "update_field"}
    old_copy = _container(OLD)
    section = old_copy["graphs"]["g1"]
    for op in ops:
        op = {k: v for k, v in op.items() if k != "graph_id"}
        em.apply_op(section, op, study=old_copy)
    graph, _ = em.load_emjson({"header": old_copy["header"], "graph": section})
    node = graph.find_node_by_id("D.1")
    assert "author" not in (node.data or {})
    assert D.author_name(graph, node) == "A. Maiuri"


@dev253
def test_riaprire_non_riconverte_e_un_documento_gia_nuovo_non_cambia():
    store = InMemorySnapshotStore()
    store.put("r1", _container(OLD))
    _open(store)
    kept = copy.deepcopy(store.get("r1"))
    again = _open(store)
    assert again.form is None
    assert again.oplog == []
    assert store.get("r1") == kept
    assert len(kept["header"][room_form.HEADER_KEY]["conversions"]) == 1


@dev253
def test_un_documento_gia_in_forma_nuova_non_si_converte():
    store = InMemorySnapshotStore()
    store.put("r1", _container(
        [{"id": "D.1", "name": "D.1", "node_type": "document"},
         {"id": "AU.a", "name": "A. Maiuri", "node_type": "author", "data": {"name": "A. Maiuri"}}],
        [{"id": "D.1__has_author__AU.a", "source": "D.1", "target": "AU.a",
          "edge_type": "has_author"}]))
    room = _open(store)
    assert room.oplog == []
    form = room.document["header"][room_form.HEADER_KEY]
    assert "conversions" not in form and form["verdict"]["ok"] is True


@dev253
def test_una_pagina_vecchia_che_riscrive_data_si_riconverte_alla_prossima_apertura():
    """Il caso opposto, misurato: in un documento già convertito una pagina che
    scrive ancora `data.author` rimette la forma vecchia, e una pagina nuova non
    la vede. La prossima apertura della copia di lavoro la riporta nei nodi."""
    store = InMemorySnapshotStore()
    store.put("r1", _container(OLD))
    room = _open(store)
    room.apply({"op": "update_field", "node_id": "D.1", "field": "data.author",
                "value": "C. Verdi", "ts": "2099-01-01T00:00:00Z"}, "g1")
    store.put("r1", room.document)
    again = _open(store)
    assert again.form and again.form["converted"] is True
    graph = _read(again)
    names = {graph.find_node_by_id(e.edge_target).name for e in graph.edges
             if e.edge_source == "D.1" and e.edge_type == "has_author"}
    assert names == {"A. Maiuri", "C. Verdi"}
    assert len(again.document["header"][room_form.HEADER_KEY]["conversions"]) == 2


@dev253
def test_un_errore_della_passata_non_impedisce_di_aprire(monkeypatch):
    store = InMemorySnapshotStore()
    store.put("r1", _container(OLD))

    def boom(*_a, **_k):
        raise RuntimeError("la libreria non ce la fa")
    monkeypatch.setattr(room_form, "one_pass", boom)
    room = _open(store)
    assert "RuntimeError" in room.form["error"]
    assert any("author" in (n.get("data") or {}) for n in room.document["graphs"]["g1"]["nodes"])


@dev253
def test_host_info_dice_la_forma_della_stanza(monkeypatch):
    store = InMemorySnapshotStore()
    store.put("r1", _container(OLD))
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(store, InMemoryRoomStore()))
    with client.websocket_connect("/v1/rooms/r1/ws?token=t") as socket:
        host = socket.receive_json()
        assert host["type"] == "host_info"
        said = host["payload"]["room_form"]
        assert said["converted"] is True
        assert said["last_conversion"]["what"] == "data_to_nodes"
        assert said["verdict"]["ok"] is True
        snapshot = socket.receive_json()
        assert snapshot["type"] == "snapshot"
        assert room_form.HEADER_KEY in snapshot["payload"]["doc"]["header"]


# ── 6 · la descrizione accanto a un valore ───────────────────────────────────

@dev253
def test_la_descrizione_accanto_a_un_valore_arriva_da_un_capo_all_altro_della_stanza():
    """«1400 — Data messa d'ufficio… da ricontrollare» (s3Dgraphy dev253,
    MICRO-LOS1): prima si perdeva a ogni apertura. Entra in una stanza che lo
    converte (il documento ha anche una chiave vecchia), resta nella copia di
    lavoro, nello store, e nella lettura di chi riapre."""
    reason = "1400 — Data messa d'ufficio, da ricontrollare"
    nodes = copy.deepcopy(OLD) + [
        {"id": "P.1", "name": "absolute_time_start", "node_type": "property",
         "description": reason,
         "data": {"property_type": "absolute_time_start", "value": "1400"}}]
    edges = [{"id": "US.1__has_property__P.1", "source": "US.1", "target": "P.1",
              "edge_type": "has_property"}]
    store = InMemorySnapshotStore()
    store.put("r1", _container(nodes, edges))
    room = _open(store)
    assert room.form["converted"] is True
    p1 = next(n for n in store.get("r1")["graphs"]["g1"]["nodes"] if n["id"] == "P.1")
    assert p1["description"] == reason
    again = _open(store)
    prop = _read(again).find_node_by_id("P.1")
    assert prop.description == reason
    assert str(getattr(prop, "value", None) or (prop.data or {}).get("value")) == "1400"
