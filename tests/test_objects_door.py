"""The one door: an object and its story in the same request.

`POST /v1/rooms/{room}/objects` (`app/objects.py`, decision of E.D. 27 November
2026). What these tests defend:

* **a deposit nobody may make costs nothing**: a viewer is refused, and the role
  is read before the body;
* **nothing enters the store before the record holds** — asserted by looking at
  the STORE after a refusal, not at the answer, because an answer can say 422
  while the bytes are already lying there under their digest;
* **the record is first on the wire**: the `dtc` part before the `file` part, so
  that a refusal can one day happen before the body is read at all;
* **one read tells the whole story**: after a deposit the corpus names the file,
  its licence and the act that brought it in — which is the whole point of
  replacing five acts with one;
* **a claim that would be false is refused**: a technique on a retrieval says
  how bytes were made by something that did not make them;
* **the responsible is accredited or nobody**: the person who answers for
  publishing is an iD this node knows, never a string a client typed;
* **a big lot is sent where big lots go**, and the refusal names that door;
* and the **old door says it is deprecated**, in the answer, naming its
  successor and the version that removes it.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app import asset_homes                                  # noqa: E402
from app import objects as objects_module                    # noqa: E402
from app import ws as ws_module                              # noqa: E402
from app.access import Acl, InMemoryAclStore                 # noqa: E402
from app.asset_homes import InMemoryAssetHomes               # noqa: E402
from app.corpus import InMemoryCorpusStore, ResidentCorpus   # noqa: E402
from app.rooms import RoomRegistry                           # noqa: E402
from app.store import InMemorySnapshotStore                  # noqa: E402

ANNA = "0000-0002-1825-0097"     # owner
CARLA = "0000-0003-1415-9265"    # editor
BRUNO = "0000-0001-5109-3700"    # viewer

PIXELS = b"\x89PNG\r\n\x1a\n" + b"a stable fake photograph"
HEAD = {"Authorization": "Bearer t"}


def _ref(blob: bytes) -> str:
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def document(room_id: str) -> dict:
    return {"header": {"format": "em.json", "version": "1.0",
                       "visibility": "restricted", "owner": ANNA},
            "graphs": {room_id: {"graph_id": room_id, "name": room_id,
                                 "nodes": [], "edges": []}},
            "active_graph_id": room_id}


def record(**over) -> dict:
    """A deposit that holds. Each test breaks exactly one thing in it."""
    body = {
        "profile": "em-bucket-dtc/1",
        "formalism": "dtc",
        "object": {"name": "nord.png", "media_type": "image/png"},
        "who": {"author": "Anna Rossi", "author_orcid": ANNA},
        "when": {},
        "source": {"dtc_kind": "ingest"},
        "transformation": {},
        "rights": {"license": "CC-BY-4.0"},
        "target": {"room": "scavo", "lot_name": "Consegna del 27"},
    }
    for block, value in over.items():
        if isinstance(value, dict) and isinstance(body.get(block), dict):
            body[block] = {**body[block], **value}
        else:
            body[block] = value
    return body


@pytest.fixture()
def node(monkeypatch):
    """An empty node with one room, a store nobody else writes to, and a corpus
    that dies with the test."""
    from app.assets import InMemoryAssetStore
    from app import main as main_module

    assets = InMemoryAssetStore()
    monkeypatch.setattr(main_module, "ASSET_STORE", assets)
    corpus = ResidentCorpus(InMemoryCorpusStore())
    monkeypatch.setattr(main_module, "RESIDENT", corpus)
    monkeypatch.setattr(asset_homes, "ASSET_HOMES", InMemoryAssetHomes())
    from app import stamp_index
    monkeypatch.setattr(stamp_index, "INDEX", stamp_index.InMemoryStampIndex())

    store = InMemorySnapshotStore()
    store.put("scavo", document("scavo"))
    acls = InMemoryAclStore()
    acls.put("scavo", Acl(owner=ANNA,
                          members={CARLA: "editor", BRUNO: "viewer"}).as_dict())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(store))
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    return {"assets": assets, "corpus": corpus}


@pytest.fixture()
def whoever(monkeypatch):
    """Tokens are enforced, and we choose whose they are.

    Patched on BOTH the relay's authenticator and the one `main` holds now:
    `tests/test_auth.py` reloads `app.main`, and a module that reads the door
    through `sys.modules` (this one does, and so does `app/objects.py`) would
    otherwise be talking to a second authenticator — in dev mode, where
    everybody may write and nobody has a name.
    """
    from app import main as main_module

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    for holder in {id(ws_module.authenticator): ws_module.authenticator,
                   id(main_module.authenticator): main_module.authenticator}.values():
        monkeypatch.setattr(holder, "settings", Enforcing())

    def be(orcid):
        claims = {"orcid": orcid} if orcid else {}
        for holder in {id(ws_module.authenticator): ws_module.authenticator,
                       id(main_module.authenticator): main_module.authenticator}.values():
            monkeypatch.setattr(holder, "verify", lambda token: claims)
            monkeypatch.setattr(holder, "require_token", lambda request: claims)
    return be


@pytest.fixture()
def client():
    """The app as it is NOW — not the one imported when this module was read:
    a reload earlier in the suite leaves those two different objects."""
    from app import main as main_module

    return TestClient(main_module.app)


def deposit(client, body: dict, blob: bytes | None = PIXELS, *, order=("dtc", "file")):
    parts = {"dtc": (None, json.dumps(body), "application/json")}
    if blob is not None:
        parts["file"] = ("nord.png", blob, "image/png")
    ordered = [(name, parts[name]) for name in order if name in parts]
    return client.post("/v1/rooms/scavo/objects", files=ordered, headers=HEAD)


# ── who may ──────────────────────────────────────────────────────────────────

def test_a_viewer_may_not_deposit_and_the_bytes_never_touch_the_store(
        client, node, whoever):
    whoever(BRUNO)
    answer = deposit(client, record())
    assert answer.status_code == 403, answer.text
    assert "editor" in answer.json()["detail"]
    assert node["assets"].head(_ref(PIXELS)) is None, \
        "the role is read before the body: a refused caller costs no disk"


# ── nothing enters before the record holds ───────────────────────────────────

@pytest.mark.parametrize("broken,word", [
    ({"rights": {"license": ""}}, "rights.license"),
    ({"source": {"dtc_kind": ""}}, "source.dtc_kind"),
    ({"source": {"dtc_kind": "fotografia"}}, "vocabulary"),
    ({"object": {"media_type": ""}}, "object.media_type"),
    ({"source": {"dtc_kind": "download"}}, "retrieved_from"),
    ({"source": {"dtc_kind": "photo"}}, "when.made_at"),
    ({"when": {"made_at": "27/11/2026"}}, "when.made_at"),
    ({"target": {"room": "un-altra"}}, "target.room"),
    ({"profile": "em-bucket-dtc/2"}, "em-bucket-dtc/1"),
])
def test_a_record_that_does_not_hold_is_refused_by_name_and_stores_nothing(
        client, node, whoever, broken, word):
    whoever(CARLA)
    answer = deposit(client, record(**broken))
    assert answer.status_code == 422, answer.text
    assert word in answer.json()["detail"], answer.json()["detail"]
    assert node["assets"].head(_ref(PIXELS)) is None, \
        "the refusal left the bytes in the store: the window this door closes"


def test_a_technique_on_a_retrieval_is_a_claim_about_bytes_it_did_not_make(
        client, node, whoever):
    whoever(CARLA)
    answer = deposit(client, record(transformation={"technique": "SfM"}))
    assert answer.status_code == 422
    assert "transformation" in answer.json()["detail"]


def test_the_record_comes_first_on_the_wire(client, node, whoever):
    whoever(CARLA)
    answer = deposit(client, record(), order=("file", "dtc"))
    assert answer.status_code == 400
    assert "`dtc` part comes first" in answer.json()["detail"]


# ── a deposit that holds ─────────────────────────────────────────────────────

def test_one_call_leaves_the_bytes_and_the_whole_story(client, node, whoever):
    whoever(CARLA)
    answer = deposit(client, record(source={"dtc_kind": "photo"},
                                    when={"made_at": "2026-09-14"},
                                    transformation={"technique": "SfM",
                                                    "software": "Metashape 2.1"}))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["ref"].startswith("sha256:") and body["created"] is True
    assert body["size"] == len(PIXELS)
    assert body["home"] == "scavo"
    assert node["assets"].head(body["ref"]) is not None

    told = client.get("/v1/corpus", params={"sha256": body["ref"]}, headers=HEAD)
    assert told.status_code == 200, told.text
    story = json.dumps(told.json())
    for said in ("CC-BY-4.0", "photo", "Metashape 2.1", "2026-09-14"):
        assert said in story, f"one read should tell {said!r}: {story[:400]}"


def test_the_same_bytes_twice_are_one_object_and_one_story(client, node, whoever):
    whoever(CARLA)
    first = deposit(client, record())
    second = deposit(client, record())
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["ref"] == second.json()["ref"]
    assert second.json()["created"] is False, "the same bytes are the same object"
    nodes = node["corpus"].read().get("nodes") or []
    resources = [n for n in nodes
                 if (n.get("data") or {}).get("checksum") == first.json()["ref"]]
    assert len(resources) == 1, "the acts are idempotent: a retry doubles nothing"


def test_a_record_alone_describes_bytes_the_node_already_holds(client, node, whoever):
    whoever(CARLA)
    ref = node["assets"].put(PIXELS, "image/png")["ref"]
    answer = client.post("/v1/rooms/scavo/objects", headers=HEAD,
                         json=record(object={"sha256": ref}))
    assert answer.status_code == 200, answer.text
    assert answer.json()["ref"] == ref and answer.json()["created"] is False


def test_a_record_about_bytes_nobody_sent_is_refused(client, node, whoever):
    whoever(CARLA)
    absent = "sha256:" + "0" * 64
    answer = client.post("/v1/rooms/scavo/objects", headers=HEAD,
                         json=record(object={"sha256": absent}))
    assert answer.status_code == 404
    assert "holds no" in answer.json()["detail"]


# ── who answers for publishing ───────────────────────────────────────────────

def test_the_responsible_is_an_accredited_id_or_the_deposit_is_refused(
        client, node, whoever, monkeypatch):
    whoever(CARLA)
    monkeypatch.setattr(objects_module.accredited_module, "is_accredited",
                        lambda orcid, environ=None: orcid == ANNA)

    refused = deposit(client, record(who={"responsible": BRUNO}))
    assert refused.status_code == 422
    assert BRUNO in refused.json()["detail"] and "accredited" in refused.json()["detail"]

    taken = deposit(client, record(who={"responsible": ANNA}))
    assert taken.status_code == 200, taken.text
    assert taken.json()["responsible"] == ANNA
    assert ANNA in json.dumps(node["corpus"].read()), \
        "who answers for the object is written down, not only checked"


def test_without_a_responsible_the_depositor_answers(client, node, whoever):
    whoever(CARLA)
    answer = deposit(client, record())
    assert answer.status_code == 200, answer.text
    assert answer.json()["responsible"] == CARLA


# ── the ceiling ──────────────────────────────────────────────────────────────

def test_a_lot_too_big_for_one_piece_is_sent_to_the_door_that_resumes(
        client, node, whoever, monkeypatch):
    whoever(CARLA)
    monkeypatch.setattr(objects_module, "SINGLE_POST_LIMIT", 16)
    answer = deposit(client, record(), blob=b"x" * 64)
    assert answer.status_code == 413
    assert "/uploads" in answer.json()["detail"], \
        "a refusal that does not say where to go is a dead end"


# ── the old door ─────────────────────────────────────────────────────────────

def test_the_old_door_says_it_is_deprecated_and_names_its_successor(
        client, node, whoever):
    whoever(CARLA)
    answer = client.put("/v1/rooms/scavo/asset", content=PIXELS, headers=HEAD,
                        params={"media_type": "image/png"})
    assert answer.status_code == 200
    assert answer.headers.get("deprecation") == "true"
    assert "/v1/rooms/scavo/objects" in answer.headers.get("link", "")
    assert answer.headers.get("x-em-removed-in") == "1.8"


# ── the profile ──────────────────────────────────────────────────────────────

def test_the_profile_lists_the_kinds_the_datamodel_declares(client, node, whoever):
    whoever(CARLA)
    answer = client.get("/v1/dtc/profile/em-bucket-dtc/1", headers=HEAD)
    assert answer.status_code == 200
    kinds = {k["kind"]: k["family"] for k in answer.json()["acquisition_kinds"]}
    assert kinds.get("photo") == "capture" and kinds.get("download") == "retrieval"
    assert "the token's identity" in answer.json()["the_depositor"]


# ── a lot is one act ─────────────────────────────────────────────────────────

def test_a_lot_that_already_is_another_kind_of_act_is_refused(client, node, whoever):
    """Measured on 28 November 2026: the register merges this in silence, and
    the file ends up described by somebody else's act."""
    whoever(CARLA)
    first = deposit(client, record(source={"dtc_kind": "photo"},
                                   when={"made_at": "2026-09-14"},
                                   target={"lot_id": "consegna-27"}))
    assert first.status_code == 200, first.text

    mixed = deposit(client, record(source={"dtc_kind": "download",
                                           "retrieved_from": "https://doi.org/10.5281/zenodo.1234567"},
                                   target={"lot_id": "consegna-27"}),
                    blob=b"other bytes entirely")
    assert mixed.status_code == 409, mixed.text
    detail = mixed.json()["detail"]
    assert "photo" in detail and "download" in detail and "consegna-27" in detail


