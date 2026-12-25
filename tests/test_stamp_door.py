"""The stamp through HTTP: in by the door, out identical — MICRO-DTC1, point 9.

What these defend (E.D., 25 Dec 2026):

* stamps with different spacing, key order, accents and line ends **enter by
  the door and come out identical byte for byte** — one at a time, as a list
  of addresses, and inside a zip that is opened and compared;
* two stamps that contradict each other both stay, and `…/dtc` says so;
* a set's stamp (`digest_covers: members`) is taken without an object of that
  digest, and found from its members;
* the third part `stamp` of a deposit must speak for the bytes, or nothing is
  stored;
* reading a stamp is reading the story — and under embargo, it follows the file;
* the stamp gives the resource a title and a description ONLY where empty, and
  the act `description` is for the home room's editors, the depositor, the
  authors — with the history kept.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile

from tests.test_objects_door import (  # noqa: F401 — fixtures
    ANNA, BRUNO, CARLA, HEAD, PIXELS, client, deposit, node, record, whoever)

DARIO = "0000-0002-9079-593X"      # in no room: an author of a file, at most


def _ref(blob: bytes) -> str:
    return "sha256:" + hashlib.sha256(blob).hexdigest()


REF = _ref(PIXELS)


def spellings(ref: str):
    """One fact, four ways: spaces, key order, accents (raw and escaped), CRLF."""
    return [
        ('{"stamp": 1, "self": {"resource_id": "r", "digest": "%s", '
         '"label": "Pòdere nord", "description": "Fronte è nord"},'
         ' "how": {"dtc_kind": "photo"}}\n' % ref).encode("utf-8"),
        ('{\r\n\t"self":{"label":"Pòdere nord","digest":"%s","resource_id":"r"},\r\n'
         '\t"how":{"dtc_kind":"photo"},"stamp":1}' % ref).encode("utf-8"),
        ('{"stamp":1,"self":{"resource_id":"r","digest":"%s",'
         '"label":"P\\u00f2dere nord"},"how":{"dtc_kind":"photo"}}' % ref).encode("utf-8"),
        ('{ "stamp" : 1 ,\n  "self" : { "digest" : "%s" , "resource_id" : "r" } ,'
         '\n  "how" : { "dtc_kind" : "photo" } }  \n' % ref).encode("utf-8"),
    ]


def contradicting(ref: str) -> bytes:
    return ('{"stamp":1,"self":{"resource_id":"r","digest":"%s"},'
            '"how":{"dtc_kind":"download"}}' % ref).encode("utf-8")


def post_stamp(client, ref: str, raw: bytes, room: str = "scavo"):
    return client.post(f"/v1/rooms/{room}/objects/{ref}/stamp", content=raw,
                       headers={**HEAD, "Content-Type": "application/json"})


def deposit_with_stamp(client, body: dict, stamp: bytes, blob: bytes = PIXELS):
    files = [("dtc", (None, json.dumps(body), "application/json")),
             ("file", ("nord.png", blob, "image/png")),
             ("stamp", ("nord.png.stamp.json", stamp, "application/json"))]
    return client.post("/v1/rooms/scavo/objects", files=files, headers=HEAD)


# ── in by the door, out identical ────────────────────────────────────────────

def test_one_stamp_in_with_the_file_comes_back_identical(client, node, whoever):
    whoever(CARLA)
    raw = spellings(REF)[0]
    made = deposit_with_stamp(client, record(), raw)
    assert made.status_code == 200, made.text
    stamp = made.json()["stamp"]
    assert stamp["stamp_ref"] == _ref(raw) and stamp["created"] is True
    assert node["assets"].head(stamp["stamp_ref"]) is None, "the bucket keeps only files"

    back = client.get(f"/v1/rooms/scavo/objects/{REF}/stamp", headers=HEAD)
    assert back.status_code == 200, back.text
    assert back.content == raw, "byte for byte"
    assert back.headers["x-stamp-ref"] == _ref(raw)


def test_four_spellings_enter_and_leave_identical_as_list_and_as_zip(
        client, node, whoever):
    whoever(CARLA)
    raws = spellings(REF)
    assert deposit_with_stamp(client, record(), raws[0]).status_code == 200
    for raw in raws[1:]:
        assert post_stamp(client, REF, raw).status_code == 200

    listed = client.get(f"/v1/rooms/scavo/objects/{REF}/stamp?name=nord.png",
                        headers=HEAD)
    assert listed.status_code == 300, listed.text
    body = listed.json()
    assert body["agree"] is True, "four spellings of one fact agree"
    names = [s["name"] for s in body["stamps"]]
    assert names[0] == "nord.png.stamp.json"
    assert all(n.startswith("nord.png.stamp.json.also-") for n in names[1:])
    got = {}
    for row in body["stamps"]:
        one = client.get(row["address"], headers=HEAD)
        assert one.status_code == 200, one.text
        got[row["stamp_ref"]] = one.content
    assert sorted(got.values()) == sorted(raws)
    # the main place goes to the most recently deposited
    assert got[body["stamps"][0]["stamp_ref"]] == raws[-1]
    for name, row in zip(names[1:], body["stamps"][1:]):
        assert name.endswith(hashlib.sha256(got[row["stamp_ref"]]).hexdigest()[:8])

    zipped = client.post("/v1/rooms/scavo/stamps", headers=HEAD,
                         json={"digests": [REF, "sha256:" + "0" * 64],
                               "names": {REF: "nord.png"}})
    assert zipped.status_code == 200, zipped.text
    assert zipped.headers["x-stamps-absent"] == "1"
    with zipfile.ZipFile(io.BytesIO(zipped.content)) as zf:
        inside = {n: zf.read(n) for n in zf.namelist()}
    # the main stamp (the last spelling) has no words, and the file has a title
    # and a description: they travel beside it in the hints (MICRO-DTC4)
    words = json.loads(inside.pop("nord.png.hints.json"))
    assert words["described"]["label"] == "nord.png"
    assert words["described"]["description"] == "Fronte è nord"
    assert sorted(inside) == sorted(names)
    assert sorted(inside.values()) == sorted(raws)
    assert inside["nord.png.stamp.json"] == raws[-1]


def test_two_that_contradict_each_other_both_stay_and_the_story_says_so(
        client, node, whoever):
    whoever(CARLA)
    deposit(client, record())
    first = post_stamp(client, REF, spellings(REF)[0])
    second = post_stamp(client, REF, contradicting(REF))
    assert (first.status_code, second.status_code) == (200, 200), second.text
    assert second.json()["agree"] is False and "do not say the same" in second.json()["note"]
    told = client.get(f"/v1/rooms/scavo/objects/{REF}/dtc", headers=HEAD).json()
    assert len(told["stamps"]) == 2 and told["agree"] is False
    assert told["stamp_ref"] == second.json()["stamp_ref"], "the main place: the latest"
    assert {d["path"].split(".")[0] for d in told["disagreements"]} == {"how"}


def test_the_same_stamp_from_the_same_person_adds_nothing(client, node, whoever):
    whoever(CARLA)
    deposit(client, record())
    raw = spellings(REF)[0]
    assert post_stamp(client, REF, raw).json()["bound"] is True
    again = post_stamp(client, REF, raw).json()
    assert (again["created"], again["bound"], again["stamps"]) == (False, False, 1)
    whoever(ANNA)
    by_anna = post_stamp(client, REF, raw).json()
    assert (by_anna["created"], by_anna["bound"]) == (False, True)
    told = client.get(f"/v1/rooms/scavo/objects/{REF}/dtc", headers=HEAD).json()
    assert len(told["stamps"][0]["deposits"]) == 2


# ── a set's stamp ────────────────────────────────────────────────────────────

def test_a_set_stamp_is_taken_without_an_object_and_found_from_its_members(
        client, node, whoever):
    whoever(CARLA)
    other = b"a material file, member of the set"
    members = [{"role": "entry_point", "path": "nord.png", "digest": REF},
               {"role": "member", "path": "m.mtl", "digest": _ref(other)}]
    set_ref = "sha256:" + "cd" * 32
    raw = json.dumps({"stamp": 1, "self": {"resource_id": "set", "digest": set_ref,
                                            "digest_covers": "members",
                                            "members": members}},
                     indent=2, ensure_ascii=False).encode("utf-8")

    alone = post_stamp(client, set_ref, raw)
    assert alone.status_code == 200, alone.text
    assert alone.json()["covers"] == "members" and alone.json()["members_here"] == []
    assert "none of the files" in alone.json()["note"]

    deposit(client, record())
    again = post_stamp(client, set_ref, raw).json()
    assert again["bound"] is False, "same person, same room: no new row"
    assert again["members_here"] == [REF], "now a member is here, and it is said"
    told = client.get(f"/v1/rooms/scavo/objects/{REF}/dtc", headers=HEAD).json()
    assert [s["digest"] for s in told["set_stamps"]] == [set_ref]
    back = client.get(f"/v1/rooms/scavo/objects/{set_ref}/stamp", headers=HEAD)
    assert back.status_code == 200 and back.content == raw



def test_an_artifact_stamp_for_bytes_not_here_is_still_refused(client, node, whoever):
    whoever(CARLA)
    absent = "sha256:" + "0" * 64
    answer = post_stamp(client, absent, spellings(absent)[0])
    assert answer.status_code == 404 and "the object comes first" in answer.json()["detail"]


# ── the third part ───────────────────────────────────────────────────────────

def test_a_third_part_for_other_bytes_refuses_the_deposit_and_stores_nothing(
        client, node, whoever):
    whoever(CARLA)
    wrong = spellings("sha256:" + "9" * 64)[0]
    answer = deposit_with_stamp(client, record(), wrong)
    assert answer.status_code == 422, answer.text
    assert "nothing was stored" in answer.json()["detail"]
    assert node["assets"].head(REF) is None, "the bytes never touched the store"
    whoever(CARLA)
    assert client.get(f"/v1/rooms/scavo/objects/{REF}/stamp",
                      headers=HEAD).status_code == 404


# ── who reads a stamp ────────────────────────────────────────────────────────

def test_a_viewer_reads_the_stamp_of_an_open_file(client, node, whoever):
    whoever(CARLA)
    deposit_with_stamp(client, record(), spellings(REF)[0])
    whoever(BRUNO)
    assert client.get(f"/v1/rooms/scavo/objects/{REF}/stamp",
                      headers=HEAD).status_code == 200
    whoever(DARIO)                                  # in no room at all
    assert client.get(f"/v1/rooms/scavo/objects/{REF}/stamp",
                      headers=HEAD).status_code == 403


def test_under_embargo_the_stamp_follows_the_file(client, node, whoever):
    whoever(CARLA)
    made = deposit_with_stamp(client, record(rights={"license": "CC-BY-4.0",
                                                     "embargo_until": "2999-01-01"}),
                              spellings(REF)[0])
    assert made.status_code == 200, made.text
    assert client.get(f"/v1/rooms/scavo/objects/{REF}/stamp",
                      headers=HEAD).status_code == 200, "an editor reads it"
    whoever(BRUNO)
    asset = client.get(f"/v1/rooms/scavo/asset/{REF}", headers=HEAD)
    stamp = client.get(f"/v1/rooms/scavo/objects/{REF}/stamp", headers=HEAD)
    assert asset.status_code == 403, asset.text
    assert stamp.status_code == 403, "the same gate as the file"
    zipped = client.post("/v1/rooms/scavo/stamps", headers=HEAD,
                         json={"digests": [REF]})
    assert zipped.status_code == 403, "in doubt, nothing leaves"


# ── the words: title and description ─────────────────────────────────────────

def _resource(client, ref: str) -> dict:
    told = client.get(f"/v1/rooms/scavo/objects/{ref}/dtc", headers=HEAD).json()
    nodes = told["corpus"].get("nodes") or []
    return next(n for n in nodes
                if str((n.get("data") or {}).get("checksum")) == ref)


def test_the_stamp_fills_only_the_words_that_are_empty(client, node, whoever):
    whoever(CARLA)
    made = deposit_with_stamp(client, record(), spellings(REF)[0]).json()
    # the record named the file «nord.png»: the stamp's label does not replace it
    assert made["stamp"]["filled"] == {"description": "Fronte è nord"}
    resource = _resource(client, REF)
    assert resource["name"] == "nord.png"
    assert (resource.get("description") or resource["data"].get("description")) \
        == "Fronte è nord"


def test_the_stamp_gives_a_title_to_a_file_that_had_none(client, node, whoever):
    whoever(CARLA)
    body = record(object={"name": "", "media_type": "image/png"})
    made = deposit_with_stamp(client, body, spellings(REF)[0]).json()
    assert made["stamp"]["filled"]["name"] == "Pòdere nord"
    assert _resource(client, REF)["name"] == "Pòdere nord"
    told = client.get(f"/v1/rooms/scavo/objects/{REF}/dtc", headers=HEAD).json()
    assert told["words_history"][0]["via"] == "stamp"


def _describe(client, ref, **words):
    return client.post("/v1/corpus/append", headers=HEAD,
                       json={"act": "description", "checksum": ref, **words})


def test_the_act_description_is_for_the_home_editors_and_keeps_the_history(
        client, node, whoever):
    whoever(CARLA)
    deposit(client, record(who={"author": "Dario", "author_orcid": DARIO}))

    whoever(BRUNO)                                   # a viewer of the home room
    refused = _describe(client, REF, description="mio")
    assert refused.status_code == 403, refused.text

    whoever(ANNA)                                    # owner of the home room
    done = _describe(client, REF, name="Fronte nord", description="Prima riga")
    assert done.status_code == 200, done.text
    assert done.json()["by"] == ANNA and done.json()["report"]["changed"] is True

    whoever(DARIO)                                   # an author, in no room
    assert _describe(client, REF, description="Seconda riga").status_code == 200

    whoever(CARLA)                                   # who brought the bytes
    told = client.get(f"/v1/rooms/scavo/objects/{REF}/dtc", headers=HEAD).json()
    history = [h for h in told["words_history"] if h["via"] == "act"]
    assert [h["by"] for h in history] == [ANNA, DARIO]
    assert history[1]["before"]["description"] == "Prima riga"
    assert history[1]["after"]["description"] == "Seconda riga"
    resource = _resource(client, REF)
    assert resource["name"] == "Fronte nord"

    # …and a stamp arriving now does not overwrite what people wrote
    filled = post_stamp(client, REF, spellings(REF)[0]).json()["filled"]
    assert filled == {}


def test_the_signer_of_a_description_is_the_token_never_the_body(client, node, whoever):
    whoever(CARLA)
    deposit(client, record())
    done = _describe(client, REF, description="x", author=ANNA)
    assert done.json()["by"] == CARLA
