"""Che cosa diventa, nella stanza, il modello di una serie (MICRO del 26 dic
2026, regola di E.D. del 23 dic alle 20:15, con le quattro componenti del 24).

La metà del server, con il motore finto di `test_photogrammetry_endpoint.py`:

1. ODM nudo (modo `local`, quattro `arbitrary`) → il modello è un file del
   documento della campagna, legato alle US con `has_documentation`; nessun
   RM, nessuna epoca, nessuna trasformazione;
2. con i punti di controllo (modo `absolute`, collocato) → un RM: dal
   documento, dalle US e dall'epoca che copre la data degli scatti, o da una
   «Stato attuale» nuova;
3. la data d'acquisizione, in ordine di fiducia — campo, EXIF dei byte, data
   della serie — e il lavoro dice quale;
4. mesh, nuvola e camere sull'atto, raggiungibili dal documento;
5. senza `subject`, le US che la serie stessa nomina.
"""

from __future__ import annotations

import io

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


def _run(room, **body):
    answer = client.post("/v1/photogrammetry",
                         json={"room_id": room.room_id, "cluster": "acq.march",
                               **body})
    assert answer.status_code == 202, answer.text
    done = _await(answer.json()["job_id"])
    assert done["status"] == "done", done.get("error")
    return done


def _gcps():
    return {"crs": "EPSG:32633", "id": "gcp.site",
            "points": [{"id": f"gcp{n}", "world": [n, n * 2.0, 0.0],
                        "observations": [{"image": f"IMG_{n:04d}.JPG",
                                          "pixel": [10.0, 20.0]}]}
                       for n in range(3)]}


def _section(room):
    return room.document["graphs"]["main"]


def _edges(room):
    return {(e["source"], e["edge_type"], e["target"]) for e in _section(room)["edges"]}


def _by_id(room):
    return {n["id"]: n for n in _section(room)["nodes"]}


# ── 1 · non collocato: un documento, e niente di inventato ───────────────────

@nuova_forma
def test_odm_nudo_atterra_come_documento_della_campagna(engine, room):
    done = _run(room, subject="US12", mode="local")
    r = done["result"]
    assert r["landing"] == "document" and r["placed"] is False
    assert r["rm_id"] is None and r["epoch_id"] is None and r["transform_id"] is None
    nodes = _by_id(room)
    doc = nodes[r["document_id"]]
    assert doc["node_type"] == "document"
    assert doc["name"] == "March cluster"          # il nome della serie
    kinds = {n["node_type"] for n in nodes.values()}
    assert not kinds & {"representation_model", "EpochNode", "registration_transform"}
    edges = _edges(room)
    assert (r["document_id"], "has_linked_resource", r["model_id"]) in edges
    assert ("US12", "has_documentation", r["document_id"]) in edges
    # gli scatti sono file del documento, non sotto-documenti
    for n in range(4):
        assert (r["document_id"], "has_linked_resource", f"res.IMG_{n:04d}.JPG") in edges
    assert sum(1 for n in nodes.values() if n["node_type"] == "document") == 1


# ── 2 · collocato: un RM nella sua epoca ─────────────────────────────────────

@nuova_forma
def test_con_i_punti_di_controllo_il_modello_e_un_rm_dello_stato_attuale(engine, room):
    _by_id(room)["acq.march"].setdefault("data", {})["created_at"] = "2026-12-23T13:53:11Z"
    done = _run(room, subject="US12", mode="absolute", gcps=_gcps())
    r = done["result"]
    assert r["landing"] == "rm" and r["placed"] is True
    nodes = _by_id(room)
    assert nodes[r["rm_id"]]["node_type"] == "representation_model"
    epoch = nodes[r["epoch_id"]]
    assert epoch["node_type"] == "EpochNode" and epoch["name"] == "Stato attuale"
    edges = _edges(room)
    assert (r["document_id"], "has_representation_model", r["rm_id"]) in edges
    # L'US NON PUNTA PIÙ ALL'RM (s3Dgraphy dev248, MICRO-COL3, E.D. 27 dic 2026):
    # «build_photogrammetry_delta … no longer write unit -has_representation_model->
    # RM»; l'RM è di un'epoca e l'US è visibile in un modello, per la via del
    # documento. Fino alla dev247 questa prova chiedeva l'arco vecchio.
    assert ("US12", "has_representation_model", r["rm_id"]) not in edges
    assert ("US12", "has_documentation", r["document_id"]) in edges
    assert (r["epoch_id"], "has_representation_model", r["rm_id"]) in edges
    assert (r["rm_id"], "has_linked_resource", r["model_id"]) in edges
    assert (r["model_id"], "has_registration_transform", r["transform_id"]) in edges


@nuova_forma
def test_un_epoca_che_copre_la_data_si_usa_invece_di_farne_una(engine, room):
    _by_id(room)["acq.march"].setdefault("data", {})["created_at"] = "2026-12-23T13:53:11Z"
    _section(room)["nodes"].append({"id": "EP.oggi", "node_type": "EpochNode",
                                    "name": "Età contemporanea",
                                    "data": {"start_time": 1900, "end_time": 2100}})
    done = _run(room, subject="US12", mode="absolute", gcps=_gcps())
    assert done["result"]["epoch_id"] == "EP.oggi"
    assert not any(n.get("name") == "Stato attuale" for n in _section(room)["nodes"])


