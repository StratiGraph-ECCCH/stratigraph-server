"""The stamp index (`app/stamp_index.py`): the same tests on its three archives.

What these defend (MICRO-DTC1, E.D. 25 Dec 2026):

* **byte for byte**: stamps with different spacing, key order, accents and line
  ends go in and come out identical — the `jsonb` is never what comes back;
* **two that contradict each other both stay**, and the index says they
  disagree (`dtcstamp.compare_stamps`) without choosing;
* **the same stamp from the same person through the same room adds nothing**;
  from another person, or another room, it is a second deposit of one stamp;
* **a stamp of a set** (`digest_covers: members`) is found from its members;
* the history of a resource's words is kept.

Postgres runs on a database of its own (`documents_dsn` in `conftest.py`),
created and dropped by the run — never the live tables.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from app import stamp_index as si

D = "ab" * 32
REF = f"sha256:{D}"

#: The same facts four times, written four ways. Accents, CRLF, tabs, key order.
SPELLINGS = [
    ('{"stamp": 1, "self": {"resource_id": "r", "digest": "%s", "label": "Pòdere"},'
     ' "how": {"dtc_kind": "photo"}}\n' % REF).encode("utf-8"),
    ('{\r\n\t"self":{"label":"Pòdere","digest":"%s","resource_id":"r"},\r\n'
     '\t"how":{"dtc_kind":"photo"},"stamp":1}' % REF).encode("utf-8"),
    ('{"stamp":1,"self":{"resource_id":"r","digest":"%s","label":"P\\u00f2dere"},'
     '"how":{"dtc_kind":"photo"}}' % REF).encode("utf-8"),
    ('{ "stamp" : 1 ,\n  "self" : { "digest" : "%s" , "resource_id" : "r" ,'
     ' "description" : "scavo è\\nnord" } ,\n  "how" : { "dtc_kind" : "photo" } }  \n'
     % REF).encode("utf-8"),
]

CONTRA = ('{"stamp":1,"self":{"resource_id":"r","digest":"%s"},'
          '"how":{"dtc_kind":"download"}}' % REF).encode("utf-8")

M1, M2 = "11" * 32, "22" * 32
SET_DIGEST = "cd" * 32
FOLDER = json.dumps({
    "stamp": 1,
    "self": {"resource_id": "set", "digest": f"sha256:{SET_DIGEST}",
             "digest_covers": "members", "packaging": "file_set",
             "members": [{"role": "entry_point", "path": "m.obj",
                          "digest": f"sha256:{M1}"},
                         {"role": "member", "path": "m.mtl",
                          "digest": f"sha256:{M2}"}]},
}, indent=2, ensure_ascii=False).encode("utf-8")


@pytest.fixture(params=["memory", "directory", "postgres"])
def index(request, tmp_path, monkeypatch):
    if request.param == "memory":
        made = si.InMemoryStampIndex()
    elif request.param == "directory":
        made = si.DirectoryStampIndex(tmp_path / "stamps")
    else:
        dsn = request.getfixturevalue("documents_dsn")
        from app import documents as docs
        pool = docs.open_pool(dsn)
        made = si.PostgresStampIndex(pool)
        with pool.connection() as conn:      # a clean slate in the test database
            conn.execute("TRUNCATE dtc_stamp_deposit, dtc_stamp, dtc_description")
            conn.commit()
        request.addfinalizer(pool.close)
    monkeypatch.setattr(si, "INDEX", made)
    return made


def test_the_bytes_come_back_as_they_went_in(index):
    for n, raw in enumerate(SPELLINGS):
        got = si.dissolve(raw, room="scavo", who=f"p{n}", via="upload",
                          at=f"2026-12-25T10:0{n}:00Z")
        assert got["stamp_sha256"] == hashlib.sha256(raw).hexdigest()
        assert got["created"] and got["deposited"]
    back = si.rehydrate(REF)
    assert [e["raw"] for e in back] == SPELLINGS, "oldest deposit first, bytes as they came"
    # counterexample: what a jsonb or a json.dumps would give is NOT what came in
    for raw in SPELLINGS:
        redone = json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"))
        assert redone.encode("utf-8") != raw


def test_four_spellings_of_one_fact_agree(index):
    for raw in SPELLINGS:
        si.dissolve(raw, room="scavo", who="anna", via="upload")
    agree, found = si.agreement(si.rehydrate(D))
    assert agree is True and found == []


def test_two_that_contradict_each_other_both_stay(index):
    si.dissolve(SPELLINGS[0], room="scavo", who="anna", via="upload",
                at="2026-12-25T10:00:00Z")
    si.dissolve(CONTRA, room="scavo", who="carla", via="upload",
                at="2026-12-25T11:00:00Z")
    kept = si.rehydrate(D)
    assert [e["raw"] for e in kept] == [SPELLINGS[0], CONTRA]
    agree, found = si.agreement(kept)
    assert agree is False
    assert any(d["path"].startswith("how") for d in found), found


def test_the_same_stamp_again_adds_nothing_and_another_person_is_a_deposit(index):
    first = si.dissolve(SPELLINGS[0], room="scavo", who="anna", via="upload")
    again = si.dissolve(SPELLINGS[0], room="scavo", who="anna", via="upload")
    assert (again["created"], again["deposited"]) == (False, False)
    other = si.dissolve(SPELLINGS[0], room="scavo", who="carla", via="upload")
    assert (other["created"], other["deposited"]) == (False, True)
    elsewhere = si.dissolve(SPELLINGS[0], room="altra", who="anna", via="sync:pi")
    assert elsewhere["deposited"] is True
    kept = si.rehydrate(D)
    assert len(kept) == 1 and first["stamp_sha256"] == kept[0]["stamp_sha256"]
    assert sorted((d["room"], d["by"]) for d in kept[0]["deposits"]) == [
        ("altra", "anna"), ("scavo", "anna"), ("scavo", "carla")]
    assert index.count() == {"stamps": 1, "deposits": 3}


def test_a_stamp_of_a_set_is_found_from_its_members(index):
    got = si.dissolve(FOLDER, room="scavo", who="anna", via="upload")
    assert got["covers"] == "members" and got["members"] == [M1, M2]
    for member in (M1, M2):
        sets = index.sets_naming(member)
        assert [e["digest"] for e in sets] == [SET_DIGEST]
        assert sets[0]["raw"] == FOLDER
    assert index.sets_naming("33" * 32) == []


def test_a_stamp_for_another_file_is_refused_and_nothing_is_kept(index):
    with pytest.raises(si.StampRefused, match="never against the one a URL names"):
        si.dissolve(SPELLINGS[0], room="scavo", who="anna", via="upload",
                    expect="ef" * 32)
    assert si.rehydrate(D) == []


@pytest.mark.parametrize("raw, said", [
    (b"", "empty"),
    (b"\xff\xfe", "UTF-8"),
    (b"{not json", "not JSON"),
    (b'{"stamp": 1}', "`self` block"),
    (b'{"self": {"digest": ""}}', "empty"),
    (b'{"self": {"digest": "emstruct1:abc"}}', "sha256"),
])
def test_what_is_not_a_stamp_is_refused_by_name(index, raw, said):
    with pytest.raises(si.StampRefused, match=said):
        si.dissolve(raw, room="scavo", who="anna", via="upload")


def test_the_history_of_the_words_is_kept(index):
    index.note_description(D, {"by": "anna", "at": "2026-12-25T10:00:00Z",
                               "before": {"name": "", "description": ""},
                               "after": {"name": "Pòdere", "description": "nord"}})
    index.note_description(D, {"by": "carla", "at": "2026-12-25T11:00:00Z",
                               "before": {"name": "Pòdere", "description": "nord"},
                               "after": {"name": "Pòdere", "description": "sud"}})
    history = index.descriptions(D)
    assert [h["by"] for h in history] == ["anna", "carla"]
    assert history[1]["before"]["description"] == "nord"


# ── the names beside one file: dtcstamp's rule, and ours until the pin moves ──

def test_the_local_layout_is_dtcstamps_layout():
    """`stamp_index._sidecar_layout` is a copy of `dtcstamp.sidecar_layout`
    kept until the installed dtcstamp carries it: the two must answer the same.
    Skipped (and said) when no dtcstamp with the function is importable."""
    import importlib
    import sys
    import pathlib

    try:
        from dtcstamp import sidecar_layout as theirs
    except ImportError:
        here = pathlib.Path(__file__).resolve().parents[2] / "dtcstamp"
        if not (here / "dtcstamp.py").exists():
            pytest.skip("no dtcstamp with sidecar_layout on this machine")
        sys.path.insert(0, str(here))
        try:
            sys.modules.pop("dtcstamp", None)
            theirs = importlib.import_module("dtcstamp").sidecar_layout
        finally:
            sys.path.remove(str(here))
            sys.modules.pop("dtcstamp", None)
    a, b, c = SPELLINGS[0], CONTRA, FOLDER
    for stamps, on_disk in ([[a, b], None], [[a, b], a], [[a], c], [[a, a], None],
                            [[], None], [[a, b, c], b]):
        assert si._sidecar_layout("x.stamp.json", stamps, on_disk=on_disk) == \
            theirs("x.stamp.json", stamps, on_disk=on_disk)


def test_the_local_words_rule_is_dtcstamps_rule():
    """`stamp_index._described_differs` / `_described_is_newer` are copies of
    dtcstamp's (MICRO-DTC4), kept until the installed dtcstamp carries them."""
    from tests.test_hints_words import _local_dtcstamp

    S = _local_dtcstamp()
    stamp = {"stamp": 1, "self": {"resource_id": "res:r", "digest": "sha256:" + "a" * 64,
                                  "label": "T", "description": "D"}}
    bare = {"stamp": 1, "self": {"resource_id": "res:r", "digest": "sha256:" + "a" * 64,
                                 "label": "r"}}
    for st in (stamp, bare, None):
        for label in (None, "", "  ", "T", "U", "r"):
            for text in (None, "", "D", "E"):
                assert si._described_differs(st, label, text) == \
                    S.described_differs(st, label, text), (st, label, text)
    moments = (None, "", "nonsense", "2026-12-25T10:00:00Z", "2026-12-25T10:00:00+00:00",
               "2026-12-25T11:00:00", "2026-12-25T10:00:01Z")
    for mine in moments:
        for theirs in moments:
            assert si._described_is_newer(mine, {"when": theirs}) == \
                S.described_is_newer(mine, {"when": theirs}), (mine, theirs)


