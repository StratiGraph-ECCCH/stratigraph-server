"""LE VERSIONI FISSATE, LE ROTTE (MICRO-LF2, E.D. 26 dic 2026).

Il registro sta in `app/pinned.py`; qui le porte, montate sul router che porta
il token (`mount(v1)`), come `objects` e `scorta`.

* `POST   /v1/rooms/{id}/versions` — fissa lo stato di adesso: nome
  obbligatorio, nota. Chi può scrivere nella stanza (editor e più).
* `GET    /v1/rooms/{id}/versions` — l'elenco. Chiunque abbia un ruolo.
* `GET    /v1/rooms/{id}/versions/{pin}` — una, con i file che cita.
* `GET    /v1/rooms/{id}/versions/{pin}/document` — aperta in sola lettura.
* `DELETE /v1/rooms/{id}/versions/{pin}` — solo chi gestisce la stanza (admin,
  owner) o l'operatore del nodo.
* `POST   /v1/rooms/{id}/versions/{pin}/restore` — ripristinata come revisione
  nuova, con le persone dentro come in DTC8 (la copia di lavoro è congedata,
  `room_repaired` e 4409). Chi gestisce la stanza, o l'operatore, nominando di
  nuovo la stanza.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import pinned

log = logging.getLogger("stratigraph.pins")


def _main():
    from . import main as main_module
    return main_module


# ── the shapes ───────────────────────────────────────────────────────────────

class PinIn(BaseModel):
    #: obbligatorio: una versione senza nome non si cita
    name: str = ""
    note: str = ""


class PinnedVersion(BaseModel):
    room: str
    #: l'identità di `s3dgraphy.container.pin_version`: `content_digest`
    id: str
    name: str
    note: str = ""
    pinned_by: Optional[str] = None
    pinned_at: str
    #: la revisione del deposito che aveva questi byte, quando la si sa
    revision: Optional[int] = None
    #: il blocco `version` del documento, com'era
    version: Optional[Dict[str, Any]] = None
    sha256: str = ""
    bytes: int = 0
    #: quanti file cita (e protegge)
    files: int = 0
    digests: Optional[List[str]] = None
    #: alla creazione: era già fissata (lo stesso contenuto è la stessa versione)
    already: Optional[bool] = None
    #: alla creazione: file citati che erano nel cestino e ne sono usciti
    untrashed: Optional[List[str]] = None


class PinList(BaseModel):
    room: str
    versions: List[PinnedVersion] = Field(default_factory=list)
    #: per quanti giorni una revisione automatica protegge i file che cita
    protect_days: int = pinned.DEFAULT_PROTECT_DAYS
    #: dove il nodo tiene le versioni fissate
    store: str = ""


class RestoreIn(BaseModel):
    #: la stanza, nominata di nuovo (come per l'archivio e la riparazione)
    confirm_room_id: str = ""


class PinDeleted(BaseModel):
    room: str
    id: str
    deleted: bool


# ── who ──────────────────────────────────────────────────────────────────────

async def _writer(room_id: str, request: Request) -> Tuple[Any, Any, Optional[str]]:
    m = _main()
    await m._room_to_read(room_id)          # a room never created: 404, not opened
    _acl, room, role, who = await m._acting_role(room_id, request)
    if role is None:
        from . import access
        raise HTTPException(status_code=access.http_refusal_code(who),
                            detail="not a member of this room")
    return room, role, who


async def _reader(room_id: str, request: Request):
    room, role, who = await _writer(room_id, request)
    return room, role, who


async def _manager(room_id: str, request: Request) -> Tuple[Optional[str], str]:
    """Chi gestisce la stanza (admin, owner) o l'operatore del nodo — letto
    dalle concessioni, come per la riparazione (`main._may_repair`)."""
    m = _main()
    principal = m.authenticator.require_token(request)
    who = None if principal.get("em_dev_mode") else m.identity_of(principal)
    if m.ops.is_operator(principal):
        return who, "operator"
    acl = m.load_acl(room_id)
    role = acl.role_for(who, groups_of=m.groups().expander()) if who else None
    if role is not None and role.can_manage:
        return who, role.value
    raise HTTPException(status_code=403, detail=(
        "deleting or restoring a pinned version is for whoever manages the room "
        "(its admins, its owner) and for the node's operator"))


def _record_or_404(room_id: str, pin_id: str) -> Dict[str, Any]:
    record = pinned.pins().get(room_id, pin_id)
    if record is None:
        raise HTTPException(status_code=404, detail=(
            f"no pinned version {pin_id!r} in room {room_id!r}"))
    return record


def _document_of(room_id: str, pin_id: str) -> Dict[str, Any]:
    raw = pinned.pins().raw(room_id, pin_id)
    if raw is None:
        raise HTTPException(status_code=404, detail=(
            f"no pinned version {pin_id!r} in room {room_id!r}"))
    return json.loads(raw.decode("utf-8"))


# ── the routes ───────────────────────────────────────────────────────────────

async def pin_room_version(room_id: str, body: PinIn, request: Request) -> PinnedVersion:
    """**Fissa una versione** della stanza: lo stato di adesso, con un nome.

    La fissa chi può scrivere nella stanza (editor e più). Il nome è
    obbligatorio; la nota no. Si fissa il documento che la stanza ha in questo
    momento — la copia di lavoro, se è aperta, che è quello che le persone
    dentro vedono — con i suoi byte: l'identità è quella di `pin_version`
    (`content_digest`), e lo stesso contenuto fissato due volte è la stessa
    versione (`already: true`, il nome resta il primo).

    Una versione fissata **protegge sempre i file che cita**: quelli che erano
    nel cestino ne escono (`untrashed`)."""
    m = _main()
    name = " ".join(str(body.name or "").split())
    if not name:
        raise HTTPException(status_code=422, detail=(
            "a pinned version needs a name: it is what a citation reads"))
    if len(name) > pinned.NAME_MAX:
        raise HTTPException(status_code=422, detail=(
            f"the name is {len(name)} characters: at most {pinned.NAME_MAX}"))
    note = str(body.note or "").strip()
    if len(note) > pinned.NOTE_MAX:
        raise HTTPException(status_code=422, detail=(
            f"the note is {len(note)} characters: at most {pinned.NOTE_MAX}"))
    room, role, who = await _writer(room_id, request)
    if not role.can_write:
        raise HTTPException(status_code=403, detail=(
            "pinning a version takes editor or above in this room"))
    document = json.loads(json.dumps(room.document, ensure_ascii=False))
    at = pinned.now_iso()
    revision = None
    raw_at = getattr(m.snapshot_store(), "raw_at", None)
    blob = pinned.serialise(document)
    if callable(raw_at):
        try:
            last = await asyncio.to_thread(raw_at, room_id, None)
            if last is not None and last[2] == hashlib.sha256(blob).hexdigest():
                revision = int(last[1])
        except Exception:  # noqa: BLE001 — the revision is a note, not the pin
            revision = None
    record, raw = pinned.make_record(room_id, document, name=name, note=note,
                                     by=who, at=at, revision=revision)
    stored, created = await asyncio.to_thread(pinned.pins().put, record, raw)
    untrashed: List[str] = []
    try:
        from . import asset_homes
        homes = asset_homes.ASSET_HOMES
        for ref in stored.get("digests") or []:
            if homes.in_trash(ref):
                homes.untrash(ref)
                untrashed.append(ref)
    except Exception as exc:  # noqa: BLE001 — said: the sweep untrashes it anyway
        log.warning("room %r: the files of pinned version %s could not all be "
                    "taken out of the trash (%s)", room_id, stored.get("id"), exc)
    if created:
        log.info("room %r: version %s «%s» pinned by %s (%d file(s))", room_id,
                 stored["id"], name, who or "dev", stored.get("files", 0))
    return PinnedVersion(**pinned.public(stored), already=not created,
                         untrashed=untrashed)


async def list_room_versions(room_id: str, request: Request) -> PinList:
    """Le versioni fissate della stanza, la più recente prima. Chiunque abbia
    un ruolo nella stanza."""
    await _reader(room_id, request)
    store = pinned.pins()
    rows = await asyncio.to_thread(store.list, room_id)
    return PinList(room=room_id, versions=[PinnedVersion(**pinned.public(r))
                                           for r in rows],
                   protect_days=pinned.protect_days(), store=store.describe())


async def get_room_version(room_id: str, pin_id: str, request: Request) -> PinnedVersion:
    """Una versione fissata, con le impronte dei file che cita."""
    await _reader(room_id, request)
    record = _record_or_404(room_id, pin_id)
    return PinnedVersion(**pinned.public(record, with_digests=True))


async def open_room_version(room_id: str, pin_id: str, request: Request) -> Response:
    """**Aperta in sola lettura**: il documento com'era, byte per byte, con il
    record della versione. Non apre nessun file: i file si chiedono alla
    stanza (`GET …/asset/{ref}`), e il cancello legge l'embargo di oggi."""
    _room, role, _who = await _reader(room_id, request)
    record = _record_or_404(room_id, pin_id)
    raw = pinned.pins().raw(room_id, pin_id)
    if raw is None:
        raise HTTPException(status_code=404, detail=f"no pinned version {pin_id!r}")
    head = json.dumps({"room_id": room_id, "read_only": True,
                       "role": role.value, "version": pinned.public(record)},
                      ensure_ascii=False)
    # il documento entra COM'È: i suoi byte, non una ri-serializzazione
    body = head[:-1].encode("utf-8") + b', "doc": ' + raw + b"}"
    return Response(content=body, media_type="application/json")


