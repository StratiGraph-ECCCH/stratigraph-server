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
from typing import Any, Dict, List, Optional, Tuple  # noqa: F401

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


# ── the embargo of today (point 3) ───────────────────────────────────────────

def embargo_today(today_doc: Any, today_study: Any, restored_doc: Any, *,
                  name: str = "") -> Dict[str, Any]:
    """What a restore of `restored_doc` would OPEN that is closed today.

    **L'embargo è quello di oggi.** Aprire una versione passata non apre
    niente: i file si chiedono alla stanza, e il cancello legge il documento
    di oggi. Ripristinarla sì, perché diventa il documento di oggi. Quindi:

    * `would_open` — i file sotto un embargo che corre oggi (nel documento di
      oggi) che la versione ripristinata lascerebbe aperti (nessun embargo, o
      uno finito). Il ripristino li tiene CHIUSI nel libro delle riparazioni
      finché una persona non decide (`POST …/repair/release`).
    * `study_would_lift` — l'embargo dello studio corre oggi e la versione non
      lo ha (o è finito): il ripristino aprirebbe la stanza intera al
      pubblico, e si rifiuta (409).
    * Un documento di oggi i cui diritti non si leggono: ogni file che uno dei
      due nomina resta chiuso (`unread`).
    """
    from s3dgraphy.study import embargo_active
    from . import room_repair

    out: Dict[str, Any] = {"would_open": [], "study_would_lift": None,
                           "unread": False}
    if embargo_active(today_study) and not embargo_active(
            pinned.study_embargo(restored_doc)):
        out["study_would_lift"] = {"today": str(today_study),
                                   "version": pinned.study_embargo(restored_doc)}
    today = room_repair.rights_of(today_doc)
    then = room_repair.rights_of(restored_doc) or {}
    label = f"«{name}»" if name else "the pinned version"
    if today is None:
        out["unread"] = True
        names = {d.split(":", 1)[-1] for d in pinned.digests_in(today_doc)} | \
            {d.split(":", 1)[-1] for d in pinned.digests_in(restored_doc)}
        out["would_open"] = [{"digest": d, "why": (
            f"what the room says today about who may read this file does not "
            f"read: restoring {label} does not get to decide it was open")}
            for d in sorted(names)]
        return out
    for digest, rights in sorted(today.items()):
        if not rights or not embargo_active(rights.get("embargo")):
            continue
        was = then.get(digest)
        if was and embargo_active(was.get("embargo")):
            continue
        out["would_open"].append({"digest": digest, "embargo": rights.get("embargo"),
                                  "why": (
            f"under embargo today (until {rights.get('embargo')}); "
            f"{label} would have opened it "
            f"({'no embargo' if not was or not was.get('embargo') else 'an embargo ended on ' + str(was.get('embargo'))}). "
            f"The embargo that counts is today's")})
    return out


# ── before restoring (point 4) ───────────────────────────────────────────────

def files_state(digests: List[str]) -> Dict[str, Any]:
    """Each file a version cites: `present` (the node holds the bytes),
    `in_trash` (held, in the trash: recoverable until `purge_after`) or
    `missing` (the node does not hold them). Read from the store's HEAD and
    from the homes' record, never from the document."""
    m = _main()
    from . import asset_homes
    from . import trash as trash_module
    homes = asset_homes.ASSET_HOMES
    out: Dict[str, Any] = {"present": [], "in_trash": [], "missing": [],
                           "unread": []}
    for ref in digests:
        try:
            meta = m.ASSET_STORE.head(ref)
        except Exception as exc:  # noqa: BLE001 — said, file by file
            out["unread"].append({"ref": ref, "why": type(exc).__name__})
            continue
        if meta is None:
            out["missing"].append({"ref": ref})
            continue
        row = {"ref": ref, "size": int(meta.get("size") or 0),
               "media_type": str(meta.get("media_type") or "")}
        try:
            mark = homes.in_trash(ref)
        except Exception:  # noqa: BLE001
            mark = None
        if mark:
            row["trashed_at"] = mark.get("trashed_at")
            row["purge_after"] = trash_module.purge_after(mark.get("trashed_at"))
            out["in_trash"].append(row)
        else:
            out["present"].append(row)
    out["counts"] = {k: len(out[k]) for k in ("present", "in_trash", "missing", "unread")}
    return out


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