def test_the_same_kind_joins_the_lot(client, node, whoever):
    whoever(CARLA)
    one = deposit(client, record(target={"lot_id": "consegna-27"}))
    two = deposit(client, record(target={"lot_id": "consegna-27"}),
                  blob=b"a second file of the same delivery")
    assert one.status_code == 200 and two.status_code == 200, two.text
    assert two.json()["acquisition_id"] == "consegna-27"


# ── the story of one object, in one read ─────────────────────────────────────

def test_one_read_tells_a_deposited_object_s_whole_story(client, node, whoever):
    whoever(CARLA)
    made = deposit(client, record(source={"dtc_kind": "photo",
                                          "campaign": "Templum Mare 2026"},
                                  when={"made_at": "2026-09-14"}))
    assert made.status_code == 200, made.text
    ref = made.json()["ref"]

    told = client.get(f"/v1/rooms/scavo/objects/{ref}/dtc", headers=HEAD)
    assert told.status_code == 200, told.text
    story = told.json()
    assert story["ref"] == ref and story["held"] is True
    assert story["room"] == "scavo" and story["home"] == "scavo"
    assert story["media_type"] == "image/png"
    assert story["stamp_ref"] is None, "nothing binds a stamp yet, and it says so"
    assert story["version"], "the answer says which version of the register it came from"
    whole = json.dumps(story)
    for said in ("CC-BY-4.0", "photo", "Templum Mare 2026"):
        assert said in whole, f"the story should tell {said!r}"