async def delete_room_version(room_id: str, pin_id: str, request: Request) -> PinDeleted:
    """La elimina solo chi gestisce la stanza (o l'operatore). I file che
    proteggeva tornano a essere protetti soltanto da chi altro li cita."""
    who, as_ = await _manager(room_id, request)
    record = _record_or_404(room_id, pin_id)
    done = await asyncio.to_thread(pinned.pins().delete, room_id, pin_id)
    log.warning("room %r: pinned version %s «%s» deleted by %s (%s)", room_id,
                pin_id, record.get("name"), who or "dev", as_)
    return PinDeleted(room=room_id, id=pin_id, deleted=bool(done))


async def restore_room_version(room_id: str, pin_id: str, body: RestoreIn,
                               request: Request) -> Dict[str, Any]:
    """**Ripristina** una versione fissata come revisione NUOVA.

    Niente si cancella: la storia della stanza resta, e la revisione di prima
    si può fissare o ripristinare a sua volta. Con persone dentro, come in
    DTC8: la copia di lavoro è congedata (non salva più), chi è dentro sente
    `room_repaired` e viene chiuso fuori con 4409, chi rientra riceve la
    versione ripristinata; quello che non era ancora salvato si perde con la
    copia vecchia."""
    m = _main()
    who, as_ = await _manager(room_id, request)
    if body.confirm_room_id != room_id:
        raise HTTPException(status_code=400, detail=(
            f"confirm the room by name: send confirm_room_id={room_id!r}. "
            f"Bringing back an older state of somebody's study is a gesture, "
            f"not a click."))
    await m._room_to_read(room_id)
    record = _record_or_404(room_id, pin_id)
    document = _document_of(room_id, pin_id)
    registry = m.rooms()
    store = registry.store
    raw_at = getattr(store, "raw_at", None)
    at = pinned.now_iso()
    live = registry.peek(room_id)
    lock = live.lock if live is not None else contextlib.nullcontext()
    async with lock:
        await asyncio.to_thread(store.put, room_id, document)
        written = await asyncio.to_thread(raw_at, room_id, None) if callable(raw_at) else None
        retired = m._retire_live_copy(
            registry, room_id, live, at=at, by=who,
            revision=(written[1] if written else None), method="restore")
    m.DIGEST_INDEX.forget(room_id)
    await m._say_retired(live)
    log.warning("room %r: pinned version %s «%s» restored by %s (%s), as a new "
                "revision (%d connection(s) closed out with 4409)", room_id, pin_id,
                record.get("name"), who or "dev", as_, retired)
    return {"room": room_id, "restored": pinned.public(record),
            "revision": (written[1] if written else None),
            "sha256": (written[2] if written else ""),
            "retired_members": retired, "at": at, "by": who}


