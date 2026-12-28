"""ONE DOOR: an object and its story, in the same request.

Decision of E.D., 27 November 2026. Until today a deposit into a room's bucket
took five acts — a PUT of the bytes, a PUT of the stamp and three acts on the
corpus — and any of them could be forgotten. It usually was. The window between
the first act and the last is exactly the «bytes with no story» this router
closes: here the record is read first, and the bytes enter the store only once
it holds.

The record's shape is **`em-bucket-dtc/1`**, the profile EMStudio already writes
(`frontend/src/bucket-dtc.ts`, `bucketRequest`). The server adopts the client's
profile rather than asking every tool of the ecosystem to learn a second one,
and the same body serves EM Tools, 3DSC, StratiField and a partner's own tool.

Three rules hold whatever a caller declares:

* **the depositor comes from the token**, never from the body — nobody deposits
  in somebody else's name;
* **the minimal fields are minimal for every formalism** (`dtc`, `prov-o`,
  `other`): admitting another vocabulary is not admitting a mute deposit;
* **a refusal is a sentence naming the field**, because a client that is told
  «422» learns nothing it can act on.

What is NOT here, and is not pretended to be: the resumable door for a large
object, and the route that takes an already-emitted `.stamp.json`. Both have
their place in the plan; neither is promised by a field that would always be
null, so `stamp_ref` is absent until the server really links a stamp.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .assets import asset_ref_valid
from . import accredited as accredited_module

#: The profile this router reads. Versioned in its own name: a server that one
#: day reads `em-bucket-dtc/2` must be able to say which one a body speaks.
PROFILE = "em-bucket-dtc/1"

#: The formalisms a caller may declare. `dtc` is recommended because dtcstamp is
#: one file without dependencies; the others are admitted with the same minimum.
FORMALISMS = ("dtc", "prov-o", "other")

#: The ceiling of ONE post, the same 64 MiB `s3dgraphy.room_import` observes for
#: a single PUT. Above it the bytes go through the resumable door; this route
#: does not pretend to stream a lot that needs resuming.
SINGLE_POST_LIMIT = 64 * 1024 * 1024

def _too_big(room_id: str) -> str:
    """Il rifiuto per un deposito troppo grande — e la strada intera.

    Un 413 che nomina solo la porta dei pezzi manda i byte e lascia a terra la
    storia: chi deposita si ritrova il file nel nodo e nessun atto che dica di
    chi è, con che licenza e da dove viene. Le due metà si dicono insieme
    perché insieme si fanno.
    """
    quanto = (f"{SINGLE_POST_LIMIT // (1024 * 1024)} MiB"
              if SINGLE_POST_LIMIT >= 1024 * 1024
              else f"{SINGLE_POST_LIMIT} bytes")
    return (f"over {quanto} this door does not take a deposit in one piece, and "
            f"the road has two halves. The bytes go through "
            f"POST /v1/rooms/{room_id}/uploads, which resumes after a cut; then "
            f"the story comes back to POST /v1/rooms/{room_id}/objects as the "
            f"record ALONE (application/json), with `object.sha256` naming the "
            f"bytes the node now holds. The acts it leaves are the same ones.")


_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_URI = re.compile(r"^https?://\S+$", re.I)
_DOI = re.compile(r"^(doi:)?10\.\d{4,9}/\S+$", re.I)


class ObjectDeposit(BaseModel):
    """What the node answers once the object is in and described."""

    ref: str = Field(description="sha256:<hex> — the object's address")
    created: bool = Field(description="false when the node already held these bytes")
    size: int
    media_type: str
    #: the room these bytes came in through (their home, F1)
    home: Optional[str] = None
    #: the lot the acquisition act landed in, as the register named it
    acquisition_id: Optional[str] = None
    #: who answers for publishing: an accredited iD, or the depositor
    responsible: Optional[str] = None
    #: what the register did, act by act — passed through, never summarised
    acts: Dict[str, Any] = Field(default_factory=dict)
    #: what the depositor should know although nothing was refused — the acts'
    #: own warnings, gathered (e.g. «author without ORCID: kept by name»)
    warnings: List[str] = Field(default_factory=list)
    #: the stamp that came with the bytes (the optional third part `stamp`),
    #: as `POST …/objects/{sha}/stamp` answers it; absent when none came
    stamp: Optional[Dict[str, Any]] = None
    #: the hints that came with the bytes (the optional fourth part `hints`),
    #: as `POST …/objects/{sha}/hints` answers it; absent when none came
    hints: Optional[Dict[str, Any]] = None


class ObjectStory(BaseModel):
    """One object's whole story, in one read."""

    ref: str
    room: str
    #: whether this node HOLDS the bytes. «I do not know this file» and «this
    #: file has no story» are different answers, and both are said here.
    held: bool
    media_type: Optional[str] = None
    size: Optional[int] = None
    #: the room these bytes came in through (F1)
    home: Optional[str] = None
    #: the stamp in the main place (`<file>.stamp.json` when rehydrated): the
    #: one most recently deposited. A place, not a verdict — read `stamps`.
    stamp_ref: Optional[str] = None
    #: EVERY stamp this node keeps for these bytes, oldest deposit first:
    #: `{stamp_ref, covers, deposits: [{room, by, at, via, origin_via}], address}`
    #: (`origin_via`: the road a deposit FIRST came by, null when not known)
    stamps: List[Dict[str, Any]] = Field(default_factory=list)
    #: whether they say the same thing (`dtcstamp.compare_stamps`); null with
    #: fewer than two. Two that disagree both stay: nothing chooses.
    agree: Optional[bool] = None
    #: where they differ: `{path, mine, theirs, mine_says, theirs_says}`
    disagreements: List[Dict[str, Any]] = Field(default_factory=list)
    #: the stamps of SETS (`digest_covers: members`) that name this file
    set_stamps: List[Dict[str, Any]] = Field(default_factory=list)
    #: the history of the file's title and description: who, when, before, after
    words_history: List[Dict[str, Any]] = Field(default_factory=list)
    #: the register's slice about this digest — the shape `GET /v1/corpus` gives
    corpus: Dict[str, Any] = Field(default_factory=dict)
    #: what made it and what it went on to make, the walk `GET
    #: /v1/corpus/neighbourhood` performs
    neighbourhood: Dict[str, Any] = Field(default_factory=dict)
    #: the corpus version both of them came out of
    version: str = ""


def _text(block: Any, key: str) -> str:
    value = (block or {}).get(key) if isinstance(block, dict) else None
    return str(value).strip() if isinstance(value, (str, int, float)) else ""


def _kinds() -> Tuple[Tuple[str, ...], Any]:
    from s3dgraphy.utils.utils import get_dtc_kinds, get_dtc_kind_family

    return tuple(get_dtc_kinds().get("acquisition", ()) or ()), get_dtc_kind_family


def _is_capture(kind: str) -> bool:
    from s3dgraphy.dtc.capture import is_capture

    return bool(is_capture(kind))