def test_the_story_of_a_file_this_node_never_saw_says_so_rather_than_404(
        client, node, whoever):
    """«I do not know this file» and «this file has no story» are different
    answers — the same rule the neighbourhood walk already follows."""
    whoever(CARLA)
    told = client.get(f"/v1/rooms/scavo/objects/sha256:{'0' * 64}/dtc", headers=HEAD)
    assert told.status_code == 200, told.text
    assert told.json()["held"] is False
    assert told.json()["neighbourhood"].get("start") is None


def test_the_story_is_told_to_the_people_of_the_room(client, node, whoever):
    whoever(BRUNO)                       # viewer: may read
    made_by_nobody = client.get(f"/v1/rooms/scavo/objects/sha256:{'0' * 64}/dtc",
                                headers=HEAD)
    assert made_by_nobody.status_code == 200

    whoever("0000-0002-9999-9999")       # a stranger to this room
    refused = client.get(f"/v1/rooms/scavo/objects/sha256:{'0' * 64}/dtc",
                         headers=HEAD)
    assert refused.status_code == 403, refused.text


# ── the stamp that speaks for an object ──────────────────────────────────────

def _stamp_for(ref: str, **over) -> dict:
    """The shape s3Dgraphy emits: a `self` block that says which object."""
    stamp = {"stamp_version": 1,
             "self": {"resource_id": "r-1", "digest": ref, "label": "nord.png"},
             "how": {"dtc_kind": "photo", "technique": "fotografia digitale"},
             "declared": {"license": "CC-BY-4.0", "as_of": "2026-11-28"}}
    stamp.update(over)
    return stamp


