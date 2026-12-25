"""Le stanze rotte si scoprono all'accensione (MICRO-DTC7, punto 1).

Appena il nodo è pronto, un giro in sottofondo legge il documento di ogni stanza
con la stessa lettura del cancello e apre i guasti di DTC6. Che cosa si difende:

* una stanza già rotta all'avvio ha il suo guasto PRIMA che qualcuno chieda un
  file, con la riga ERROR e la voce per l'operatore, e il file chiesto dopo non
  ne scrive una seconda;
* il giro non apre copie di lavoro, va una stanza alla volta, salta ciò che
  supera il limite di memoria, non chiude un guasto di una copia viva;
* l'avvio e `/v1/health` non lo aspettano; `/v1/health` dice a che punto è,
  senza nomi; `EM_ROOM_SWEEP=0` lo spegne;
* su Postgres, uno store che non legge la stanza apre il guasto d'origine
  `store`, e il giro dopo la riparazione lo chiude.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import room_sweep
from app import rooms as rooms_module
from app import ws as ws_module
from app.main import app
from app.store import DirectorySnapshotStore
from tests.test_asset_rights import ANNA, document
from tests.test_la_stanza_che_non_si_legge import (  # noqa: F401 — fixtures
    HEAD, _doc_pozzo, _errori, _node, client, quick_health, su_disco, whoever)


def _giro(registry, **kw):
    sweep = room_sweep.RoomSweep()
    kw.setdefault("pause", 0)
    kw.setdefault("delay", 0)
    said = asyncio.run(room_sweep.run(registry, sweep, **kw))
    return sweep, said


def test_la_stanza_rotta_si_scopre_prima_della_prima_domanda(
        client, su_disco, whoever, caplog, quick_health, monkeypatch):
    su_disco["rompi"]("pozzo")
    registry = su_disco["registry"]
    caplog.set_level(logging.INFO, logger="stratigraph.rooms")
    sweep, said = _giro(registry)
    monkeypatch.setattr(room_sweep, "SWEEP", sweep)
    # il guasto c'è senza che nessuno abbia chiesto niente
    assert registry.faults.is_open("pozzo")
    errori = _errori(caplog)
    assert len(errori) == 1 and "Pozzo romano" in errori[0].getMessage()
    assert said["state"] == "done" and said["rooms"] == 2
    assert (said["read"], said["unreadable"], said["skipped"], said["live"]) == (1, 1, 0, 0)
    # /v1/health: numeri, nessun nome
    salute = client.get("/v1/health").json()["room_reads"]
    assert salute["state"] == "degraded" and salute["unreadable"] == 1
    assert salute["sweep"]["state"] == "done" and salute["sweep"]["unreadable"] == 1
    assert "pozzo" not in json.dumps(salute).lower()
    # l'operatore ha la voce intera
    whoever(ANNA)
    [guasto] = client.get("/v1/admin/health", headers=HEAD).json()["room_faults"]["open"]
    assert guasto["room"] == "pozzo" and guasto["origin"] == "store"
    assert "backup" in guasto["what_to_do"]
    # e il primo file chiesto dopo non scrive una seconda riga
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 503
    assert len(_errori(caplog)) == 1


def test_il_giro_non_apre_copie_di_lavoro(su_disco):
    registry = su_disco["registry"]
    before = main_module.DIGEST_INDEX.stats()["rooms"]
    _giro(registry)
    assert registry.rooms() == [], "nessuna copia di lavoro"
    assert main_module.DIGEST_INDEX.stats()["rooms"] == before, "nessuna voce d'indice"
    assert registry.faults.count() == 0


def test_un_documento_che_il_cancello_rifiuta_apre_un_guasto_documento(
        su_disco, monkeypatch):
    real = rooms_module._gate_reads

    def gate(document):
        if "pozzo" in (document.get("graphs") or {}):
            raise ValueError("the gate will not read this document")
        return real(document)
    monkeypatch.setattr(rooms_module, "_gate_reads", gate)
    registry = su_disco["registry"]
    _sweep, said = _giro(registry)
    assert said["unreadable"] == 1
    [guasto] = registry.faults.open_faults()
    assert guasto["room"] == "pozzo" and guasto["origin"] == "document"


def test_il_limite_di_memoria_salta_senza_aprire_guasti(su_disco):
    registry = su_disco["registry"]
    su_disco["rompi"]("pozzo")
    # un limite più piccolo di ogni documento: nessuno si legge, nessun guasto
    _sweep, said = _giro(registry, max_mb=1e-6)
    assert said["skipped"] == 2 and said["read"] == 0 and said["unreadable"] == 0
    assert registry.faults.count() == 0, "saltata vuol dire: la legge il cancello"


def test_una_copia_viva_non_si_tocca_e_il_suo_guasto_non_si_chiude(su_disco):
    registry = su_disco["registry"]
    asyncio.run(registry.get("pozzo"))                 # qualcuno è dentro
    registry.faults.failed("pozzo", ValueError("la copia viva"), origin="document")
    _sweep, said = _giro(registry)
    assert said["live"] == 1 and said["read"] == 1
    assert registry.faults.is_open("pozzo"), "il giro non legge la copia viva"


def test_il_giro_dopo_la_riparazione_chiude_il_guasto(su_disco):
    registry = su_disco["registry"]
    su_disco["rompi"]("pozzo")
    _giro(registry)
    assert registry.faults.is_open("pozzo")
    su_disco["ripara"]("pozzo", _doc_pozzo(su_disco["altro"]))
    _giro(registry)
    assert not registry.faults.is_open("pozzo")
    assert [f["room"] for f in registry.faults.history()] == ["pozzo"]


def test_la_stanza_nel_cestino_non_si_legge(su_disco):
    registry = su_disco["registry"]
    su_disco["rompi"]("pozzo")
    descriptor = registry.descriptor("pozzo")
    descriptor.trashed_at = "2026-12-25T00:00:00Z"
    registry.declare(descriptor)
    _sweep, said = _giro(registry)
    assert said["skipped"] == 1 and registry.faults.count() == 0


# ── l'accensione non aspetta, /v1/health non aspetta, si spegne ───────────────

def test_l_accensione_e_la_salute_non_aspettano_il_giro(su_disco, monkeypatch):
    monkeypatch.setenv("EM_ROOM_SWEEP", "1")
    monkeypatch.setenv("EM_ROOM_SWEEP_DELAY", "0")
    monkeypatch.setenv("EM_ROOM_SWEEP_PAUSE", "0.5")      # piano davvero
    monkeypatch.setattr(main_module, "knock", lambda *_a, **_k: None)
    monkeypatch.setattr(room_sweep, "SWEEP", room_sweep.RoomSweep())
    su_disco["rompi"]("pozzo")
    t0 = time.perf_counter()
    with TestClient(app) as live:
        salute = live.get("/v1/health")
        assert time.perf_counter() - t0 < 5
        assert salute.status_code == 200
        assert salute.json()["room_reads"]["sweep"]["state"] in ("waiting", "running")
        deadline = time.time() + 10
        while time.time() < deadline:
            said = live.get("/v1/health").json()["room_reads"]["sweep"]
            if said["state"] == "done":
                break
            time.sleep(0.05)
        assert said["state"] == "done" and said["unreadable"] == 1
        assert said["started"] and said["finished"]
    assert su_disco["registry"].faults.is_open("pozzo")


def test_si_spegne_con_una_variabile(su_disco, monkeypatch):
    monkeypatch.setenv("EM_ROOM_SWEEP", "0")
    monkeypatch.setattr(main_module, "knock", lambda *_a, **_k: None)
    monkeypatch.setattr(room_sweep, "SWEEP", room_sweep.RoomSweep())
    su_disco["rompi"]("pozzo")
    with TestClient(app) as live:
        time.sleep(0.2)
        assert live.get("/v1/health").json()["room_reads"]["sweep"]["state"] == "off"
    assert su_disco["registry"].faults.count() == 0


# ── su Postgres ───────────────────────────────────────────────────────────────

def test_su_postgres_lo_store_che_non_legge_apre_il_guasto(documents_dsn, monkeypatch):
    from app.store import PostgresSnapshotStore

    store = PostgresSnapshotStore(documents_dsn)
    node = _node(monkeypatch, store)
    registry = node["registry"]
    suffix = uuid.uuid4().hex[:8]
    buona, rotta = f"buona-{suffix}", f"rotta-{suffix}"
    store.put(buona, document(buona, embargoed=node["embargoed"], plain=node["plain"]))
    store.put(rotta, _doc_pozzo(node["altro"]))
    store.put(rotta, {**_doc_pozzo(node["altro"]), "active_graph_id": "pozzo2"})
    real_get, rotto = store.get, {"si": True}

    def get(room_id):
        if room_id == rotta and rotto["si"]:
            raise ValueError("the current revision of this room will not read")
        return real_get(room_id)
    monkeypatch.setattr(store, "get", get)
    # solo le due stanze di questa prova: il database è di tutto il giro
    monkeypatch.setattr(room_sweep, "room_ids", lambda _r: [buona, rotta])
    _sweep, said = _giro(registry)
    assert (said["read"], said["unreadable"]) == (1, 1)
    [guasto] = registry.faults.open_faults()
    assert guasto["room"] == rotta and guasto["origin"] == "store"
    assert guasto["last_readable_revision"] == 0
    rotto["si"] = False
    _giro(registry)
    assert registry.faults.count() == 0
    assert registry.rooms() == []
