"""Il mezzo file sul nodo da campo (28 dic 2026, MICRO; decisioni di E.D.).

Il ricevente tiene i byte arrivati di un file sincronizzato a metà
(`sync-<hex>.part`). Che cosa si difende qui:

* **la finestra di fabbrica dipende dal tipo di nodo dichiarato**
  (`EM_NODE_KIND`): sette giorni sull'istituzionale e su un nodo che non
  dichiara il tipo (com'era), due sul campo e sul personale — un Pi con una
  scheda piccola non regge più mezzi file da gigabyte;
* **`EM_SYNC_PARTIAL_DAYS` vince su tutto**, quando c'è;
* **il ricevente pulisce da sé**, in sottofondo, senza che nessuno bussi alle
  porte della sincronizzazione — e il mezzo file che si sta scrivendo in quel
  momento non lo tocca;
* il giro si spegne con `EM_SYNC_PARTIAL_SWEEP=0`, e la porta continua a
  dire la finestra vera (`keeps_days`).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import main as main_module, transfer, uploads, delivery

HEX_A = hashlib.sha256(b"a").hexdigest()
HEX_B = hashlib.sha256(b"b").hexdigest()


def _env(**kv):
    return {k: v for k, v in kv.items() if v is not None}


# ── la finestra di fabbrica ──────────────────────────────────────────────────

@pytest.mark.parametrize("kind, days", [
    ("field", 2.0), ("personal", 2.0), ("institutional", 7.0), (None, 7.0), ("boh", 7.0)])
def test_la_finestra_di_fabbrica_viene_dal_tipo_di_nodo(kind, days):
    assert uploads.sync_partial_days(_env(EM_NODE_KIND=kind)) == days


def test_il_nome_vecchio_del_profilo_personale_vale_ancora():
    assert uploads.sync_partial_days({"EM_NODE_PROFILE": "personal"}) == 2.0


@pytest.mark.parametrize("kind", ["field", "personal", "institutional", None])
def test_la_variabile_scritta_vince_sul_tipo(kind):
    assert uploads.sync_partial_days(_env(EM_NODE_KIND=kind, EM_SYNC_PARTIAL_DAYS="10")) == 10.0
    assert uploads.sync_partial_days(_env(EM_NODE_KIND=kind, EM_SYNC_PARTIAL_DAYS="0.5")) == 0.5


@pytest.mark.parametrize("scritto", ["", "  ", "niente", "0", "-3"])
def test_una_variabile_vuota_o_sbagliata_lascia_la_finestra_del_tipo(scritto):
    assert uploads.sync_partial_days({"EM_NODE_KIND": "field",
                                      "EM_SYNC_PARTIAL_DAYS": scritto}) == 2.0
    assert uploads.sync_partial_days({"EM_NODE_KIND": "institutional",
                                      "EM_SYNC_PARTIAL_DAYS": scritto}) == 7.0


def _mezzo(partials, hex_digest, eta_giorni, n=100):
    partials.open(hex_digest, size=1000, media_type="application/octet-stream",
                  room_id="r", sender="s")
    part = partials.part(hex_digest)
    part.write_bytes(b"x" * n)
    quando = time.time() - eta_giorni * 86400
    os.utime(part, (quando, quando))
    return part


def test_tre_giorni_sono_troppi_sul_campo_e_pochi_al_centro(tmp_path, monkeypatch):
    partials = uploads.SyncPartials(tmp_path)
    monkeypatch.delenv("EM_SYNC_PARTIAL_DAYS", raising=False)
    part = _mezzo(partials, HEX_A, 3)
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    assert partials.sweep() == [] and part.exists()
    monkeypatch.setenv("EM_NODE_KIND", "field")
    assert partials.sweep() == [f"sha256:{HEX_A}"] and not part.exists()
    assert not (tmp_path / f"sync-{HEX_A}.json").exists(), "anche la dichiarazione va via"


def test_la_porta_dice_la_finestra_del_campo(tmp_path, monkeypatch):
    monkeypatch.setattr(uploads, "SYNC_PARTIALS", uploads.SyncPartials(tmp_path))
    monkeypatch.setattr(main_module, "ASSET_STORE",
                        __import__("app.assets", fromlist=["x"]).InMemoryAssetStore())
    for name in list(transfer.trusted()):
        transfer.distrust(name)
    transfer.trust("mittente", transfer.public_b64(), by="prova")
    monkeypatch.setenv("EM_NODE_KIND", "field")
    monkeypatch.delenv("EM_SYNC_PARTIAL_DAYS", raising=False)
    busta = transfer.sealed(delivery.BYTES_AT, "mittente", room="r",
                            ref=f"sha256:{HEX_A}", size=10,
                            media_type="application/octet-stream")
    r = TestClient(main_module.app).post("/v1/sync/bytes/offset", json=busta)
    assert r.status_code == 200, r.text
    assert r.json()["keeps_days"] == 2.0
    transfer.distrust("mittente")


# ── il giro in sottofondo ────────────────────────────────────────────────────

def test_il_giro_butta_il_mezzo_file_vecchio_senza_che_nessuno_bussi(tmp_path, monkeypatch):
    """Il giro vero (`_sync_partial_sweeper`), con le attese accorciate: nessuna
    richiesta arriva al nodo, e il mezzo file vecchio sparisce lo stesso; quello
    giovane resta."""
    partials = uploads.SyncPartials(tmp_path)
    monkeypatch.setattr(uploads, "SYNC_PARTIALS", partials)
    monkeypatch.setenv("EM_NODE_KIND", "field")
    monkeypatch.delenv("EM_SYNC_PARTIAL_DAYS", raising=False)
    vecchio = _mezzo(partials, HEX_A, 3)
    giovane = _mezzo(partials, HEX_B, 1)

    async def giro():
        task = asyncio.create_task(main_module._sync_partial_sweeper(first=0, every=0.05))
        try:
            for _ in range(100):
                if not vecchio.exists():
                    break
                await asyncio.sleep(0.02)
        finally:
            task.cancel()
    asyncio.run(giro())
    assert not vecchio.exists(), "più vecchio di due giorni sul campo: via, senza richieste"
    assert giovane.exists()


def test_il_giro_non_tocca_il_mezzo_file_che_si_sta_scrivendo(tmp_path, monkeypatch):
    partials = uploads.SyncPartials(tmp_path)
    monkeypatch.setattr(uploads, "SYNC_PARTIALS", partials)
    monkeypatch.setenv("EM_NODE_KIND", "field")
    monkeypatch.delenv("EM_SYNC_PARTIAL_DAYS", raising=False)
    scritto = _mezzo(partials, HEX_A, 30)
    libero = _mezzo(partials, HEX_B, 30)
    assert partials.claim(HEX_A)          # un pezzo lo sta scrivendo
    try:
        async def giro():
            task = asyncio.create_task(main_module._sync_partial_sweeper(first=0, every=0.02))
            try:
                for _ in range(100):
                    if not libero.exists():
                        break
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.1)  # qualche giro in più col pezzo ancora aperto
            finally:
                task.cancel()
        asyncio.run(giro())
        assert not libero.exists()
        assert scritto.exists(), "in scrittura: il giro non lo tocca, per quanto vecchio"
    finally:
        partials.release(HEX_A)
    # finito il pezzo (e la linea caduta di nuovo), il giro dopo lo prende
    assert uploads.sweep_round() == [f"sha256:{HEX_A}"]


def test_claim_e_giro_non_si_scavalcano(tmp_path, monkeypatch):
    """Il giro gira in un thread suo: fra «non è occupato» e «lo butto» un pezzo
    non può prendersi il mezzo file. Mille prove di corsa: ogni volta che il
    pezzo l'ha preso, il file c'è."""
    partials = uploads.SyncPartials(tmp_path)
    monkeypatch.setenv("EM_SYNC_PARTIAL_DAYS", "1")
    for _ in range(300):
        part = _mezzo(partials, HEX_A, 5)
        preso = threading.Event()

        def pezzo():
            if partials.claim(HEX_A):
                preso.set()
        t = threading.Thread(target=pezzo)
        t.start()
        partials.sweep()
        t.join()
        if preso.is_set():
            # chi ha il pezzo o ha trovato il file, o il file era già andato
            # PRIMA del claim: mai dopo
            esiste_ora = part.exists()
            partials.sweep()
            assert part.exists() == esiste_ora, "occupato: il giro non lo tocca"
            partials.release(HEX_A)
        partials.drop(HEX_A)


def test_il_giro_si_accende_all_avvio_e_si_spegne_con_la_sua_variabile(monkeypatch):
    partenze = []

    async def finto(first=None, every=None):
        partenze.append(True)
        await asyncio.sleep(3600)
    monkeypatch.setattr(main_module, "_sync_partial_sweeper", finto)
    monkeypatch.setenv("EM_SYNC_PARTIAL_SWEEP", "1")
    with TestClient(main_module.app):
        time.sleep(0.05)
    assert partenze == [True]
    monkeypatch.setenv("EM_SYNC_PARTIAL_SWEEP", "0")
    with TestClient(main_module.app):
        time.sleep(0.05)
    assert partenze == [True], "spento: nessun giro"


def test_il_primo_giro_non_e_in_mezzo_all_accensione():
    assert uploads.SYNC_PARTIAL_SWEEP_FIRST > 0
    assert uploads.SYNC_PARTIAL_SWEEP_EVERY <= 6 * 3600