def test_a_stamp_is_bound_to_its_object_and_the_story_then_carries_it(
        client, node, whoever):
    whoever(CARLA)
    made = deposit(client, record())
    ref = made.json()["ref"]

    bound = client.post(f"/v1/rooms/scavo/objects/{ref}/stamp", headers=HEAD,
                        json=_stamp_for(ref))
    assert bound.status_code == 200, bound.text
    assert bound.json()["bound"] is True
    stamp_ref = bound.json()["stamp_ref"]
    assert stamp_ref.startswith("sha256:") and stamp_ref != ref

    told = client.get(f"/v1/rooms/scavo/objects/{ref}/dtc", headers=HEAD)
    assert told.json()["stamp_ref"] == stamp_ref, \
        "one read of the story carries the stamp, which is the whole point"
    # MICRO-DTC1: the bucket keeps only bytes of files; the stamp is in the index
    assert node["assets"].head(stamp_ref) is None, "the stamp is not in the bucket"
    sent = bound.request.content
    assert stamp_ref == "sha256:" + hashlib.sha256(sent).hexdigest(), \
        "stamp_ref is the sha256 of the bytes RECEIVED, not of a re-dump"


def test_binding_the_same_stamp_twice_is_one_binding(client, node, whoever):
    whoever(CARLA)
    ref = deposit(client, record()).json()["ref"]
    first = client.post(f"/v1/rooms/scavo/objects/{ref}/stamp", headers=HEAD,
                        json=_stamp_for(ref))
    second = client.post(f"/v1/rooms/scavo/objects/{ref}/stamp", headers=HEAD,
                         json=_stamp_for(ref))
    assert first.status_code == 200 and second.status_code == 200, second.text
    assert second.json()["bound"] is False
    assert second.json()["stamp_ref"] == first.json()["stamp_ref"]