def _refusal(record: Dict[str, Any], room_id: str, *, bytes_travel: bool) -> Optional[str]:
    """Why this deposit cannot be written, in one sentence, or None.

    The same rules EMStudio's `dtcProblem` applies before it offers the button,
    said here as well: a client is free to be wrong, a register is not.
    """
    if not isinstance(record, dict):
        return "the `dtc` part is not an object"
    profile = _text(record, "profile")
    if profile != PROFILE:
        return (f"this door reads the profile {PROFILE!r}, and the body declares "
                f"{profile or 'none'!r}: GET /v1/dtc/profile/{PROFILE} says what it holds")
    formalism = _text(record, "formalism") or "dtc"
    if formalism not in FORMALISMS:
        return (f"`formalism` is {formalism!r}: this door reads "
                f"{', '.join(FORMALISMS)}")

    obj = record.get("object") or {}
    if not _text(obj, "media_type"):
        return "`object.media_type` is missing: the register describes a file by what it is"
    if not bytes_travel and not _text(obj, "sha256"):
        return ("no file part and no `object.sha256`: say which bytes this record "
                "is about, or send them")

    source = record.get("source") or {}
    kind = _text(source, "dtc_kind")
    kinds, _family = _kinds()
    if not kind:
        return "`source.dtc_kind` is missing: an object comes from an act, and the act has a kind"
    if kinds and kind not in kinds:
        return (f"`source.dtc_kind` {kind!r} is not in the vocabulary's acquisition "
                f"axis: {', '.join(sorted(kinds))}")
    retrieved = _text(source, "retrieved_from")
    if kind == "download" and not retrieved:
        return "a download says where from: `source.retrieved_from` (a URL or a DOI)"
    if retrieved and not (_URI.match(retrieved) or _DOI.match(retrieved)):
        return (f"`source.retrieved_from` is read as a locator: {retrieved!r} is "
                f"neither a URL nor a DOI — prose belongs in `source.note`")

    made_at = _text(record.get("when"), "made_at")
    if made_at and not _DATE.match(made_at):
        return f"`when.made_at` is a date (YYYY-MM-DD), not {made_at!r}"
    capture = _is_capture(kind)
    if capture and not made_at:
        return ("a capture IS the act that made the bytes, so it says when: "
                "`when.made_at`")

    transformation = record.get("transformation") or {}
    if not capture and (_text(transformation, "technique")
                        or _text(transformation, "software")):
        return ("a technique and a software say how the bytes were MADE: on a "
                "retrieval they would be a false claim — leave `transformation` empty")

    rights = record.get("rights") or {}
    if not _text(rights, "license"):
        return "`rights.license` is missing: bytes nobody may use are bytes nobody will"
    embargo = _text(rights, "embargo_until")
    if embargo and not _DATE.match(embargo):
        return f"`rights.embargo_until` is a date (YYYY-MM-DD), not {embargo!r}"

    target = record.get("target") or {}
    room = _text(target, "room")
    if room and room != room_id:
        return (f"`target.room` says {room!r} and the call was made on {room_id!r}: "
                f"one of the two is a mistake, and the server will not choose")
    return None


def _model_call(record: Dict[str, Any], room_id: str,
                who: Optional[str]) -> Optional[Dict[str, Any]]:
    """The node's own receipt for the model call this file came out of.

    Decided by E.D. on 30 November 2026: a file a model produced carries that
    model in its DTC. The client sends the `call_ref` the switchboard gave it
    (`transformation.model_call`), and the node fills the provenance **from
    its own record of the call** — a provenance a client could write freely is
    a provenance nobody can check.

    Returns None when no call is declared. Raises :class:`ValueError` with the
    sentence when one is declared and does not hold.
    """
    from . import switchboard

    ref = _text(record.get("transformation"), "model_call")
    if not ref:
        return None
    found = switchboard.RECEIPTS.get(ref)
    if not found:
        raise ValueError(
            f"`transformation.model_call` {ref!r} is not a call this node "
            f"remembers: deposit a model's product with the `call_ref` that "
            f"POST /v1/ask gave you, on this node, within its day")
    if who and found.get("person") and found["person"] != who:
        raise ValueError(
            f"the call {ref!r} was made by somebody else: a model's product is "
            f"deposited by the person who asked for it")
    its_room = str(found.get("room") or "")
    if its_room and its_room != room_id:
        raise ValueError(
            f"the call {ref!r} was made in the name of the room {its_room!r} "
            f"and this deposit is in {room_id!r}")
    return found


def _lot_already_is(graph_doc: Dict[str, Any], lot_id: str) -> Optional[str]:
    """The kind of act the register already records for this lot, or None.

    Measured on 28 November 2026: appending an acquisition with an id that
    exists and a DIFFERENT `dtc_kind` is merged in silence — the lot keeps the
    first kind and the new file joins it, with no warning in the answer. So a
    survey and a download deposited under one lot become, in the register, one
    survey. The library is right not to guess which of the two is wrong; the
    door is the place to refuse.
    """
    for node in (graph_doc or {}).get("nodes") or []:
        if str(node.get("id")) != lot_id:
            continue
        kind = (node.get("data") or {}).get("dtc_kind")
        return str(kind) if isinstance(kind, str) and kind.strip() else None
    return None


def _facts(record: Dict[str, Any], responsible: Optional[str]) -> Dict[str, Any]:
    """The acquisition's open block — the facts of the act that are not claims
    about how the bytes were made. Same keys EMStudio writes, so a deposit from
    the desktop and one from a partner's tool read the same in the register."""
    source = record.get("source") or {}
    target = record.get("target") or {}
    transformation = record.get("transformation") or {}
    kind = _text(source, "dtc_kind")
    capture = _is_capture(kind)
    facts: Dict[str, Any] = {}
    for key, value in (("retrieved_from", _text(source, "retrieved_from")),
                       ("source_note", _text(source, "note"))):
        if value:
            facts[key] = value
    made_at = _text(record.get("when"), "made_at")
    if made_at and not capture:
        facts["content_date"] = made_at
    if capture:
        for key, value in (("campaign", _text(source, "campaign")),
                           ("technique", _text(transformation, "technique")),
                           ("software", _text(transformation, "software"))):
            if value:
                facts[key] = value
    if _text(target, "document_id"):
        facts["documents"] = _text(target, "document_id")
    formalism = _text(record, "formalism") or "dtc"
    if formalism != "dtc":
        facts["formalism"] = formalism
        statement = record.get("statement")
        if statement not in (None, "", {}):
            facts["statement"] = statement
    call = record.get("_model_call") if isinstance(record.get("_model_call"), dict) else None
    if call:
        # THE MODEL, AS THE NODE MEASURED IT (30 Nov 2026). Flat keys, like the
        # rest of this block, so the register stays readable by eye.
        facts["model"] = str(call.get("model") or "")
        facts["model_runs_at"] = str(call.get("runs_at") or "")
        facts["model_sovereign"] = bool(call.get("sovereign"))
        facts["model_role"] = str(call.get("role") or "")
        facts["model_called_at"] = str(call.get("at") or "")
        facts["model_called_by"] = str(call.get("person") or "")
        facts["model_call"] = str(call.get("ref") or "")
    if responsible:
        # D8 · who answers for publishing when it is not the depositor. It lives
        # in the act's facts because that is where a fact about the act lives;
        # the register has no field of its own for it yet, and inventing one in
        # the server would be a dialect.
        facts["responsible"] = responsible
    return facts


