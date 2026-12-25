"""The derived index of the files: two archives, the same behaviour — MICRO-DTC2.

The same tests on memory and on Postgres (the test database `conftest` creates
and drops, never the live one): a source is replaced whole, patched digest by
digest, dropped; the pre-selection finds every term as the START of a word,
across the sources it is told the caller may read, and never narrower than
the exact match in Python; a rebuild from zero gives back the same rows.
"""

from __future__ import annotations

import pytest

from app import files_index as fx

A, B, C = "a" * 64, "b" * 64, "c" * 64


@pytest.fixture(params=["memory", "postgres"])
def archive(request, monkeypatch):
    if request.param == "memory":
        made = fx.InMemoryFilesIndex()
    else:
        dsn = request.getfixturevalue("documents_dsn")
        from app import documents as docs
        pool = docs.open_pool(dsn)
        made = fx.PostgresFilesIndex(pool)
        made.clear()
        request.addfinalizer(pool.close)
    monkeypatch.setattr(fx, "INDEX", made)
    return made


def test_replace_patch_drop(archive):
    archive.replace("room:scavo", "v1", {A: {"title": "Pòdere nord"},
                                         B: {"title": "Sezione"}})
    assert archive.version("room:scavo") == "v1"
    assert set(archive.candidates([], None)) == {A, B}
    archive.replace("room:scavo", "v2", {A: {"title": "Pòdere nord"}})
    assert set(archive.candidates([], None)) == {A}, "replaced whole"
    archive.patch("room:scavo", "v3", {C: {"title": "Nuovo"}, A: None})
    assert set(archive.candidates([], None)) == {C}
    assert archive.sources() == {"room:scavo": "v3"}
    archive.drop("room:scavo")
    assert archive.candidates([], None) == {} and archive.sources() == {}


def test_every_term_as_the_start_of_a_word_across_visible_sources(archive):
    archive.replace("room:scavo", "v", {A: {"title": "Pòdere nord",
                                            "units": [{"id": "u", "name": "US 101"}]}})
    archive.replace("room:altra", "v", {A: {"title": "Zebra"}, B: {"title": "Zebra"}})
    archive.replace(fx.REGISTER, "v", {A: {"description": "muro di cinta"}})
    found = archive.candidates(fx.terms_of("POD muro"), None)
    assert set(found) == {A} and set(found[A]) == {"room:scavo", "room:altra", fx.REGISTER}
    assert archive.candidates(fx.terms_of("odere"), None) == {}, "the START of a word"
    mine = {"room:scavo", fx.REGISTER}
    assert archive.candidates(fx.terms_of("zebra"), mine) == {}, \
        "words of a room the caller cannot read do not pre-select"
    assert set(archive.candidates(fx.terms_of("101 cinta"), mine)) == {A}


def test_nul_and_accents_survive(archive):
    archive.replace(fx.REGISTER, "v", {A: {"title": "caffè\x00latte"}})
    row = archive.rows_for([A])[A][fx.REGISTER]
    assert row["title"] == "caffèlatte"
    assert set(archive.candidates(["caffelatte"], None)) == {A}


def test_match_says_where_and_needs_every_term():
    seen = {"title": ["Pòdere nord"], "unit": ["US 101"], "software": ["Metashape"]}
    assert fx.match(["pod", "101"], seen)[:2] == (True, ["title", "unit"])
    assert fx.match(["pod", "zebra"], seen)[0] is False
    ok, matched, score = fx.match(["nord"], seen)
    assert ok and matched == ["title"] and score == fx.WEIGHTS["title"] * 2


def test_kinds():
    assert fx.kind_of("model/gltf-binary") == "model"
    assert fx.kind_of("", "tile.3tz") == "model"
    assert fx.kind_of("image/jpeg") == "photo"
    assert fx.kind_of("application/pdf") == "document"
    assert fx.kind_of("text/csv") == "data"
    assert fx.kind_of("application/octet-stream", "x.bin") == "other"


class _Room:
    def __init__(self, document, instance="i1", revision=0):
        self.document, self.instance, self.revision = document, instance, revision


class _Register:
    def __init__(self, document):
        self.document = document

    def read(self):
        return self.document


def _doc(title):
    return {"graphs": {"g": {"name": "Sito", "nodes": [
        {"id": "r", "node_type": "resource", "name": title,
         "data": {"checksum": f"sha256:{A}"}}], "edges": []}}}


def _sources(room, register=None):
    from app.asset_homes import InMemoryAssetHomes
    from app.stamp_index import InMemoryStampIndex
    stamps = InMemoryStampIndex()
    return dict(rooms={"scavo": (room, "Scavo")},
                register=register or _Register({"nodes": [], "edges": []}),
                stamp_digests=stamps.digests, stamps_of=stamps.stamps,
                stamp_store=stamps, homes=InMemoryAssetHomes(), titles={"scavo": "Scavo"})


def test_rewritten_when_the_revision_moves_and_rebuilt_from_zero(archive):
    room = _Room(_doc("Primo"))
    src = _sources(room)
    assert fx.refresh(**src)["rooms"] == 1
    assert fx.refresh(**src)["rooms"] == 0, "same revision: nothing rewritten"
    room.document, room.revision = _doc("Secondo"), 1
    assert fx.refresh(**src)["rooms"] == 1
    assert archive.rows_for([A])[A]["room:scavo"]["title"] == "Secondo"
    before = archive.rows_for([A])
    fx.rebuild(**src)
    assert archive.rows_for([A]) == before, "derived: from zero, the same rows"
    src["rooms"] = {}
    fx.refresh(**src)
    assert "room:scavo" not in archive.sources(), "a room gone: its rows go"


def test_a_register_write_is_heard(archive):
    from app.corpus import InMemoryCorpusStore, ResidentCorpus
    corpus = ResidentCorpus(InMemoryCorpusStore())
    src = _sources(_Room(_doc("x")), register=corpus)
    fx.refresh(**src)
    assert fx.REGISTER not in archive.candidates(fx.terms_of("anfora"), None).get(A, {})
    corpus.append("resource", {"checksum": f"sha256:{A}", "name": "Anfora"}, author=None)
    fx.refresh(**src)
    assert archive.rows_for([A])[A][fx.REGISTER]["title"] == "Anfora"