def test_index_from_env_chooses_the_directory_beside_the_snapshots(tmp_path):
    chosen = si.index_from_env({"EM_SNAPSHOT_DIR": str(tmp_path)})
    assert isinstance(chosen, si.DirectoryStampIndex)
    assert chosen.root == tmp_path / "stamps"
    assert isinstance(si.index_from_env({}), si.InMemoryStampIndex)


def test_a_stamp_from_a_peer_keeps_its_deposits_on_the_three_archives(index):
    """MICRO-DTC5: what the sync lane files — the same bytes, one deposit per
    original deposit (room, person, moment kept; the road `sync:<node>`), the
    question `held` answering with the (room, person) pairs, and the words'
    history entering once."""
    import base64

    from app import delivery

    raw = SPELLINGS[1]
    rec = {"digest": REF, "stamp_sha256": hashlib.sha256(raw).hexdigest(),
           "covers": "artifact", "raw": base64.b64encode(raw).decode(),
           "deposits": [{"room": "scavo", "by": "anna", "at": "2026-12-20T10:00:00Z",
                         "via": "upload"},
                        {"room": "altra", "by": "carla", "at": "2026-12-21T09:30:00Z",
                         "via": "upload"}]}
    entry = {"by": "anna", "at": "2026-12-20T11:00:00Z", "via": "act",
             "before": {"name": "", "description": ""},
             "after": {"name": "T", "description": "D"}}
    got = delivery.receive_stamps([rec], {D: [entry]}, sender="campo", room="scavo")
    assert got == {"stamps": 1, "created": 1, "deposits_added": 2, "words_added": 1}
    (back,) = si.rehydrate(REF)
    assert back["raw"] == raw
    # a peer that does not send `origin_via` (a node from before MICRO-DTC7):
    # the origin is «not known», never guessed from its `via`
    assert back["deposits"] == [
        {"room": "scavo", "by": "anna", "at": "2026-12-20T10:00:00Z", "via": "sync:campo",
         "origin_via": None},
        {"room": "altra", "by": "carla", "at": "2026-12-21T09:30:00Z", "via": "sync:campo",
         "origin_via": None}]
    assert si.held([[D, back["stamp_sha256"]], [D, "0" * 64]]) == [
        {"digest": D, "stamp_sha256": back["stamp_sha256"],
         "deposits": [["altra", "carla"], ["scavo", "anna"]]}]
    again = delivery.receive_stamps([rec], {D: [entry]}, sender="campo", room="scavo")
    assert again == {"stamps": 1, "created": 0, "deposits_added": 0, "words_added": 0}
    (story,) = si.index().descriptions(D)
    assert story["arrived_via"] == "sync:campo" and story["after"]["description"] == "D"