async def post_object(room_id: str, request: Request) -> ObjectDeposit:
    """Bytes and their provenance in one request.

    **Two shapes, one door.** `multipart/form-data` with the part `dtc` (the
    record, JSON) FIRST and then `file` — the order is required, so that the
    record can be refused before the body is read, and so a streaming parser can
    do exactly that tomorrow without the clients changing. Or
    `application/json`: the record alone, with `object.sha256` of bytes the node
    already holds.

    **Who may**: editor or above in the room. The old `PUT …/asset` asks only for
    a valid token — anybody could put bytes into any room's name — and that is
    one of the reasons this door exists. **Without a role, only the words**
    (MICRO-DTC7): whoever may change a file's words (its author, whoever brought
    it, an editor of its home room) may send its `hints` beside a `dtc` record
    that names bytes already here — no `file`, no `stamp`, and no act of the
    record is written.

    **Nothing enters the store before the record holds.** A refused deposit
    leaves no orphan bytes, which is the property the test asserts by looking at
    the store rather than at the answer.
    """
    from . import uploads
    from . import main as main_module
    from .main import CorpusAct, _acting_role, _record_home, _store_file

    # THE CEILING FIRST, from the length the client declares: refusing after
    # reading 2 GB is not refusing, it is reading 2 GB and then saying no.
    #
    # …and only when BYTES TRAVEL. Measured on 30 November 2026 while proving
    # the long road: the check read the request's length whatever its shape, so
    # a record-ALONE deposit — the second half of that very road — was refused
    # for being longer than a ceiling that is about a file. At 64 MiB nobody
    # would ever have met it; it was wrong all the same, because what this
    # ceiling measures is the file and not the request.
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    declared_length = request.headers.get("content-length") or ""
    if (content_type == "multipart/form-data"
            and declared_length.isdigit()
            and int(declared_length) > SINGLE_POST_LIMIT):
        raise HTTPException(status_code=413, detail=_too_big(room_id))

    # THE ROLE SECOND, before any body: a caller who may not write must not cost
    # a disk write either.
    _acl, _room, role, who = await _acting_role(room_id, request)
    # MICRO-DTC7 · WITHOUT A ROLE, ONLY THE WORDS: an author may bring the
    # `hints` of a file the node holds, beside its `dtc` record, with the right
    # of the act `description` — no bytes, no stamp, no act of the record.
    # The record alone (JSON) carries no words: refused at once, as before.
    words_only = role is None or not getattr(role, "can_write", False)
    if words_only and content_type != "multipart/form-data":
        raise HTTPException(status_code=403,
                            detail=_words_only_refusal(room_id, "deposit"))

    upload = None
    stamp_raw: Optional[bytes] = None
    hints_raw: Optional[bytes] = None
    if content_type == "multipart/form-data":
        form = await request.form()
        items = list(form.multi_items())
        if not items or items[0][0] != "dtc":
            raise HTTPException(
                status_code=400,
                detail="the `dtc` part comes first and the `file` part after it: "
                       "the record is read before the bytes, not beside them")
        raw = items[0][1]
        if not isinstance(raw, str):
            raw = (await raw.read()).decode("utf-8", "replace")
        try:
            record = json.loads(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400,
                                detail=f"the `dtc` part is not JSON: {exc}") from None
        upload = form.get("file")
        if upload is not None and isinstance(upload, str):
            upload = None
        # THE THIRD PART, optional (25 Dec 2026): the `.stamp.json` that sits
        # beside the file, as bytes. Read whole (a stamp is kilobytes) and
        # checked against the file's digest BEFORE the bytes enter the store.
        part = form.get("stamp")
        if part is not None:
            stamp_raw = (part.encode("utf-8") if isinstance(part, str)
                         else await part.read())
        # THE FOURTH PART, optional (MICRO-DTC4): the `.hints.json` beside the
        # file. Its `described` — the current words — is taken after the
        # deposit, if more recent and if the depositor may change them.
        part = form.get("hints")
        if part is not None:
            hints_raw = (part.encode("utf-8") if isinstance(part, str)
                         else await part.read())
        if words_only:
            # nothing but `dtc` and `hints`: no bytes, no stamp, nothing else
            if ({name for name, _v in items} - {"dtc", "hints"}
                    or hints_raw is None):
                raise HTTPException(status_code=403,
                                    detail=_words_only_refusal(room_id, "deposit"))
            return await _deposit_words_only(room_id, record, hints_raw, who, request)
    elif content_type == "application/json":
        try:
            record = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400,
                                detail=f"the body is not JSON: {exc}") from None
    else:
        raise HTTPException(
            status_code=415,
            detail="this door reads multipart/form-data (`dtc` then `file`) or "
                   "application/json (the record alone)")

    refusal = _refusal(record, room_id, bytes_travel=upload is not None)
    if refusal:
        raise HTTPException(status_code=422, detail=refusal)

    # THE MODEL'S PRODUCT, if this is one: the receipt is looked up among the
    # node's own, and nothing enters the store if it does not hold.
    try:
        call = _model_call(record, room_id, who)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if call:
        record = dict(record, _model_call=call)

    # D8 · the responsible is an iD this node has accredited, or nobody.
    who_block = record.get("who") or {}
    responsible = _text(who_block, "responsible") or None
    if responsible and not accredited_module.is_accredited(responsible):
        raise HTTPException(
            status_code=422,
            detail=(f"{responsible} is not accredited on this node, so it cannot "
                    f"be the one who answers for this object: accredit the iD "
                    f"first, or leave `who.responsible` out and the depositor "
                    f"answers"))
    responsible = responsible or who

    obj = record.get("object") or {}
    media_type = _text(obj, "media_type") or "application/octet-stream"

    if upload is not None:
        temp = uploads.SESSIONS.temp_file()
        hasher = hashlib.sha256()
        size = 0
        try:
            with temp.open("wb") as out:
                while True:
                    chunk = await upload.read(1 << 20)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > SINGLE_POST_LIMIT:
                        raise HTTPException(status_code=413,
                                            detail=_too_big(room_id))
                    hasher.update(chunk)
                    out.write(chunk)
            if not size:
                raise HTTPException(status_code=400,
                                    detail="the `file` part is empty: nothing to store")
            digest = hasher.hexdigest()
            declared = _text(obj, "sha256")
            wanted = uploads.normalise_sha256(declared) if declared else None
            if declared and wanted is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"`object.sha256` is not a sha256: {declared!r}")
            if wanted and wanted != digest:
                raise HTTPException(
                    status_code=422,
                    detail=(f"the bytes that arrived are sha256:{digest}, not the "
                            f"sha256:{wanted} the record declares — nothing was "
                            f"stored; send them again"))
            _stamp_holds(stamp_raw, f"sha256:{digest}")
            _read_hints(hints_raw, f"sha256:{digest}")
            info = await _store_file(temp, digest, size, media_type)
        finally:
            uploads.SESSIONS.drop_temp(temp)
        ref = str(info.get("ref") or f"sha256:{digest}")
        created = bool(info.get("created", True))
        size = int(info.get("size") or size)
        media_type = str(info.get("media_type") or media_type)
    else:
        declared = _text(obj, "sha256")
        ref = declared if declared.startswith("sha256:") else f"sha256:{declared}"
        if not asset_ref_valid(ref):
            raise HTTPException(status_code=400,
                                detail=f"not an asset reference: {ref!r} "
                                       f"(expected 'sha256:<hex>')")
        # main's store, not a copy of the import: a test (and an operator's
        # monkeypatch) swaps it in ONE place, and a door reading its own
        # reference would be looking into a different bucket than the gate.
        held = main_module.ASSET_STORE.head(ref)
        if held is None:
            raise HTTPException(
                status_code=404,
                detail=(f"this node holds no {ref}: send the bytes in the same "
                        f"request (the `file` part) — a record about bytes that "
                        f"are not here describes nothing"))
        _stamp_holds(stamp_raw, ref)
        _read_hints(hints_raw, ref)
        created = False
        size = int((held or {}).get("size") or 0) if isinstance(held, dict) else 0
        if not size:
            try:
                size = int(_text(obj, "size_bytes") or 0)
            except ValueError:
                size = 0

    home = _record_home(ref, room_id, who)

    # THE THREE ACTS, in the order a reader needs them: the file exists, whose
    # it is and under which licence, and which lot brought it in. Each one is
    # the library's, through the same adapter `POST /v1/corpus/append` uses, so
    # a deposit made here and one made by hand leave the same register behind.
    def act(**fields: Any) -> Dict[str, Any]:
        one = CorpusAct(**fields)
        try:
            report, _version = main_module.RESIDENT.append(
                one.act, one.model_dump(exclude_none=True), author=who)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        return report or {}

    rights = record.get("rights") or {}
    target = record.get("target") or {}
    source = record.get("source") or {}
    kind = _text(source, "dtc_kind")
    made_at = _text(record.get("when"), "made_at")

    # A LOT IS ONE ACT. Joining a lot whose kind is not this deposit's would be
    # taken in silence by the register (measured), and the file would end up
    # described by somebody else's act.
    #
    # …and by NAME too (E.D., 14 Dec 2026): the same `lot_name` gathers files
    # into one acquisition on purpose, so a photo and a plan under one name were
    # fused in silence exactly as by id. The id a name designates is asked of
    # the library — the rule `bucket_acquisition` itself uses — never rebuilt
    # here: a copy of the rule would be a second lot the day the rule changes.
    lot_id = _text(target, "lot_id")
    lot_name = _text(target, "lot_name")
    if lot_id:
        lot_said, lot_key = f"the lot {lot_id!r}", lot_id
    elif lot_name:
        try:
            from s3dgraphy.dtc import named_acquisition_id
        except ImportError:   # a library older than the rule (≤ 1.6.0.dev194):
            named_acquisition_id = None   # the deposit goes on unchecked, as before
        register = main_module.RESIDENT.graph()[0] if named_acquisition_id else None
        lot_said = f"the lot named {lot_name!r}"
        lot_key = named_acquisition_id(register, lot_name) if register is not None \
            else None
    else:
        lot_said = lot_key = None
    if lot_key:
        was = _lot_already_is(main_module.RESIDENT.read(), lot_key)
        if was and was != kind:
            raise HTTPException(
                status_code=409,
                detail=(f"{lot_said} is a {was!r} and this deposit is a "
                        f"{kind!r}: a lot is one act, so either send this file "
                        f"under a lot of its own or say the same kind"))

    acts: Dict[str, Any] = {}
    acts["resource"] = act(act="resource", checksum=ref, media_type=media_type,
                           name=_text(obj, "name") or None,
                           size=size or None, residency="resident")
    acts["attribution"] = act(act="attribution", checksum=ref,
                              author=_text(who_block, "author_orcid") or None,
                              author_name=_text(who_block, "author") or None,
                              license=_text(rights, "license"),
                              embargo=_text(rights, "embargo_until") or None,
                              reason=_text(rights, "embargo_reason") or None,
                              at=made_at if _is_capture(kind) else None)
    acquisition = act(act="acquisition", resources=[ref], dtc_kind=kind,
                      acquisition_id=_text(target, "lot_id") or None,
                      name=_text(target, "lot_name") or None,
                      metadata=_facts(record, responsible) or None,
                      at=made_at if _is_capture(kind) else None)
    acts["acquisition"] = acquisition

    # …and, when a model made these bytes, the act that says so. A derivation,
    # because that is what the register already calls «this came out of that»:
    # the tool is the model, and the facts are the node's measurement of the
    # call, not the client's claim about it.
    if call:
        acts["derivation"] = act(act="derivation", output=ref,
                                 inputs=[acquisition.get("id") or ref],
                                 tool=str(call.get("model") or ""),
                                 process_id=str(call.get("ref") or "") or None)

    lot = acquisition.get("acquisition_id") or acquisition.get("id") \
        or (_text(target, "lot_id") or None)
    warnings: List[str] = []
    for report in acts.values():
        for said in (report or {}).get("warnings") or []:
            if isinstance(said, str) and said not in warnings:
                warnings.append(said)
    stamped = (_dissolve_here(stamp_raw, ref, room_id, who, via="upload").model_dump()
               if stamp_raw is not None else None)
    hinted = None
    if hints_raw is not None:
        hinted = (await _take_hints(_read_hints(hints_raw, ref) or {}, ref, who,
                                    request)).model_dump()
    return ObjectDeposit(ref=ref, created=created, size=size,
                         media_type=media_type, home=home,
                         acquisition_id=lot if isinstance(lot, str) else None,
                         responsible=responsible, acts=acts, warnings=warnings,
                         stamp=stamped, hints=hinted)