def test_another_stamp_over_one_already_there_stays_beside_it(client, node, whoever):
    """Until 25 Dec 2026 this was a 409. Two stamps that contradict each other
    are a discovery, not a conflict (dtcstamp): both stay, and the node says
    they disagree without choosing."""
    whoever(CARLA)
    ref = deposit(client, record()).json()["ref"]
    first = client.post(f"/v1/rooms/scavo/objects/{ref}/stamp", headers=HEAD,
                        json=_stamp_for(ref))
    other = client.post(f"/v1/rooms/scavo/objects/{ref}/stamp", headers=HEAD,
                        json=_stamp_for(ref, how={"dtc_kind": "download"}))
    assert other.status_code == 200, other.text
    assert other.json()["stamps"] == 2 and other.json()["agree"] is False
    told = client.get(f"/v1/rooms/scavo/objects/{ref}/dtc", headers=HEAD).json()
    assert [s["stamp_ref"] for s in told["stamps"]] == [
        first.json()["stamp_ref"], other.json()["stamp_ref"]]
    assert told["agree"] is False and told["disagreements"]


def test_a_stamp_that_speaks_for_another_file_is_refused(client, node, whoever):
    whoever(CARLA)
    ref = deposit(client, record()).json()["ref"]
    wrong = client.post(f"/v1/rooms/scavo/objects/{ref}/stamp", headers=HEAD,
                        json=_stamp_for("sha256:" + "9" * 64))
    assert wrong.status_code == 422, wrong.text
    assert "9" * 8 in wrong.json()["detail"], "the refusal names the file it speaks for"
    assert client.get(f"/v1/rooms/scavo/objects/{ref}/dtc",
                      headers=HEAD).json()["stamp_ref"] is None