@nuova_forma
def test_collocato_ma_senza_nessuna_data_l_epoca_non_si_inventa(engine, room):
    done = _run(room, subject="US12", mode="absolute", gcps=_gcps())
    assert done["result"]["landing"] == "rm" and done["result"]["epoch_id"] is None
    assert any("no epoch" in w for w in done["result"]["warnings"])


# ── 3 · la data d'acquisizione, e da dove viene ──────────────────────────────

@nuova_forma
def test_senza_date_sulle_foto_vale_la_data_della_serie_e_il_lavoro_lo_dice(engine, room):
    _by_id(room)["acq.march"].setdefault("data", {})["created_at"] = "2026-12-23T13:53:11Z"
    done = _run(room, subject="US12", mode="local")
    r = done["result"]
    assert r["acquired_from"] == "series"
    assert r["acquired"] == {"start": "2026-12-23T13:53:11Z", "end": "2026-12-23T13:53:11Z"}
    # LA DATA DEL DOCUMENTO È UNA PROPRIETÀ (s3Dgraphy dev253, MICRO-PYA8:
    # «DocumentNode · date, year, absolute_time_start → has_property
    # absolute_time_start»), non più `data.absolute_time_start`
    nodes = _by_id(room)
    assert "absolute_time_start" not in (nodes[r["document_id"]].get("data") or {})
    dates = [nodes[t] for s, k, t in _edges(room)
             if s == r["document_id"] and k == "has_property"
             and (nodes[t].get("data") or {}).get("property_type") == "absolute_time_start"]
    assert [d["data"]["value"] for d in dates] == ["2026-12-23"]
    assert any("closed" in w for w in r["warnings"])


@nuova_forma
def test_l_istante_del_campo_vince_su_tutto(engine, room):
    section = _section(room)
    _by_id(room)["acq.march"].setdefault("data", {})["created_at"] = "2026-12-30T00:00:00Z"
    for n, at in enumerate(("2026-12-23T13:41:00+01:00", "2026-12-23T13:40:02+01:00",
                            "2026-12-23T13:51:40+01:00", "2026-12-23T13:45:00+01:00")):
        shot = f"shot.{n}"
        section["nodes"].append({"id": shot, "node_type": "dtc_acquisition",
                                 "name": "scatto", "data": {"taken_at": at}})
        section["edges"].append({"id": f"{shot}__out", "source": shot,
                                 "target": f"res.IMG_{n:04d}.JPG",
                                 "edge_type": "dtc_had_output"})
    done = _run(room, subject="US12", mode="local")
    r = done["result"]
    assert r["acquired_from"] == "field"
    assert r["acquired"] == {"start": "2026-12-23T13:40:02+01:00",
                             "end": "2026-12-23T13:51:40+01:00"}
    doc = _by_id(room)[r["document_id"]]
    assert doc["data"]["acquired"] == r["acquired"]


def test_l_exif_dei_byte_quando_il_campo_non_ha_scritto_niente():
    PIL = pytest.importorskip("PIL.Image", reason="Pillow is in the image, not in every venv")
    img = PIL.new("RGB", (4, 4))
    exif = img.getexif()
    ifd = exif.get_ifd(0x8769)
    ifd[36867] = "2026:12:23 13:40:02"
    ifd[36881] = "+01:00"
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", exif=exif)
    doc = {"graphs": {"g": {"nodes": [{"id": "r1", "node_type": "resource", "data": {}}],
                            "edges": []}}}
    acquired, source = pg.acquisition_date(doc, ["r1"], [("a.jpg", buffer.getvalue())], "")
    assert source == "exif"
    assert acquired == {"start": "2026-12-23T13:40:02+01:00",
                        "end": "2026-12-23T13:40:02+01:00"}


def test_una_data_exif_storta_e_nessuna_data():
    assert pg._exif_iso("0000:00:00 00:00:00") is None
    assert pg._exif_iso("2026:12:23 13:40:02") == "2026-12-23T13:40:02"
    assert pg._exif_iso("2026:12:23 13:40:02", "+01:00") == "2026-12-23T13:40:02+01:00"


# ── 4 · i prodotti sull'atto, e dal documento ────────────────────────────────

@nuova_forma
def test_la_nuvola_e_l_archivio_sono_sull_atto_e_si_trovano_dal_documento(engine, room):
    import s3dgraphy.api as em
    from s3dgraphy.importer.emjson_importer import parse_emjson

    done = _run(room, subject="US12", mode="local")
    r = done["result"]
    process = _by_id(room)[r["process_id"]]
    roles = sorted(p["role"] for p in process["data"]["products"])
    assert roles == ["archive", "point_cloud"]
    graph, _w = parse_emjson(room.document)
    assert sorted(p["role"] for p in em.model_products(graph, r["document_id"])) == roles


# ── 5 · le US della serie ────────────────────────────────────────────────────

@nuova_forma
def test_senza_subject_valgono_le_US_che_la_serie_nomina(engine, room):
    _by_id(room)["acq.march"].setdefault("data", {})["subjects"] = ["US12", "US42"]
    done = _run(room, mode="local")
    r = done["result"]
    assert r["subjects"] == ["US12"] and r["missing_subjects"] == ["US42"]
    assert ("US12", "has_documentation", r["document_id"]) in _edges(room)
    assert not any("US42" in (e["source"], e["target"]) for e in _section(room)["edges"])