async def before_restore(room_id: str, pin_id: str, request: Request) -> Dict[str, Any]:
    """**Prima di ripristinare**: i file che la versione cita, presenti, nel
    cestino (recuperabili: il ripristino li riprende) e mancanti; e che cosa
    l'embargo di oggi terrebbe chiuso (`kept_closed`) o rifiuterebbe
    (`study_would_lift`). Non cambia niente. Chiunque abbia un ruolo nella
    stanza."""
    room, _role, _who = await _reader(room_id, request)
    record = _record_or_404(room_id, pin_id)
    document = _document_of(room_id, pin_id)
    files = await asyncio.to_thread(files_state, list(record.get("digests") or []))
    check = await asyncio.to_thread(embargo_today, room.document, room.embargo,
                                    document, name=str(record.get("name") or ""))
    return {"room": room_id, "version": pinned.public(record), "files": files,
            "kept_closed": [{"digest": f"sha256:{d['digest']}", "why": d["why"]}
                            for d in check["would_open"]],
            "study_would_lift": check["study_would_lift"],
            "may_restore": not check["study_would_lift"]}


def _names_by_digest(document: Any) -> Dict[str, List[str]]:
    """`ref` → the names the document gives these bytes: the node's name and
    the last part of its `url`/`path` — hints for a file name, never a path."""
    import posixpath
    out: Dict[str, List[str]] = {}
    graphs = document.get("graphs") if isinstance(document, dict) else None
    for section in (graphs.values() if isinstance(graphs, dict) else []):
        if not isinstance(section, dict):
            continue
        for node in section.get("nodes") or []:
            data = node.get("data") if isinstance(node, dict) else None
            if not isinstance(data, dict):
                continue
            ref = str(data.get("checksum") or "").lower()
            if not ref.startswith("sha256:"):
                continue
            names = out.setdefault(ref, [])
            for value in (data.get("url"), data.get("path"), node.get("name")):
                text = str(value or "").strip()
                if not text:
                    continue
                base = posixpath.basename(text.replace("\\", "/").split("?", 1)[0])
                if base and base not in names:
                    names.append(base)
    return out


async def _download(room_id: str, pin_id: Optional[str], request: Request) -> Dict[str, Any]:
    m = _main()
    room, _role, _who = await _reader(room_id, request)
    base = f"/v1/rooms/{room_id}"
    if pin_id is None:
        document = room.document
        record = None
        doc_url = f"{base}/document"
        doc_sha = hashlib.sha256(pinned.serialise(document)).hexdigest()
    else:
        record = _record_or_404(room_id, pin_id)
        document = _document_of(room_id, pin_id)
        doc_url = f"{base}/versions/{pin_id}/document"
        doc_sha = str(record.get("sha256") or "")
    refs = pinned.digests_in(document)
    names = _names_by_digest(document)
    states = await asyncio.to_thread(files_state, refs)
    where = {row["ref"]: ("present", row) for row in states["present"]}
    where.update({row["ref"]: ("in_trash", row) for row in states["in_trash"]})
    where.update({row["ref"]: ("missing", row) for row in states["missing"]})
    where.update({row["ref"]: ("unread", row) for row in states["unread"]})
    files: List[Dict[str, Any]] = []
    totals = {"files": len(refs), "open": 0, "bytes_open": 0, "withheld": 0,
              "missing": 0, "unread": 0}
    memo = m._GateMemo()
    token = m._GATE_MEMO.set(memo)
    try:
        await m._gate_memo_prepare(memo)
        for ref in refs:
            state, row = where.get(ref, ("missing", {}))
            entry: Dict[str, Any] = {"ref": ref, "sha256": ref.split(":", 1)[1],
                                     "size": int(row.get("size") or 0),
                                     "media_type": row.get("media_type") or "",
                                     "names": names.get(ref, [])}
            if state in ("missing", "in_trash"):
                # [scelta] a file in the trash is not served (as «which of
                # these do you have?»): restore the version, or take it back
                entry["state"] = "missing" if state == "missing" else "in_trash"
                totals["missing"] += 1
            elif state == "unread":
                entry["state"] = "unread"
                totals["unread"] += 1
            else:
                verdict = await m._file_verdict(room_id, ref, request)
                if verdict["verdict"] == "open":
                    entry["state"] = "open"
                    entry["url"] = f"{base}/asset/{ref}"
                    totals["open"] += 1
                    totals["bytes_open"] += entry["size"]
                elif verdict["verdict"] == "unread":
                    entry["state"] = "unread"
                    totals["unread"] += 1
                else:
                    entry["state"] = "withheld"
                    entry["why"] = verdict["verdict"]
                    totals["withheld"] += 1
            files.append(entry)
    finally:
        m._GATE_MEMO.reset(token)
    return {"format": "em-room-download/1", "room": room_id,
            "version": pinned.public(record) if record else None,
            "taken_at": pinned.now_iso(),
            "document": {"url": doc_url, "sha256": doc_sha},
            "files": files, "totals": totals,
            "resume": ("each file is named by its fingerprint: a file already "
                       "here with that sha256 is done; a partial one continues "
                       "with a Range request on its url (206); the document of "
                       "a pinned version never changes (its sha256)")}


