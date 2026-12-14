"""Three things a partner's deposit showed (E.D., 14 December 2026).

pyArchInit deposits its media through `POST /v1/rooms/{room}/objects` with the
`em-bucket-dtc/1` record. Three decisions follow from what it found:

1. **an author without an ORCID is not lost** — the name is kept as the author,
   and the answer says «author without ORCID: kept by name»;
2. **a lot is one act, also by name** — a `lot_name` that designates a lot of
   another kind is refused with the same 409 as a `lot_id`, naming the lot;
3. **a story is corrected with an act** — `POST /v1/corpus/append`, act
   `attribution`, on the checksum: a new value updates, the empty string
   retracts, and the correction is signed by whoever makes it.
"""

from __future__ import annotations

from tests.test_objects_door import (                        # noqa: F401 — fixtures
    ANNA, CARLA, HEAD, client, deposit, node, record, whoever)


def _authors(story: dict) -> list:
    return [n for n in story["corpus"]["nodes"] if n.get("node_type") == "author"]


# ── 1 · an author by name ────────────────────────────────────────────────────

def test_an_author_without_orcid_is_kept_by_name_and_the_answer_says_so(
        client, node, whoever):
    whoever(CARLA)
    made = deposit(client, record(who={"author": "Enzo Cocca",
                                       "author_orcid": None}))
    assert made.status_code == 200, made.text
    answer = made.json()
    assert "author without ORCID: kept by name" in answer["warnings"]
    assert answer["acts"]["attribution"]["changed"]["author"] == "declared"

    story = client.get(f"/v1/rooms/scavo/objects/{answer['ref']}/dtc",
                       headers=HEAD).json()
    (author,) = _authors(story)
    assert author["name"] == "Enzo Cocca"
    # no iD: the key absent, or the datamodel's own «no identity» that every
    # reload of the register puts back (AuthorNode's constructor)
    assert (author.get("data") or {}).get("orcid") in (None, "noorcid")
    assert author["data"]["attributed_by"] == CARLA

    rights = node["corpus"].rights_for(answer["ref"])
    assert rights["authors"] == [{"name": "Enzo Cocca", "orcid": None}]


def test_with_an_orcid_the_answer_has_nothing_to_warn(client, node, whoever):
    whoever(CARLA)
    made = deposit(client, record())
    assert made.status_code == 200, made.text
    assert made.json()["warnings"] == []


# ── 2 · a lot by name ────────────────────────────────────────────────────────

def test_a_lot_named_for_another_kind_of_act_is_refused(client, node, whoever):
    whoever(CARLA)
    photo = deposit(client, record(source={"dtc_kind": "photo"},
                                   when={"made_at": "2026-09-14"},
                                   target={"lot_name": "Scavo 2026"}))
    assert photo.status_code == 200, photo.text

    plan = deposit(client, record(source={"dtc_kind": "field_drawing"},
                                  when={"made_at": "2026-09-14"},
                                  target={"lot_name": "Scavo 2026"}),
                   blob=b"a plan, not a photograph")
    assert plan.status_code == 409, plan.text
    detail = plan.json()["detail"]
    assert "Scavo 2026" in detail and "photo" in detail \
        and "field_drawing" in detail

    # nothing of the refused deposit reached the register
    told = node["corpus"].read()
    assert sum(1 for n in told["nodes"] if n.get("node_type") == "resource") == 1


def test_the_same_kind_under_one_name_is_one_lot(client, node, whoever):
    whoever(CARLA)
    one = deposit(client, record(source={"dtc_kind": "photo"},
                                 when={"made_at": "2026-09-14"},
                                 target={"lot_name": "Scavo 2026"}))
    two = deposit(client, record(source={"dtc_kind": "photo"},
                                 when={"made_at": "2026-09-15"},
                                 target={"lot_name": "Scavo 2026"}),
                  blob=b"a second photograph of the campaign")
    assert one.status_code == 200 and two.status_code == 200, two.text
    assert one.json()["acquisition_id"] == two.json()["acquisition_id"]


# ── 3 · correcting a story ───────────────────────────────────────────────────

def test_a_deposited_story_is_corrected_with_an_attribution_act(
        client, node, whoever):
    whoever(CARLA)
    made = deposit(client, record(who={"author": "Anna Rossi",
                                       "author_orcid": ANNA}))
    assert made.status_code == 200, made.text
    ref = made.json()["ref"]

    # somebody else corrects it: another licence, an author with no ORCID
    whoever(ANNA)
    fixed = client.post("/v1/corpus/append", headers=HEAD, json={
        "act": "attribution", "checksum": ref,
        "license": "CC-BY-SA-4.0", "author_name": "Enzo Cocca",
        "at": "2026-12-14T16:00:00Z"})
    assert fixed.status_code == 200, fixed.text
    body = fixed.json()
    assert body["by"] == ANNA
    assert body["report"]["changed"] == {"author": "updated",
                                         "license": "updated"}
    assert body["report"]["warnings"] == ["author without ORCID: kept by name"]

    story = client.get(f"/v1/rooms/scavo/objects/{ref}/dtc", headers=HEAD)
    assert story.status_code == 200, story.text
    nodes = story.json()["corpus"]["nodes"]
    (licence,) = [n for n in nodes if n.get("node_type") == "license"]
    assert licence["data"]["license_type"] == "CC-BY-SA-4.0"
    assert licence["data"]["attributed_by"] == ANNA
    assert licence["data"]["attributed_at"] == "2026-12-14T16:00:00Z"
    (author,) = _authors(story.json())
    assert author["name"] == "Enzo Cocca"
    assert author["data"].get("orcid") in (None, "noorcid"), \
        "the old iD is not pinned on a new name"
    assert author["data"]["attributed_by"] == ANNA

    # …and the empty string retracts
    gone = client.post("/v1/corpus/append", headers=HEAD, json={
        "act": "attribution", "checksum": ref, "author_name": ""})
    assert gone.json()["report"]["changed"] == {"author": "removed"}
    story = client.get(f"/v1/rooms/scavo/objects/{ref}/dtc", headers=HEAD).json()
    assert _authors(story) == []