def test_a_stamp_for_bytes_this_node_does_not_hold_is_refused(client, node, whoever):
    whoever(CARLA)
    absent = "sha256:" + "0" * 64
    answer = client.post(f"/v1/rooms/scavo/objects/{absent}/stamp", headers=HEAD,
                         json=_stamp_for(absent))
    assert answer.status_code == 404
    assert "the object comes first" in answer.json()["detail"]


def test_binding_a_stamp_takes_editor_or_above(client, node, whoever):
    whoever(CARLA)
    ref = deposit(client, record()).json()["ref"]
    whoever(BRUNO)
    refused = client.post(f"/v1/rooms/scavo/objects/{ref}/stamp", headers=HEAD,
                          json=_stamp_for(ref))
    assert refused.status_code == 403, refused.text


def test_a_register_that_will_not_read_is_not_an_empty_story(client, node,
                                                             whoever, monkeypatch):
    """503, not 200 with nothing in it: a provenance panel that shows «no
    story» for a store that is down is a panel that lies once a day."""
    from app import main as main_module

    class Rotto:
        def graph(self):
            raise OSError("the corpus store is not answering")

        def read_slice(self, digests):
            raise OSError("the corpus store is not answering")

    whoever(CARLA)
    ref = deposit(client, record()).json()["ref"]
    monkeypatch.setattr(main_module, "RESIDENT", Rotto())
    told = client.get(f"/v1/rooms/scavo/objects/{ref}/dtc", headers=HEAD)
    assert told.status_code == 503, told.text
    assert "not the same as" in told.json()["detail"]


# ── un file fatto da un modello porta il modello, preso dal nodo ─────────────

def _receipt(monkeypatch, **over):
    """Una ricevuta vera, messa nel magazzino del nodo come la mette una
    chiamata a `POST /v1/ask`."""
    from app import switchboard as sw

    store = sw.InMemoryUsageStore()
    receipts = sw.Receipts(store)
    monkeypatch.setattr(sw, "RECEIPTS", receipts)
    record = {"model": "mistral-small:24b", "runs_at": "node", "sovereign": True,
              "provider": "ollama", "role": "sheet_and_commands",
              "person": ANNA, "room": "scavo", "at": "2026-11-30T09:00:00Z"}
    record.update(over)
    return receipts.put(record)


def test_a_file_a_model_made_carries_the_model_the_node_measured(
        client, node, whoever, monkeypatch):
    """E.D., 30 novembre 2026: la provenienza nel DTC è obbligatoria per i
    prodotti di un modello — e la scrive il nodo dalla sua ricevuta, non il
    cliente dalla sua parola."""
    whoever(ANNA)
    ref = _receipt(monkeypatch)
    answer = deposit(client, record(transformation={"model_call": ref}))
    assert answer.status_code == 200, answer.text
    acts = answer.json()["acts"]
    assert "derivation" in acts
    told = node["corpus"].read()
    facts = [((n.get("data") or {})) for n in told.get("nodes") or []]
    model_said = [f for f in facts if f.get("model")]
    assert model_said and model_said[0]["model"] == "mistral-small:24b"
    assert model_said[0]["model_sovereign"] is True
    assert model_said[0]["model_call"] == ref


def test_a_receipt_the_node_does_not_remember_is_refused(client, node, whoever,
                                                         monkeypatch):
    whoever(ANNA)
    _receipt(monkeypatch)
    answer = deposit(client, record(
        transformation={"model_call": "2026-11-30:inventata"}))
    assert answer.status_code == 422
    assert "not a call this node remembers" in answer.json()["detail"]
    assert node["assets"].head(_ref(PIXELS)) is None, \
        "una ricevuta che non regge non lascia byte nel magazzino"