async def _deposit_words_only(room_id: str, record: Dict[str, Any],
                              hints_raw: bytes, who: Optional[str],
                              request: Request) -> ObjectDeposit:
    """The deposit of somebody without a role in the room (MICRO-DTC7): the
    record only NAMES the bytes (`object.sha256`, held here), and only the
    hints' words are taken — no act of the record is written, nothing enters
    the store, no stamp, no home."""
    from . import main as main_module

    obj = record.get("object") if isinstance(record, dict) else None
    declared = _text(obj or {}, "sha256")
    ref = declared if declared.startswith("sha256:") else f"sha256:{declared}"
    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {ref!r} "
                                   f"(expected 'sha256:<hex>')")
    await _may_send_words_only(room_id, ref, who, request, door="deposit")
    held = main_module.ASSET_STORE.head(ref)
    if held is None:
        raise HTTPException(
            status_code=404,
            detail=(f"this node holds no {ref}: the words of a file are taken "
                    f"for bytes the node already holds"))
    register = _read_hints(hints_raw, ref) or {}
    hinted = (await _take_hints(register, ref, who, request)).model_dump()
    size = int(held.get("size") or 0) if isinstance(held, dict) else 0
    media_type = (str(held.get("media_type") or "") if isinstance(held, dict) else "") \
        or "application/octet-stream"
    return ObjectDeposit(
        ref=ref, created=False, size=size, media_type=media_type,
        warnings=["without a role in this room only the words were taken (the "
                  "`hints`): the record's acts were not written"],
        hints=hinted)


def _stamp_holds(raw: Optional[bytes], ref: str) -> None:
    """The third part of a deposit is a stamp OF THESE BYTES, or the deposit is
    refused before anything is stored."""
    if raw is None:
        return
    from . import stamp_index

    try:
        facts = stamp_index.read_facts(raw)
    except stamp_index.StampRefused as exc:
        raise HTTPException(status_code=422,
                            detail=f"the `stamp` part: {exc} — nothing was stored") from None
    if facts["digest"] != stamp_index.hex_of(ref):
        raise HTTPException(
            status_code=422,
            detail=(f"the `stamp` part speaks for sha256:{facts['digest']} and the "
                    f"bytes are {ref}: a stamp travels with the file it names — "
                    f"nothing was stored"))


async def get_object_story(room_id: str, sha: str, request: Request) -> ObjectStory:
    """Everything the node can say about one object, in one request.

    Written on 28 November 2026 because EMStudio had to ask three times — the
    register's slice, the walk, and the store — to show one file's provenance,
    and a client that must join three answers is a client that will join them
    differently from the next one.

    **Who may**: somebody who has a role in the room. The bytes are not here,
    only what is said about them, but what is said about them names people and
    licences, and a room is where that belongs.

    `stamp_ref` is null until a stamp has been bound to the object: the binding
    arrives with `POST …/objects/{sha}/stamp`, and until then EMStudio keeps
    sending the stamp as a file of its own — which is honest, and which this
    field will make unnecessary rather than pretend to have done.
    """
    from s3dgraphy.dtc import neighbourhood_of_digest
    from s3dgraphy.dtc.neighbourhood import DEFAULT_HOPS

    from . import main as main_module
    from .main import _acting_role

    _acl, _room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(
            status_code=403,
            detail=f"the story of a file in {room_id} is told to the people of "
                   f"that room")

    ref = sha if str(sha).startswith("sha256:") else f"sha256:{sha}"
    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {ref!r} "
                                   f"(expected 'sha256:<hex>')")
    digest = ref.split(":", 1)[1]

    held = main_module.ASSET_STORE.head(ref)
    # «I cannot read the register» is not «there is nothing in the register»,
    # and a client that cannot tell them apart will show an empty provenance
    # panel for a store that is down (asked for by EMStudio, 28 Nov 2026).
    try:
        graph, version = main_module.RESIDENT.graph()
        walk = neighbourhood_of_digest(graph, digest, hops=DEFAULT_HOPS)
        slice_ = main_module.RESIDENT.read_slice([digest])
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — whatever a store fails with
        raise HTTPException(
            status_code=503,
            detail=(f"this node cannot read its register right now ({exc}): "
                    f"the story of {ref} is unknown, which is not the same as "
                    f"empty")) from None

    from . import asset_homes as homes_module

    home = homes_module.ASSET_HOMES.home(ref)
    told = {"graph": slice_} if not isinstance(slice_, dict) else slice_
    kept, agree, found, sets, words = _stamps_told(room_id, digest)
    return ObjectStory(
        ref=ref, room=room_id, held=held is not None,
        media_type=(held or {}).get("media_type") if isinstance(held, dict) else None,
        size=(held or {}).get("size") if isinstance(held, dict) else None,
        home=home, stamp_ref=kept[-1]["stamp_ref"] if kept else None,
        stamps=kept, agree=agree, disagreements=found, set_stamps=sets,
        words_history=words,
        corpus=told, neighbourhood=walk, version=version)


def _stamp_address(room_id: str, digest: str, stamp_sha: str) -> str:
    return f"/v1/rooms/{room_id}/objects/sha256:{digest}/stamp/sha256:{stamp_sha}"


def _stamp_row(room_id: str, entry: Dict[str, Any]) -> Dict[str, Any]:
    return {"stamp_ref": f"sha256:{entry['stamp_sha256']}",
            "digest": f"sha256:{entry['digest']}",
            "covers": entry.get("covers") or "artifact",
            "size": len(entry.get("raw") or b""),
            "deposits": list(entry.get("deposits") or []),
            "address": _stamp_address(room_id, entry["digest"], entry["stamp_sha256"])}


