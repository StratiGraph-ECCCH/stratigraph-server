"""THE NODE'S MCP SURFACE: a room, seen by an assistant, with its person's name on it.

Steps 5 and 6 of the AI part (E.D., 30 November 2026), built together because
the surface is one: publishing a server that can only read and changing its
contract the next day is worse than publishing it whole.

**How you come in.** With the person's Keycloak token, that is with their
ORCID — this router hangs off `v1`, which carries the token, so there is no
second way in. No service key: an MCP that acts in nobody's name is a door
without a name.

**What you see.** The rooms that person has a role in, with the rights of that
role, no more and no less. Every read here is a read the REST door already
does, through the same functions.

**What you may write, and how.** The operations the socket already accepts,
and **by default they are born as proposals** that somebody in the room
confirms with one gesture. Direct writing is turned on per room by whoever
manages it. A proposal is not a write: it waits in a store beside the room
(`app/proposals.py`), never in the graph.

**And when it is written**, it goes through `_ws.apply_from_connector`, the
one path the REST door uses: the author is the server's, from the token, never
the client's, and the operation carries two annotations — `via: mcp` and the
model the client declared. So an archaeologist rereading the story of a unit
can see that this relation was written by them, by the hand of an assistant.

**The families become tools** (E.D., 13 December 2026, NIGHT MCP2). Beside
the generic operations — which stay, for EMStudio and for whatever the
repertoire does not cover, and always as proposals — the surface offers the
typed tools of the field (`app/family_tools.py`), read from the phrasebook of
stratigraph-templates. A family tool PROPOSES and never writes; a delicate
operation (changing a written value, removing a relation, deleting a unit or an
attachment) is never written directly, not even where the room's direct
writing is on, and its confirmation declares an explicit gesture. Every
operation that comes from a recording carries `source` beside `via` and
`model`: the recording's digest, the seconds, the transcript's version, the
engine, the path (`rules` | `llm`) and the phrase — so that a corrected
transcript finds the operations to review.

**Written by hand, not with an SDK**, for the reason that cost a release on 28
November: a new dependency also has to reach the Dockerfile's pip line, which
is written by hand, and that is exactly where `python-multipart` went missing.
JSON-RPC 2.0 over one POST is two hundred lines and no new dependency.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

#: The revision of the protocol this surface answers with. Said out loud
#: because a client that gets no version has to guess one.
PROTOCOL_VERSION = "2025-06-18"

#: what goes on an operation that came through here
VIA = "mcp"

#: JSON-RPC's own numbers, so a client's library can tell the cases apart
PARSE_ERROR, BAD_REQUEST, NO_METHOD, BAD_PARAMS, INTERNAL = (
    -32700, -32600, -32601, -32602, -32603)

#: the operations this surface accepts — the socket's, and nothing invented
WRITE_OPS = ("add_node", "update_field", "remove_node", "add_edge", "remove_edge")


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


# ── quello che il nodo sa dire di sé ─────────────────────────────────────────

def _server_info() -> Dict[str, Any]:
    from . import __version__

    return {"name": "stratigraph-server", "version": __version__}


async def _rooms_of(request: Request) -> List[Dict[str, Any]]:
    """The rooms this token has a role in — the same list `GET /v1/rooms`
    answers, through the same function, so the two cannot drift."""
    from .main import list_rooms

    told = await list_rooms(request)
    return [r.model_dump() if hasattr(r, "model_dump") else dict(r)
            for r in (told.rooms if hasattr(told, "rooms") else told)]


async def _room_for(room_id: str, request: Request, *, write: bool = False):
    """The room and the caller's role in it, or an RPC error with the sentence.

    Resolved by `_acting_role`, the same one the REST and socket doors use:
    two implementations of «who are you here» is one more than the number that
    can stay right.
    """
    from fastapi import HTTPException

    from .main import _acting_role

    try:
        _acl, room, role, who = await _acting_role(room_id, request)
    except HTTPException as exc:
        raise RpcError(BAD_PARAMS, str(exc.detail)) from None
    if role is None:
        raise RpcError(BAD_PARAMS,
                       f"you have no role in the room {room_id!r}, so this "
                       f"node tells you nothing about it")
    if write and not getattr(role, "can_write", False):
        raise RpcError(BAD_PARAMS,
                       f"writing in {room_id!r} takes editor or above; a "
                       f"reader reads")
    return room, role, who


def _ops_or_refuse(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise RpcError(BAD_PARAMS, "`operations` is a non-empty list")
    out: List[Dict[str, Any]] = []
    for one in raw:
        if not isinstance(one, dict):
            raise RpcError(BAD_PARAMS, "every operation is an object")
        verb = str(one.get("op") or "")
        if verb not in WRITE_OPS:
            raise RpcError(
                BAD_PARAMS,
                f"{verb or 'nothing'!r} is not an operation of a room: "
                f"{', '.join(WRITE_OPS)}")
        out.append(dict(one))
    return out


#: the keys of `source` (decision 4 of E.D., 13 December 2026)
SOURCE_KEYS = ("object", "start", "end", "transcript_version", "engine", "path",
               "phrase")
#: who interpreted what was said: the rules of the phrasebook, or a model
SOURCE_PATHS = ("rules", "llm")

#: THE KEY THE PROVENANCE IS WRITTEN UNDER, and why it is not `source`.
#:
#: An operation is a flat object, and `source` is already a word in that
#: vocabulary: on an `add_edge` it is WHERE THE EDGE STARTS
#: (`family_tools._edge_op`). Stamping the provenance of a recording into
#: `source` therefore overwrote the origin of every edge a spoken command
#: produced — measured on StratiField's bench on 15 December 2026: a unit
#: created with its area no longer belonged to that area, and the relation said
#: next answered «there is no unit 105 in area B».
#:
#: It is the same collision `app/wire.py` describes between the envelope's
#: `source` and an edge's, cured there by giving each vocabulary its own room.
#: The cure is the same one layer down: provenance travels under a word that
#: belongs to nothing else, for nodes and for edges alike — a relation said out
#: loud carries its source as much as a unit does.
PROVENANCE = "provenance"


def _source_or_refuse(raw: Any) -> Dict[str, Any]:
    """`source`, checked: where an operation that came from a recording came
    from. Written in the room's register beside `via` and `model`, so that when
    a transcript is corrected the operations to review can be found
    (`operations_from_recording`).

    Strict on the shape (a digest is a digest, seconds are seconds, the path is
    `rules` or `llm`); open on two names the node may not know yet — an engine
    not on its list of models, a phrase not in its phrasebook — which are kept
    and MARKED (`engine_listed`, `phrase_known`), because refusing the
    provenance of a real recording would lose it, and losing it is worse.
    """
    if raw in (None, "", {}):
        return {}
    if not isinstance(raw, dict):
        raise RpcError(BAD_PARAMS, "`source` is an object")
    unknown = [k for k in raw if k not in SOURCE_KEYS]
    if unknown:
        raise RpcError(BAD_PARAMS, f"`source` takes {', '.join(SOURCE_KEYS)} "
                                   f"(not {', '.join(unknown)})")
    out: Dict[str, Any] = {}
    obj = str(raw.get("object") or "").strip().lower()
    if obj:
        import re as _re
        hit = _re.match(r"^(sha256:)?([0-9a-f]{64})$", obj)
        if not hit:
            raise RpcError(BAD_PARAMS, "`source.object` is the recording's digest "
                                       "in the bucket: 'sha256:<64 hex>'")
        out["object"] = f"sha256:{hit.group(2)}"
    for key in ("start", "end"):
        if raw.get(key) not in (None, ""):
            try:
                value = float(raw[key])
            except (TypeError, ValueError):
                raise RpcError(BAD_PARAMS, f"`source.{key}` is seconds, a number") from None
            if value < 0:
                raise RpcError(BAD_PARAMS, f"`source.{key}` is seconds from the "
                                           f"start of the recording, not negative")
            out[key] = value
    if "start" in out and "end" in out and out["end"] < out["start"]:
        raise RpcError(BAD_PARAMS, "`source.end` comes after `source.start`")
    if (out.get("start") is not None or out.get("end") is not None) and not out.get("object"):
        raise RpcError(BAD_PARAMS, "seconds without `source.object` point into no "
                                   "recording")
    for key in ("transcript_version", "engine", "phrase"):
        if raw.get(key) not in (None, ""):
            out[key] = str(raw[key]).strip()[:200]
    path = str(raw.get("path") or "").strip().lower()
    if path:
        if path not in SOURCE_PATHS:
            raise RpcError(BAD_PARAMS, f"`source.path` is {' or '.join(SOURCE_PATHS)}")
        out["path"] = path
    if out.get("engine"):
        from . import models_catalog
        try:
            listed = models_catalog.models() or []
        except Exception:                                   # noqa: BLE001
            listed = []
        out["engine_listed"] = any(m.get("id") == out["engine"] for m in listed)
    if out.get("phrase"):
        from . import phrasebook as _pb
        try:
            out["phrase_known"] = _pb.phrase_known(out["phrase"])
        except Exception:                                   # noqa: BLE001
            out["phrase_known"] = False
    return out


def _stamped(ops: List[Dict[str, Any]], model: str,
             source: Optional[Dict[str, Any]] = None,
             tool: str = "") -> List[Dict[str, Any]]:
    """`via: mcp`, the model if the client declared one, and the provenance when
    the operation came from a recording. The author is NOT set here:
    `apply_from_connector` takes it from the token, which is the whole point.

    The provenance goes under :data:`PROVENANCE` and never under `source`,
    which an edge already owns."""
    out = []
    for one in ops:
        entry = dict(one, via=VIA)
        if model:
            entry["model"] = model
        if source:
            entry[PROVENANCE] = dict(source)
        if tool:
            entry["tool"] = tool
        out.append(entry)
    return out


def _section_of(room, graph_id: str = "") -> Dict[str, Any]:
    """The graph of the study a tool reads (the active one by default)."""
    section = room._section(graph_id or None)
    if section is None:
        raise RpcError(BAD_PARAMS, f"the study has no graph {graph_id!r}"
                       if graph_id else "the study has no graph yet")
    return section


# ── le risorse: quello che si legge ──────────────────────────────────────────

async def _resource_list(request: Request) -> Dict[str, Any]:
    rooms = await _rooms_of(request)
    found = [{"uri": "em://node",
              "name": "This node",
              "description": "what kind of node this is, the roles its models "
                             "cover, and its phrasebook",
              "mimeType": "application/json"},
             {"uri": "em://phrasebook",
              "name": "The phrasebook of this node",
              "description": "the families of field commands, the tools that "
                             "answer them (fields, closed values, risk, readback) "
                             "and which are not available, and why",
              "mimeType": "application/json"},
             {"uri": "em://phrasebook/phrases",
              "name": "The phrases",
              "description": "what can be said in the field, phrase by phrase, "
                             "with the tool each calls — the common ones and "
                             "this node's own",
              "mimeType": "application/json"}]
    for room in rooms:
        rid = str(room.get("room_id") or "")
        if not rid:
            continue
        title = str(room.get("title") or rid)
        found.append({"uri": f"em://rooms/{rid}/document", "name": title,
                      "description": "the room's study, as em.json",
                      "mimeType": "application/json"})
        found.append({"uri": f"em://rooms/{rid}/changes",
                      "name": f"{title} — since you last looked",
                      "description": "what changed in this room, counted and "
                                     "never replayed",
                      "mimeType": "application/json"})
    return {"resources": found}


async def _resource_read(request: Request, uri: str) -> Dict[str, Any]:
    from .main import node_models, room_changes, room_document
    from . import node_kind as node_kind_module

    async def payload() -> Any:
        from . import phrasebook as phrasebook_module
        if uri == "em://node":
            told = node_models(request)
            return {"kind": node_kind_module.kind(),
                    "model_roles": list(told.roles),
                    "models_offered": bool(told.offered),
                    "phrasebook": phrasebook_module.describe()}
        if uri == "em://phrasebook":
            try:
                cat = phrasebook_module.catalogue()
            except phrasebook_module.PhrasebookMissing as exc:
                raise RpcError(INTERNAL, str(exc)) from None
            return {**phrasebook_module.describe(),
                    "unit_kinds": cat.get("unit_kinds"),
                    "relations": cat.get("relations"),
                    "quantities": cat.get("quantities"),
                    "correctable": cat.get("correctable"),
                    "vocabularies": cat.get("vocabularies"),
                    "tools": cat.get("tools")}
        if uri == "em://phrasebook/phrases":
            return {"common": phrasebook_module.phrases(),
                    "local": phrasebook_module.local_phrases()}
        parts = uri.split("/")
        if len(parts) == 5 and uri.startswith("em://rooms/"):
            room_id, what = parts[3], parts[4]
            await _room_for(room_id, request)
            if what == "document":
                return (await room_document(room_id, request)).model_dump()
            if what == "changes":
                since = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                      time.gmtime(time.time() - 24 * 3600))
                return (await room_changes(room_id, request, since)).model_dump()
        raise RpcError(BAD_PARAMS, f"{uri!r} is not a resource of this node")

    body = await payload()
    return {"contents": [{"uri": uri, "mimeType": "application/json",
                          "text": json.dumps(body, ensure_ascii=False,
                                             default=str)}]}


# ── gli strumenti: quello che si fa ──────────────────────────────────────────

def _tools() -> List[Dict[str, Any]]:
    room = {"type": "string", "description": "the room's id"}
    return [
        {"name": "list_rooms",
         "description": "The rooms you have a role in on this node.",
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "read_room",
         "description": "One room's study, as em.json.",
         "inputSchema": {"type": "object", "properties": {"room": room},
                         "required": ["room"]}},
        {"name": "room_changes",
         "description": "What changed in a room since an instant — counted, "
                        "never replayed. The answer says how far back the "
                        "room can read.",
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "since": {"type": "string",
                                                  "description": "an ISO instant"}},
                         "required": ["room"]}},
        {"name": "list_recordings",
         "description": "The recordings this room keeps: mode (command or "
                        "diary), who made each, the units it touches, and the "
                        "transcriptions made from it with the engine of each. "
                        "Reads; writes nothing.",
         "annotations": {"readOnlyHint": True},
         "inputSchema": {"type": "object", "properties": {"room": room},
                         "required": ["room"]}},
        {"name": "list_todos",
         "description": "The things to do this room keeps — what, on which "
                        "unit, by when, done or not. They are not in the "
                        "study: the graph documents the site, a thing to do "
                        "organises the work. Reads; writes nothing.",
         "annotations": {"readOnlyHint": True},
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "open_only": {"type": "boolean"},
                                        "about": {"type": "string",
                                                  "description": "the id of a unit"}},
                         "required": ["room"]}},
        {"name": "add_todo",
         "description": "Propose a thing to do in this room: the sentence, the "
                        "unit it is about, the day it is for. Like every "
                        "field verb it PROPOSES: a person in the room "
                        "confirms, and the thing to do is theirs.",
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "said": {"type": "string"},
                                        "about": {"type": "string",
                                                  "description": "the id of a unit of this room"},
                                        "due": {"type": "string",
                                                "description": "YYYY-MM-DD"},
                                        "model": {"type": "string"},
                                        "source": {"type": "object"}},
                         "required": ["room", "said"]}},
        {"name": "recording_address",
         "description": "An address a transcription service can read one "
                        "recording from, for a few minutes. Say which engine "
                        "it is for: the release is written down. Reads; the "
                        "engine never writes to the store.",
         "annotations": {"readOnlyHint": True},
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "ref": {"type": "string",
                                                "description": "sha256:<hex> of the audio"},
                                        "engine": {"type": "string",
                                                   "description": "which engine will read it"},
                                        "seconds": {"type": "integer",
                                                    "description": "how long it should live"}},
                         "required": ["room", "ref"]}},
        {"name": "propose_operations",
         "description": "Propose graph operations for somebody in the room to "
                        "confirm. This does NOT change the study. Where the "
                        "room's manager has turned direct writing on, use "
                        "apply_operations instead.",
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "operations": {"type": "array",
                                                       "items": {"type": "object"}},
                                        "model": {"type": "string"},
                                        "note": {"type": "string"},
                                        "source": {"type": "object"},
                                        "graph_id": {"type": "string"}},
                         "required": ["room", "operations"]}},
        {"name": "list_proposals",
         "description": "The proposals waiting in a room.",
         "inputSchema": {"type": "object", "properties": {"room": room},
                         "required": ["room"]}},
        {"name": "confirm_proposal",
         "description": "Apply a waiting proposal. The author is the person "
                        "whose token confirms it. A DELICATE proposal is "
                        "confirmed only with an explicit `gesture` (touch, "
                        "click, keyboard) — never the voice.",
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "proposal": {"type": "string"},
                                        "gesture": {"type": "string",
                                                    "enum": ["touch", "click",
                                                             "keyboard", "voice"]}},
                         "required": ["room", "proposal"]}},
        {"name": "discard_proposal",
         "description": "Throw a waiting proposal away.",
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "proposal": {"type": "string"}},
                         "required": ["room", "proposal"]}},
        {"name": "apply_operations",
         "description": "Write graph operations into a room at once. Allowed "
                        "only where the room's manager turned direct writing "
                        "on, and never for a delicate operation (a removal, "
                        "or a change to a value already written): those are "
                        "always proposals.",
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "operations": {"type": "array",
                                                       "items": {"type": "object"}},
                                        "model": {"type": "string"},
                                        "source": {"type": "object"},
                                        "graph_id": {"type": "string"}},
                         "required": ["room", "operations"]}},
    ] + _family_tools()


def _family_tools() -> List[Dict[str, Any]]:
    from . import family_tools
    return family_tools.mcp_tools()


async def apply_now(room, ops: List[Dict[str, Any]], *, request: Request,
                    who: Optional[str], graph_id: str = "") -> Dict[str, Any]:
    """The one way this surface writes: the path the REST door uses.

    No `room.apply` here and nowhere else outside `ws.py`
    (`tests/test_write_paths.py`), so the MCP surface is a transport and not a
    second arbiter.
    """
    from . import ws as _ws
    from .main import authenticator, signature_auth

    return await _ws.apply_from_connector(
        room, ops, source=VIA, graph_id=graph_id or None, author=who,
        auth=signature_auth(authenticator.require_token(request)))


async def _tool_call(request: Request, name: str,
                     args: Dict[str, Any]) -> Dict[str, Any]:
    from .main import room_changes, room_document
    from .proposals import PROPOSALS, ProposalError

    room_id = str(args.get("room") or "")

    if name == "list_rooms":
        return {"rooms": await _rooms_of(request)}

    if name == "read_room":
        await _room_for(room_id, request)
        return (await room_document(room_id, request)).model_dump()

    if name == "room_changes":
        await _room_for(room_id, request)
        return (await room_changes(room_id, request,
                                   str(args.get("since") or ""))).model_dump()

    if name == "list_recordings":
        await _room_for(room_id, request)
        from .main import room_recordings
        return (await room_recordings(room_id, request)).model_dump()

    if name == "list_todos":
        room, _role, _who = await _room_for(room_id, request)
        from .main import room_todos
        answer = await room_todos(room_id, request,
                                  bool(args.get("open_only")),
                                  str(args.get("about") or ""))
        return answer.model_dump()

    if name == "add_todo":
        room, _role, who = await _room_for(room_id, request, write=True)
        from . import todos as todos_module
        source = _source_or_refuse(args.get("source"))
        about = str(args.get("about") or "").strip()
        if about:
            section = _section_of(room, str(args.get("graph_id") or ""))
            from s3dgraphy.crdt import live_nodes
            if about not in {str(n.get("id")) for n in live_nodes(section)}:
                raise RpcError(BAD_PARAMS, f"there is no {about} in this room: a "
                                           f"thing to do is about something that "
                                           f"is here")
        try:
            raw_ops = todos_module.write_ops(
                str(args.get("said") or ""), node_id=todos_module.new_id(),
                about=about, due=str(args.get("due") or ""))
        except todos_module.TodoRefused as exc:
            raise ToolAnswerError({"tool": name, "said": str(exc)}) from None
        model = str(args.get("model") or "")
        ops = _stamped(raw_ops, model, source, tool=name)
        try:
            made = PROPOSALS.add(room_id, ops=ops, person=str(who or ""), model=model,
                                 note="", graph_id=str(args.get("graph_id") or ""),
                                 risk="normal", tool=name,
                                 readback={"en": f"To do: {args.get('said')}",
                                           "it": f"Da fare: {args.get('said')}"},
                                 source=source)
        except ProposalError as exc:
            raise ToolAnswerError({"tool": name, "said": str(exc)}) from None
        return {"proposed": made["id"], "tool": name, "risk": "normal",
                "applied": False,
                "said": "nothing changed in the study — and a thing to do never "
                        "changes it: read the sentence back to the person; it is "
                        "written when they confirm"}

    if name == "recording_address":
        await _room_for(room_id, request)
        from .main import AddressIn, room_recording_address
        body = AddressIn(engine=str(args.get("engine") or ""),
                         seconds=args.get("seconds"))
        answer = await room_recording_address(
            room_id, str(args.get("ref") or ""), request, body)
        return answer.model_dump()

    if name == "list_proposals":
        await _room_for(room_id, request)
        return {"room": room_id, "direct": PROPOSALS.writes_directly(room_id),
                "proposals": PROPOSALS.waiting(room_id)}

    if name == "propose_operations":
        room, _role, who = await _room_for(room_id, request, write=True)
        from . import family_tools
        source = _source_or_refuse(args.get("source"))
        raw_ops = _ops_or_refuse(args.get("operations"))
        risk, why = family_tools.risk_of_ops(
            raw_ops, room._section(str(args.get("graph_id") or "") or None))
        ops = _stamped(raw_ops, str(args.get("model") or ""), source)
        try:
            made = PROPOSALS.add(room_id, ops=ops, person=str(who or ""),
                                 model=str(args.get("model") or ""),
                                 note=str(args.get("note") or ""),
                                 graph_id=str(args.get("graph_id") or ""),
                                 risk=risk, source=source, why=why)
        except ProposalError as exc:
            raise RpcError(BAD_PARAMS, str(exc)) from None
        return {"proposed": made["id"], "operations": len(ops),
                "applied": False, "risk": risk, "why": why,
                "said": "nothing changed in the study: somebody in the room "
                        "confirms this proposal, and only then is it written"
                        + ("; it is DELICATE, so the confirmation declares an "
                           "explicit gesture" if risk == "delicate" else "")}

    if name == "discard_proposal":
        _room, _role, _who = await _room_for(room_id, request, write=True)
        try:
            gone = PROPOSALS.drop(room_id, str(args.get("proposal") or ""))
        except ProposalError as exc:
            raise RpcError(BAD_PARAMS, str(exc)) from None
        return {"discarded": gone["id"]}

    if name == "confirm_proposal":
        room, _role, who = await _room_for(room_id, request, write=True)
        from .proposals import confirmation_refused
        pid = str(args.get("proposal") or "")
        gesture = str(args.get("gesture") or "").strip().lower()
        try:
            seen = PROPOSALS.peek(room_id, pid)
        except ProposalError as exc:
            raise RpcError(BAD_PARAMS, str(exc)) from None
        refused = confirmation_refused(seen, gesture)
        if refused:
            raise RpcError(BAD_PARAMS, refused, {"risk": seen.get("risk"),
                                                 "proposal": pid})
        try:
            item = PROPOSALS.take(room_id, pid)
        except ProposalError as exc:
            raise RpcError(BAD_PARAMS, str(exc)) from None
        outcome = await apply_now(room, confirmed_ops(item, gesture),
                                  request=request, who=who,
                                  graph_id=item.get("graph_id") or "")
        return {"confirmed": item["id"], **outcome}

    if name == "apply_operations":
        room, _role, who = await _room_for(room_id, request, write=True)
        if not PROPOSALS.writes_directly(room_id):
            return {"applied": 0,
                    "said": "this room takes proposals: use "
                            "propose_operations, and somebody in the room "
                            "confirms. Whoever manages the room can turn "
                            "direct writing on for it"}
        from . import family_tools
        raw_ops = _ops_or_refuse(args.get("operations"))
        risk, why = family_tools.risk_of_ops(
            raw_ops, room._section(str(args.get("graph_id") or "") or None))
        if risk == "delicate":
            # MAI DIRETTE (decisione 3, 13 dic 2026): togliere, cancellare o
            # cambiare un valore scritto resta una proposta anche dove la
            # stanza scrive direttamente.
            return {"applied": 0, "risk": risk, "why": why,
                    "said": "these operations are DELICATE — they remove or change "
                            "what is already written — and are never written "
                            "directly, not even where direct writing is on: use "
                            "propose_operations, and a person confirms with an "
                            "explicit gesture"}
        ops = _stamped(raw_ops, str(args.get("model") or ""),
                       _source_or_refuse(args.get("source")))
        return await apply_now(room, ops, request=request, who=who,
                               graph_id=str(args.get("graph_id") or ""))

    from . import family_tools
    if name in family_tools.tool_names():
        return await _family_call(request, name, args)

    raise RpcError(BAD_PARAMS, f"{name!r} is not a tool of this node")


def confirmed_ops(item: Dict[str, Any], gesture: str) -> List[Dict[str, Any]]:
    """The operations of a proposal as they are written: with the gesture that
    confirmed them, when one was declared — part of the story of the unit."""
    if not gesture:
        return list(item["ops"])
    return [dict(op, confirmed_with=gesture) for op in item["ops"]]


class ToolAnswerError(Exception):
    """A family tool refused: answered as a result with `isError: true`."""

    def __init__(self, body: Dict[str, Any]) -> None:
        super().__init__(str(body.get("said") or ""))
        self.body = body


async def _family_call(request: Request, name: str,
                       args: Dict[str, Any]) -> Dict[str, Any]:
    """One family tool: checks, plan, proposal — or a read."""
    from . import family_tools, phrasebook as phrasebook_module
    from .proposals import PROPOSALS, ProposalError

    tool = phrasebook_module.tool(name) or {}
    room_id = str(args.get("room") or "")
    risk = str(tool.get("risk") or "normal")
    proposing = risk != "read" and tool.get("status") == "available"
    writes_aside = name in ("next_unit_number", "cancel_last_proposal")
    room, _role, who = await _room_for(room_id, request,
                                       write=proposing or writes_aside)
    graph_id = str(args.get("graph_id") or "")
    try:
        if tool.get("status") != "available":
            raise family_tools.ToolRefusal(
                str((tool.get("reason") or {}).get("en") or "not available"),
                available=False, family=tool.get("family"),
                reason=tool.get("reason") or {})
        if name == "next_unit_number":
            return _next_number(room, room_id, args, who, tool)
        if name == "cancel_last_proposal":
            mine = [p for p in PROPOSALS.waiting(room_id)
                    if p.get("person") == str(who or "")]
            if not mine:
                raise family_tools.ToolRefusal(
                    "you have no proposal waiting in this room: what is already "
                    "written is undone with remove_relation, delete_unit or "
                    "correct_value")
            last = mine[-1]
            try:
                PROPOSALS.drop(room_id, last["id"])
            except ProposalError as exc:
                raise family_tools.ToolRefusal(str(exc)) from None
            lang = str(args.get("lang") or "en")[:2]
            said = (last.get("readback") or {}).get(lang) or \
                (last.get("readback") or {}).get("en") or f"{len(last['ops'])} operations"
            return {"discarded": last["id"],
                    "readback": family_tools.fill(
                        (tool.get("readback") or {}).get(lang if lang in
                                                         family_tools.LANGUAGES else "en", ""),
                        {"readback": said})}
        if name == "operations_from_recording":
            return _from_recording(room, room_id, args, tool)
        section = _section_of(room, graph_id)
        if not proposing:
            return family_tools.read_tool(name, args, section=section)
        source = _source_or_refuse(args.get("source"))
        from .assets import ASSET_STORE
        from . import asset_homes as asset_homes_module
        from .numbers import RESERVATIONS
        plan = family_tools.plan_for(
            name, args, section=section, document=room.document,
            room_id=room_id, person=str(who or ""), reservations=RESERVATIONS,
            asset_store=ASSET_STORE, asset_homes=asset_homes_module.ASSET_HOMES)
    except family_tools.ToolRefusal as exc:
        raise ToolAnswerError({"tool": name, "said": exc.message, **exc.details}) from None

    model = str(args.get("model") or "")
    ops = _stamped(plan.ops, model, source, tool=name)
    try:
        made = PROPOSALS.add(room_id, ops=ops, person=str(who or ""), model=model,
                             note=str(args.get("note") or ""), graph_id=graph_id,
                             risk=plan.risk, tool=name, readback=plan.readback,
                             source=source, why=plan.overwrites)
    except ProposalError as exc:
        raise ToolAnswerError({"tool": name, "said": str(exc)}) from None
    return {"proposed": made["id"], "tool": name, "risk": plan.risk,
            "readback": plan.readback, "operations": len(ops), "applied": False,
            **({"overwrites": plan.overwrites} if plan.overwrites else {}),
            **{k: v for k, v in plan.answer.items() if k in ("unit", "before")},
            "said": "nothing changed in the study: read the sentence back to the "
                    "person; it is written only when they confirm"
                    + (" with an explicit gesture (touch, click, keyboard)"
                       if plan.risk == "delicate" else "")}


def _next_number(room, room_id: str, args: Dict[str, Any], who: Optional[str],
                 tool: Dict[str, Any]) -> Dict[str, Any]:
    from . import family_tools
    from .numbers import RESERVATIONS, NumberError

    cat = family_tools.catalogue()
    label, _node_type = family_tools._kind(cat, args.get("kind"))
    try:
        told = RESERVATIONS.ask(room_id, "next", kind=label,
                                area=args.get("area") or "",
                                person=str(who or ""), document=room.document)
    except NumberError as exc:
        raise family_tools.ToolRefusal(str(exc)) from None
    if not told.get("ok"):
        raise family_tools.ToolRefusal(str(told.get("reason") or "not kept"))
    record = told["reservation"]
    slots = {"kind": label, "number": record["number"], "area": record.get("area") or ""}
    return {"reservation": record,
            "readback": family_tools.readbacks(tool, {"en": slots, "it": slots}),
            "said": "kept aside, not written: the number becomes a unit's name "
                    "when create_unit is confirmed"}


def _from_recording(room, room_id: str, args: Dict[str, Any],
                    tool: Dict[str, Any]) -> Dict[str, Any]:
    from . import family_tools
    from .proposals import PROPOSALS

    source = _source_or_refuse({"object": args.get("object")})
    ref = source.get("object")
    if not ref:
        raise family_tools.ToolRefusal("name the recording by its digest: 'sha256:<64 hex>'")
    version = str(args.get("transcript_version") or "").strip()

    def same(op: Dict[str, Any]) -> bool:
        # `provenance` today; a DICT in `source` is a row written before 15 Dec
        # 2026, when the stamp still landed on the edge's own word. Read, never
        # rewritten: the registers stay as they were.
        src = op.get(PROVENANCE)
        if not isinstance(src, dict):
            src = op.get("source") if isinstance(op.get("source"), dict) else {}
        return src.get("object") == ref and (
            not version or str(src.get("transcript_version") or "") == version)

    rows = room.journal.read() if getattr(room, "journal", None) is not None \
        else list(room.oplog)
    written = [op for op in rows if isinstance(op, dict) and same(op)]
    waiting = [p for p in PROPOSALS.waiting(room_id) if any(same(o) for o in p["ops"])]
    slots = {"count": len(written), "waiting": len(waiting)}
    return {"object": ref, "transcript_version": version or None,
            "operations": written,
            "proposals": [{"id": p["id"], "tool": p.get("tool"), "risk": p.get("risk"),
                           "readback": p.get("readback")} for p in waiting],
            "readback": family_tools.readbacks(tool, {"en": slots, "it": slots})}


# ── JSON-RPC ─────────────────────────────────────────────────────────────────

async def _dispatch(request: Request, method: str,
                    params: Dict[str, Any]) -> Any:
    if method == "initialize":
        return {"protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"resources": {}, "tools": {}},
                "serverInfo": _server_info(),
                "instructions":
                    "The rooms you have a role in on this StratiGraph node. "
                    "Reads are resources and tools; writes are proposals a "
                    "person in the room confirms, unless that room's manager "
                    "turned direct writing on. Every operation carries your "
                    "ORCID, taken from your token. The field tools of the "
                    "phrasebook (create_unit, describe_unit, add_relation…) "
                    "always propose: read their `readback` to the person. "
                    "Delicate proposals — removing, deleting, changing a "
                    "written value — are confirmed only with an explicit "
                    "gesture. Put `source` on what came from a recording."}
    if method == "ping":
        return {}
    if method == "resources/list":
        return await _resource_list(request)
    if method == "resources/read":
        return await _resource_read(request, str(params.get("uri") or ""))
    if method == "tools/list":
        return {"tools": _tools()}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments")
        try:
            told = await _tool_call(request, name,
                                    args if isinstance(args, dict) else {})
        except ToolAnswerError as exc:
            return {"content": [{"type": "text",
                                 "text": json.dumps(exc.body, ensure_ascii=False,
                                                    default=str)}],
                    "isError": True}
        return {"content": [{"type": "text",
                             "text": json.dumps(told, ensure_ascii=False,
                                                default=str)}],
                "isError": False}
    raise RpcError(NO_METHOD, f"this node's MCP surface has no method "
                              f"{method!r}")


def _answer(rid: Any, result: Any = None,
            error: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {"jsonrpc": "2.0", "id": rid}
    if error is not None:
        body["error"] = error
    else:
        body["result"] = result
    return body


async def _one(request: Request, message: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _answer(None, error={"code": BAD_REQUEST,
                                    "message": "a message of this surface is "
                                               "JSON-RPC 2.0"})
    rid = message.get("id")
    method = str(message.get("method") or "")
    params = message.get("params")
    params = params if isinstance(params, dict) else {}
    try:
        result = await _dispatch(request, method, params)
    except RpcError as exc:
        if rid is None:
            return None            # una notifica non riceve risposta
        return _answer(rid, error={"code": exc.code, "message": exc.message,
                                   **({"data": exc.data} if exc.data else {})})
    if rid is None:
        return None                # `notifications/initialized` e simili
    return _answer(rid, result=result)


async def rpc(request: Request, body: Any = Body(default=None)) -> JSONResponse:
    """The node's MCP surface, over one POST.

    JSON-RPC 2.0, JSON in and JSON out: the plain HTTP transport, which is
    what a client that asks and waits needs. A notification (no `id`) gets 202
    and no body, as the protocol says.
    """
    if body is None:
        return JSONResponse(status_code=400, content=_answer(
            None, error={"code": PARSE_ERROR, "message": "no JSON-RPC body"}))
    if isinstance(body, list):
        out = [a for a in [await _one(request, m) for m in body] if a]
        if not out:
            return JSONResponse(status_code=202, content=None)
        return JSONResponse(content=out)
    answer = await _one(request, body)
    if answer is None:
        return JSONResponse(status_code=202, content=None)
    return JSONResponse(content=answer)


def mount(token_router: APIRouter) -> None:
    """One route on the router that carries the token: there is no second way
    into this surface, and no key that is not a person's."""
    token_router.add_api_route(
        "/mcp", rpc, methods=["POST"], tags=["node"],
        summary="The node's MCP surface: the rooms you work in, for an assistant",
        response_model=None,
        responses={200: {"description": "the JSON-RPC answer"},
                   202: {"description": "a notification: nothing to answer"}})
