"""MICRO-DTC1, punto 8: i timbri che la porta di prima metteva nel bucket
entrano nell'indice, e i byte nel bucket restano."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib

from app import stamp_index
from app.asset_homes import InMemoryAssetHomes
from app.assets import InMemoryAssetStore
from app.corpus import InMemoryCorpusStore, ResidentCorpus

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / \
    "migra_timbri_nell_indice.py"


def _script():
    spec = importlib.util.spec_from_file_location("migra", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _old_node():
    """Un nodo come lo lasciava la porta di prima: il file, il timbro riscritto
    come oggetto del bucket, e il legame sul nodo risorsa."""
    store, homes = InMemoryAssetStore(), InMemoryAssetHomes()
    corpus = ResidentCorpus(InMemoryCorpusStore())
    obj = store.put(b"a photograph", "image/png")["ref"]
    stamp = {"stamp": 1, "self": {"resource_id": "r", "digest": obj}}
    body = json.dumps(stamp, sort_keys=True, separators=(",", ":")).encode()
    stamp_ref = store.put(body, "application/json")["ref"]
    homes.record(stamp_ref, "scavo", "anna")
    corpus.append("resource", {"checksum": obj, "residency": "resident"}, author="anna")
    corpus.append("resource", {"checksum": obj, "dtc_stamp": stamp_ref}, author="anna")
    return store, homes, corpus, obj, stamp_ref, body


def test_a_dry_run_says_and_writes_nothing():
    store, homes, corpus, obj, _ref, _body = _old_node()
    report = _script().migrate(corpus.read(), store, homes, apply=False)
    assert report["links"] == 1 and report["moved"] == 1
    assert stamp_index.rehydrate(obj) == []


def test_applied_the_stamp_is_in_the_index_and_still_in_the_bucket():
    store, homes, corpus, obj, stamp_ref, body = _old_node()
    migra = _script()
    report = migra.migrate(corpus.read(), store, homes, apply=True)
    assert report["moved"] == 1 and report["left_in_bucket"] == 1
    kept = stamp_index.rehydrate(obj)
    assert [e["raw"] for e in kept] == [body]
    assert kept[0]["stamp_sha256"] == hashlib.sha256(body).hexdigest() \
        == stamp_ref.split(":", 1)[1], "the old stamp_ref and the new one coincide"
    assert kept[0]["deposits"][0]["room"] == "scavo"
    assert kept[0]["deposits"][0]["via"] == "migration"
    assert store.get(stamp_ref) == body, "the bytes in the bucket stay"
    again = migra.migrate(corpus.read(), store, homes, apply=True)
    assert again["moved"] == 0 and again["already"] == 1


def test_a_link_whose_bytes_are_gone_is_named():
    store, homes, corpus, obj, stamp_ref, _body = _old_node()
    store._blobs.pop(stamp_ref)          # the bytes went missing from the bucket
    report = _script().migrate(corpus.read(), store, homes, apply=True)
    assert report["missing"] == [stamp_ref]