def _stamps_told(room_id: str, digest: str):
    """The index's part of a story: the stamps, whether they agree, the sets
    that name the file, and the history of its words. An index that will not
    read is a 503, like the register: «unknown» is not «none»."""
    from . import stamp_index

    try:
        entries = stamp_index.rehydrate(digest)
        agree, found = stamp_index.agreement(entries)
        sets = stamp_index.index().sets_naming(stamp_index.hex_of(digest))
        words = stamp_index.index().descriptions(stamp_index.hex_of(digest))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — whatever an index fails with
        raise HTTPException(
            status_code=503,
            detail=(f"this node cannot read its stamp index right now ({exc}): "
                    f"the stamps of sha256:{digest} are unknown, which is not the "
                    f"same as none")) from None
    return ([_stamp_row(room_id, e) for e in entries], agree, found,
            [_stamp_row(room_id, e) for e in sets], words)


class StampBound(BaseModel):
    """What the node answers once a stamp has been dissolved into its index."""

    ref: str = Field(description="the object (or the set) the stamp is about")
    stamp_ref: str = Field(description="sha256 of the stamp's bytes AS RECEIVED: its key in the index")
    created: bool = Field(description="false when this node already kept these exact bytes")
    bound: bool = Field(description="false when this person had already brought this stamp through this room: nothing was added")
    #: `artifact` (one file) or `members` (a set of files, a folder)
    covers: str = "artifact"
    #: how many stamps this node now keeps for the same digest
    stamps: int = 1
    #: whether they say the same thing (`dtcstamp.compare_stamps`); null with one
    agree: Optional[bool] = None
    #: a set's stamp: the members it names that this node holds
    members_here: List[str] = Field(default_factory=list)
    #: what the depositor should know although nothing was refused
    note: Optional[str] = None
    #: the words the stamp gave the resource, when its title or description were
    #: empty (`self.label`, `self.description`): `{name?, description?}`
    filled: Dict[str, str] = Field(default_factory=dict)


def _stamp_refusal(exc: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


def _fill_words(ref: str, said: Dict[str, Any], who: Optional[str]) -> Dict[str, str]:
    """`self.label` and `self.description` give the resource its title and its
    description **only where they are empty** (E.D., 25 Dec 2026). The stamp is
    a signed, immutable record; the words a reader searches by live on the
    node's resource, and once somebody has written them a stamp does not
    overwrite them. Through the register's own act, `description`."""
    from . import main as main_module

    title, description = said.get("title"), said.get("description")
    if not title and not description:
        return {}
    try:
        report, _version = main_module.RESIDENT.append(
            "description", {"checksum": ref, "name": title,
                            "description": description, "only_if_empty": True},
            author=who)
    except (LookupError, ValueError):
        return {}                     # no resource to fill: a set, or bytes not described
    filled = {k: v for k, v in ((report or {}).get("filled") or {}).items() if v}
    if filled:
        _note_words(ref, report, who, via="stamp")
    return filled


def _note_words(ref: str, report: Dict[str, Any], who: Optional[str], *, via: str,
                declared: Optional[Dict[str, str]] = None) -> None:
    """The history of a resource's words: who, when, the text before.

    `declared` (words that came in a file's hints, MICRO-DTC4): the author and
    the moment the hints declare, kept AS DECLARED beside the signer (`by`,
    the token) — `declared_by`, `declared_at`."""
    from . import stamp_index

    entry = {"by": who or "", "at": stamp_index._now(), "via": via,
             "before": report.get("before") or {}, "after": report.get("after") or {}}
    if declared:
        if declared.get("by"):
            entry["declared_by"] = declared["by"]
        if declared.get("when"):
            entry["declared_at"] = declared["when"]
    stamp_index.index().note_description(stamp_index.hex_of(ref), entry)


def _dissolve_here(raw: bytes, ref: str, room_id: str, who: Optional[str], *,
                   via: str) -> StampBound:
    """One stamp into the index, its words onto the resource, and the answer."""
    from . import main as main_module
    from . import stamp_index

    try:
        got = stamp_index.dissolve(raw, room=room_id, who=who, via=via, expect=ref)
    except stamp_index.StampRefused as exc:
        raise _stamp_refusal(exc) from None
    kept = stamp_index.rehydrate(ref)
    agree, _found = stamp_index.agreement(kept)
    here: List[str] = []
    note = None
    if got["covers"] == stamp_index.MEMBERS:
        here = [f"sha256:{m}" for m in got["members"]
                if main_module.ASSET_STORE.head(f"sha256:{m}") is not None]
        if not here:
            note = ("none of the files this stamp names is on this node: it is "
                    "kept, and it will speak for them when they arrive")
    filled = _fill_words(ref, got, who) if got["covers"] != stamp_index.MEMBERS else {}
    if agree is False:
        note = ((note + " — ") if note else "") + (
            f"this node keeps {len(kept)} stamps for {ref} and they do not say the "
            f"same thing: both stay, GET …/objects/{{sha}}/dtc says where they differ")
    return StampBound(ref=ref, stamp_ref=f"sha256:{got['stamp_sha256']}",
                      created=got["created"], bound=got["deposited"],
                      covers=got["covers"], stamps=len(kept), agree=agree,
                      members_here=here, note=note, filled=filled)


def _covers_of(raw: bytes) -> Optional[str]:
    from . import stamp_index

    try:
        return stamp_index.read_facts(raw)["covers"]
    except stamp_index.StampRefused:
        return None


async def post_object_stamp(room_id: str, sha: str, request: Request) -> StampBound:
    """Dissolve an already-emitted stamp into this node's index.

    The stamp is a `.stamp.json` somebody else emitted — EM Tools, 3DSC, the
    EMStudio bridge — and the node does not make one: emitting is the tool's
    act. What the node does is KEEP THE BYTES AS THEY CAME, in its index
    (`app/stamp_index.py`, decision of E.D. 25 Dec 2026), and nowhere else:
    not in the bucket, and never re-serialized. `stamp_ref` is the sha256 of
    those bytes.

    **Accepted by digest.** The stamp says which object it is about
    (`self.digest`); if that is not the object in the path, it is refused.

    **Two different stamps for one object both stay** — a contradiction is a
    discovery, not a conflict: no 409. The answer says how many the node keeps
    and whether they agree. The same stamp again from the same person through
    the same room adds nothing (`bound: false`).

    **A set's stamp** (`digest_covers: members`) is taken without an object of
    that digest — a folder has no bytes of its own — and is linked to the
    members it names; when none of them is here, the answer says so.

    **Who may**: editor or above in the room, as for a deposit.
    """
    from . import main as main_module
    from .main import _acting_role

    _acl, _room, role, who = await _acting_role(room_id, request)
    if role is None or not getattr(role, "can_write", False):
        raise HTTPException(
            status_code=403,
            detail=f"binding a stamp in {room_id} takes editor or above")

    ref = sha if str(sha).startswith("sha256:") else f"sha256:{sha}"
    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {ref!r} "
                                   f"(expected 'sha256:<hex>')")
    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="the body is the stamp, and it is empty")
    covers = _covers_of(raw)
    if covers != "members" and main_module.ASSET_STORE.head(ref) is None:
        raise HTTPException(
            status_code=404,
            detail=(f"this node holds no {ref}: a stamp speaks for an object, "
                    f"so the object comes first (a set's stamp, "
                    f"`digest_covers: members`, is the exception)"))
    return _dissolve_here(raw, ref, room_id, who, via="upload")


def _stamp_of(slice_: Dict[str, Any], ref: str) -> Optional[str]:
    """The stamp bound to THIS object in the register, when one is.

    Reads `data.dtc_stamp` off the resource node whose `data.checksum` is the
    digest asked for — and the second half of that sentence is the whole fix.

    **Measured on 30 November 2026 from the EMStudio side** (referto BK5,
    «Per E.D.» punto 2): this function used to return the first `dtc_stamp`
    found among the slice's nodes, whichever resource it belonged to. A slice
    is not one file: `corpus.slice_for` walks the DTC edges outward on purpose,
    so the lot and its sibling files come with it, and seven different objects
    came back wearing the same `stamp_ref`.

    The reading was the smaller harm. `POST …/stamp` asks this same question
    before binding, and a brother's stamp answered it: a first, legitimate
    stamp could be refused with a 409 saying the object «already has one».
    """
    wanted = str(ref or "").rsplit(":", 1)[-1].strip().lower()
    for node in (slice_ or {}).get("nodes") or []:
        data = node.get("data")
        if not isinstance(data, dict):
            continue
        mine = str(data.get("checksum") or "").rsplit(":", 1)[-1].strip().lower()
        if not wanted or mine != wanted:
            continue
        value = data.get("dtc_stamp")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


