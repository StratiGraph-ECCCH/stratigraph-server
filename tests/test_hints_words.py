"""The current words travel in the hints — MICRO-DTC4, point 5.

What these defend (E.D., 25 Dec 2026, «Ok»): the stamp stays identical; when a
file's title or description differ from its stamp's, they travel in
`<file>.hints.json`, under `described` = {label, description, by, when}, the
register the format already has. No new kind of file.

Round trips with the words changed on the node, changed on disk, changed in
both, equal (no hints written), and without a stamp; `seen` and `from` intact
on the depositor's side; the stamp identical byte for byte in every case.
"""

from __future__ import annotations

import importlib
import io
import json
import pathlib
import sys
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_objects_door import (  # noqa: F401 — fixtures
    ANNA, BRUNO, CARLA, HEAD, PIXELS, client, deposit, node, record, whoever)
from tests.test_stamp_door import (
    DARIO, REF, deposit_with_stamp, post_stamp, spellings)

STAMP = spellings(REF)[0]          # label «Pòdere nord», description «Fronte è nord»


def _when(**delta) -> str:
    return (datetime.now(timezone.utc) + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _equal(client):
    """A file whose words are its stamp's: the record names it as the stamp
    does, and the stamp fills the empty description."""
    body = record(object={"name": "Pòdere nord", "media_type": "image/png"})
    made = deposit_with_stamp(client, body, STAMP)
    assert made.status_code == 200, made.text
    return made.json()


def _zip(client, *digests, names=None):
    got = client.post("/v1/rooms/scavo/stamps", headers=HEAD,
                      json={"digests": list(digests) or [REF],
                            "names": names or {REF: "nord.png"}})
    assert got.status_code == 200, got.text
    with zipfile.ZipFile(io.BytesIO(got.content)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}, got.headers


def _hints(register_words: dict, *, seen=True) -> bytes:
    register = {"hints": 1, "digest": REF, "described": register_words, "seen": []}
    if seen:
        register["seen"] = [{"locator": "/Users/carla/scavo/nord.png", "kind": "local",
                             "scope": "private", "machine": "mbp", "when": _when()}]
        register["from"] = {"blend:1": [{"locator": "blend:///Users/carla/s.blend#Object/N",
                                         "kind": "blend", "scope": "private",
                                         "when": _when()}]}
    return json.dumps(register).encode("utf-8")


def _send_hints(client, raw: bytes, room: str = "scavo"):
    return client.post(f"/v1/rooms/{room}/objects/{REF}/hints", content=raw,
                       headers={**HEAD, "Content-Type": "application/json"})


def _words(client) -> dict:
    told = client.get(f"/v1/rooms/scavo/objects/{REF}/dtc", headers=HEAD).json()
    node = next(n for n in told["corpus"].get("nodes") or []
                if str((n.get("data") or {}).get("checksum")) == REF)
    return {"name": node["name"],
            "description": node.get("description") or node["data"].get("description"),
            "history": told["words_history"]}


def _the_stamp_is_untouched(client, inside=None):
    back = client.get(f"/v1/rooms/scavo/objects/{REF}/stamp", headers=HEAD)
    assert back.status_code == 200 and back.content == STAMP, "byte for byte"
    if inside is not None:
        assert inside["nord.png.stamp.json"] == STAMP, "byte for byte, in the zip"
    return back


# ── equal: nothing is written ────────────────────────────────────────────────

def test_equal_words_write_no_hints(client, node, whoever):
    whoever(CARLA)
    assert _equal(client)["stamp"]["filled"] == {"description": "Fronte è nord"}
    inside, headers = _zip(client)
    assert sorted(inside) == ["nord.png.stamp.json"], "never an empty hints file"
    assert headers["x-hints"] == "0"
    back = _the_stamp_is_untouched(client, inside)
    assert "link" not in back.headers and "x-hints" not in back.headers
    assert client.get(f"/v1/rooms/scavo/objects/{REF}/hints",
                      headers=HEAD).status_code == 404


# ── changed on the node ──────────────────────────────────────────────────────

def test_words_changed_on_the_node_leave_in_the_hints(client, node, whoever):
    whoever(CARLA)
    _equal(client)
    whoever(ANNA)
    done = client.post("/v1/corpus/append", headers=HEAD,
                       json={"act": "description", "checksum": REF,
                             "name": "Fronte nord, ortofoto"})
    assert done.status_code == 200, done.text

    inside, headers = _zip(client)
    assert sorted(inside) == ["nord.png.hints.json", "nord.png.stamp.json"]
    assert headers["x-hints"] == "1"
    register = json.loads(inside["nord.png.hints.json"])
    assert register["digest"] == REF and register["seen"] == []
    described = register["described"]
    assert described["label"] == "Fronte nord, ortofoto"
    assert described["description"] == "Fronte è nord"
    assert described["by"] == ANNA and described["when"]
    back = _the_stamp_is_untouched(client, inside)
    assert back.headers["x-hints"] == REF.split(":")[1] + ".hints.json", "no ?name: the digest"
    assert "/hints" in back.headers["link"]
    alone = client.get(f"/v1/rooms/scavo/objects/{REF}/hints", headers=HEAD)
    assert alone.status_code == 200 and alone.content == inside["nord.png.hints.json"]


def test_an_emptied_description_is_a_word_too(client, node, whoever):
    whoever(CARLA)
    _equal(client)
    done = client.post("/v1/corpus/append", headers=HEAD,
                       json={"act": "description", "checksum": REF, "description": ""})
    assert done.status_code == 200, done.text
    inside, _headers = _zip(client)
    described = json.loads(inside["nord.png.hints.json"])["described"]
    assert described["description"] == "", "emptied on purpose, and it travels"
    _the_stamp_is_untouched(client, inside)


def test_with_several_stamps_the_list_names_the_hints(client, node, whoever):
    whoever(CARLA)
    _equal(client)
    assert post_stamp(client, REF, spellings(REF)[3]).status_code == 200  # no words
    listed = client.get(f"/v1/rooms/scavo/objects/{REF}/stamp?name=nord.png",
                        headers=HEAD)
    assert listed.status_code == 300
    assert listed.json()["hints"]["name"] == "nord.png.hints.json"


# ── changed on disk ──────────────────────────────────────────────────────────

def test_words_changed_on_disk_come_back_and_the_token_signs(client, node, whoever):
    whoever(CARLA)
    _equal(client)
    when = _when(minutes=1)
    taken = _send_hints(client, _hints({"label": "Da disco", "by": DARIO, "when": when}))
    assert taken.status_code == 200, taken.text
    body = taken.json()
    assert body["applied"] is True and body["changed"] == {"name": "Da disco"}
    assert body["described"]["by"] == DARIO, "declared, kept as declared"

    words = _words(client)
    assert words["name"] == "Da disco" and words["description"] == "Fronte è nord"
    last = words["history"][-1]
    assert (last["via"], last["by"]) == ("hints", CARLA), "the token signs"
    assert (last["declared_by"], last["declared_at"]) == (DARIO, when)

    inside, _headers = _zip(client)
    out = json.loads(inside["nord.png.hints.json"])
    assert out["described"]["label"] == "Da disco"
    assert (out["described"]["by"], out["described"]["when"]) == (DARIO, when)
    assert out["seen"] == [] and "from" not in out, "the depositor's places stay theirs"
    assert "/Users/" not in inside["nord.png.hints.json"].decode("utf-8")
    _the_stamp_is_untouched(client, inside)

    # the same hints again: nothing more recent, nothing changes
    again = _send_hints(client, _hints({"label": "Da disco", "by": DARIO, "when": when}))
    assert again.json()["applied"] is False and "more recent" in again.json()["note"]


def test_hints_come_back_as_the_fourth_part_of_a_deposit(client, node, whoever):
    whoever(CARLA)
    files = [("dtc", (None, json.dumps(record()), "application/json")),
             ("file", ("nord.png", PIXELS, "image/png")),
             ("stamp", ("nord.png.stamp.json", STAMP, "application/json")),
             ("hints", ("nord.png.hints.json",
                        _hints({"label": "Fronte nord", "description": "Riga nuova",
                                "when": _when(minutes=1)}), "application/json"))]
    made = client.post("/v1/rooms/scavo/objects", files=files, headers=HEAD)
    assert made.status_code == 200, made.text
    assert made.json()["hints"]["applied"] is True
    assert _words(client)["description"] == "Riga nuova"
    _the_stamp_is_untouched(client)


def test_hints_for_other_bytes_refuse_the_deposit_and_store_nothing(client, node, whoever):
    whoever(CARLA)
    wrong = json.dumps({"hints": 1, "digest": "sha256:" + "9" * 64,
                        "described": {"label": "x"}}).encode()
    files = [("dtc", (None, json.dumps(record()), "application/json")),
             ("file", ("nord.png", PIXELS, "image/png")),
             ("hints", ("nord.png.hints.json", wrong, "application/json"))]
    answer = client.post("/v1/rooms/scavo/objects", files=files, headers=HEAD)
    assert answer.status_code == 422 and "nothing was stored" in answer.json()["detail"]
    assert node["assets"].head(REF) is None


# ── changed in both ──────────────────────────────────────────────────────────

def test_changed_in_both_the_more_recent_wins(client, node, whoever):
    whoever(CARLA)
    _equal(client)
    client.post("/v1/corpus/append", headers=HEAD,
                json={"act": "description", "checksum": REF, "name": "Dal nodo"})
    older = _send_hints(client, _hints({"label": "Dal disco", "when": "2020-01-01T00:00:00Z"}))
    assert older.json()["applied"] is False
    assert "more recent" in older.json()["note"]
    assert _words(client)["name"] == "Dal nodo"
    inside, _headers = _zip(client)
    assert json.loads(inside["nord.png.hints.json"])["described"]["label"] == "Dal nodo"

    undated = _send_hints(client, _hints({"label": "Dal disco"}))
    assert undated.json()["applied"] is False and "no `when`" in undated.json()["note"]

    newer = _send_hints(client, _hints({"label": "Dal disco", "when": _when(hours=1)}))
    assert newer.json()["applied"] is True
    assert _words(client)["name"] == "Dal disco"
    _the_stamp_is_untouched(client)


# ── without a stamp ──────────────────────────────────────────────────────────

def test_without_a_stamp_the_words_still_travel(client, node, whoever):
    whoever(CARLA)
    assert deposit(client, record()).status_code == 200
    inside, headers = _zip(client)
    assert sorted(inside) == ["nord.png.hints.json"]
    assert headers["x-stamps-absent"] == "1"
    assert json.loads(inside["nord.png.hints.json"])["described"]["label"] == "nord.png"
    assert client.get(f"/v1/rooms/scavo/objects/{REF}/stamp",
                      headers=HEAD).status_code == 404
    taken = _send_hints(client, _hints({"description": "Scritta a casa",
                                        "when": _when(minutes=1)}))
    assert taken.json()["applied"] is True
    assert _words(client)["description"] == "Scritta a casa"


# ── who may ──────────────────────────────────────────────────────────────────

def test_who_may_not_change_the_words_is_told_so(client, node, whoever):
    from app import ws as ws_module
    from app.access import Acl
    from tests.test_objects_door import document

    whoever(CARLA)
    _equal(client)
    ws_module.SNAPSHOT_STORE.put("altra", document("altra"))
    ws_module.ACL_STORE.put("altra", Acl(owner=BRUNO, members={}).as_dict())

    whoever(BRUNO)                  # a viewer at the file's home: may not send there
    assert _send_hints(client, _hints({"label": "mio", "when": _when(minutes=1)})
                       ).status_code == 403
    # owner of another room: may send there, may not change the words
    answer = _send_hints(client, _hints({"label": "mio", "when": _when(minutes=1)}),
                         room="altra")
    assert answer.status_code == 200, answer.text
    assert answer.json()["applied"] is False
    assert "editor" in answer.json()["note"]
    whoever(CARLA)
    assert _words(client)["name"] == "Pòdere nord"


# ── the depositor's side: seen and from intact (dtcstamp, local checkout) ────

def _local_dtcstamp():
    """The dtcstamp checkout beside this repository, which carries
    `adopt_described` before the installed one does. Skipped when absent."""
    try:
        from dtcstamp import adopt_described  # noqa: F401
        import dtcstamp
        return dtcstamp
    except ImportError:
        pass
    here = pathlib.Path(__file__).resolve().parents[2] / "dtcstamp"
    if not (here / "dtcstamp.py").exists():
        pytest.skip("no dtcstamp with adopt_described on this machine")
    saved = sys.modules.pop("dtcstamp", None)
    sys.path.insert(0, str(here))
    try:
        return importlib.import_module("dtcstamp")
    finally:
        sys.path.remove(str(here))
        sys.modules.pop("dtcstamp", None)
        if saved is not None:
            sys.modules["dtcstamp"] = saved


def test_on_the_depositors_disk_seen_and_from_stay_and_the_stamp_too(
        client, node, whoever, tmp_path):
    S = _local_dtcstamp()
    whoever(CARLA)
    _equal(client)
    client.post("/v1/corpus/append", headers=HEAD,
                json={"act": "description", "checksum": REF, "name": "Dal nodo"})
    # on disk, before: the file, its stamp, its hints with private places
    (tmp_path / "nord.png.stamp.json").write_bytes(STAMP)
    local = json.loads(_hints({"label": "Vecchio", "when": "2020-01-01T00:00:00Z"}))
    seen, parents = json.dumps(local["seen"]), json.dumps(local["from"])
    inside, _headers = _zip(client)
    verdict = S.adopt_described(local, json.loads(inside["nord.png.hints.json"]))
    assert verdict == "adopted"
    assert json.dumps(local["seen"]) == seen and json.dumps(local["from"]) == parents
    words = S.current_words(json.loads(STAMP), local)
    assert (words["title"], words["title_from"]) == ("Dal nodo", "hints")
    assert inside["nord.png.stamp.json"] == (tmp_path / "nord.png.stamp.json").read_bytes()


# ── MICRO-DTC7, point 3 · the author's words, without a role in the room ─────

ELIO = "0000-0002-3843-3472"        # in no room, author of nothing


def _by_dario(client):
    """CARLA deposits a file whose declared author is DARIO, who has no role
    in `scavo` (nor anywhere)."""
    body = record(who={"author": "Dario", "author_orcid": DARIO},
                  object={"name": "Pòdere nord", "media_type": "image/png"})
    made = deposit_with_stamp(client, body, STAMP)
    assert made.status_code == 200, made.text


def _words_only(client, hints: bytes, *, more=()):
    files = [("dtc", (None, json.dumps(record(object={"sha256": REF})), "application/json")),
             *more,
             ("hints", ("nord.png.hints.json", hints, "application/json"))]
    return client.post("/v1/rooms/scavo/objects", files=files, headers=HEAD)


def test_an_author_without_a_role_sends_the_words_by_the_route(client, node, whoever):
    whoever(CARLA)
    _by_dario(client)
    whoever(DARIO)
    when = _when(minutes=1)
    taken = _send_hints(client, _hints({"label": "Detto dall'autore", "when": when}))
    assert taken.status_code == 200, taken.text
    assert taken.json()["applied"] is True
    whoever(CARLA)
    words = _words(client)
    assert words["name"] == "Detto dall'autore"
    assert (words["history"][-1]["via"], words["history"][-1]["by"]) == ("hints", DARIO)
    _the_stamp_is_untouched(client)


def test_an_author_without_a_role_sends_the_words_as_the_fourth_part(client, node, whoever):
    whoever(CARLA)
    _by_dario(client)
    before = client.get(f"/v1/rooms/scavo/objects/{REF}/dtc", headers=HEAD).json()
    whoever(DARIO)
    made = _words_only(client, _hints({"description": "Scritta dall'autore",
                                       "when": _when(minutes=1)}))
    assert made.status_code == 200, made.text
    said = made.json()
    assert said["hints"]["applied"] is True
    assert said["acts"] == {} and said["created"] is False and said["home"] is None
    assert said["stamp"] is None and "only the words" in said["warnings"][0]
    whoever(CARLA)
    assert _words(client)["description"] == "Scritta dall'autore"
    after = client.get(f"/v1/rooms/scavo/objects/{REF}/dtc", headers=HEAD).json()
    # only the words moved: no node of the record, no edge, no new acquisition
    assert len(after["corpus"]["nodes"]) == len(before["corpus"]["nodes"])
    assert len(after["corpus"].get("edges") or []) == len(before["corpus"].get("edges") or [])
    _the_stamp_is_untouched(client)


def test_an_author_without_a_role_brings_nothing_but_the_words(client, node, whoever):
    whoever(CARLA)
    _by_dario(client)
    whoever(DARIO)
    hints = _hints({"label": "di più", "when": _when(minutes=1)})
    other = b"\x89PNG altri byte"
    for more in ([("file", ("altro.png", other, "image/png"))],
                 [("stamp", ("nord.png.stamp.json", STAMP, "application/json"))]):
        answer = _words_only(client, hints, more=more)
        assert answer.status_code == 403, answer.text
        assert "words" in answer.json()["detail"].lower()
    # the record alone, no hints at all: refused before reading it
    alone = client.post("/v1/rooms/scavo/objects", headers=HEAD,
                        json=record(object={"sha256": REF}))
    assert alone.status_code == 403
    import hashlib
    assert node["assets"].head("sha256:" + hashlib.sha256(other).hexdigest()) is None
    whoever(CARLA)
    assert _words(client)["name"] == "Pòdere nord"


def test_who_is_not_an_author_and_has_no_role_is_refused_on_both_doors(
        client, node, whoever):
    whoever(CARLA)
    _by_dario(client)
    hints = _hints({"label": "di un estraneo", "when": _when(minutes=1)})
    for who in (ELIO, BRUNO):               # nobody here; a viewer, not an author
        whoever(who)
        route = _send_hints(client, hints)
        assert route.status_code == 403, route.text
        assert "author" in route.json()["detail"]
        assert _words_only(client, hints).status_code == 403
    whoever(CARLA)
    assert _words(client)["name"] == "Pòdere nord"
    assert len(_words(client)["history"]) == 0 or all(
        h["by"] not in (ELIO, BRUNO) for h in _words(client)["history"])
