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


def _stamped(ops: List[Dict[str, Any]], model: str) -> List[Dict[str, Any]]:
    """`via: mcp`, and the model if the client declared one. The author is NOT
    set here: `apply_from_connector` takes it from the token, which is the
    whole point."""
    out = []
    for one in ops:
        entry = dict(one, via=VIA)
        if model:
            entry["model"] = model
        out.append(entry)
    return out


# ── le risorse: quello che si legge ──────────────────────────────────────────

async def _resource_list(request: Request) -> Dict[str, Any]:
    rooms = await _rooms_of(request)
    found = [{"uri": "em://node",
              "name": "This node",
              "description": "what kind of node this is, and the roles its "
                             "models cover",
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
        if uri == "em://node":
            told = node_models(request)
            return {"kind": node_kind_module.kind(),
                    "model_roles": list(told.roles),
                    "models_offered": bool(told.offered)}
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
                                        "graph_id": {"type": "string"}},
                         "required": ["room", "operations"]}},
        {"name": "list_proposals",
         "description": "The proposals waiting in a room.",
         "inputSchema": {"type": "object", "properties": {"room": room},
                         "required": ["room"]}},
        {"name": "confirm_proposal",
         "description": "Apply a waiting proposal. The author is the person "
                        "whose token confirms it.",
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "proposal": {"type": "string"}},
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
                        "on; otherwise it answers with what to do instead.",
         "inputSchema": {"type": "object",
                         "properties": {"room": room,
                                        "operations": {"type": "array",
                                                       "items": {"type": "object"}},
                                        "model": {"type": "string"},
                                        "graph_id": {"type": "string"}},
                         "required": ["room", "operations"]}},
    ]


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

    if name == "list_proposals":
        await _room_for(room_id, request)
        return {"room": room_id, "direct": PROPOSALS.writes_directly(room_id),
                "proposals": PROPOSALS.waiting(room_id)}

    if name == "propose_operations":
        _room, _role, who = await _room_for(room_id, request, write=True)
        ops = _stamped(_ops_or_refuse(args.get("operations")),
                       str(args.get("model") or ""))
        try:
            made = PROPOSALS.add(room_id, ops=ops, person=str(who or ""),
                                 model=str(args.get("model") or ""),
                                 note=str(args.get("note") or ""),
                                 graph_id=str(args.get("graph_id") or ""))
        except ProposalError as exc:
            raise RpcError(BAD_PARAMS, str(exc)) from None
        return {"proposed": made["id"], "operations": len(ops),
                "applied": False,
                "said": "nothing changed in the study: somebody in the room "
                        "confirms this proposal, and only then is it written"}

    if name == "discard_proposal":
        _room, _role, _who = await _room_for(room_id, request, write=True)
        try:
            gone = PROPOSALS.drop(room_id, str(args.get("proposal") or ""))
        except ProposalError as exc:
            raise RpcError(BAD_PARAMS, str(exc)) from None
        return {"discarded": gone["id"]}

    if name == "confirm_proposal":
        room, _role, who = await _room_for(room_id, request, write=True)
        try:
            item = PROPOSALS.take(room_id, str(args.get("proposal") or ""))
        except ProposalError as exc:
            raise RpcError(BAD_PARAMS, str(exc)) from None
        outcome = await apply_now(room, item["ops"], request=request, who=who,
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
        ops = _stamped(_ops_or_refuse(args.get("operations")),
                       str(args.get("model") or ""))
        return await apply_now(room, ops, request=request, who=who,
                               graph_id=str(args.get("graph_id") or ""))

    raise RpcError(BAD_PARAMS, f"{name!r} is not a tool of this node")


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
                    "ORCID, taken from your token."}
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
        told = await _tool_call(request, name,
                                args if isinstance(args, dict) else {})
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