# ── THE CURRENT WORDS travel in the hints (MICRO-DTC4) ───────────────────────
#
# The stamp is a record and stays identical byte for byte. The node's resource
# keeps the current title and description; when they differ from the stamp's,
# they leave beside it in `<file>.hints.json`, under `described` (dtcstamp's
# rule), and come back the same way. Never an empty file.

def _resource_words(digests: Sequence[str]) -> Dict[str, Dict[str, str]]:
    """The current words of each digest's resource in the register:
    `{hex: {name, description}}`, a placeholder name read as no name. A digest
    with no resource is absent."""
    from . import main as main_module
    from .corpus import _digest_of, _placeholder_name

    wanted = {str(d).rsplit(":", 1)[-1].lower() for d in digests}
    graph, _version = main_module.RESIDENT.graph()
    out: Dict[str, Dict[str, str]] = {}
    for node in graph.nodes:
        data = getattr(node, "data", None)
        if not isinstance(data, dict):
            continue
        h = _digest_of(data.get("checksum"))
        if not h or h not in wanted or h in out:
            continue
        name = str(getattr(node, "name", "") or "")
        text = str(data.get("description") or getattr(node, "description", "") or "")
        out[h] = {"name": "" if _placeholder_name(name, h, node.node_id) else name.strip(),
                  "description": text.strip()}
    return out


