"""La verifica del deposito (MICRO-LF2, punto 5).

Un giro lento rilegge i byte di ogni file e ne ricalcola l'impronta; il guasto
va nel registro dei problemi (DTC8); si legge quando ogni file è stato
verificato l'ultima volta.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging

import pytest
from fastapi.testclient import TestClient

from app import asset_homes
from app import main as main_module
from app import problems
from app import store_check
from app.main import app


class Store:
    """Uno store che tiene byte per impronta — e che si può guastare."""

    def __init__(self):
        self.data = {}

    def add(self, blob):
        key = hashlib.sha256(blob).hexdigest()
        self.data[key] = blob
        return key

    def head(self, ref):
        blob = self.data.get(ref.split(":")[1])
        return None if blob is None else {"size": len(blob), "media_type": "x/y"}

    def read_range(self, ref, start, length):
        return self.data[ref.split(":")[1]][start:start + length]

    def refs(self):
        return [f"sha256:{k}" for k in self.data]


T0 = dt.datetime(2026, 12, 27, 10, 0, tzinfo=dt.timezone.utc)


@pytest.fixture()
def deposito():
    store = Store()
    good = store.add(b"buono" * 1000)
    bad = store.add(b"cattivo" * 1000)
    store.data[bad] = b"cattivo" * 999 + b"marcio!"       # stessi byte? no: guasti
    homes = asset_homes.InMemoryAssetHomes()
    return {"store": store, "homes": homes, "good": good, "bad": bad,
            "check": store_check.StoreCheck(store_check.MemoryRecords())}


def test_rilegge_e_trova_il_guasto(deposito, caplog):
    check = deposito["check"]
    with caplog.at_level(logging.ERROR, logger="stratigraph.store"):
        done = check.run_once(deposito["store"], deposito["homes"], now=T0,
                              sleep=lambda s: None)
    assert done["checked"] == 2 and done["ok"] == 1
    assert done["failed"] == [{"ref": f"sha256:{deposito['bad']}", "state": "changed"}]
    said = [r for r in caplog.records if r.name == "stratigraph.store"]
    assert said and said[0].problem_key == f"store-check|{deposito['bad']}"
    good = check.records.get(deposito["good"])
    assert good["ok"] is True and good["verified_at"] == "2026-12-27T10:00:00Z"


def test_il_guasto_va_nel_registro_dei_problemi(deposito, monkeypatch):
    seen = []
    monkeypatch.setattr(problems, "record_hook", seen.append)
    logger = logging.getLogger("stratigraph.store")
    logger.addHandler(problems.HANDLER)
    try:
        deposito["check"].run_once(deposito["store"], deposito["homes"], now=T0,
                                   sleep=lambda s: None)
    finally:
        logger.removeHandler(problems.HANDLER)
    errors = [e for e in seen if e["level"] == "ERROR"]
    assert len(errors) == 1 and deposito["bad"] in errors[0]["message"]
    assert errors[0]["detail"]["state"] == "changed"


def test_non_rilegge_prima_del_tempo_e_i_mai_verificati_vengono_prima(deposito):
    check = deposito["check"]
    check.run_once(deposito["store"], deposito["homes"], now=T0, sleep=lambda s: None)
    again = check.run_once(deposito["store"], deposito["homes"],
                           now=T0 + dt.timedelta(days=1), sleep=lambda s: None)
    # il guasto resta «dovuto» solo se la sua verifica è vecchia: il buono no
    assert again["checked"] == 0
    new = deposito["store"].add(b"nuovo")
    order = check.due(check.known(deposito["store"], deposito["homes"]),
                      now=T0 + dt.timedelta(days=40))
    assert order[0] == new


def test_lento_per_davvero(deposito):
    store = Store()
    big = store.add(b"x" * (3 * 1024 * 1024))
    slept = []
    check = store_check.StoreCheck(store_check.MemoryRecords())
    check.verify(store, big, mbps=1, sleep=slept.append, now=T0)
    # il finto sonno non fa passare il tempo: chiede ogni volta quanto manca
    # dall'inizio, e alla fine mancano circa tre secondi
    assert 2.9 < slept[-1] <= 3.0, "tre MiB a un MiB al secondo: circa tre secondi"


def test_un_file_sparito_si_dice_e_la_data_buona_resta(deposito):
    check = deposito["check"]
    check.run_once(deposito["store"], deposito["homes"], now=T0, sleep=lambda s: None)
    deposito["homes"].trash(f"sha256:{deposito['good']}", {"trashed_at": "x"})
    del deposito["store"].data[deposito["good"]]
    entry = check.verify(deposito["store"], deposito["good"],
                         now=T0 + dt.timedelta(days=31), sleep=lambda s: None)
    assert entry["ok"] is False and entry["state"] == "missing"
    assert entry["verified_at"] == "2026-12-27T10:00:00Z"
    assert entry["failed_since"] == "2027-01-27T10:00:00Z"


def test_la_pagina_dell_operatore(deposito, monkeypatch):
    monkeypatch.setattr(main_module, "ASSET_STORE", deposito["store"])
    monkeypatch.setattr(asset_homes, "ASSET_HOMES", deposito["homes"])
    monkeypatch.setattr(store_check, "CHECK", deposito["check"])
    client = TestClient(app)
    ran = client.post("/v1/admin/store-check/run?limit=10")
    assert ran.status_code == 200 and ran.json()["checked"] == 2
    said = client.get("/v1/admin/store-check").json()
    assert said["totals"] == {"known": 2, "verified": 1, "failed": 1, "never": 0}
    rows = {r["ref"]: r for r in said["files"]}
    assert rows[f"sha256:{deposito['good']}"]["verified_at"]
    assert rows[f"sha256:{deposito['bad']}"]["state"] == "changed"
    only = client.get("/v1/admin/store-check?failed_only=true").json()["files"]
    assert [r["ref"] for r in only] == [f"sha256:{deposito['bad']}"]


def test_le_verifiche_restano_in_un_file(tmp_path):
    rec = store_check.FileRecords(tmp_path / "v.json")
    rec.put("a" * 64, {"ok": True, "verified_at": "2026-12-27T10:00:00Z"})
    assert store_check.FileRecords(tmp_path / "v.json").get("a" * 64)["ok"] is True


def test_le_verifiche_restano_in_postgres(documents_dsn):
    from app import documents as docs
    pool = docs.open_pool(documents_dsn)
    try:
        rec = store_check.PostgresRecords(pool)
        rec.put("b" * 64, {"ok": False, "state": "changed"})
        rec.put("b" * 64, {"ok": True, "state": "ok"})
        assert rec.many(["b" * 64, "c" * 64]) == {"b" * 64: {"ok": True, "state": "ok"}}
    finally:
        pool.close()