# ── MICRO-DTC7 · the road a deposit FIRST came by (`origin_via`) ─────────────

def test_a_local_deposit_s_origin_is_its_road_on_the_three_archives(index):
    si.dissolve(SPELLINGS[0], room="scavo", who="anna", via="upload")
    si.dissolve(SPELLINGS[0], room="altra", who="carla", via="migration")
    (back,) = si.rehydrate(REF)
    assert sorted((d["via"], d["origin_via"]) for d in back["deposits"]) == [
        ("migration", "migration"), ("upload", "upload")]


def test_the_origin_is_kept_at_every_passage_on_the_three_archives(index):
    import base64

    from app import delivery

    raw = SPELLINGS[1]
    rec = {"digest": REF, "stamp_sha256": hashlib.sha256(raw).hexdigest(),
           "covers": "artifact", "raw": base64.b64encode(raw).decode(),
           "deposits": [{"room": "scavo", "by": "anna", "at": "2026-12-20T10:00:00Z",
                         "via": "sync:campo", "origin_via": "upload"},
                        {"room": "altra", "by": "carla", "at": "2026-12-21T09:30:00Z",
                         "via": "sync:campo", "origin_via": None}]}
    delivery.receive_stamps([rec], {}, sender="centro", room="scavo")
    (back,) = si.rehydrate(REF)
    assert [(d["via"], d["origin_via"]) for d in back["deposits"]] == [
        ("sync:centro", "upload"), ("sync:centro", None)], "kept, and «not known» stays so"
    # …and it leaves again as it is
    out = delivery.stamp_record(back)
    assert [d["origin_via"] for d in out["deposits"]] == ["upload", None]