def test_a_receipt_of_somebody_else_is_refused(client, node, whoever, monkeypatch):
    whoever(ANNA)
    ref = _receipt(monkeypatch, person=CARLA)
    answer = deposit(client, record(transformation={"model_call": ref}))
    assert answer.status_code == 422
    assert "somebody else" in answer.json()["detail"]


def test_a_receipt_of_another_room_is_refused(client, node, whoever, monkeypatch):
    whoever(ANNA)
    ref = _receipt(monkeypatch, room="un-altro-saggio")
    answer = deposit(client, record(transformation={"model_call": ref}))
    assert answer.status_code == 422
    assert "un-altro-saggio" in answer.json()["detail"]


def test_a_deposit_without_a_model_is_unchanged(client, node, whoever):
    whoever(ANNA)
    answer = deposit(client, record())
    assert answer.status_code == 200
    assert "derivation" not in answer.json()["acts"]


# ── il timbro è di UN file, non del lotto ───────────────────────────────────
#
# Trovato dal lato EMStudio il 30 novembre 2026 (referto BK5 in s3Dgraphy,
# «Per E.D.» punto 2): sette oggetti diversi tornavano con lo stesso
# `stamp_ref`. `_stamp_of` prendeva il primo `dtc_stamp` trovato fra i nodi
# della fetta, e una fetta non è un file solo — `corpus.slice_for` cammina
# sugli archi apposta, quindi il lotto e i file fratelli arrivano con lei.

def _due_file(client):
    """Due depositi nello stesso lotto: byte diversi, quindi impronte diverse,
    e una fetta che li contiene entrambi."""
    uno = deposit(client, record()).json()["ref"]
    altro = deposit(client, record(object={"name": "sud.png"}),
                    blob=PIXELS + b" il secondo file").json()["ref"]
    assert uno != altro
    return uno, altro


def test_il_timbro_di_un_FRATELLO_non_diventa_il_timbro_di_questo_oggetto(
        client, node, whoever):
    whoever(CARLA)
    uno, altro = _due_file(client)
    bound = client.post(f"/v1/rooms/scavo/objects/{uno}/stamp", headers=HEAD,
                        json=_stamp_for(uno))
    assert bound.status_code == 200, bound.text

    mio = client.get(f"/v1/rooms/scavo/objects/{uno}/dtc", headers=HEAD).json()
    suo = client.get(f"/v1/rooms/scavo/objects/{altro}/dtc", headers=HEAD).json()
    assert mio["stamp_ref"] == bound.json()["stamp_ref"]
    assert suo["stamp_ref"] is None, (
        "il secondo file non ha un timbro suo, e il timbro del primo viaggia "
        "nella stessa fetta: dirlo suo sarebbe attribuirgli una dichiarazione "
        "che nessuno ha fatto su di lui")


def test_e_non_IMPEDISCE_a_un_fratello_di_prendere_il_suo(client, node, whoever):
    """Il danno peggiore era in scrittura: `POST …/stamp` fa la stessa domanda
    prima di legare, e il timbro di un fratello rispondeva — così un primo
    timbro legittimo veniva rifiutato con un 409 «ne ha già uno»."""
    whoever(CARLA)
    uno, altro = _due_file(client)
    client.post(f"/v1/rooms/scavo/objects/{uno}/stamp", headers=HEAD,
                json=_stamp_for(uno))
    secondo = client.post(f"/v1/rooms/scavo/objects/{altro}/stamp", headers=HEAD,
                          json=_stamp_for(altro))
    assert secondo.status_code == 200, secondo.text
    assert secondo.json()["bound"] is True
    assert secondo.json()["stamp_ref"] != client.get(
        f"/v1/rooms/scavo/objects/{uno}/dtc", headers=HEAD).json()["stamp_ref"]
