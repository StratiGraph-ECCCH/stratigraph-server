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

from tests.test_photogrammetry_endpoint import (  # noqa: E402,F401
    _await, client, engine, live_loop, room,
)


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

def test_in_modo_locale_ODM_dichiara_le_quattro_arbitrary(engine, room):
    done = _run(room, subject="US12", mode="local")
    by_id = {n["id"]: n for n in room.document["graphs"]["main"]["nodes"]}
    data = by_id[done["result"]["transform_id"]]["data"]
    for component in ("scale", "levelling", "orientation", "position"):
        assert data[f"{component}_origin"] == "arbitrary", component
    assert done["result"]["placement"] == {
        "scale": "arbitrary", "levelling": "arbitrary",
        "orientation": "arbitrary", "position": "arbitrary"}
    assert done["result"]["metric"] is False


def test_in_modo_assoluto_le_quattro_vengono_dai_punti(engine, room):
    done = _run(room, mode="absolute", gcps=_gcps())
    by_id = {n["id"]: n for n in room.document["graphs"]["main"]["nodes"]}
    data = by_id[done["result"]["transform_id"]]["data"]
    for component in ("scale", "levelling", "orientation", "position"):
        assert data[f"{component}_origin"] == "control", component
    assert set(done["result"]["placement"].values()) == {"control"}


def test_la_libreria_rilegge_le_origini_dal_grafo_della_stanza(engine, room):
    import s3dgraphy.api as em

    done = _run(room, subject="US12", mode="local")
    graph = _graph_of(room)
    origins = em.placement_origins_of(graph, done["result"]["transform_id"])
    assert origins == {"scale": "arbitrary", "levelling": "arbitrary",
                       "orientation": "arbitrary", "position": "arbitrary"}
    assert not em.is_placed(graph, done["result"]["model_id"])


# ── 2 · più US, un modello ───────────────────────────────────────────────────

def test_subject_come_lista_lega_il_modello_a_ciascuna_US(engine, room):
    section = room.document["graphs"]["main"]
    section["nodes"].append({"id": "US13", "node_type": "US", "name": "US 13"})
    done = _run(room, subject=["US12", "US13", "US12"], mode="local")
    model_id = done["result"]["model_id"]
    links = [(e["source"], e["target"]) for e in section["edges"]
             if e["edge_type"] == "has_linked_resource" and e["target"] == model_id]
    assert sorted(links) == [("US12", model_id), ("US13", model_id)]
    assert done["result"]["subjects"] == ["US12", "US13"]
    # UN modello solo
    models = [n for n in section["nodes"]
              if (n.get("data") or {}).get("resource_type") == "3d_model"]
    assert len(models) == 1


def test_una_stringa_resta_una_US(engine, room):
    done = _run(room, subject="US12", mode="local")
    assert done["result"]["subjects"] == ["US12"]


def test_una_US_che_non_c_e_e_404_prima_del_lavoro(engine, room):
    answer = client.post("/v1/photogrammetry",
                         json={"room_id": room.room_id, "cluster": "acq.march",
                               "subject": ["US12", "US999"], "mode": "local"})
    assert answer.status_code == 404
    assert "US999" in answer.json()["detail"]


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