def _words_moment(history: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    """Who wrote the current words and when: the last entry of the history,
    the declared author and moment when the words came in hints."""
    if not history:
        return {}
    last = history[-1]
    out = {}
    by = last.get("declared_by") or last.get("by")
    when = last.get("declared_at") or last.get("at")
    if by:
        out["by"] = str(by)
    if when:
        out["when"] = str(when)
    return out


def _current_described(words: Optional[Dict[str, str]],
                       history: Sequence[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """The node's words as a `described` entry, or None when it says nothing.

    **[DTC4]** An empty title is no title (the stamp's stands). An empty
    description is a word only when somebody emptied it: the last change of
    the description in the history went to `""`."""
    if not words:
        return None
    entry: Dict[str, str] = {}
    if words.get("name"):
        entry["label"] = words["name"]
    if words.get("description"):
        entry["description"] = words["description"]
    else:
        for h in reversed(list(history)):
            was = (h.get("before") or {}).get("description") or ""
            now = (h.get("after") or {}).get("description") or ""
            if was != now:
                if not now:
                    entry["description"] = ""
                break
    if not entry:
        return None
    entry.update(_words_moment(history))
    return entry


def _hints_out(digests: Sequence[str],
               found: Dict[str, List[Dict[str, Any]]]) -> Tuple[Dict[str, bytes], bool]:
    """`{hex: bytes of <file>.hints.json}` for the digests whose current words
    differ from their main stamp's (the most recently deposited, the one at
    `<file>.stamp.json`) — or, with no stamp, that have words at all. The
    second value is true when the register could not be read: the stamps still
    leave, the words are unknown."""
    from . import stamp_index

    try:
        words = _resource_words(digests)
    except Exception:  # noqa: BLE001 — a register that will not read: words unknown
        return {}, True
    out: Dict[str, bytes] = {}
    for d in digests:
        if d not in words:
            continue
        history = stamp_index.index().descriptions(d)
        described = _current_described(words[d], history)
        if described is None:
            continue
        entries = found.get(d) or []
        stamp = None
        if entries:
            try:
                stamp = json.loads(bytes(entries[-1]["raw"]).decode("utf-8"))
            except ValueError:
                stamp = None
        if stamp_index.described_differs(stamp, described.get("label"),
                                         described.get("description")):
            out[d] = stamp_index.hints_bytes(d, described)
    return out, False


def _hints_address(room_id: str, digest: str) -> str:
    return f"/v1/rooms/{room_id}/objects/sha256:{digest}/hints"


class HintsTaken(BaseModel):
    """What the node did with the words a file's hints brought back."""

    ref: str = Field(description="the object the hints are about")
    #: the `described` entry as the hints declare it (author and moment
    #: included, kept as declared); null when they carried none
    described: Optional[Dict[str, str]] = None
    applied: bool = Field(default=False, description="whether the node's words changed")
    #: the words that changed: `{name?, description?}`
    changed: Dict[str, str] = Field(default_factory=dict)
    #: why nothing changed, when nothing did
    note: Optional[str] = None


def _read_hints(raw: Optional[bytes], ref: str) -> Optional[Dict[str, Any]]:
    """A `<file>.hints.json` that came with a file: a JSON object, and if it
    names a digest, the file's. Only `described` is read — the places in
    `seen` and `from` are the depositor's, and the node does not keep them."""
    if raw is None:
        return None
    try:
        register = json.loads(bytes(raw).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422,
                            detail=f"the hints are not JSON ({exc}) — nothing was stored") from None
    if not isinstance(register, dict):
        raise HTTPException(status_code=422,
                            detail="the hints are a JSON object (`{hints, digest, seen, …}`) "
                                   "— nothing was stored")
    named = register.get("digest")
    if named and str(named).rsplit(":", 1)[-1].strip().lower() != \
            str(ref).rsplit(":", 1)[-1].strip().lower():
        raise HTTPException(
            status_code=422,
            detail=(f"the hints speak for {named} and the bytes are {ref}: hints "
                    f"travel with the file they name — nothing was stored"))
    return register


async def _take_hints(register: Dict[str, Any], ref: str, who: Optional[str],
                      request: Request) -> HintsTaken:
    """`described` updates the resource's words **only if it is more recent**
    than the node's, and only if the caller may change them (the rule of
    DTC1, `_may_describe`); otherwise the answer says why. The token signs;
    the author the hints declare is kept as declared."""
    from starlette.concurrency import run_in_threadpool

    from . import main as main_module
    from . import stamp_index

    described = stamp_index.described_entry(register.get("described"))
    out = HintsTaken(ref=ref, described=described)
    if not described or not ({"label", "description"} & set(described)):
        out.note = "these hints carry no words (`described`): nothing to take"
        return out
    h = stamp_index.hex_of(ref)
    words = _resource_words([h]).get(h)
    if words is None:
        out.note = (f"no resource with {ref} in this node's register: a file's "
                    f"words are taken after it is registered")
        return out
    history = stamp_index.index().descriptions(h)
    mine = _words_moment(history).get("when")
    if not stamp_index.described_is_newer(mine, described):
        out.note = (("these words carry no `when`, so they cannot be more recent "
                     "than anything: the node's stay")
                    if not described.get("when") else
                    (f"the node's words are more recent ({mine}) than these "
                     f"({described['when']}): the node's stay"))
        return out
    label = described.get("label")
    text = described.get("description")
    same_title = not (label and label.strip()) or label.strip() == words["name"]
    same_text = text is None or text.strip() == words["description"]
    if same_title and same_text:
        out.note = "these are already the node's words"
        return out
    try:
        await main_module._may_describe(ref, who, request)
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        out.note = str(exc.detail)
        return out
    payload = {"checksum": ref,
               "name": label.strip() if label and label.strip() else None,
               "description": text}
    try:
        report, _version = await run_in_threadpool(
            main_module.RESIDENT.append, "description", payload, author=who)
    except (LookupError, ValueError) as exc:
        out.note = str(exc)
        return out
    if (report or {}).get("changed"):
        _note_words(ref, report, who, via="hints", declared=described)
        out.applied = True
        out.changed = {k: v for k, v in (report.get("filled") or {}).items()}
    else:
        out.note = "these are already the node's words"
    return out


#: MICRO-DTC7 · what somebody without a role in the room hears when they bring
#: more than the words (or may not change them either)
def _words_only_refusal(room_id: str, door: str) -> str:
    return (f"{'depositing in' if door == 'deposit' else 'bringing a file’s hints back to'} "
            f"{room_id} takes editor or above. Without a role here, the author of a "
            f"file (or whoever brought it, or an editor of its home room) may send "
            f"its WORDS only — the `hints` "
            f"{'part beside the `dtc` record, and no `file` or `stamp`' if door == 'deposit' else 'body'}"
            f" — with the same right as the act `description`")


async def _may_send_words_only(room_id: str, ref: str, who: Optional[str],
                               request: Request, *, door: str) -> None:
    """The door for somebody WITHOUT a role in the room (MICRO-DTC7, point 3):
    the right of the act `description` (`main._may_describe`), or a 403 that
    says what a role-less author may send. Asked before anything is taken."""
    from . import main as main_module
    try:
        await main_module._may_describe(ref, who, request)
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        raise HTTPException(status_code=403,
                            detail=_words_only_refusal(room_id, door)) from None


async def post_object_hints(room_id: str, sha: str, request: Request) -> HintsTaken:
    """A file's `<file>.hints.json`, back to the node: its `described` (the
    current title and description, dtcstamp's rule) changes the resource's
    words if it is more recent than the node's and if the caller may change
    them; otherwise the answer says why, and nothing changes. The token signs;
    the author the hints declare is kept as declared in the history
    (`…/dtc`, `words_history`). `seen` and `from` are not kept: they are the
    depositor's places.

    **Who may send**: editor or above in the room, as for a stamp — **or
    whoever may change the file's words** (MICRO-DTC7, E.D. 25 Dec 2026): an
    author, whoever brought the bytes, an editor of its home room, with the
    same right as the act `description`, even without a role in this room.
    Only the words: this route takes nothing else. **Who may change the
    words**: as for the act `description` (home room's editors, whoever
    brought the bytes, the authors)."""
    from .main import _acting_role

    _acl, _room, role, who = await _acting_role(room_id, request)
    ref = f"sha256:{_ref_hex(sha)}"
    if role is None or not getattr(role, "can_write", False):
        await _may_send_words_only(room_id, ref, who, request, door="hints")
    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="the body is the hints, and it is empty")
    register = _read_hints(raw, ref)
    return await _take_hints(register or {}, ref, who, request)


async def get_object_hints(room_id: str, sha: str, request: Request):
    """`<file>.hints.json` as the node would put it beside the file: the
    current words (`described`), **only when** they differ from the stamp's —
    otherwise 404, because an empty file is never written. Same gates as the
    stamp."""
    from fastapi.responses import Response
    from . import stamp_index

    digest = _ref_hex(sha)
    entries = stamp_index.rehydrate(digest)
    await _stamp_gate(room_id, _gated_digests(entries, digest), request)
    hints, unknown = _hints_out([digest], {digest: entries})
    if unknown:
        raise HTTPException(
            status_code=503,
            detail=(f"this node cannot read its register right now: the words of "
                    f"sha256:{digest} are unknown, which is not the same as none"))
    if digest not in hints:
        raise HTTPException(
            status_code=404,
            detail=(f"the words of sha256:{digest} are its stamp's (or it has "
                    f"none): no hints to write"))
    return Response(content=hints[digest], media_type="application/json")


# ── REHYDRATE: the stamps come back out, byte for byte ────────────────────────

#: The most digests one zip is asked for. A room's whole shelf comes in pages.
MAX_STAMPS_PER_ZIP = 1000


async def _stamp_gate(room_id: str, digests: List[str], request: Request) -> None:
    """Who may read a stamp: who may read the story (`…/dtc`, a role in the
    room) AND, file by file, whoever the FILE's own gates let through — the
    embargo, the register's rights, the room's default (D-C). A stamp names
    people and says where bytes came from; under embargo it follows the bytes.
    For a set, every member it names is asked. No new rule: the gates of
    `GET …/asset/{ref}`, called in the same order."""
    from . import main as main_module

    _acl, _room, role, _who = await main_module._acting_role(room_id, request)
    if role is None:
        raise HTTPException(
            status_code=403,
            detail=f"the stamps of the files in {room_id} are for the people of that room")
    await main_module._room_to_read(room_id)
    for digest in digests:
        ref = f"sha256:{digest}"
        citing: Dict[str, Dict[str, Any]] = {}
        rights = await main_module._rights_seen_anywhere(room_id, ref, request,
                                                         citing=citing)
        rights = await main_module._corpus_gate(ref, request, door=room_id,
                                                room_rights=rights)
        await main_module._participants_gate(room_id, ref, request,
                                             rights=rights, citing=citing)


def _gated_digests(entries: List[Dict[str, Any]], digest: str) -> List[str]:
    out = [digest]
    for e in entries:
        for member in e.get("members") or []:
            if member not in out:
                out.append(member)
    return out


def _ref_hex(sha: str) -> str:
    from . import stamp_index

    h = stamp_index.hex_of(sha)
    if not h:
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {sha!r} "
                                   f"(expected 'sha256:<hex>')")
    return h


def _safe_asset_name(name: Any, digest: str) -> str:
    text = str(name or "").strip()
    if not text:
        return digest
    if ("/" in text or "\\" in text or text.startswith(".")
            or any(ord(c) < 32 for c in text)):
        raise HTTPException(
            status_code=422,
            detail=f"{text!r} is not a file name: a name, not a path, and not hidden")
    return text


async def get_object_stamp(room_id: str, sha: str, request: Request,
                           name: Optional[str] = None):
    """The stamp of a file, **byte for byte as it was deposited**.

    One stamp: its bytes (`application/json`), the `.stamp.json` to put beside
    the file. **Several** (two that contradict each other, say): `300 Multiple
    Choices` with the list — every stamp with its address, and the name each
    takes on disk by dtcstamp's rule (`<file>.stamp.json` for the most recently
    deposited, `<file>.stamp.json.also-<h8>` for the others; `?name=` is the
    file's name, the digest otherwise) and whether they agree. None: 404.

    **Who may**: as `…/dtc`, and the file's own gates (`_stamp_gate`).
    """
    from fastapi.responses import JSONResponse, Response
    from . import stamp_index

    digest = _ref_hex(sha)
    entries = stamp_index.rehydrate(digest)
    await _stamp_gate(room_id, _gated_digests(entries, digest), request)
    if not entries:
        raise HTTPException(status_code=404,
                            detail=f"this node keeps no stamp for sha256:{digest}")
    asset_name = _safe_asset_name(name, digest)
    hints, unknown = _hints_out([digest], {digest: entries})
    if len(entries) == 1:
        e = entries[0]
        headers = {"X-Stamp-Ref": f"sha256:{e['stamp_sha256']}",
                   "ETag": f'"sha256:{e["stamp_sha256"]}"'}
        if digest in hints:
            headers["Link"] = f'<{_hints_address(room_id, digest)}>; rel="describedby"'
            headers["X-Hints"] = asset_name + stamp_index.HINTS_SUFFIX
        elif unknown:
            headers["X-Hints"] = "unknown"
        return Response(content=e["raw"], media_type="application/json",
                        headers=headers)
    main = asset_name + stamp_index.STAMP_SUFFIX
    layout = stamp_index.sidecar_layout(main, [e["raw"] for e in entries])
    by_bytes = {bytes(e["raw"]): e for e in entries}
    agree, found = stamp_index.agreement(entries)
    rows = []
    for file_name, raw in layout:
        row = _stamp_row(room_id, by_bytes[bytes(raw)])
        row["name"] = file_name
        rows.append(row)
    told_hints = ({"name": asset_name + stamp_index.HINTS_SUFFIX,
                   "address": _hints_address(room_id, digest)}
                  if digest in hints else ("unknown" if unknown else None))
    return JSONResponse(status_code=300, content={
        "ref": f"sha256:{digest}", "agree": agree, "disagreements": found,
        "stamps": rows, "hints": told_hints})


async def get_object_stamp_one(room_id: str, sha: str, stamp: str,
                               request: Request):
    """One of the stamps of a file, by its own sha256: its bytes."""
    from fastapi.responses import Response
    from . import stamp_index

    digest = _ref_hex(sha)
    wanted = _ref_hex(stamp)
    entries = stamp_index.rehydrate(digest)
    await _stamp_gate(room_id, _gated_digests(entries, digest), request)
    e = next((e for e in entries if e["stamp_sha256"] == wanted), None)
    if e is None:
        raise HTTPException(status_code=404,
                            detail=f"this node keeps no stamp sha256:{wanted} "
                                   f"for sha256:{digest}")
    return Response(content=e["raw"], media_type="application/json",
                    headers={"X-Stamp-Ref": f"sha256:{wanted}",
                             "ETag": f'"sha256:{wanted}"'})


class StampsWanted(BaseModel):
    """The stamps of several files, in one zip."""

    digests: List[str] = Field(description="`sha256:<hex>` of each file")
    #: the file's name for each digest (`{digest: "nord.png"}`): the stamp is
    #: written `nord.png.stamp.json`. Without it, the digest's hex.
    names: Dict[str, str] = Field(default_factory=dict)


async def post_room_stamps(room_id: str, request: Request, wanted: StampsWanted):
    """Many files' stamps → one zip, named as dtcstamp names them beside a file.

    For each digest: `<name>.stamp.json` (the most recently deposited) and
    `<name>.stamp.json.also-<h8>` for the others, each byte for byte. A digest
    this node keeps no stamp for is left out and counted in `X-Stamps-Absent`.
    Beside them, `<name>.hints.json` **only when** the file's current title or
    description differ from its main stamp's (or, without a stamp, when it has
    words at all): the words travel there, under `described`, and the stamp is
    never touched (MICRO-DTC4). `X-Hints` counts them (`unknown` when the
    register could not be read).
    **Any** digest the caller may not read refuses the whole request, naming it:
    in doubt, nothing leaves.
    """
    import io
    import zipfile

    from fastapi.responses import Response
    from . import stamp_index

    if not wanted.digests:
        raise HTTPException(status_code=422, detail="`digests` is empty: nothing to give back")
    if len(wanted.digests) > MAX_STAMPS_PER_ZIP:
        raise HTTPException(
            status_code=413,
            detail=f"{len(wanted.digests)} digests: one zip carries up to "
                   f"{MAX_STAMPS_PER_ZIP}; ask in pages")
    names = {stamp_index.hex_of(k): v for k, v in (wanted.names or {}).items()}
    digests: List[str] = []
    for d in wanted.digests:
        h = _ref_hex(d)
        if h not in digests:
            digests.append(h)
    found = {d: stamp_index.rehydrate(d) for d in digests}
    gated: List[str] = []
    for d in digests:
        for g in _gated_digests(found[d], d):
            if g not in gated:
                gated.append(g)
    await _stamp_gate(room_id, gated, request)

    hints, unknown = _hints_out(digests, found)
    buffer = io.BytesIO()
    used: Dict[str, str] = {}
    absent = 0
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for d in digests:
            entries = found[d]
            base = _safe_asset_name(names.get(d), d)
            beside: List[Tuple[str, bytes]] = []
            if not entries:
                absent += 1
            else:
                beside = list(stamp_index.sidecar_layout(
                    base + stamp_index.STAMP_SUFFIX, [e["raw"] for e in entries]))
            if d in hints:
                beside.append((base + stamp_index.HINTS_SUFFIX, hints[d]))
            for file_name, raw in beside:
                if file_name in used and used[file_name] != d:
                    raise HTTPException(
                        status_code=422,
                        detail=f"two files would write {file_name!r} "
                               f"(sha256:{used[file_name]} and sha256:{d}): give "
                               f"them different names")
                used[file_name] = d
                zf.writestr(file_name, bytes(raw))
    return Response(content=buffer.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition":
                             f'attachment; filename="{room_id}-stamps.zip"',
                             "X-Stamps-Absent": str(absent),
                             "X-Hints": "unknown" if unknown else str(len(hints))})


