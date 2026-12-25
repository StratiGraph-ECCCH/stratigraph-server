"""«The files I have a right to, and the search by descriptors» — MICRO-DTC2.

E.D., 25 December 2026, 16:22: a person must be able to see **everything on the
node they may read**, not only the files of one room, and to look for it by
what the descriptors say — then park it on the shelf and drag it into a scene.

Four routes, registered in `main.py`:

* `GET /v1/me/files` — every file this person may read on this node, in one list;
* `GET /v1/rooms/{room}/files` — the same list and the same shape, inside a room;
* `GET /v1/rooms/{room}/files/{sha}/readers` — how many participants of this
  room could NOT read the file from there (no names): EMStudio warns before a
  colleague opens a scene and finds an empty model;
* `POST /v1/rooms/{room}/objects/{sha}/address` — an address that expires in
  minutes, signed by the store, for big open files.

## Who may read what: the gates that exist, and nothing else

«May read» is the verdict of the three gates of `GET …/asset/{ref}`, called in
the same order (`main._file_verdict`): the embargo stated by any room, the
register's rights, the room's default (D-C: participants of the home, the
depositor, the authors, or a licence). No new rule. In doubt — a room or a
register that will not read — the file is NOT shown, and the answer says the
list may be incomplete.

* **A file the person may not read does not appear and is not counted**, not
  even in the totals.
* **The exception**: a file under embargo that a room of theirs cites appears
  CLOSED, with the date (`may_open: false`, `embargo`). The room's document they
  can already read names it; hiding it would be a lie they can disprove.
* What a row says about units, documents, sites and studies comes **only from
  the rooms the person can read**; a room of somebody else is never named by a
  count, a `matched`, a title or a total.

## The index is derived; the permission is computed at the question

The words searched live in `files_index` (Postgres or memory), rewritten when a
room's revision, the register, a stamp or a home changes. The verdict is never
read from there: it is asked of the gates at every request, so a role taken
away or an embargo put on between two requests is obeyed by the second.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from fastapi import HTTPException, Request

from . import files_index as fx

LOG = logging.getLogger("stratigraph.my_files")

DEFAULT_LIMIT = 50
MAX_LIMIT = 500
SORTS = ("relevance", "date", "name", "size")
#: the natural direction of each order
NATURAL = {"relevance": "desc", "date": "desc", "name": "asc", "size": "desc"}
#: how often the listing hands the event loop back (point 8: `/health` answers)
YIELD_EVERY = 100

#: below this, the address of a file is the node's own (env
#: `EM_SIGNED_ADDRESS_MIN_BYTES`): a signed address is for what is worth not
#: passing through the server
DEFAULT_SIGNED_MIN_BYTES = 32 * 1024 * 1024
DEFAULT_ADDRESS_SECONDS = 300
MIN_ADDRESS_SECONDS = 60
MAX_ADDRESS_SECONDS = 900


def signed_min_bytes(environ: Optional[Dict[str, str]] = None) -> int:
    env = environ if environ is not None else os.environ
    raw = str(env.get("EM_SIGNED_ADDRESS_MIN_BYTES") or "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_SIGNED_MIN_BYTES
    except ValueError:
        return DEFAULT_SIGNED_MIN_BYTES


def _main():
    from . import main as main_module
    return main_module


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _epoch(value: Any) -> Optional[float]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            text += "T00:00:00+00:00"
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ── who is asking ────────────────────────────────────────────────────────────

def _caller(request: Request) -> Tuple[Optional[str], bool]:
    m = _main()
    principal = m.authenticator.require_token(request)
    dev_mode = bool(principal.get("em_dev_mode"))
    orcid = None if dev_mode else m._ws._identity(principal)
    return orcid, dev_mode


async def _readable_rooms(memo: Any, orcid: Optional[str], dev_mode: bool,
                          request: Request) -> Tuple[List[str], List[str]]:
    """The rooms this person has a role in (participant, any role — a PUBLIC
    study's room grants viewer to everybody, by `access.role_of`'s rule), and
    those of THEIR rooms whose document would not read (named: they are theirs).
    Roles are READ, never claimed (`_role_without_bootstrap`)."""
    m = _main()
    readable: List[str] = []
    unread_mine: List[str] = []
    expander = None
    for room_id, found in memo.found.items():
        if isinstance(found, BaseException):
            try:
                if dev_mode:
                    unread_mine.append(room_id)
                    continue
                if expander is None:
                    expander = m.groups().expander()
                if m.load_acl(room_id).role_for(orcid, groups_of=expander) is not None:
                    unread_mine.append(room_id)
            except Exception:  # noqa: BLE001 — not even the ACL: say nothing
                pass
            continue
        if found is None:
            continue
        if dev_mode:
            readable.append(room_id)
            continue
        try:
            role = await m._role_without_bootstrap(room_id, orcid, request)
        except Exception:  # noqa: BLE001 — a room that will not read grants nothing
            role = None
        if role is not None:
            readable.append(room_id)
    return sorted(readable), sorted(unread_mine)


def _titles() -> Dict[str, str]:
    m = _main()
    out: Dict[str, str] = {}
    try:
        for d in m.rooms().declared():
            if not d.trashed_at:
                out[d.room_id] = str(d.title or d.room_id)
    except Exception:  # noqa: BLE001 — titles are words, not verdicts
        pass
    return out


async def _refresh(memo: Any, titles: Dict[str, str]) -> Dict[str, Any]:
    """Bring the derived index in step — off the event loop."""
    from . import asset_homes, stamp_index

    m = _main()
    rooms_now = {rid: (room, titles.get(rid) or rid) for rid, room in memo.found.items()
                 if room is not None and not isinstance(room, BaseException)}
    fx.hold_unread(memo.unread_rooms())
    return await asyncio.to_thread(
        fx.refresh, rooms=rooms_now, register=m.RESIDENT,
        stamp_digests=stamp_index.digests, stamps_of=stamp_index.rehydrate,
        stamp_store=stamp_index.index(), homes=asset_homes.ASSET_HOMES,
        titles=titles, head=m.ASSET_STORE.head)


# ── one row, as THIS person may see it ───────────────────────────────────────

def _authors_of(rights: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    return [{"orcid": str(a.get("orcid") or ""), "name": str(a.get("name") or "")}
            for a in (rights or {}).get("authors") or [] if isinstance(a, dict)]


def _view(digest: str, sources: Dict[str, Dict[str, Any]], *, readable: set,
          open_: bool, rights: Optional[Dict[str, Any]], embargo: Optional[str],
          stamps_visible: bool) -> Dict[str, Any]:
    """The row, built from the sources this person may see — and nothing else.

    * the rooms' words: only from rooms they can read;
    * the register and the home: only for a file they may open (a CLOSED row
      says what their own room says, and the date);
    * the stamps: only where they could read the stamp itself (`_stamp_gate`:
      a role in a room, and the file's gates).
    """
    rooms_seen = sorted(fx.room_of_source(s) for s in sources
                        if fx.room_of_source(s) in readable)
    homes = sources.get(fx.HOMES) or {}
    home = homes.get("home") if homes else None
    register = sources.get(fx.REGISTER) if open_ else None
    stamps = sources.get(fx.STAMPS) if (open_ and stamps_visible) else None
    home_readable = bool(home and home in readable)

    ordered_rooms = ([home] if home_readable and fx.room_source(home) in sources else []) + \
        [r for r in rooms_seen if r != home]
    room_rows = [(r, sources[fx.room_source(r)]) for r in ordered_rooms]

    def first(key: str) -> Any:
        for fields in ([register] if register else []) + [f for _r, f in room_rows] + \
                ([stamps] if stamps else []):
            value = fields.get(key)
            if value not in (None, "", []):
                return value
        return None

    title = first("title") or ""
    filename = first("filename") or ""
    media_type = first("media_type") or (homes.get("media_type") if open_ else "") or ""
    size = first("size")
    if size is None and open_:
        size = homes.get("size")
    dates = [f.get("date") for f in ([register] if register else []) +
             ([stamps] if stamps else []) + [f for _r, f in room_rows] if f.get("date")]
    units = [{"room": r, **u} for r, f in room_rows for u in f.get("units") or []]
    documents = [{"room": r, **d} for r, f in room_rows for d in f.get("documents") or []]
    study = ""
    if home_readable:
        study = homes.get("study") or ""
    if not study and room_rows:
        study = room_rows[0][1].get("study") or ""
    sites = list(dict.fromkeys(f.get("site") for _r, f in room_rows if f.get("site")))

    authors = _authors_of(rights)
    if not authors:
        for fields in ([register] if register else []) + [f for _r, f in room_rows]:
            if fields.get("authors"):
                authors = list(fields["authors"])
                break
    license_ = None
    if rights and (rights.get("license") or rights.get("license_effective")):
        license_ = str(rights.get("license") or rights.get("license_effective"))
    else:
        license_ = first("license")

    row: Dict[str, Any] = {
        "digest": f"sha256:{digest}",
        "title": title or filename,
        "description": first("description") or "",
        "filename": filename,
        "kind": fx.kind_of(media_type, filename or title),
        "media_type": media_type,
        "size": size,
        "date": min(dates) if dates else None,
        "home": home if (open_ or home_readable) else None,
        "study": study,
        "site": sites[0] if sites else "",
        "rooms": rooms_seen,
        "units": units,
        "documents": documents,
        "authors": authors,
        "license": license_,
        "embargo": embargo,
        "stamps": int((stamps or {}).get("stamps") or 0),
        "stamps_agree": (stamps or {}).get("agree"),
        "software": list((stamps or {}).get("software") or []),
        "technique": (stamps or {}).get("technique") or "",
        "acquisition": ", ".join(x for x in ((stamps or {}).get("dtc_kind"),
                                             (stamps or {}).get("acquisition")) if x),
        "here": None,
        "may_open": open_,
    }
    seen: Dict[str, List[str]] = {}
    for fields in ([register] if register else []) + [f for _r, f in room_rows] + \
            ([stamps] if stamps else []):
        for field, texts in fx.searchable(fields).items():
            if field == "study":
                continue
            seen.setdefault(field, []).extend(texts)
    if study:
        seen.setdefault("study", []).append(study)
    for f in room_rows:
        if f[1].get("study"):
            seen.setdefault("study", []).append(f[1]["study"])
    if authors:
        seen.setdefault("author", []).extend(a["name"] or a["orcid"] for a in authors)
    row["_seen"] = seen
    return row


# ── the filters ──────────────────────────────────────────────────────────────

def _words_in(filter_text: str, texts: Sequence[str]) -> bool:
    wanted = fx.terms_of(filter_text)
    have = [w for t in texts for w in fx.words(t)]
    return all(any(w.startswith(t) for w in have) for t in wanted)


def _passes(row: Dict[str, Any], f: Dict[str, Any]) -> bool:
    if f.get("kind") and row["kind"] != f["kind"]:
        return False
    if f.get("room") and f["room"] not in row["rooms"] and row.get("home") != f["room"]:
        return False
    if f.get("site") and not _words_in(f["site"], row["_seen"].get("site", [])):
        return False
    if f.get("author"):
        wanted = str(f["author"]).strip()
        orcids = {a["orcid"].rsplit("/", 1)[-1].upper() for a in row["authors"] if a["orcid"]}
        if wanted.rsplit("/", 1)[-1].upper() not in orcids and \
                not _words_in(wanted, [a["name"] for a in row["authors"] if a["name"]]):
            return False
    if f.get("license") and fx.fold(row.get("license") or "") != fx.fold(f["license"]):
        return False
    if f.get("date_from") or f.get("date_to"):
        day = str(row.get("date") or "")[:10]
        if not day:
            return False
        if f.get("date_from") and day < str(f["date_from"])[:10]:
            return False
        if f.get("date_to") and day > str(f["date_to"])[:10]:
            return False
    if f.get("without_description") and str(row.get("description") or "").strip():
        return False
    return True


# ── the order, and a cursor that stays put ───────────────────────────────────

def _key(row: Dict[str, Any], sort: str) -> List[Any]:
    """An ASCENDING key for the natural direction of each order; the digest last,
    so two rows never tie and a cursor always knows where it was."""
    name = fx.fold(row["title"] or row["filename"] or row["digest"])
    if sort == "relevance":
        return [-int(row.get("_score") or 0), name, row["digest"]]
    if sort == "date":
        ts = _epoch(row.get("date"))
        return [0 if ts is not None else 1, -(ts or 0.0), name, row["digest"]]
    if sort == "size":
        size = row.get("size")
        return [0 if size is not None else 1, -int(size or 0), name, row["digest"]]
    return [name, row["digest"]]


def _question_sig(scope: str, params: Dict[str, Any]) -> str:
    raw = json.dumps({"scope": scope, **{k: v for k, v in sorted(params.items())
                                         if k not in ("cursor", "limit")}},
                     sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _encode_cursor(key: List[Any], sig: str) -> str:
    raw = json.dumps({"k": key, "q": sig}, separators=(",", ":"), ensure_ascii=False)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str, sig: str) -> List[Any]:
    try:
        pad = "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(cursor + pad).decode("utf-8"))
        key = data["k"]
        assert isinstance(key, list)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="this cursor does not read: "
                            "ask the first page again") from None
    if data.get("q") != sig:
        raise HTTPException(status_code=400, detail=(
            "this cursor belongs to another question (other words, filters or "
            "order): a cursor continues the list it came from"))
    return key


def _after(key: List[Any], cursor_key: List[Any], reverse: bool) -> bool:
    try:
        return (key < cursor_key) if reverse else (key > cursor_key)
    except TypeError:
        return False


# ── the listing ──────────────────────────────────────────────────────────────

async def listing(request: Request, *, scope_room: Optional[str],
                  q: Optional[str] = None, kind: Optional[str] = None,
                  room: Optional[str] = None, site: Optional[str] = None,
                  author: Optional[str] = None, license: Optional[str] = None,
                  date_from: Optional[str] = None, date_to: Optional[str] = None,
                  without_description: bool = False,
                  sort: Optional[str] = None, order: Optional[str] = None,
                  cursor: Optional[str] = None, limit: int = DEFAULT_LIMIT
                  ) -> Dict[str, Any]:
    m = _main()
    started = time.perf_counter()
    if kind and kind not in fx.KINDS:
        raise HTTPException(status_code=422, detail=(
            f"kind {kind!r} is not one of {', '.join(fx.KINDS)}"))
    terms = fx.terms_of(q)
    sort = sort or ("relevance" if terms else "date")
    if sort not in SORTS:
        raise HTTPException(status_code=422, detail=(
            f"sort {sort!r} is not one of {', '.join(SORTS)}"))
    if sort == "relevance" and not terms:
        sort = "date"                      # relevance to nothing is no order
    order = (order or NATURAL[sort]).lower()
    if order not in ("asc", "desc"):
        raise HTTPException(status_code=422, detail="order is asc or desc")
    reverse = order != NATURAL[sort]
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    for label, value in (("date_from", date_from), ("date_to", date_to)):
        if value and _epoch(value) is None:
            raise HTTPException(status_code=422, detail=(
                f"{label} {value!r} is not a date (YYYY-MM-DD)"))
    params = {"q": " ".join(terms), "kind": kind, "room": room, "site": site,
              "author": author, "license": license, "date_from": date_from,
              "date_to": date_to, "without_description": bool(without_description),
              "sort": sort, "order": order}
    sig = _question_sig(scope_room or "@me", params)
    cursor_key = _decode_cursor(cursor, sig) if cursor else None

    if scope_room is not None:
        _acl, _room, role, _who = await m._acting_role(scope_room, request)
        if role is None:
            raise HTTPException(status_code=403, detail=(
                f"the files of {scope_room} are listed for the people of that room"))
    orcid, dev_mode = _caller(request)

    memo = m._GateMemo()
    token = m._GATE_MEMO.set(memo)
    try:
        await m._gate_memo_prepare(memo)
        titles = _titles()
        refreshed = await _refresh(memo, titles)
        readable, unread_mine = await _readable_rooms(memo, orcid, dev_mode, request)
        readable_set = set(readable)
        if scope_room is not None and dev_mode:
            readable_set.add(scope_room)
        visible_sources = {fx.room_source(r) for r in readable_set} | \
            {fx.REGISTER, fx.STAMPS, fx.HOMES}
        archive = fx.index()
        found = await asyncio.to_thread(archive.candidates, terms, visible_sources)

        from . import asset_homes
        homes_store = asset_homes.ASSET_HOMES
        complete = not memo.unread_rooms()
        rows: List[Dict[str, Any]] = []
        stamps_visible = dev_mode or bool(readable_set)
        for n, (digest, sources) in enumerate(sorted(found.items())):
            if n and n % YIELD_EVERY == 0:
                await asyncio.sleep(0)     # the event loop is not ours to keep
            if not any(s != fx.STAMPS for s in sources):
                continue                   # a stamp with no file known here
            homes_row = sources.get(fx.HOMES) or {}
            if scope_room is not None:
                inside = (fx.room_source(scope_room) in sources
                          or homes_row.get("home") == scope_room
                          or scope_room in (homes_row.get("rooms") or []))
                if not inside:
                    continue
            if homes_row:
                try:
                    if homes_store.in_trash(digest):
                        continue           # in the bin: not a file to offer
                except Exception:  # noqa: BLE001 — unread record: in doubt, out
                    continue
            ref = f"sha256:{digest}"
            door = scope_room if scope_room is not None else (homes_row.get("home") or None)
            verdict = await m._file_verdict(door, ref, request)
            if verdict["verdict"] == "refused" and orcid and scope_room is None:
                # the authors a room declares are asked of the room the request
                # came through: try the room that names this person as author
                for rid, said in verdict["citing"].items():
                    if rid != door and orcid in {a["orcid"] for a in _authors_of(said)}:
                        verdict = await m._file_verdict(rid, ref, request)
                        break
            state = verdict["verdict"]
            if state == "unread":
                complete = False
                continue
            embargo = None
            if state == "embargo":
                cited_mine = any(fx.room_of_source(s) in readable_set for s in sources)
                if not cited_mine:
                    continue
                dates = [str(r.get("embargo")) for r in verdict["citing"].values()
                         if r and r.get("embargo")]
                try:
                    said = memo.corpus_rights(digest)
                except Exception:  # noqa: BLE001
                    said = None
                if said and said.get("embargo"):
                    dates.append(str(said["embargo"]))
                embargo = max(dates) if dates else None
            elif state != "open":
                continue
            rights = verdict["rights"]
            if state == "open" and rights and rights.get("embargo"):
                embargo = str(rights["embargo"])
            row = _view(digest, sources, readable=readable_set, open_=(state == "open"),
                        rights=rights, embargo=embargo, stamps_visible=stamps_visible)
            ok, matched, score = fx.match(terms, row["_seen"])
            if not ok:
                continue
            if not _passes(row, params):
                continue
            row["matched"] = matched
            row["_score"] = score
            rows.append(row)
    finally:
        m._GATE_MEMO.reset(token)

    by_kind: Dict[str, int] = {}
    by_room: Dict[str, int] = {}
    for row in rows:
        by_kind[row["kind"]] = by_kind.get(row["kind"], 0) + 1
        for rid in dict.fromkeys(row["rooms"] + ([row["home"]] if row.get("home")
                                                 in readable_set else [])):
            if rid in readable_set:
                by_room[rid] = by_room.get(rid, 0) + 1

    for row in rows:
        row["_key"] = _key(row, sort)
    rows.sort(key=lambda r: r["_key"], reverse=reverse)
    start = 0
    if cursor_key is not None:
        start = next((i for i, r in enumerate(rows) if _after(r["_key"], cursor_key, reverse)),
                     len(rows))
    page = rows[start:start + limit]
    next_cursor = (_encode_cursor(page[-1]["_key"], sig)
                   if page and start + limit < len(rows) else None)

    # `here` and the size, asked of the store for THIS page only: a HEAD per
    # file on a bucket for 10 000 files would be the slow part of the answer
    def heads() -> List[Optional[Dict[str, Any]]]:
        out = []
        for row in page:
            if not row["may_open"]:
                out.append(None)
                continue
            try:
                out.append(m.ASSET_STORE.head(row["digest"]))
            except Exception:  # noqa: BLE001 — unknown is not «absent»
                out.append({"_error": True})
        return out

    for row, meta in zip(page, await asyncio.to_thread(heads)):
        if row["may_open"]:
            if meta and meta.get("_error"):
                row["here"] = None
            else:
                row["here"] = meta is not None
                if meta:
                    if row.get("size") is None and meta.get("size") is not None:
                        row["size"] = int(meta["size"])
                    if not row.get("media_type") and meta.get("media_type"):
                        row["media_type"] = str(meta["media_type"])
                        row["kind"] = fx.kind_of(row["media_type"], row["filename"])
        if terms:
            row["score"] = row["_score"]
        for key in ("_seen", "_score", "_key"):
            row.pop(key, None)

    notes = []
    if not complete:
        notes.append("some rooms or the register could not be read just now: the files "
                     "only they could vouch for are not listed until they read again")
    return {
        "scope": "room" if scope_room is not None else "me",
        "room_id": scope_room,
        "q": q or "",
        "terms": terms,
        "sort": sort,
        "order": order,
        "limit": limit,
        "total": len(rows),
        "open": sum(1 for r in rows if r["may_open"]),
        "closed": sum(1 for r in rows if not r["may_open"]),
        "by_kind": dict(sorted(by_kind.items())),
        "by_room": dict(sorted(by_room.items())),
        "files": page,
        "next_cursor": next_cursor,
        "complete": complete,
        "unread_rooms": unread_mine,
        "note": "; ".join(notes),
        "index": {"archive": fx.describe(fx.index()), "refreshed": refreshed},
        "took_ms": int((time.perf_counter() - started) * 1000),
        "taken_at": _now_iso(),
    }


# ── who of this room could not read it from here ─────────────────────────────

def _participants(room_id: str, document: Any) -> Tuple[List[str], int]:
    """The named participants of a room — owner, members, members of the groups
    it grants — and how many granted groups could not be expanded."""
    m = _main()
    from . import access

    acl = m.load_acl(room_id)
    people: List[str] = []
    owner = acl.owner or access.owner_from_document(document)
    if owner:
        people.append(owner)
    people.extend(acl.members)
    unexpanded = 0
    if acl.groups:
        try:
            registry = m.groups().all()
        except Exception:  # noqa: BLE001
            registry = {}
        for name in acl.groups:
            group = registry.get(name)
            if group is None:
                unexpanded += 1
                continue
            people.extend(group.members)
    return list(dict.fromkeys(p for p in people if p)), unexpanded


async def readers(request: Request, room_id: str, sha: str) -> Dict[str, Any]:
    m = _main()
    _acl, room, role, who = await m._acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403, detail=(
            f"who may read the files of {room_id} is asked by the people of that room"))
    ref = sha if str(sha).startswith("sha256:") else f"sha256:{sha}"
    if not m.asset_ref_valid(ref):
        raise HTTPException(status_code=400, detail=(
            f"not an asset reference: {sha!r} (expected 'sha256:<hex>')"))
    digest = m._digest_of(ref)
    cited_here = ref in m._digests_in(room.document)
    base = m._GateMemo()
    token = m._GATE_MEMO.set(base)
    try:
        await m._gate_memo_prepare(base)
        mine = await m._file_verdict(room_id, ref, request)
    finally:
        m._GATE_MEMO.reset(token)
    if not cited_here and mine["verdict"] != "open":
        # not this room's file and not one the caller may read: no probing of
        # digests through somebody else's verdicts
        raise HTTPException(status_code=404, detail=(
            f"{ref} is not cited by {room_id} and is not a file you may read"))
    people, unexpanded = _participants(room_id, room.document)
    cannot = 0
    for person in people:
        memo = m._GateMemo(person=person, as_someone=True)
        memo.found, memo.entries = base.found, base.entries
        memo.candidates, memo._order = base.candidates, base._order
        memo._by_digest, memo._always, memo._corpus = base._by_digest, base._always, base._corpus
        memo.ready = True
        token = m._GATE_MEMO.set(memo)
        try:
            verdict = await m._file_verdict(room_id, ref, request)
        finally:
            m._GATE_MEMO.reset(token)
        if verdict["verdict"] != "open":
            cannot += 1
    home = m._home_of(ref)
    notes = []
    if cannot:
        notes.append(f"{cannot} of the {len(people)} participants of {room_id} could "
                     f"not open this file from here"
                     + (f": it lives in another room ({home})" if home and home != room_id
                        else ""))
    if unexpanded:
        notes.append(f"{unexpanded} group(s) granted here could not be expanded and "
                     f"are not counted")
    if getattr(room, "is_public", False) or getattr(room, "visibility", "") == "public":
        notes.append("this room is public: anybody with a token is a viewer, and only "
                     "the named participants are counted")
    return {"room_id": room_id, "ref": ref, "home": home,
            "home_is_here": (home == room_id) if home else None,
            "cited_here": cited_here,
            "participants": len(people), "cannot_read": cannot,
            "groups_not_counted": unexpanded, "note": "; ".join(notes)}


# ── an address that expires ──────────────────────────────────────────────────

async def address(request: Request, room_id: str, sha: str, seconds: Optional[int]
                  ) -> Dict[str, Any]:
    """Sul modello di `recordings.signed_by_store`: the store signs, the bytes
    do not pass through the node — only for a file that is OPEN to this caller
    through the full gate, BIG (`EM_SIGNED_ADDRESS_MIN_BYTES`), and under NO
    embargo (a signed address cannot be taken back: it is a copy of the key for
    minutes, and an embargo is exactly what must not be copied). Otherwise the
    address is the node's own (`GET …/asset/{ref}`, through the gate), and
    `reason` says why."""
    m = _main()
    from . import recordings

    _acl, _room, role, who = await m._acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403, detail=(
            f"an address for a file of {room_id} is given to the people of that room"))
    ref = sha if str(sha).startswith("sha256:") else f"sha256:{sha}"
    if not m.asset_ref_valid(ref):
        raise HTTPException(status_code=400, detail=(
            f"not an asset reference: {sha!r} (expected 'sha256:<hex>')"))
    meta = m.ASSET_STORE.head(ref)
    if meta is None:
        raise HTTPException(status_code=404, detail=(
            f"this node does not hold {ref}: an address is for bytes that are here"))
    await m._room_to_read(room_id)
    citing: Dict[str, Dict[str, Any]] = {}
    rights = await m._rights_seen_anywhere(room_id, ref, request, citing=citing)
    rights = await m._corpus_gate(ref, request, door=room_id, room_rights=rights)
    await m._participants_gate(room_id, ref, request, rights=rights, citing=citing)

    size = int(meta.get("size") or 0)
    threshold = signed_min_bytes()
    embargoed = bool((rights or {}).get("embargo_active")) or any(
        (r or {}).get("embargo_active") for r in citing.values())
    asked = int(seconds or DEFAULT_ADDRESS_SECONDS)
    secs = max(MIN_ADDRESS_SECONDS, min(asked, MAX_ADDRESS_SECONDS))
    base = (os.environ.get("EM_PUBLIC_BASE") or "").rstrip("/")
    node_url = f"{base}/v1/rooms/{room_id}/asset/{ref}"
    reason = ""
    signed = None
    if embargoed:
        reason = "embargo: never a signed address — the node's, through the gate"
    elif size < threshold:
        reason = (f"small ({size} bytes, below {threshold}): the node's address "
                  f"is as fast")
    else:
        signed = recordings.signed_by_store(m.ASSET_STORE, ref, secs)
        if not signed:
            reason = "this store does not sign addresses: the node's, through the gate"
    if signed:
        LOG.info("signed address for %s in %s to %s, %ss", ref, room_id, who or "dev", secs)
        return {"ref": ref, "url": signed, "signed_by": "store", "expires_in": secs,
                "expires_at": recordings._iso(time.time() + secs), "size": size,
                "threshold": threshold, "reason": ""}
    return {"ref": ref, "url": node_url, "signed_by": "node", "expires_in": None,
            "expires_at": None, "size": size, "threshold": threshold, "reason": reason}