def test_a_deposit_written_before_the_column_reads_not_known_on_disk(tmp_path):
    made = si.DirectoryStampIndex(tmp_path / "stamps")
    made.put(D, hashlib.sha256(SPELLINGS[0]).hexdigest(), SPELLINGS[0], covers="artifact",
             members=[], room="scavo", by="anna", via="upload")
    meta_path = next((tmp_path / "stamps").glob("??/*/*.json"))
    meta = json.loads(meta_path.read_text("utf-8"))
    for d in meta["deposits"]:
        d.pop("origin_via")                 # as a deposit of DTC5 was written
    meta_path.write_text(json.dumps(meta), "utf-8")
    (entry,) = made.stamps(D)
    assert entry["deposits"][0]["via"] == "upload"
    assert entry["deposits"][0]["origin_via"] is None, "not known, not inferred"


def test_the_migration_of_the_table_loses_nothing(documents_dsn):
    """A `dtc_stamp_deposit` without the column (as DTC5 made it), with a row:
    the index built on it adds the column, keeps the row, and the row's origin
    is «not known»."""
    from app import documents as docs

    pool = docs.open_pool(documents_dsn)
    try:
        si.PostgresStampIndex(pool)
        sha = hashlib.sha256(SPELLINGS[0]).hexdigest()
        with pool.connection() as conn:
            conn.execute("TRUNCATE dtc_stamp_deposit, dtc_stamp, dtc_description")
            conn.execute("ALTER TABLE dtc_stamp_deposit DROP COLUMN origin_via")
            conn.execute("INSERT INTO dtc_stamp (digest, covers, stamp_sha256, raw) "
                         "VALUES (%s, 'artifact', %s, %s)", (D, sha, SPELLINGS[0]))
            conn.execute("INSERT INTO dtc_stamp_deposit (digest, stamp_sha256, room_id, "
                         "deposited_by, deposited_at, via) VALUES "
                         "(%s, %s, 'scavo', 'anna', '2026-12-20T10:00:00Z', 'upload')",
                         (D, sha))
            conn.commit()
        again = si.PostgresStampIndex(pool)
        (entry,) = again.stamps(D)
        assert entry["raw"] == SPELLINGS[0]
        assert entry["deposits"] == [{"room": "scavo", "by": "anna",
                                      "at": "2026-12-20T10:00:00Z", "via": "upload",
                                      "origin_via": None}]
        again.put(D, sha, SPELLINGS[0], covers="artifact", members=[], room="altra",
                  by="carla", via="upload", origin_via="upload")
        assert [d["origin_via"] for d in again.stamps(D)[0]["deposits"]] == [None, "upload"]
    finally:
        with pool.connection() as conn:
            conn.execute("TRUNCATE dtc_stamp_deposit, dtc_stamp, dtc_description")
            conn.commit()
        pool.close()


def test_who_left_stamps_in_a_room(index):
    """MICRO «i nomi dei membri» (28 Dec 2026): the room's list of names reads
    who brought stamps through it — the author who has since left the room."""
    si.dissolve(SPELLINGS[0], room="scavo", who="anna", via="upload")
    si.dissolve(SPELLINGS[1], room="scavo", who="bruno", via="upload")
    si.dissolve(SPELLINGS[1], room="scavo", who="", via="upload")
    si.dissolve(SPELLINGS[0], room="altra", who="carla", via="upload")
    assert si.depositors("scavo") == ["anna", "bruno"]
    assert si.depositors("altra") == ["carla"]
    assert si.depositors("nessuna") == []