def dtc_profile() -> Dict[str, Any]:
    """The profile `em-bucket-dtc/1`, so a tool can be written against something
    readable rather than against an example.

    The acquisition kinds are READ from the datamodel, never listed by hand: a
    kind added to the vocabulary is offered here the same day, and a server that
    answered a frozen list would be teaching partners a vocabulary it no longer
    speaks.
    """
    kinds, family = _kinds()
    return {
        "profile": PROFILE,
        "formalisms": list(FORMALISMS),
        "single_post_limit_bytes": SINGLE_POST_LIMIT,
        "required": ["object.media_type", "source.dtc_kind", "rights.license",
                     "object.sha256 (when the bytes do not travel)",
                     "source.retrieved_from (a download)",
                     "when.made_at (a capture)"],
        "the_depositor": "the token's identity, never a field of the body",
        "acquisition_kinds": [
            {"kind": k, "family": family(k) or ""} for k in sorted(kinds)
        ],
        "blocks": {
            "object": ["sha256", "name", "media_type", "size_bytes"],
            "who": ["author", "author_orcid", "responsible"],
            "when": ["made_at"],
            "source": ["dtc_kind", "family", "retrieved_from", "note", "campaign"],
            # `model_call` is the receipt POST /v1/ask gives: a file a model
            # made is deposited with it, and the node writes the provenance
            # from its own record of that call (30 Nov 2026).
            "transformation": ["technique", "software", "model_call"],
            "rights": ["license", "embargo_until", "embargo_reason"],
            "target": ["room", "graph_id", "document_id", "lot_id", "lot_name"],
        },
    }


def mount(token_router: APIRouter) -> None:
    """Add the two routes to `main`'s `v1` — the router that carries the token.

    Mounted rather than kept on a router of this module's own, for one measured
    reason: the lock shown in `/docs`, and the test that holds the documentation
    to the code, read the authenticated routes from `v1` itself. A second router
    with the same dependency would be as closed in fact and open in the
    documentation, which is the one kind of disagreement a door must not have.
    """
    token_router.add_api_route(
        "/rooms/{room_id}/objects", post_object, methods=["POST"],
        response_model=ObjectDeposit, tags=["assets"],
        summary="Deposit an object and the record that says where it comes from")
    token_router.add_api_route(
        "/rooms/{room_id}/objects/{sha}/stamp", post_object_stamp, methods=["POST"],
        response_model=StampBound, tags=["assets"],
        summary="Dissolve an already-emitted stamp into the node's index, byte for byte")
    token_router.add_api_route(
        "/rooms/{room_id}/objects/{sha}/stamp", get_object_stamp, methods=["GET"],
        tags=["assets"], response_class=Response,
        responses={200: {"description": "the stamp, byte for byte as deposited",
                         "content": {"application/json": {}}},
                   300: {"description": "several stamps: the list, each with its address and its name beside the file"},
                   404: {"description": "this node keeps no stamp for these bytes"}},
        summary="The stamp of a file, byte for byte (several: the list)")
    token_router.add_api_route(
        "/rooms/{room_id}/objects/{sha}/stamp/{stamp}", get_object_stamp_one,
        methods=["GET"], tags=["assets"],
        response_class=Response,
        responses={200: {"description": "the stamp, byte for byte as deposited",
                         "content": {"application/json": {}}}},
        summary="One of the stamps of a file, by its own sha256")
    token_router.add_api_route(
        "/rooms/{room_id}/objects/{sha}/hints", get_object_hints, methods=["GET"],
        tags=["assets"], response_class=Response,
        responses={200: {"description": "`<file>.hints.json`: the current words (`described`)",
                         "content": {"application/json": {}}},
                   404: {"description": "the words are the stamp's: no hints to write"}},
        summary="The file's current words, as the hints beside it — only when they differ from the stamp's")
    token_router.add_api_route(
        "/rooms/{room_id}/objects/{sha}/hints", post_object_hints, methods=["POST"],
        response_model=HintsTaken, tags=["assets"],
        summary="A file's hints back to the node: newer words change its title and description")
    token_router.add_api_route(
        "/rooms/{room_id}/stamps", post_room_stamps, methods=["POST"],
        tags=["assets"], response_class=Response,
        responses={200: {"description": "a zip of `.stamp.json` (and `.also-<h8>`)",
                         "content": {"application/zip": {}}}},
        summary="The stamps of many files, in one zip, named as beside the file")
    token_router.add_api_route(
        "/rooms/{room_id}/objects/{sha}/dtc", get_object_story, methods=["GET"],
        response_model=ObjectStory, tags=["assets"],
        summary="Everything this node can say about one object, in one read")
    token_router.add_api_route(
        "/dtc/profile/" + PROFILE, dtc_profile, methods=["GET"],
        response_model=Dict[str, Any], tags=["assets"],
        summary="The shape of a deposit's record, with its vocabulary inside")