def mount(token_router: APIRouter) -> None:
    """Sul router che porta il token (vedi `objects.mount` per perché non un
    router di questo modulo)."""
    member = {403: {"description": "not a member of this room"},
              404: {"description": "no such room, or no such pinned version"}}
    token_router.add_api_route(
        "/rooms/{room_id}/versions", pin_room_version, methods=["POST"],
        response_model=PinnedVersion, response_model_exclude_none=True,
        tags=["rooms"], responses={**member, 422: {"description": "no name"}},
        summary="Pin a version of the room: the state of now, with a name")
    token_router.add_api_route(
        "/rooms/{room_id}/versions", list_room_versions, methods=["GET"],
        response_model=PinList, response_model_exclude_none=True, tags=["rooms"],
        responses=member, summary="The pinned versions of a room")
    token_router.add_api_route(
        "/rooms/{room_id}/versions/{pin_id}", get_room_version, methods=["GET"],
        response_model=PinnedVersion, response_model_exclude_none=True,
        tags=["rooms"], responses=member,
        summary="One pinned version, with the files it cites")
    token_router.add_api_route(
        "/rooms/{room_id}/versions/{pin_id}/document", open_room_version,
        methods=["GET"], tags=["rooms"], response_class=Response,
        responses={**member, 200: {"description": "the pinned document, read-only",
                                   "content": {"application/json": {}}}},
        summary="A pinned version, opened read-only")
    token_router.add_api_route(
        "/rooms/{room_id}/versions/{pin_id}", delete_room_version,
        methods=["DELETE"], response_model=PinDeleted, tags=["rooms"],
        responses={403: {"description": "not a manager of the room nor an operator"},
                   404: member[404]},
        summary="Delete a pinned version (managers of the room, operators)")
    token_router.add_api_route(
        "/rooms/{room_id}/versions/{pin_id}/restore", restore_room_version,
        methods=["POST"], tags=["rooms"],
        responses={400: {"description": "the room was not named again"},
                   403: {"description": "not a manager of the room nor an operator"},
                   404: member[404]},
        summary="Restore a pinned version as a new revision (managers, operators)")