async def room_download(room_id: str, request: Request) -> Dict[str, Any]:
    """**Lo scarico di una stanza** (per LF1, punto 5: `room_export`): il
    documento di adesso e, per ogni file che cita, impronta, dimensione, i nomi
    che il documento gli dà, se lo si può scaricare (`open`, con l'indirizzo
    attraverso il cancello della stanza) o no (`withheld`: l'embargo o il
    default della stanza, per chi chiede; `missing`/`in_trash`; `unread`).

    **Con ripresa**: niente sessione da tenere. Un file si riconosce dalla sua
    impronta — già qui con quella sha256 è fatto — e uno a metà riprende con
    `Range` sul suo indirizzo (206), come per i `.3tz` di EMStudio."""
    return await _download(room_id, None, request)


async def version_download(room_id: str, pin_id: str, request: Request) -> Dict[str, Any]:
    """**Lo scarico di una versione fissata**: come quello della stanza, con il
    documento della versione (`…/versions/{pin}/document`, che ha la forma di
    `GET …/document`: `room_export(fetch_document=…)` lo legge com'è) e i file
    che cita. I cancelli sono quelli di oggi."""
    return await _download(room_id, pin_id, request)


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
    copia vecchia.

    **L'embargo è quello di oggi** (punto 3, `embargo_today`): un file sotto
    embargo oggi che la versione lascerebbe aperto resta CHIUSO nel libro
    delle riparazioni (`kept_closed`) finché una persona non decide
    (`POST …/repair/release`); un embargo dello studio che la versione non ha
    fa rifiutare il ripristino (409 `embargo_would_lift`)."""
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
        room = await registry.find(room_id)
        today_doc = room.document if room is not None else None
        today_study = room.embargo if room is not None else None
        check = await asyncio.to_thread(embargo_today, today_doc, today_study,
                                        document, name=str(record.get("name") or ""))
        if check["study_would_lift"]:
            said = check["study_would_lift"]
            raise HTTPException(status_code=409, detail={
                "code": "embargo_would_lift",
                "detail": (f"the study is under embargo today (until {said['today']}) "
                           f"and the version «{record.get('name')}» "
                           + (f"says {said['version']}, which is over"
                              if said.get("version") else "declares none")
                           + ": restoring it would open the whole room. The embargo "
                             "that counts is today's: pin the room as it is, or "
                             "declare the embargo in the version's content first.")})
        await asyncio.to_thread(store.put, room_id, document)
        written = await asyncio.to_thread(raw_at, room_id, None) if callable(raw_at) else None
        files = await asyncio.to_thread(files_state, list(record.get("digests") or []))
        # [scelta] what the restored version cites and is in the trash comes
        # back out: it is cited again (the sweep would take it out anyway)
        from . import asset_homes
        for row in files["in_trash"]:
            try:
                asset_homes.ASSET_HOMES.untrash(row["ref"])
            except Exception as exc:  # noqa: BLE001 — said; the sweep untrashes it
                log.warning("room %r: %s could not leave the trash (%s)",
                            room_id, row["ref"], exc)
        kept_closed = m._repair_book().hold(
            room_id, check["would_open"], at=at,
            source={"version": pin_id, "name": record.get("name"), "by": who})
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
            "retired_members": retired, "at": at, "by": who, "files": files,
            "kept_closed": [{"digest": f"sha256:{d['digest']}", "why": d["why"]}
                            for d in check["would_open"]
                            if d["digest"] in set(kept_closed)
                            or m._repair_book().is_held(d["digest"])]}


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
        "/rooms/{room_id}/download", room_download, methods=["GET"],
        tags=["rooms"], responses=member,
        summary="What to download to take a room into a folder (resumable)")
    token_router.add_api_route(
        "/rooms/{room_id}/versions/{pin_id}/download", version_download,
        methods=["GET"], tags=["rooms"], responses=member,
        summary="What to download to take a pinned version into a folder (resumable)")
    token_router.add_api_route(
        "/rooms/{room_id}/versions/{pin_id}/before-restore", before_restore,
        methods=["GET"], tags=["rooms"], responses=member,
        summary="Before restoring: the files present, in the trash and missing")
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
