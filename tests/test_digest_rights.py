"""`digest_rights`: the photograph of the digest index (MICRO-DTC3).

What these defend:

* the photograph is **what s3Dgraphy said**, per room and digest, with the
  room's revision — rewritten whole when the index rebuilds the room;
* **the verdict is not saved**: `embargo_active` is taken out before writing
  and decided again at the date of the question;
* a room deleted takes its photograph with it;
* the same tests on memory and on Postgres (the test database, never the live
  tables).
"""

from __future__ import annotations

import datetime

import pytest

from app import digest_rights as dr
from app.digest_index import DigestIndex

D1, D2 = "ab" * 32, "cd" * 32


@pytest.fixture(params=["memory", "postgres"])
def photo(request, monkeypatch):
    if request.param == "memory":
        made = dr.InMemoryDigestRights()
    else:
        pool = request.getfixturevalue("permissions_pg")
        made = dr.PostgresDigestRights(pool)
        with pool.connection() as conn:
            conn.execute("TRUNCATE digest_rights")
            conn.commit()
    monkeypatch.setattr(dr, "PHOTO", made)
    return made


def test_a_photograph_is_the_facts_with_the_revision(photo):
    photo.write("scavo", 3, "i1", {f"sha256:{D1}": {"license": "CC-BY-4.0",
                                                     "embargo": None,
                                                     "embargo_active": False}})
    photo.flush()
    rev, inst, rights = photo.room("scavo")
    assert (rev, inst) == (3, "i1")
    assert rights == {D1: {"license": "CC-BY-4.0", "embargo": None}}, \
        "the verdict is not written"
    assert photo.rooms_for(D1) == [("scavo", 3, {"license": "CC-BY-4.0", "embargo": None})]


def test_rewritten_whole_when_the_room_moves(photo):
    photo.write("scavo", 1, "i1", {D1: {"license": "a"}, D2: {"license": "b"}})
    photo.write("scavo", 2, "i1", {D2: {"license": "c"}})
    photo.flush()
    assert photo.room("scavo") == (2, "i1", {D2: {"license": "c"}})
    assert photo.rooms_for(D1) == []
    assert photo.count() == {"rooms": 1, "rows": 1}


def test_the_verdict_is_decided_at_the_date_of_the_question(photo):
    photo.write("scavo", 1, "i1", {D1: {"embargo": "2027-03-01", "embargo_active": True}})
    photo.flush()
    before = photo.rights_for(D1, today=datetime.date(2027, 2, 28))
    after = photo.rights_for(D1, today=datetime.date(2027, 3, 2))
    assert before == [("scavo", {"embargo": "2027-03-01", "embargo_active": True})]
    assert after == [("scavo", {"embargo": "2027-03-01", "embargo_active": False})]


def test_a_room_forgotten_takes_its_photograph(photo):
    photo.write("scavo", 1, "i1", {D1: {}})
    photo.write("altra", 1, "i2", {D1: {}})
    photo.forget("scavo")
    photo.flush()
    assert photo.room("scavo") is None
    assert [r for r, _v, _f in photo.rooms_for(D1)] == ["altra"]


class _Room:
    def __init__(self, document):
        self.document = document
        self.revision = 0
        self.instance = "w1"


def _doc(digest, embargo=None):
    data = {"checksum": f"sha256:{digest}"}
    node = {"id": "r", "node_type": "resource", "name": "r", "data": data}
    return {"graphs": {"g": {"nodes": [node], "edges": []}}}


def test_the_digest_index_writes_the_photograph_when_it_builds(photo):
    index = DigestIndex()
    room = _Room(_doc(D1))
    assert index.rooms_for(D1, [("scavo", room)]) == ["scavo"]
    photo.flush()
    rev, inst, rights = photo.room("scavo")
    assert (rev, inst) == (0, "w1") and D1 in rights
    room.document = _doc(D2)
    room.revision = 1
    index.rights("scavo", room, D2)
    photo.flush()
    assert photo.room("scavo")[0] == 1 and set(photo.room("scavo")[2]) == {D2}
    index.forget("scavo")
    photo.flush()
    assert photo.room("scavo") is None


def test_a_photograph_that_cannot_be_written_costs_nothing(monkeypatch):
    class Broken(dr.InMemoryDigestRights):
        def write(self, *a, **k):
            raise OSError("no database")
    monkeypatch.setattr(dr, "PHOTO", Broken())
    index = DigestIndex()
    assert index.rooms_for(D1, [("scavo", _Room(_doc(D1)))]) == ["scavo"]
