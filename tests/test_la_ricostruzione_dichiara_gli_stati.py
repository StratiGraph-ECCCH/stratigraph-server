"""La ricostruzione dichiara gli stati della collocazione (MICRO del 26 dic 2026).

Con s3Dgraphy 1.6.0.dev235 una collocazione ha quattro componenti — scala,
orizzontamento, orientamento, posizione — ognuna con la sua origine. Qui si
misura la metà del server:

1. in modo `local` ODM dichiara le quattro `arbitrary`, in `absolute` `control`,
   e `s3dgraphy.api.placement_origins_of` lo rilegge dal grafo della stanza;
2. `subject` accetta una lista di US: un modello, legato a ciascuna;
3. i marker (e il modo) verificati PRIMA del 202;
4. le viste della stanza non mostrano gli archi tolti.

Il motore è finto, come in `test_photogrammetry_endpoint.py`, da cui si
prendono la stanza e il trasporto.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="needs the [dev] extra")
pytest.importorskip("s3dgraphy", reason="s3dgraphy not importable")

from app import photogrammetry as pg  # noqa: E402
from tests.test_photogrammetry_endpoint import (  # noqa: E402,F401
    _await, client, engine, live_loop, room,
)

#: la forma nuova vuole s3Dgraphy dev237 (MICRO «il modello della serie»): con
#: una di prima — il pin resta dov'è finché la dev non è su PyPI — il server
#: scrive la forma vecchia, e queste prove non hanno niente da misurare
nuova_forma = pytest.mark.skipif(
    not pg.NEW_LANDING,
    reason="s3Dgraphy senza la biforcazione collocato/documento (dev237)")


def _graph_of(room):
    """Il documento della stanza come grafo di s3Dgraphy, per leggerlo con le
    letture della libreria e non con una seconda regola."""
    from s3dgraphy.importer.emjson_importer import parse_emjson
    graph, _warnings = parse_emjson(room.document)
    return graph


def _run(room, **body):
    answer = client.post("/v1/photogrammetry",
                         json={"room_id": room.room_id, "cluster": "acq.march",
                               **body})
    assert answer.status_code == 202, answer.text
    done = _await(answer.json()["job_id"])
    assert done["status"] == "done", done
    return done


def _gcps(seen: int = 3, crs="EPSG:32633"):
    return {"crs": crs, "id": "gcp.site",
            "points": [{"id": f"gcp{n}", "world": [n, n * 2.0, 0.0],
                        "observations": ([{"image": f"IMG_{n:04d}.JPG",
                                           "pixel": [10.0, 20.0]}]
                                         if n < seen else [])}
                       for n in range(3)]}


# ── 1 · le quattro componenti ────────────────────────────────────────────────

@nuova_forma
def test_in_modo_locale_ODM_dichiara_le_quattro_arbitrary(engine, room):
    """Il lavoro le dichiara. Il grafo, dal MICRO «il modello della serie» (23
    dic 2026), non scrive una trasformazione che non direbbe niente di vero:
    il modello non collocato è un file del documento della campagna."""
    done = _run(room, subject="US12", mode="local")
    assert done["result"]["transform_id"] is None
    assert not any(n["node_type"] == "registration_transform"
                   for n in room.document["graphs"]["main"]["nodes"])
    assert done["result"]["placement"] == {
        "scale": "arbitrary", "levelling": "arbitrary",
        "orientation": "arbitrary", "position": "arbitrary"}
    assert done["result"]["metric"] is False
    assert done["result"]["landing"] == "document"


def test_in_modo_assoluto_le_quattro_vengono_dai_punti(engine, room):
    done = _run(room, mode="absolute", gcps=_gcps())
    by_id = {n["id"]: n for n in room.document["graphs"]["main"]["nodes"]}
    data = by_id[done["result"]["transform_id"]]["data"]
    for component in ("scale", "levelling", "orientation", "position"):
        assert data[f"{component}_origin"] == "control", component
    assert set(done["result"]["placement"].values()) == {"control"}


@nuova_forma
def test_la_libreria_rilegge_le_origini_dal_grafo_della_stanza(engine, room):
    import s3dgraphy.api as em

    done = _run(room, subject="US12", mode="local")
    graph = _graph_of(room)
    assert not em.is_placed(graph, done["result"]["model_id"])
    assert not em.is_metric(graph, done["result"]["model_id"])
    placed = _run(room, mode="absolute", gcps=_gcps())
    graph = _graph_of(room)
    origins = em.placement_origins_of(graph, placed["result"]["transform_id"])
    assert set(origins.values()) == {"control"}
    assert em.is_placed(graph, placed["result"]["model_id"])


# ── 2 · più US, un modello ───────────────────────────────────────────────────

@nuova_forma
def test_subject_come_lista_lega_il_modello_a_ciascuna_US(engine, room):
    section = room.document["graphs"]["main"]
    section["nodes"].append({"id": "US13", "node_type": "US", "name": "US 13"})
    done = _run(room, subject=["US12", "US13", "US12"], mode="local")
    document_id = done["result"]["document_id"]
    links = [e["source"] for e in section["edges"]
             if e["edge_type"] == "has_documentation" and e["target"] == document_id]
    assert sorted(links) == ["US12", "US13"]
    assert done["result"]["subjects"] == ["US12", "US13"]
    # UN modello solo
    models = [n for n in section["nodes"]
              if (n.get("data") or {}).get("resource_type") == "3d_model"]
    assert len(models) == 1


def test_una_stringa_resta_una_US(engine, room):
    done = _run(room, subject="US12", mode="local")
    assert done["result"]["subjects"] == ["US12"]


@nuova_forma
def test_una_US_che_non_c_e_e_detta_negli_avvisi_e_non_ha_archi(engine, room):
    """IL MODELLO DELLA SERIE (23 dic 2026): fino al 24 era un 404, e la serie
    su una US non ancora creata non si ricostruiva. Ora il lavoro va avanti,
    non scrive l'arco verso il niente, e nomina l'unità mancante."""
    done = _run(room, subject=["US12", "US999"], mode="local")
    assert done["result"]["subjects"] == ["US12"]
    assert done["result"]["missing_subjects"] == ["US999"]
    assert any("US999" in w for w in done["result"]["warnings"])
    section = room.document["graphs"]["main"]
    assert not any("US999" in (e["source"], e["target"]) for e in section["edges"])


# ── 3 · i marker verificati prima del 202 ────────────────────────────────────

def test_marker_visti_su_meno_di_tre_foto_sono_400(engine, room):
    answer = client.post("/v1/photogrammetry",
                         json={"room_id": room.room_id, "cluster": "acq.march",
                               "mode": "absolute", "gcps": _gcps(seen=2)})
    assert answer.status_code == 400, answer.text
    assert "fewer than" in answer.json()["detail"]


def test_marker_senza_CRS_in_modo_assoluto_sono_400(engine, room):
    answer = client.post("/v1/photogrammetry",
                         json={"room_id": room.room_id, "cluster": "acq.march",
                               "mode": "absolute", "gcps": _gcps(crs=None)})
    assert answer.status_code == 400, answer.text
    assert "CRS" in answer.json()["detail"]


def test_marker_in_modo_locale_sono_400(engine, room):
    answer = client.post("/v1/photogrammetry",
                         json={"room_id": room.room_id, "cluster": "acq.march",
                               "mode": "local", "gcps": _gcps()})
    assert answer.status_code == 400, answer.text
    assert "absolute" in answer.json()["detail"]


def test_un_modo_sconosciuto_e_400(engine, room):
    answer = client.post("/v1/photogrammetry",
                         json={"room_id": room.room_id, "cluster": "acq.march",
                               "mode": "georeferenziato"})
    assert answer.status_code == 400, answer.text
    assert "unknown mode" in answer.json()["detail"]


# ── 4 · le viste non mostrano gli archi tolti ────────────────────────────────

def _tombstoned_document():
    gone = {"removed": {"ts": "2026-12-23T08:00:00Z", "by": "x", "lamport": 9,
                        "node": "n1"}}
    return {"graphs": {"main": {"nodes": [
        {"id": "US1", "node_type": "US", "name": "US 1"},
        {"id": "EP1", "node_type": "EpochNode", "name": "Età romana"},
        {"id": "US2", "node_type": "US", "name": "US 2",
         "data": {"removed": gone["removed"]}},
    ], "edges": [
        {"id": "e1", "source": "US1", "target": "EP1",
         "edge_type": "has_first_epoch", "attributes": gone},
    ]}}}


def test_le_viste_scartano_gli_archi_e_i_nodi_tolti():
    from s3dgraphy.crdt import is_removed

    from app import roomview

    document = _tombstoned_document()
    # la lapide la vede s3Dgraphy: il documento finto è nella sua forma
    assert is_removed(document["graphs"]["main"]["nodes"][2])
    assert roomview.edges(document) == []
    assert [n["id"] for n in roomview.nodes(document)] == ["US1", "EP1"]
    # …e chi le lapidi le vuole le chiede
    assert len(roomview.edges(document, include_removed=True)) == 1
    assert len(roomview.nodes(document, include_removed=True)) == 3
