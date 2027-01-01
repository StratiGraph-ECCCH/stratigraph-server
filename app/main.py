"""StratiGraph Server — the s3Dgraphy access API, over HTTP.

**P0: read-only, local, no auth.** Auth (Keycloak), assets (S3), the WebSocket
op-log and the deployment on the shared infrastructure are P1–P4, and they land
with 3DR. Nothing here anticipates them beyond leaving the seams where they go.

The architectural rule this file exists to honour: **FastAPI lives only in
StratiGraph Server.** s3Dgraphy stays a pure library — no web framework, no transport — and
this is a *thin adapter* over `s3dgraphy.api`. There is no new logic here, and
there must not be: if an endpoint needs to compute something, that something
belongs in the library, where it is testable without a server and reusable by
EMStudio's local bridge, by EMtools, and by EMLab.

**The contract is em-bridge's.** EMStudio already speaks to a local sidecar
(`EMStudio/tools/em_bridge.py`) with exactly these payloads; StratiGraph Server answers the
same shapes so the frontend's `bridgeUrl()` can point here instead, with nothing
else changed. Where the two differ it is stated in the endpoint's docstring.

**Stateless (12-factor).** No session, no upload directory, no database: a document
arrives in the request and leaves in the response. That is what makes it safe to
run several replicas behind a load balancer, and it is a property to defend rather
than an accident — the first endpoint that keeps a file on disk breaks it.

**Everything lives under `/v1`.** The prefix is not decoration: 3DR will build
against this contract, and a path is the cheapest promise to keep. `/v1` means the
route names and payloads of P0 do not move; the multi-client WebSocket work of P3
may well need a `/v2`, and it should be able to appear beside this one rather than
replace it.

The single exception is `GET /health`, which exists **unversioned as well**. A
health probe belongs to the infrastructure, not to the API: a Docker HEALTHCHECK, a
Kubernetes liveness probe and a Caddy upstream check should not have to be edited
the day the API version changes. `/v1/health` is the API's answer, `/health` is the
orchestrator's, and they return the same thing.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import hashlib
import os
import pathlib
import uuid
from typing import Any, Dict, Iterable, List, Literal, Optional, Tuple, Union

from fastapi import APIRouter, Body, FastAPI, HTTPException, Query, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from html import escape as html_escape
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, model_validator

from fastapi import Request

from .assets import ASSET_STORE, asset_ref_valid
from .assets import describe as asset_describe
from .auth import AuthDependency, authenticator
from .identity import auth_mode_of, identity_of, node_name, orcid_idp_alias, signature_auth
from . import clock as clock_module
from . import accredited as accredited_module
from . import people as people_module
from . import keycloak_admin
from . import stay_logged_in as stay_module
from . import ambiente as ambiente_module
from . import models_catalog as models_module
from . import phrasebook as phrasebook_module
from . import phrasebook_feedback as feedback_module
from . import voice_archive as voice_archive_module
from . import ai_feedback as ai_feedback_module
from . import recordings as recordings_module
from . import my_files as my_files_module
from . import proposals as proposals_module
from . import switchboard as switchboard_module
from . import node_kind as node_kind_module
from . import node_card as node_card_module
from . import access_requests as access_requests_module
from . import peers as peers_module
from . import reconcile as reconcile_module
from . import delivery as delivery_module
from . import numbers as numbers_module
from . import transfer as transfer_module
from . import twinning as twinning_module
from . import enrolment as enrolment_module
from . import trial as trial_module
from . import field_entry as field_entry_module
from . import my_account as _my_account_module
from .access import Acl, Group, Role, may_assign, parse_role
from .access import describe as acl_describe
from .corpus import (CORPUS_STORE, RESIDENT, canonical_digest, may_read_whole,
                     whole_read_refusal)
from .corpus import describe as corpus_describe
from .digest_index import INDEX as DIGEST_INDEX
from .invites import Invites, invite_store_from_env, offerable, parse_offer
from .invites import describe as invite_describe
from . import operators as ops
from .blend_backups import (BLEND_MEDIA_TYPE, BlendBackups,
                            blobs_from_env as backup_blobs_from_env,
                            describe as backup_describe,
                            register_from_env as backup_register_from_env)
from .node_health import node_health, node_services
from . import oplog as oplog_module
from . import reach as reach_module
from . import conversation as chat
from . import roomview
from .rooms import RoomDescriptor, RoomGraphTaken, RoomInTrash, RoomUnreadable
from . import trash as trash_module
from . import vocabularies as vocabularies_module
from .store import describe as snapshot_describe
from .store import describe_rooms as room_describe
from . import ws as _ws
from .ws import (ACL_STORE, SNAPSHOT_STORE, authorize, groups, load_acl,
                 save_acl, ws_router)


#: Where the invitations live. HTTP-only on purpose: the relay never mints or
#: reads one — a link is how somebody ARRIVES, and by the time a socket opens the
#: ACL is already the only thing that matters. Kept beside the ACLs by
#: `invite_store_from_env`, because they are the same room's operational state.
INVITE_STORE = invite_store_from_env()


def invites() -> Invites:
    """The invitation register, resolved when asked (same reason as `rooms()`)."""
    return Invites(INVITE_STORE)


def rooms():
    """The relay's room registry, resolved WHEN ASKED and not bound at import.

    `from .ws import ROOMS` binds the object, so a test (or anything else) that
    replaced `ws.ROOMS` left these HTTP routes talking to the original registry
    — a footgun that has cost two debugging sessions and is documented in
    `tests/test_topology_and_visibility.py`. One registry, one place to find it.
    """
    return _ws.ROOMS


def snapshot_store():
    """The snapshot store, resolved when asked — same reason as `rooms()`.

    Binding it at import is how `_rooms_holding` ended up asking a store nobody
    was using: the gate looked correct and let an embargoed asset through in a
    test that had replaced the store. One accessor, one footgun less.
    """
    return _ws.SNAPSHOT_STORE

try:  # the whole point of the service; a clear failure beats a mysterious one
    from s3dgraphy import api as em
except ImportError as exc:  # pragma: no cover — deployment error, not runtime
    raise RuntimeError(
        "StratiGraph Server needs s3dgraphy importable: pip install s3dgraphy "
        f"(or -e ../s3Dgraphy). {exc}"
    ) from exc

# IMPORTED, not declared again. There were two literals in this package until
# 2026-09-18 (`app/__init__.py:3` and this line), which is one more than the
# number that can stay right. `app/__init__.py` carries the reasoning about the
# convention.
from . import __version__

#: Il logger dell'AVVIO. Esiste da oggi perché non esisteva: il ramo `except`
#: qui sotto chiamava `log`, che in questo modulo non è mai stato un nome
#: globale — una bussata fallita avrebbe dato NameError invece della riga che
#: voleva scrivere. Trovato il 30 novembre 2026 aggiungendo l'avviso dei nomi
#: vecchi, che quel nome lo usava a ogni accensione e non solo in disgrazia.
_avvio = logging.getLogger("stratigraph.avvio")

from . import problems as problems_module  # noqa: E402 — MICRO-DTC8, point 4
# NESSUN GETTONE NEGLI INDIRIZZI DEI LOG (1 gennaio 2027): subito, all'import,
# e di nuovo nell'avvio (`configure_stdout`). uvicorn ha già configurato i suoi
# logger quando carica l'applicazione, quindi il filtro resta dove lo mettiamo.
problems_module.hide_url_secrets()
problems_module.REGISTER.version = __version__


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI):
    """L'avvio bussa una volta a ciò che questo nodo dichiara.

    **Non può impedire l'avvio.** Un server che si rifiuta di partire perché
    l'object store è lento parte dopo l'object store per sempre, e lo scopo di questa misura è
    farla vedere, non farne una precondizione: si annota e si continua.

    `knock` è definita molto più in basso, dove stanno gli store: qui il nome si
    risolve alla chiamata, che è dopo che il modulo è finito di caricarsi.
    """
    #: Una riga sola, e solo se serve: l'ambiente usa ancora i nomi vecchi
    #: delle variabili di StratiField. Qui e non alla lettura, perché un avviso
    #: ripetuto a ogni richiesta è un avviso che nessuno legge.
    # IL REGISTRO DEI PROBLEMI (MICRO-DTC8, punto 4): righe con orario e
    # livello sull'uscita del container, le WARNING/ERROR dei moduli nel
    # registro, e l'accensione stessa come voce
    problems_module.configure_stdout()
    if problems_module.enabled():
        problems_module.install_handler()
        problems_module.record(problems_module.event(
            "lifecycle", "INFO", f"node started ({__version__})", key="started",
            detail={"version": __version__}))
    ambiente_module.warn_once(log=_avvio)
    try:
        knock("startup")
    except Exception as exc:          # noqa: BLE001
        _avvio.warning("reachability: the start-up knock itself failed: %s", exc)
    apply_accredited_list()
    import asyncio
    sweeper = None
    if os.environ.get("EM_TRASH_SWEEP", "1") != "0":
        sweeper = asyncio.get_running_loop().create_task(_trash_sweeper())
    # I MEZZI FILE DELLA SINCRONIZZAZIONE (E.D., 28 dic 2026): il ricevente li
    # pulisce da sé, non solo quando qualcuno bussa alle porte — un nodo da
    # campo a cui non bussa più nessuno non tiene gigabyte per sempre.
    # `EM_SYNC_PARTIAL_SWEEP=0` lo spegne
    partial_sweeper = None
    from . import uploads as _uploads
    if _uploads.sync_partial_sweep_on():
        partial_sweeper = asyncio.get_running_loop().create_task(_sync_partial_sweeper())
    # the driver's automatic round (policy 1): always running, and doing
    # nothing until an operator switches it on (`PUT /v1/admin/sync/auto`)
    auto_sync = None
    if os.environ.get("EM_SYNC_AUTO_LOOP", "1") != "0":
        auto_sync = asyncio.get_running_loop().create_task(_auto_sync_loop())
    # LA SCORTA (23–24 dic 2026): in sottofondo, mai in mezzo all'accensione —
    # il nodo parte senza rete con la copia che ha; da campo e istituzionale
    # poi la riempiono da sé (`app/scorta.py`, `loop`)
    scorta_task = None
    if os.environ.get("EM_SCORTA_LOOP", "1") != "0":
        from . import scorta as _scorta
        scorta_task = asyncio.get_running_loop().create_task(_scorta.loop())
    # LE STANZE ROTTE SI SCOPRONO ALL'ACCENSIONE (MICRO-DTC7, punto 1): un giro
    # in sottofondo legge il documento di ogni stanza con la lettura del
    # cancello e apre i guasti di DTC6. Non ritarda l'avvio, non apre copie di
    # lavoro, una stanza alla volta; `EM_ROOM_SWEEP=0` lo spegne
    # LA VERIFICA DEL DEPOSITO (MICRO-LF2, punto 5): rilegge i byte, piano,
    # in sottofondo; `EM_STORE_CHECK=0` la spegne
    from . import store_check as _store_check
    store_check_task = None
    if _store_check.enabled():
        from . import asset_homes as _asset_homes
        store_check_task = asyncio.get_running_loop().create_task(_store_check.loop(
            lambda: ASSET_STORE, lambda: _asset_homes.ASSET_HOMES))
    # LA CLASSE DEL NODO (29 dic 2026): il collaudo vocale breve, in
    # sottofondo un minuto dopo l'accensione e solo se su questa macchina non
    # ce n'è uno; non la ritarda e non la impedisce. `EM_NODE_CLASS_PROBE=0`
    # lo spegne (`app/node_class.py`, `loop`)
    from . import node_class as _node_class
    node_class_task = None
    if _node_class.enabled():
        node_class_task = asyncio.get_running_loop().create_task(_node_class.loop())
    # GLI AUDIO CONSERVATI (29 dic 2026): la pulizia degli scaduti legge la
    # data sull'oggetto, un minuto dopo l'accensione e poi ogni sei ore.
    # `EM_VOICE_ARCHIVE_PURGE=0` la spegne (`app/voice_archive.py`, `loop`)
    voice_purge_task = None
    if voice_archive_module.purge_enabled():
        voice_purge_task = asyncio.get_running_loop().create_task(voice_archive_module.loop())
    from . import room_sweep as _room_sweep
    sweep_task = None
    if _room_sweep.enabled():
        sweep_task = asyncio.get_running_loop().create_task(_room_sweep.run(rooms()))
    else:
        _room_sweep.SWEEP._set(state="off")
    try:
        yield
    finally:
        if problems_module.enabled():
            problems_module.record(problems_module.event(
                "lifecycle", "INFO", f"node stopped ({__version__})", key="stopped",
                detail={"version": __version__}))
            try:
                await asyncio.to_thread(problems_module.REGISTER.stop)
            except Exception:  # noqa: BLE001 — a register never holds the stop
                pass
        if node_class_task is not None:
            node_class_task.cancel()
        if voice_purge_task is not None:
            voice_purge_task.cancel()
        if sweep_task is not None:
            sweep_task.cancel()
        if store_check_task is not None:
            store_check_task.cancel()
        if scorta_task is not None:
            scorta_task.cancel()
        if sweeper is not None:
            sweeper.cancel()
        if partial_sweeper is not None:
            partial_sweeper.cancel()
        if auto_sync is not None:
            auto_sync.cancel()


def apply_accredited_list() -> Optional[Dict[str, int]]:
    """LA LISTA FA LE PERSONE (31 ott 2026): profili e squadre dal file degli
    accreditati, a ogni avvio (`accredited_apply.py`). Come la bussata, non
    impedisce l'avvio: una lista sbagliata si dice nel log e il nodo parte."""
    import logging
    from . import accredited, accredited_apply
    log = logging.getLogger("stratigraph.people")
    path = (os.environ.get(accredited.ENV_FILE) or "").strip()
    if not path:
        return None
    try:
        entries = accredited.load(path)
        said = accredited_apply.make_people(entries, people_module.registry(), groups())
    except Exception as exc:          # noqa: BLE001
        log.warning("accredited list %s not applied: %s", path, exc)
        return None
    if any(said.values()):
        people_module.log_event("accredited-list", by=accredited_apply.BY, **said)
    log.info("accredited list %s applied: %s", path, said)
    return said


# ── WHAT THE /docs PAGE SAYS ABOUT THIS SERVER (17 Oct 2026) ─────────────────
#
# The summary said «read-only (P0)» long after the first write; the description
# was this module's docstring, which describes P0. Both are for the people who
# open `/docs` first — project partners (WP4, PSNC), archaeologists who build
# with the API — so they are written for them, in words, and they say what the
# server does today. `tests/test_la_documentazione_dice_il_vero.py` checks that
# the page agrees with the code. The long docstrings of the routes stay as
# they are: they ARE the extended documentation.
API_SUMMARY = ("A shared workplace for stratigraphic studies: rooms where people "
               "and tools work on the same graph, with its files, its "
               "documentation, and services that check, export and place it.")

API_DESCRIPTION = """\
StratiGraph Server is the place where a study lives while people work on it. A
study here is an Extended Matrix graph — stratigraphic units, the relations
between them, their dating, the sources and the 3D models that document them —
kept in the `em.json` container that EMStudio, EM-tools for Blender and
StratiField all read and write.

**Rooms.** Work happens in a *room*: one study, the people who may enter it, and
their roles (owner, admin, editor, viewer). A room has two doors. Desktop and
tablet clients stay inside through a live connection (the WebSocket
`/v1/rooms/{room_id}/ws`, not listed on this page because OpenAPI does not
describe sockets) and see every change as it happens. A phone in the field
comes and goes, so it uses plain requests: it reads the document with
`GET /v1/rooms/{room_id}/document`, writes with `POST /v1/rooms/{room_id}/ops`,
and on its return asks `GET /v1/rooms/{room_id}/ops?after=<cursor>` for what
arrived meanwhile. Same room, same operations, two doors.

**Changes are operations.** Nobody uploads a whole new version: every edit is a
small operation (add a unit, set a field, link two units), stamped with who
made it and when. When two people change the same field the more recent
stamp wins, and the answer says whose value lost and what it was — nothing is
silently thrown away.

**Files, access, documentation.** Photographs, 3D models and Blender files are
*assets*, stored once and cited by the graph (`assets`). Who may enter which
room, and which groups exist, is `access`. The node's documentation corpus —
what made a file and what it went on to make — is `corpus`.

**Services on the graph.** Checking a document against the data model, exporting
it as Linked Data (as Turtle text), moving coordinates between reference
systems, looking terms up in a thesaurus or gazetteer: `graph`, `geo`,
`authority`. Images are served to IIIF viewers (`iiif`), and a set of
photographs can be turned into a placed 3D model (`photogrammetry`).

**Signing in.** Most routes need a bearer token from the node's identity service
(Keycloak; people sign in with ORCID). On this page, press *Authorize* and
paste a token: every *Execute* then carries it. A few routes are public on
purpose — `/v1/health`, `/v1/node`, `/v1/auth-config`, the IIIF ones — and
show no lock.

**Further reading.** `docs/REST-API.md` in the repository walks through the two
doors and the phone's cycle with real requests. Each route below opens to its
long description, which is the reference for what it does and why.
"""

#: The sections of /docs, in the order a reader needs them: what this node is,
#: then the rooms and what lives in them, then the services.
OPENAPI_TAGS = [
    {"name": "meta", "description": "This node: is it up, which versions it "
     "speaks, what it can do, how to log in, who you are."},
    {"name": "rooms", "description": "Rooms, where a study is worked on: create "
     "and list them, read their document and what changed, write operations, "
     "invitations, and the questions a room answers about itself (who is "
     "here, what is waiting, who wrote what)."},
    {"name": "assets", "description": "The files a study cites — photographs, 3D "
     "models, Blender files — stored once, addressed by their content, "
     "uploaded in pieces when large."},
    {"name": "access", "description": "Who may enter a room and with which role, "
     "the groups of this node, and who may see a study (visibility, embargo)."},
    {"name": "corpus", "description": "The node's documentation corpus: the "
     "graphs of the files themselves — what made them, what they went on to "
     "make."},
    {"name": "graph", "description": "Services on a graph you send: check it "
     "against the data model, export it as Linked Data."},
    {"name": "geo", "description": "Move coordinates from one reference system to "
     "another."},
    {"name": "authority", "description": "Look terms up in an authority — a "
     "thesaurus, a gazetteer — and get ranked candidates."},
    {"name": "iiif", "description": "Images and documents for IIIF viewers: "
     "manifests, and the check an image server asks before serving."},
    {"name": "photogrammetry", "description": "Turn a set of photographs into a "
     "3D model placed in the study, as a job you can follow."},
    {"name": "vocabularies", "description": "The controlled vocabularies this "
     "node has: their packages for another machine's manager (tiers A and B "
     "only), and the reads EMStudio's page asks (installed, search, concepts)."},
    {"name": "training", "description": "EMStudio's training paths, kept by "
     "the node (its store, `/v1/scorta`): the catalogue, the packages, and the "
     "engine's open and check — the same shapes as the desktop's bridge, so the "
     "page studies on the node without a bridge and without a network."},
    {"name": "voice", "description": "The voice recordings this node keeps to "
     "make the voice tools work and improve them (project phase): the person's "
     "consent, the text shown to whoever speaks (a draft), and the archive "
     "itself. Pseudonymous, not anonymous: a voice identifies who speaks."},
    {"name": "node", "description": "For the people who run the node "
     "(operators): every room, storage, orphan files, the health of the "
     "services around the server."},
]

app = FastAPI(
    lifespan=_lifespan,
    title="StratiGraph Server",
    version=__version__,
    summary=API_SUMMARY,
    description=API_DESCRIPTION,
    openapi_tags=OPENAPI_TAGS,
    # «Try it out» BEHIND A PREFIX. The node is served at `/em` and Caddy strips
    # it (`dev-stack/Caddyfile.dev`, `handle_path /em/*`), so the page FastAPI
    # generated asked for `/openapi.json` and every Execute went to `/v1/…`:
    # measured on 17 Oct, `/em/docs` 200 and the definition it pointed to 404.
    # A RELATIVE server is resolved against the address of `openapi.json`
    # itself, so the same file works at `/em/` behind the proxy and at `/` on
    # a bare `uvicorn` — no setting to keep in step with the deployment.
    servers=[{"url": ".", "description": "this node, wherever it is mounted"}],
    # …and the pages are ours, so they can ask for `openapi.json` relatively
    docs_url=None,
    redoc_url=None,
)

# ── ONE translation of «that graph has another home now» ─────────────────────
#
# `RoomRegistry.archive` refuses to bring a room back onto a graph a live room
# has taken, and it does so with a DOMAIN exception: `app/rooms.py` does not know
# FastAPI and is not about to learn. So the HTTP status and the wording live
# here, once — and every caller of `archive`, including one written next month,
# gets both without doing anything.
#
# THE SENTENCE IS NOT THE CREATION'S. There, «enter that room instead» is the
# whole remedy: you wanted to work on that graph and it has an address. Here the
# person is trying to get THEIR OWN room back, and sending them into somebody
# else's house does not help them. So it names who took the graph and says what
# can be done, because a refusal that only refuses leaves somebody with nothing
# to do.
#
# AND IT ONLY OFFERS WHAT EXISTS. The first version of this sentence said «point
# this room at a container of its own (POST /v1/rooms with its own
# container_refs)» — and then the live measurement refused that call with a 409,
# because `POST /v1/rooms` rightly rejects a room that is already declared. There
# is no verb, today, that changes a declared room's `container_refs`: the two
# things a person can actually do are ask the room that took the graph to step
# off it, or start a new room and carry the work there. A remedy nobody can
# perform is worse than no remedy, because it sends somebody looking for a door.
#
# (The missing verb is named in the end-of rather than invented here: who may
# re-point a room, and what happens if it is live while being re-pointed, is a
# design question and not an afternoon inside a refusal handler.)
@app.exception_handler(RoomInTrash)
async def _room_in_trash(_request: Request, exc: RoomInTrash):
    return JSONResponse(status_code=410, content={"detail": (
        f"the room {exc.room_id!r} is in the trash since {exc.trashed_at}: it "
        f"does not open. Its owner or the node's operator can take it back "
        f"(POST /v1/rooms/{exc.room_id}/restore) until "
        f"{trash_module.purge_after(exc.trashed_at)}.")})


def room_unreadable_response(request: Request, room_id: str) -> JSONResponse:
    """MICRO-DTC8, point 3 · a room whose document does not open, said so a
    client RECOGNISES it: 503, `X-EM-Room-Unreadable: true`, `code:
    room_unreadable` — distinct from the network and from 401/403. A member
    learns whether they may repair it (`may_repair`, from the grants and the
    node's operators, never from the document) and where; somebody with no
    grant hears what they heard before: that the room cannot be told now."""
    claims: Dict[str, Any] = {}
    author = None
    try:
        claims = authenticator.require_token(request) or {}
        author = None if claims.get("em_dev_mode") else identity_of(claims)
    except Exception:  # noqa: BLE001 — no identity: a stranger
        claims = {}
    member, repairer = _ws.may_repair(room_id, author, claims)
    if not member:
        return JSONResponse(status_code=503, headers={"Retry-After": "300"}, content={
            "detail": f"cannot tell whether the room {room_id!r} exists right "
                      f"now: its store will not read"})
    return JSONResponse(
        status_code=503,
        headers={"Retry-After": "300", "X-EM-Room-Unreadable": "true"},
        content={"detail": _ws.UNREADABLE_SENTENCE, "code": "room_unreadable",
                 "room": room_id, "may_repair": repairer,
                 "repair": f"/v1/rooms/{room_id}/repair" if repairer else None})


@app.exception_handler(RoomUnreadable)
async def _room_unreadable(request: Request, exc: RoomUnreadable):
    return room_unreadable_response(request, exc.room_id)


@app.exception_handler(RoomGraphTaken)
async def _room_graph_taken(request: Request, exc: RoomGraphTaken):
    return JSONResponse(
        status_code=409,
        content={"detail": (
            f"{exc.room_id!r} cannot come back yet: the graph {exc.graph!r} is "
            f"now the live copy of the room {exc.taken_by!r} — one room, one live "
            f"graph. What you can do: ask the owner of {exc.taken_by!r} to archive "
            f"it, which frees the graph; or create a new room on a container of "
            f"your own and carry the work there. {exc.room_id!r} stays archived "
            f"and keeps its title, its creator and its references — nothing has "
            f"been lost. (Re-pointing a declared room at another container has no "
            f"verb yet.)"),
            "room_id": exc.room_id, "graph": exc.graph,
            "taken_by": exc.taken_by})


# ── who may call this from a browser ─────────────────────────────────────────
#
# Until now nothing did, and it showed: EMStudio talks to a room over a
# WebSocket (not subject to CORS) and everything worked — until the first
# ordinary HTTP call from the app. A `PUT` with an `Authorization` header is a
# preflighted request, and with no CORS policy the browser refuses it before
# StratiGraph Server ever sees it. The symptom is a bare "Failed to fetch", which reads
# like the server is down.
#
# `*` by default, and it is not laxity: **there are no cookies here**. Every
# route is opened by a bearer token the caller attaches deliberately, so a page
# that has no token gets exactly what an anonymous caller gets, whatever its
# origin. `allow_credentials` stays False for the same reason — turning it on is
# what would make `*` dangerous, and nothing here needs it.
#
# `EM_CORS_ORIGINS` (comma-separated) narrows it for a deployment that wants to.
_CORS = [o.strip() for o in (os.environ.get("EM_CORS_ORIGINS") or "*").split(",")
         if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS,
    allow_credentials=False,
    # PATCH: a resumable upload's pieces (U1). A browser client — EMStudio —
    # preflights it, and a method left out here is an upload that works from
    # Python and fails from the page with nothing but a CORS line in a console
    allow_methods=["GET", "HEAD", "PUT", "POST", "PATCH", "DELETE", "OPTIONS"],
    # `Range`/`If-Range`: a `.3tz` read from another origin asks for its tail
    # first, and a browser preflights a Range it does not consider simple.
    # `Upload-Offset` and `X-EM-Expected-SHA256`: the two headers of U1
    allow_headers=["Authorization", "Content-Type", "Range", "If-Range",
                   "Upload-Offset", "X-EM-Expected-SHA256"],
    # …and the client must be able to READ where the server is: a 409 or a
    # HEAD that answers with an offset the page cannot see resumes nothing
    expose_headers=["ETag", "X-EM-License", "X-EM-License-Default",
                    "X-EM-Embargo", "X-EM-Author", "X-EM-Authz",
                    "Content-Range", "Accept-Ranges", "Content-Length",
                    "Upload-Offset", "Upload-Length", "X-EM-Home-Room",
                    # why a room does not open, and the case number of a
                    # recorded problem: the only place a deliberate 502/503
                    # carries it (EMStudio, web and desktop, is another origin)
                    "X-EM-Room-Unreadable", "X-EM-Problem"],
)

#: Every endpoint hangs off this router, so the prefix is declared once and cannot
#: drift between routes. A future v2 is a second router beside it, not an edit.
#:
#: **P1: the router carries the auth dependency**, so protection is a property of
#: the prefix rather than a decoration each route has to remember. A new endpoint
#: is authenticated because of where it is declared — the opposite arrangement,
#: where every handler opts in, is one forgotten line away from a public write op.
v1 = APIRouter(prefix="/v1", dependencies=[AuthDependency])

#: The two health routes live here instead, unauthenticated.
#:
#: Same prefix, no dependency: a probe is infrastructure. `/v1/health` is public
#: for the same reason `/health` is — and, more to the point, because making the
#: two paths of ONE function differ in security is how a misconfiguration hides.
#: Neither leaks anything: a version string and which optional libraries were
#: installed are things `docker inspect` already tells you.
v1_public = APIRouter(prefix="/v1")


# ── how optional dependencies are reported ────────────────────────────────────
# rdflib (TTL) and pyproj (reprojection) are optional in s3Dgraphy and stay
# optional here. A missing one is **501 Not Implemented**, never 500: the request
# was valid and the server simply cannot do that op in this build. It is the same
# mapping em-bridge uses, and it is what lets a client degrade honestly instead of
# showing an error it cannot explain.
def _missing_dependency(exc: Exception, what: str, extra: str) -> HTTPException:
    return HTTPException(
        status_code=501,
        detail=f"{what} unavailable — this build has no {extra} ({exc})",
    )


def _load(doc: Dict[str, Any]):
    """em.json dict → (graph, warnings), with a 400 for a document we cannot read.

    A document the importer refuses is the CLIENT's problem, so it is a 400 with
    the importer's own message — not a 500, which would send someone reading server
    logs for a malformed upload.
    """
    try:
        return em.load_emjson(doc)
    except Exception as exc:
        raise HTTPException(status_code=400,
                            detail=f"not a readable em.json: {exc}") from exc


def _speaks() -> Dict[str, Any]:
    """The version triple, asked of the library that owns it.

    Wrapped in a `try` because a node that cannot answer «what do I speak»
    should still answer «am I alive»: `/health` is what a probe calls, and a
    liveness check that raises because a contract module moved would take the
    node down in every dashboard while the node was fine.
    """
    try:
        from s3dgraphy.contract.connector import current_versions
        return current_versions().as_dict()
    except Exception:      # pragma: no cover — an older s3dgraphy, or none
        return {}


# ── health ────────────────────────────────────────────────────────────────────

class Health(BaseModel):
    ok: bool = True
    #: WHO answered. Renamed with the repo (2026-08-25): a probe reading this
    #: reads a product name, not a package. The wire `source` in `ws.py` did NOT
    #: change — that one is a protocol value the editors match on.
    service: str = "stratigraph-server"
    version: str
    s3dgraphy: Optional[str] = None
    #: WHAT THIS NODE CAN SPEAK, as opposed to who it is.
    #:
    #: `version` above is a number FOR PEOPLE — the coordinate somebody puts in
    #: a test report. This is the triple FOR MACHINES: the em.json schema, the
    #: connections datamodel (the EM language itself), and the connector API.
    #: A peer reads it to decide whether the two of them understand each other,
    #: and `None` in any slot means *not declared*, which a handshake must treat
    #: as unknown rather than as compatible.
    #:
    #: Not composed here: `s3dgraphy.contract.connector.current_versions()`
    #: already answers it, and two implementations of «what do I speak» is one
    #: more than the number that can stay right.
    speaks: Dict[str, Any] = Field(default_factory=dict)
    #: which optional ops this build can actually perform. A client that reads
    #: this does not have to discover a 501 by trying.
    capabilities: Dict[str, bool] = Field(default_factory=dict)
    #: the node's LIMITS, read before a call instead of discovered by a refusal.
    #: `ops_batch_max` is the most operations one `POST /v1/rooms/{id}/ops`
    #: accepts (`OPS_BATCH_MAX`, 413 above it): a client sizes its pages from
    #: here rather than re-paging from the 413's detail (Enzo Cocca,
    #: s3Dgraphy#25, 7 Oct 2026).
    limits: Dict[str, int] = Field(default_factory=dict)
    #: `keycloak` when tokens are enforced, `dev-no-auth` when every /v1 route is
    #: open. Reported because a warning that only exists in a log is a warning
    #: nobody reads: this way "is this deployment actually protected?" is one
    #: unauthenticated GET away, for the operator and for the client alike.
    auth: str = "dev-no-auth"
    #: N2 (4 Oct 2026) · `personal` (a node on one's own computer: the files
    #: stay in the project's folders, registered by reference) or `node`
    profile: str = "node"
    #: the declared kind of node — personal | field | institutional | node
    kind: str = "node"
    #: …and the sentence a desk shows about it
    custody: str = ""
    #: WHAT WAS ACTUALLY REACHED, and when. Every other field on this model is a
    #: description of the configuration: `asset_store` says «s3 (http://rustfs:9000,
    #: bucket em-assets)» whether or not anything is listening there. This one is
    #: the only field that has touched something.
    #:
    #: It carries a DATE because the knock happens at start-up and on request,
    #: never on this route: a Docker HEALTHCHECK runs every few seconds, and a
    #: probe that dialled the identity provider each time would be a denial of
    #: service the operator installed themselves. An observation with its instant
    #: is honest an hour later; a cache pretending to be current is not.
    #:
    #: `POST /v1/health/reach` knocks again.
    reachability: Dict[str, Any] = Field(default_factory=dict)
    #: SE LA STORIA DI UNA STANZA SOPRAVVIVE A UN RIAVVIO, e fin dove.
    #:
    #: Sta accanto a `snapshot_store` per la stessa ragione: un operatore deve
    #: poter chiedere «quello che questo nodo tiene, lo tiene davvero?» senza
    #: leggere il deployment. Un registro in memoria non è un guasto — è una
    #: funzione spenta — e si dice così.
    oplog: Dict[str, Any] = Field(default_factory=dict)
    #: CHE COSA CI SIAMO DETTI, dove. Una conversazione che dura è un'altra cosa
    #: che la stanza tiene, quindi si vede dove si vedono le altre — accanto a
    #: `keeping` e a `oplog`, non in un pannello suo.
    #:
    #: E porta il proprio confine: `in_documents` è quanti messaggi
    #: attraverserebbero la pubblicazione, ed è **zero per costruzione** finché
    #: nessuno costruisce la promozione a paradato. Un numero a zero che si
    #: guarda è meglio di una garanzia scritta in un commento.
    conversations: Dict[str, Any] = Field(default_factory=dict)
    #: LE STANZE CHE STANNO ACCUMULANDO LAVORO NON TENUTO. Un fatto sulla salute
    #: del nodo, non una curiosità: il 25 settembre questo numero sarebbe stato
    #: alto per ore e nessuno aveva un posto dove leggerlo.
    #:
    #: Contato sulle stanze VIVE in questo processo — le uniche che possono
    #: avere lavoro in memoria — e costa un giro su una lista di interi.
    keeping: Dict[str, Any] = Field(default_factory=dict)
    #: P4.2 · WHERE THE DURABLE TRUTH IS. The relay holds a working copy in RAM;
    #: this says what is behind it — and an operator who reads "memory" knows
    #: their snapshots die with the process, instead of finding out.
    snapshot_store: str = "memory"
    #: how many rooms this instance currently owns (sticky routing)
    rooms: int = 0
    #: where a room's ASSET bytes live. Same question as `snapshot_store`, asked
    #: of the other half of what a room provides: the graph AND the models it
    #: points at. An operator who reads "memory" knows their uploads die with the
    #: process, instead of finding out later.
    asset_store: str = "memory"
    #: …and where the per-room ACCESS LISTS live. Same question again, asked of
    #: the third piece of room state: a deployment whose grants die with the
    #: process would silently re-open every restricted room on restart.
    acl_store: str = "memory"
    #: …and where the HOMES of the assets live (`asset_homes.py`): which room
    #: the bytes came in through, and who brought them. It takes part in the
    #: gate, so it moved with the ACLs (MICRO-DTC3).
    asset_homes_store: str = "memory"
    #: …and where the PHOTOGRAPH of the digest index is written
    #: (`digest_rights.py`): what the graph says about each file, per room and
    #: revision. A photograph: the gate never reads it.
    digest_rights_store: str = "memory"
    #: and where the RESIDENT DTC CORPUS lives — the documentation the asset gate
    #: reads a licence and an embargo out of. An operator who reads "memory" knows
    #: the rights they declared die with the process.
    corpus_store: str = "memory"
    #: where the DURABLE ROOM RECORDS live — the register that makes a room a
    #: place instead of a side effect of somebody connecting. An operator who
    #: reads "memory" knows their room titles and container references die with
    #: the process.
    room_store: str = "memory"
    #: …and where the INVITATIONS live. It holds no usable link (only a digest of
    #: each secret), but a deployment whose invites die on restart hands people a
    #: URL that stops working for no visible reason.
    invite_store: str = "memory"
    #: HOW this node recognises an operator — the capability that opens the
    #: node console. No names: a health endpoint open enough to be a probe is
    #: open enough to be a screenshot.
    operators: str = "none"
    #: where the OPAQUE `.blend` safety snapshots go — a separate namespace from
    #: the publishable assets, on purpose. "memory" here means somebody's safety
    #: copy would die with the process, which is the one place that must not be a
    #: surprise.
    blend_backup_store: str = "memory"
    #: THE ROOMS THAT DO NOT READ (MICRO-DTC6): `ok`, or `degraded` with how
    #: many. NO NAMES — this route is public; the names, titles and errors are
    #: on `/v1/admin/health`. `ok` above stays true: the process is up, and a
    #: probe that restarted it for a broken document would repair nothing.
    room_reads: Dict[str, Any] = Field(
        default_factory=lambda: {"state": "ok", "unreadable": 0, "held_files": 0})
    #: MICRO-DTC9 · WHETHER THIS NODE RECEIVES THE TOOLS' ERRORS, and for how
    #: many days it keeps them: what EMStudio reads before it asks a person
    #: (PT127, point 6). No counts, no names — this route is public.
    tool_errors: Dict[str, Any] = Field(default_factory=dict)


#: This node's `.blend` safety archive: the opaque snapshots people deliberately
#: keep, in their own namespace, plus the small register that says whose they are.
#: Built at import like the other stores, so a misconfigured S3 store refuses to
#: start rather than failing at somebody's first backup.
BACKUPS = BlendBackups(backup_blobs_from_env(), backup_register_from_env())


class AuthConfig(BaseModel):
    """What a BROWSER needs to sign in against this node's realm.

    Public by construction — an issuer and a client id are not secrets, and the
    one thing that would be (a client secret) does not exist for this client: the
    console is a public OIDC client and uses PKCE instead. See
    `app/node_admin/auth.js`.
    """

    #: the realm, e.g. `https://sso.example.org/realms/em`. Empty when this node
    #: runs in dev-no-auth, and the console then says so instead of redirecting
    #: to nowhere.
    issuer: str = ""
    #: the PUBLIC client the browser authenticates as (never `StratiGraph Server`, which
    #: is confidential and does not do the standard flow)
    client_id: str = ""
    #: where the IdP sends the browser back. Advertised so a deployment can be
    #: read from one place, but the console computes its OWN from the page's URL
    #: (it is served under `/admin` bare and under `/em/admin` behind a proxy)
    #: and sends that — the two must agree with what the realm allows.
    redirect_uri: str = ""
    #: the OIDC endpoints, derived from the issuer the way Keycloak lays them
    #: out. Derived rather than configured: two URLs that must agree are two
    #: URLs that will one day disagree (`auth.py` makes the same argument about
    #: the issuer and the JWKS).
    authorization_endpoint: str = ""
    token_endpoint: str = ""
    end_session_endpoint: str = ""
    #: what the browser will ask for
    scope: str = "openid profile email"
    #: False when this node enforces nothing — the console then keeps the paste
    #: box and says why, instead of offering a Sign in that cannot work
    enforcing: bool = False
    #: the realm's identity-provider alias for ORCID — what a page passes as
    #: `kc_idp_hint` to go straight to ORCID (`EM_ORCID_IDP_ALIAS`, default
    #: `orcid`). Configuration, not a probe: whether ORCID ANSWERS is the
    #: caller's to measure, since that is exactly what fails on the field
    orcid_idp: str = ""
    #: 3 Oct 2026 · whether that provider HAS an ORCID client, measured by
    #: asking the realm what a browser would get (`orcid_idp_probe.py`): True,
    #: False with `orcid_idp_why`, or None when the realm could not be asked
    #: (then nothing is claimed and the way is offered as before)
    orcid_idp_ready: Optional[bool] = None
    orcid_idp_why: str = ""
    #: who attests an identity signed in with the node's password (see
    #: `/v1/whoami`). Empty when the node never said its name
    node_name: str = ""
    #: 4 Oct 2026 · the PUBLIC client a NATIVE app signs in as (EM Tools in
    #: Blender): Authorization Code + PKCE with its return on the loopback,
    #: `http://127.0.0.1:<port>/` (RFC 8252). `EM_NATIVE_CLIENT_ID`; empty when
    #: the realm has none, and then a native app says so instead of opening a
    #: browser on a «redirect_uri» refusal. Not `client_id`: that one's returns
    #: are pages, and a loopback URI does not belong on it
    native_client_id: str = ""
    #: 19 Dec 2026 · whether this node offers its OWN password as a way in —
    #: the field password, which exists because there is no network. False on
    #: an institutional node (`app/node_kind.py`), and the entrance then shows
    #: ORCID alone. It belongs here and not only in `/v1/node` because this is
    #: the answer to «how does a browser sign in here», and a way in that the
    #: node refuses is not a way in: a door drawn from the node's kind in the
    #: page would be the policy written twice.
    field_password: bool = True
    #: 29 Dec 2026 · whether this node lets people in with their NAME instead
    #: of their iD (`POST /v1/field-sign-in`): a declared field node with the
    #: sign-in client configured (`app/field_entry.py`)
    field_sign_in: bool = False
    #: …and the shortest password it accepts: 4 on a field node, 8 elsewhere —
    #: the same number `GET /v1/node` declares in `sign_in`
    password_min_length: int = 8
    #: GLI UTENTI DI COLLAUDO (E.D., 1 gen 2027, `app/trial.py`): lo stesso
    #: blocco della carta — `{on, count}`, e le frasi quando `on` — perché anche
    #: la porta del nodo e l'editor lo dipingano rosso. Il numero, mai i nomi
    trial: Dict[str, Any] = Field(default_factory=lambda: {"on": False, "count": 0})
    #: RESTA COLLEGATO (1 gen 2027, MICRO-angolo-6, `app/stay_logged_in.py`):
    #: quanti giorni dura la sessione con la casella «Resta collegato su questo
    #: computer» (0: nessuna casella; null: il nodo non legge il realm)…
    remember_days: Optional[int] = None
    #: …e il parametro che una porta aggiunge alla richiesta quando la casella,
    #: messa PRIMA del passaggio a ORCID, è spuntata (`em_remember`, valore
    #: `1`). Vuoto quando il realm non porta la casella attraverso ORCID: la
    #: porta allora non la mostra accanto a ORCID
    remember_param: str = ""


@v1_public.get("/auth-config", summary="How to sign in to this node: realm, client and endpoints", response_model=AuthConfig, tags=["meta"])
def auth_config() -> AuthConfig:
    """How the browser signs in to THIS node. No secret, by construction.

    The console used to be handed a bearer token pasted by hand. That is fine for
    a dev stack and wrong for a service: a person administering a node should sign
    in the way everybody else does — same IdP, same token, a different surface —
    and a console that made its own login would be a second thing to keep correct.
    So the node says where its realm is and which public client to use, and the
    browser does Authorization Code + PKCE.

    `EM_CONSOLE_CLIENT_ID` names the public client (default `em-console`). It is
    deliberately NOT `CLIENT_ID_em`: that one is confidential, has a secret, and
    does not do the standard flow — pointing a browser at it produces a login that
    fails at the last step with a message about the client rather than about the
    configuration.
    """
    settings = authenticator.settings
    issuer = str(getattr(settings, "issuer", "") or "")
    client_id = os.environ.get("EM_CONSOLE_CLIENT_ID", "em-console").strip()
    alias = orcid_idp_alias() if issuer else ""
    ready, why = _orcid_idp_verdict(issuer, client_id, alias)
    return AuthConfig(
        issuer=issuer,
        client_id=client_id if issuer else "",
        redirect_uri=os.environ.get("EM_CONSOLE_REDIRECT_URI", "").strip(),
        authorization_endpoint=(f"{issuer}/protocol/openid-connect/auth"
                                if issuer else ""),
        token_endpoint=(f"{issuer}/protocol/openid-connect/token"
                        if issuer else ""),
        end_session_endpoint=(f"{issuer}/protocol/openid-connect/logout"
                              if issuer else ""),
        scope=os.environ.get("EM_CONSOLE_SCOPE", "openid profile email").strip(),
        enforcing=bool(getattr(settings, "enforcing", False)),
        orcid_idp=alias,
        orcid_idp_ready=ready,
        orcid_idp_why=why,
        node_name=node_name(),
        native_client_id=(os.environ.get("EM_NATIVE_CLIENT_ID", "").strip()
                          if issuer else ""),
        field_password=node_kind_module.gives_field_passwords(),
        field_sign_in=field_entry_module.is_field() and field_entry_module.signin().configured(),
        password_min_length=field_entry_module.min_length(),
        trial=trial_module.card(),
        **_remember_for_doors(issuer),
    )


def _remember_for_doors(issuer: str) -> Dict[str, Any]:
    """`remember_days` e `remember_param` per `/v1/auth-config`."""
    if not issuer:
        return {"remember_days": None, "remember_param": ""}
    said = stay_module.card()
    return {"remember_days": said["remember_days"],
            "remember_param": stay_module.PARAM if said["remember_orcid"] else ""}


#: the return of EMStudio desktop, registered on `em-console` in the dev realm
#: (3 Oct 2026): the redirect the probe uses when the node names none
DESKTOP_RETURN = "org.extendedmatrix.emstudio:/oidc-return"


def _orcid_idp_verdict(issuer: str, client_id: str, alias: str):
    """Does the realm's ORCID provider have a client? (`orcid_idp_probe.py`)

    Off with `EM_ORCID_IDP_PROBE=0`. The realm is reached by its INTERNAL name
    when the server has one (`OIDC_JWKS_URI`, `http://keycloak:8080/…` on the
    dev stack), since the issuer's public name may not resolve inside the
    container.
    """
    from . import orcid_idp_probe as probe
    if not (issuer and client_id and alias):
        return None, ""
    if os.environ.get("EM_ORCID_IDP_PROBE", "1").strip() in ("0", "false", "no"):
        return None, ""
    jwks = os.environ.get("OIDC_JWKS_URI", "").strip()
    suffix = "/protocol/openid-connect/certs"
    internal = jwks[: -len(suffix)] if jwks.endswith(suffix) else ""
    from . import handoff as ho
    base = (ho.public_base() or "").rstrip("/")
    #: the round trip needs a redirect the client accepts: the node's own, the
    #: desktop's, and the editor's page on this node — the first one the realm
    #: does not refuse answers
    redirects = [r for r in (os.environ.get("EM_CONSOLE_REDIRECT_URI", "").strip(),
                             DESKTOP_RETURN, f"{base}/studio/" if base else "") if r]

    def run():
        for redirect in redirects:
            verdict = probe.probe_orcid_idp(
                authorization_endpoint=f"{issuer}/protocol/openid-connect/auth",
                client_id=client_id, redirect_uri=redirect, alias=alias,
                public_prefix=issuer if internal else "", internal_prefix=internal)
            if verdict[0] is not None:
                return verdict
        return None, ""
    return probe.cached_probe(f"{issuer}|{client_id}|{alias}", run)


class NodeOffer(BaseModel):
    """One face this node offers, as somebody arriving needs to see it."""

    name: str
    label: str
    #: ok · degraded · unreachable · not configured — from the SAME probes the
    #: operator report runs, so a service cannot be up on one page and down on
    #: the other.
    state: str = "not configured"
    #: where a browser should go, or "" when this deployment published no
    #: address. Empty means the page draws no link: a guessed path is a button
    #: that 404s and a claim about where things are that nobody made.
    url: str = ""
    detail: str = ""
    #: what the service is FOR, in one sentence (English, the source) — the
    #: showcase draws it beside the label. From `node_health.OFFERED`.
    what: str = ""
    #: What that face declares it CAN DO — the shape the neighbour publishes,
    #: carried through. `List[Dict]` and NOT a typed model, deliberately: a typed
    #: model would silently DROP a field the neighbour adds, and forwarding what
    #: the neighbour declares is this route's entire job. The day the field
    #: assistant declares a third capability it must arrive here, and reach the
    #: page, without anybody editing either.
    #:
    #: Shaped down in `node_health._reduce_capabilities` — objects only, strings
    #: and lists of strings only — so a public answer stays one this node can
    #: vouch for.
    capabilities: List[Dict[str, Any]] = Field(default_factory=list)


class NodeTool(BaseModel):
    """A tool you run on YOUR machine, which this node can only point at.

    The node cannot know whether EMStudio is installed on the laptop reading
    this, so it says nothing about state — two honest links beat a list that
    pretends to know. They are here rather than written into the page for the
    same reason the addresses above are: a page that carried them would be a
    place to keep aligned, and an air-gapped deployment could not point them at
    its own mirror.
    """

    name: str
    label: str
    download: str = ""
    manual: str = ""


class NodeFace(BaseModel):
    """One face of THIS server: a page or a route a caller can reach.

    Published here — and not only on `/v1/admin/health` — because a bar shared
    by four pages has to know where its siblings are, and the alternative is
    each page carrying the paths in its own source. That is what
    `rooms_ui/rooms.js` was doing until 7 October 2026.

    **Nothing is disclosed by this that was not already.** `/docs` lists every
    route this build serves, `/admin/`'s existence is in it, and what `/admin/`
    CONTAINS stays behind `/v1/admin/whoami`. Publishing the path of a locked
    door is not unlocking it; hiding it only means nobody can find the handle.
    """

    path: str
    #: for a dictionary, so a bar can be drawn in somebody's language
    key: str = ""
    label: str
    what: str
    #: what a VIEWER must be able to do to use it: "" or "operator"
    needs: str = ""
    #: "yes" for the faces a person opens; "" for the ones a machine calls
    page: str = ""
    #: absolute, when this node has a public name; "" when it never said
    url: str = ""


class NodeAI(BaseModel):
    """What this node can be asked of a model — in ROLES, never in names.

    Public on purpose, and reduced on purpose (E.D., 30 Nov 2026). A client
    needs to know whether this node can translate or fill a sheet before it
    asks; WHICH model does it, and at which address, is the configuration of
    somebody's field node, and that is told to a person with a token.
    """

    #: whether this node offers any model at all
    offered: bool = False
    #: the roles it can cover, in the order `models_catalog.ROLES` declares
    roles: List[str] = Field(default_factory=list)
    #: whether anything on this node's list is a third party's service. Said
    #: out loud because it is the fact a person deserves BEFORE asking: on a
    #: node that offers only sovereign models nothing ever leaves.
    external_offered: bool = False


class NodeFamily(BaseModel):
    """One family of field commands, and whether this node offers it."""

    id: str
    name: str = ""
    #: available | unavailable | not_a_tool
    status: str = ""
    #: why, when it is not available
    reason: str = ""
    #: the tools of the family this node offers on its MCP surface
    tools: List[str] = Field(default_factory=list)


class NodePhrasebook(BaseModel):
    """What can be asked in the field here (E.D., 13 December 2026): the
    phrasebook's version, how many phrases this node keeps of its own, and the
    families — available, not, and why. Public, like the roles of the models:
    a client must know what it can ask before it asks."""

    version: str = ""
    digest: str = ""
    phrases: int = 0
    languages: List[str] = Field(default_factory=list)
    local_phrases: int = 0
    #: quanti riscontri dal campo tiene questo nodo (15 dic 2026): una frase è
    #: `proposed` finché qualcuno non l'ha detta a un microfono davvero
    feedback: int = 0
    families: List[NodeFamily] = Field(default_factory=list)
    error: str = ""


class NodeOffers(BaseModel):
    """What this node is, and what it offers."""

    service: str = "stratigraph-server"
    version: str
    #: WHAT THIS NODE CAN SPEAK, as opposed to who it is.
    #:
    #: `version` above is a number FOR PEOPLE — the coordinate somebody puts in
    #: a test report. This is the triple FOR MACHINES: the em.json schema, the
    #: connections datamodel (the EM language itself), and the connector API.
    #: A peer reads it to decide whether the two of them understand each other,
    #: and `None` in any slot means *not declared*, which a handshake must treat
    #: as unknown rather than as compatible.
    #:
    #: Not composed here: `s3dgraphy.contract.connector.current_versions()`
    #: already answers it, and two implementations of «what do I speak» is one
    #: more than the number that can stay right.
    speaks: Dict[str, Any] = Field(default_factory=dict)
    #: what the node calls itself publicly — `EM_PUBLIC_BASE`, which is also
    #: what the handoff links are built from. Empty on a node that never said.
    public_base: str = ""
    #: THE NAME THIS NODE WAS GIVEN (`EM_NODE_NAME`), and empty when nobody
    #: gave it one. Published on 30 Nov 2026, asked for by Nicolò Paraciani,
    #: who set it on the CNR node to make a STAGING environment recognisable
    #: and then found it nowhere on screen: the node signed with it (offline
    #: sign-ins, people packages, the transfers panel) and never showed it.
    #:
    #: Deliberately the DECLARED name and not `identity.node_name()`, which
    #: falls back to the authority of the public address: a page that printed
    #: `em.localhost:8443` beside every title would be adding noise, not a
    #: name somebody chose.
    name: str = ""
    #: what kind of node this is, as it DECLARES it (`EM_NODE_KIND`):
    #: personal | field | institutional, or `node` when undeclared.
    #: See `app/node_kind.py`.
    kind: str = "node"
    #: 19 Dec 2026 · whether this node gives people a password of its own. The
    #: kind above already implies it, and it is published all the same: a page
    #: that derived the rule from the kind would hold a copy of the rule, and
    #: the day a third kind arrives the page would be the one that is wrong.
    #: `app/node_kind.py:gives_field_passwords`.
    field_passwords: bool = True
    #: whether tokens are actually being checked here. `dev-no-auth` is not a
    #: detail to bury: it changes what every list on the page means.
    auth: str = "dev-no-auth"
    offers: List[NodeOffer] = Field(default_factory=list)
    #: …and what you install yourself. A different KIND of thing from `offers`,
    #: and kept apart on purpose: one is what this node runs, the other is what
    #: you run.
    tools: List[NodeTool] = Field(default_factory=list)
    #: THE FACES OF THIS SERVER — `ENTRANCES`, the same list `/v1/admin/health`
    #: carries. Here so that a page can find its siblings without owning their
    #: addresses; `offers` above is the other direction, the neighbours.
    faces: List[NodeFace] = Field(default_factory=list)
    #: WHAT THIS NODE CAN BE ASKED OF A MODEL — the ROLES, never the names
    #: (E.D., 30 Nov 2026). A client decides from this whether it is worth
    #: asking; which model covers a role, and where it answers, is the node's
    #: own business and is told to somebody with a token (`GET /v1/models`).
    #: The repertoire of spoken intentions and the languages of the commands
    #: stay with StratiField, where they are compiled.
    ai: NodeAI = Field(default_factory=lambda: NodeAI())
    #: the phrasebook: which field tools this node offers, which not, and why
    phrasebook: NodePhrasebook = Field(default_factory=lambda: NodePhrasebook())
    #: COSE DA FARE (15 dic 2026): questo nodo tiene i promemoria delle sue
    #: stanze, e lo dice — un cliente che non lo trova dichiarato non deve
    #: scoprirlo con una chiamata che fallisce. Non dice quanti: quelli sono di
    #: una stanza, e si leggono con un ruolo in quella stanza.
    todos: bool = True
    #: L'OROLOGIO DEL CAMPO (28 dic 2026, `app/clock.py`): il sistema di
    #: riferimento del tempo di questo nodo — la sua ora adesso, il fuso che
    #: dichiara, di quanto era fuori rispetto a quale pari l'ultima volta che si
    #: è potuto misurare e quando, o che non lo si sa. Ridotto: senza le buste
    #: ascoltate dagli altri nodi, che sono loro e si leggono con un token
    clock: Dict[str, Any] = Field(default_factory=dict)
    #: LA CLASSE DEL NODO (29 dic 2026, `app/node_class.py`): che classe è la
    #: macchina su cui il nodo gira (`below_a`, `A`, `B`, `C`), su che cosa
    #: poggia (`probe`, `requirements`, `minimum`) e il modo dei comandi che
    #: StratiField sceglie da sé (`commands`: `off` | `rec` | `both`). La
    #: stessa forma di `GET /v1/node/class`; vuoto se la lettura è caduta
    node_class: Dict[str, Any] = Field(default_factory=dict)
    #: LA VOCE (29 dic 2026), nella forma del contratto proposto da
    #: StratiField: `class` e `commands` dalla classe del nodo, e `archive` —
    #: gli audio conservati (`app/voice_archive.py`): se conserva, per quanto,
    #: il testo per chi parla (una BOZZA), dove si dice il consenso e dove si
    #: deposita. I dati sono pseudonimi, non anonimi. Senza `gpu`: se il motore
    #: di ARC gira su una GPU è configurazione di ARC, e il nodo non lo sa
    voice: Dict[str, Any] = Field(default_factory=dict)
    #: GLI UTENTI DI COLLAUDO (E.D., 1 gen 2027, `app/trial.py`; fino a quel
    #: giorno il «modo collaudo» di `EM_NODE_TRIAL`, che non decide più niente):
    #: `{"on": false, "count": 0}`, o `{"on": true, "count": n, "by": "register",
    #: "it", "en", "password_door"?}` — il nodo CONTA nel suo registro le
    #: persone segnate come utenti di collaudo (e gli iD di prova) e lo dice.
    #: Il numero sì, i nomi no: la carta la legge chiunque. `password_door`:
    #: un istituzionale, dove quelle persone e soltanto quelle entrano con la
    #: password del nodo. Pubblico apposta: StratiField e chi guarda da fuori
    #: lo devono sapere prima di entrare, non dopo
    trial: Dict[str, Any] = Field(default_factory=lambda: {"on": False, "count": 0})
    #: IL REGIME D'ACCESSO (E.D., 29 dic 2026, `app/field_entry.py`):
    #: `{regime: field|standard|orcid|trial, min_length, by_name, it, en}` (`trial`, con
    #: `trial: true`, `trial_users` e `trial_min_length`: un istituzionale con
    #: utenti di collaudo, 1 gen 2027; `trial_users`/`trial_min_length` anche
    #: su un nodo standard che ne ha). Su un nodo
    #: da campo le password hanno almeno 4 caratteri e si entra anche col
    #: nome: il nodo lo DICHIARA, perché una firma vale quanto la porta da cui
    #: è entrata. Lo stesso blocco viaggia nella ricevuta del gemellaggio.
    #: RESTA COLLEGATO (1 gen 2027, MICRO-angolo-6, `app/stay_logged_in.py`):
    #: qui soltanto, non nella ricevuta, anche `remember_days` (quanti giorni
    #: dura la sessione con la casella spuntata; 0 senza casella; null quando
    #: il nodo non legge il realm) e `remember_orcid` (se la casella passa
    #: anche per ORCID, col parametro `em_remember=1`)
    sign_in: Dict[str, Any] = Field(default_factory=dict)
    #: I RISCONTRI SULL'AI (1 gen 2027, `app/ai_feedback.py`): se il nodo li
    #: raccoglie, per quali meccanismi, dove si mandano. Un client mostra i
    #: pollici solo dove il nodo li raccoglie; `mechanisms` vuoto se spento
    ai_feedback: Dict[str, Any] = Field(default_factory=dict)
    #: DI CHI È FIGLIO (1 gen 2027, MICRO-angolo-1, `app/node_card.py`): il
    #: nome che si dà il nodo istituzionale che ha gemellato questo nodo, letto
    #: dal gemellaggio accettato. Vuoto se il gemellaggio manca o se la sua
    #: campagna è finita. Solo il nome: nessuna chiave, nessun indirizzo. La
    #: porta di EMStudio scrive «nodo da campo · figlio di …»
    parent: str = ""
    #: CHI GESTISCE QUESTO NODO (1 gen 2027, MICRO-angolo-1): una riga libera
    #: scritta dal gestore nella console (una persona o un ufficio), vuota di
    #: fabbrica e mai riempita da sola con gli operatori del registro. Le frasi
    #: «chiedi a chi gestisce il nodo» la leggono qui
    managed_by: str = ""
    #: CHIEDERE L'ACCESSO (1 gen 2027, MICRO-angolo-3, `app/access_requests.py`):
    #: `{"on": false}`, o `{"on": true, "it", "en"}` su un istituzionale il cui
    #: gestore riceve le richieste d'accesso. Nessun numero: quante persone
    #: chiedono non è della vetrina
    access_requests: Dict[str, Any] = Field(default_factory=lambda: {"on": False})


#: Where the desktop tools come from. Overridable per deployment (`EM_TOOLS_*`)
#: because a node on a dig with no route out should be able to point at the
#: mirror on its own disk instead of at a domain nobody can reach.
_TOOLS = (
    ("emstudio", "EMStudio", "EM_TOOLS_EMSTUDIO_DOWNLOAD",
     "https://extendedmatrix.org/download",
     "EM_TOOLS_EMSTUDIO_MANUAL", "https://docs.extendedmatrix.org"),
    ("blender", "EMtools (Blender)", "EM_TOOLS_BLENDER_DOWNLOAD",
     "https://blender.extendedmatrix.org",
     "EM_TOOLS_BLENDER_MANUAL",
     "https://docs.extendedmatrix.org/projects/EM-tools/en/1.5/installation.html"),
)


@v1_public.get("/node", summary="What this node offers: its services and where they live", response_model=NodeOffers, tags=["meta"])
def node_offers() -> NodeOffers:
    """What this node offers, and where. Public, and reduced on purpose.

    Three health questions live on this server and they are not the same one:

    * `/v1/health` — is this process up, and what can this build do (a probe for
      an orchestrator);
    * `/v1/admin/health` — what does StratiGraph Server depend on, how much is it
      holding, at which internal address. That is an infrastructure map, and it
      is operator-scoped for exactly that reason;
    * this one — what does this node OFFER, and where does a browser go. It is a
      REDUCTION of the second: same probes, same states, and then every internal
      hostname, latency and bucket count dropped.

    Why it exists at all, when the design note said no new endpoint: because the
    entrance page has to compose the node's faces without OWNING a list of where
    they live. A page that carried `/catalog` and `/chat` in its own source would
    be a fifth place to keep aligned, and would be wrong the day a deployment
    moves one. This route holds no new truth — every value in it is configuration
    the node already reads — it only publishes what the node already knows. Same
    argument as `/v1/auth-config`, and the same shape.
    """
    from . import handoff as ho

    return NodeOffers(
        version=__version__,
        speaks=_speaks(),
        # Empty when nobody configured it — `public_base` already returns "" in
        # that case rather than guessing `localhost`, and the page then says the
        # node has no public name instead of printing one that only works here.
        public_base=ho.public_base(),
        kind=node_kind_module.kind(),
        field_passwords=node_kind_module.gives_field_passwords(),
        name=os.environ.get("EM_NODE_NAME", "").strip(),
        auth=authenticator.settings.describe(),
        offers=[NodeOffer(**offer) for offer in node_services()],
        tools=[NodeTool(name=name, label=label,
                        download=os.environ.get(dl_var, dl_default).strip(),
                        manual=os.environ.get(man_var, man_default).strip())
               for name, label, dl_var, dl_default, man_var, man_default
               in _TOOLS],
        # …and this server's own faces, from the ONE list. `entrances` is defined
        # below next to the mounts it describes — imported at call time, which is
        # why this route can name it before Python has read that far.
        faces=[NodeFace(**face) for face in entrances(ho.public_base())],
        ai=_node_ai(),
        phrasebook=NodePhrasebook(**phrasebook_module.describe()),
        clock={k: v for k, v in _clock_frame().items() if k != "heard"},
        node_class=_node_class_card(),
        voice=_voice_card(),
        trial=trial_module.card(),
        sign_in=_card_sign_in(),
        ai_feedback=_ai_feedback_card(),
        parent=_card_parent(),
        managed_by=_card_managed_by(),
        access_requests=_card_access_requests(),
    )


def _card_access_requests() -> Dict[str, Any]:
    try:
        return access_requests_module.card()
    except Exception as exc:   # noqa: BLE001
        _avvio.warning("access requests: the settings do not read: %s", exc)
        return {"on": False}


def _card_parent() -> str:
    """Il genitore sulla carta; una lettura caduta lo lascia vuoto."""
    try:
        return node_card_module.parent()
    except Exception as exc:   # noqa: BLE001
        _avvio.warning("node card: the twinning does not read: %s", exc)
        return ""


def _card_managed_by() -> str:
    try:
        return node_card_module.managed_by()
    except Exception as exc:   # noqa: BLE001
        _avvio.warning("node card: who manages the node does not read: %s", exc)
        return ""


def _ai_feedback_card() -> Dict[str, Any]:
    """Il blocco `ai_feedback` della carta; una lettura caduta toglie solo lui."""
    try:
        return ai_feedback_module.public()
    except Exception as exc:   # noqa: BLE001
        _avvio.warning("ai feedback: the settings do not read: %s", exc)
        return {}


def _voice_card() -> Dict[str, Any]:
    """Il blocco `voice` della carta; una lettura caduta non porta giù
    l'ingresso, e toglie solo la sua parte."""
    out: Dict[str, Any] = {}
    klass = _node_class_card()
    if klass.get("class"):
        out["class"] = klass["class"]
        out["commands"] = klass.get("commands")
    try:
        out["archive"] = voice_archive_module.public()
    except Exception as exc:   # noqa: BLE001
        _avvio.warning("voice archive: the settings do not read: %s", exc)
    return out


def _node_class_card() -> Dict[str, Any]:
    """La carta della classe; una lettura caduta non porta giù l'ingresso."""
    from . import node_class
    try:
        return node_class.public()
    except Exception as exc:   # noqa: BLE001
        _avvio.warning("node class: the reading failed: %s", exc)
        return {}


@v1_public.get("/node/class", summary="Which class of machine this node runs on, and what to expect",
               tags=["meta"])
def node_class_public() -> Dict[str, Any]:
    """LA CLASSE DEL NODO (29 dic 2026): `below_a` (non arriva alla classe A),
    `A`, `B` o `C`, su che cosa poggia e che cosa ci si può chiedere — il modo
    dei comandi (`off`, `rec`, `both`), la didascalia in diretta, il diario.
    Pubblica e ridotta, come la carta del nodo che la porta uguale
    (`node_class`): il dettaglio della macchina e del collaudo è dei gestori,
    `GET /v1/admin/node-class`. Le soglie stanno in un posto solo,
    `app/node_class.py`."""
    from . import node_class
    return node_class.public()


def _node_ai() -> NodeAI:
    """The public half of the models: the roles, and whether anything leaves.

    A list that is named and unreadable answers like a node with no list — the
    page stays up and the problem is shown where problems are shown (the
    console, `describe`), instead of taking down the entrance of the node.
    """
    told = models_module.describe()
    return NodeAI(offered=bool(told["offered"]),
                  roles=list(told["roles"]),
                  external_offered=told["external"] > 0)


#: N2 · what a personal node says about the files, in the desks' words
_PERSONAL_CUSTODY = ("Personal node: the files stay in your folders; keep them on a "
                     "backed-up disk.")


def _profile() -> str:
    from .assets import node_profile
    return node_profile()


@v1_public.get("/health", summary="Liveness, versions and what this node can do", response_model=Health, tags=["meta"])
def health() -> Health:
    """Liveness, version, and what this build can do.

    `capabilities` is the part worth having: it answers "can you export TTL, can
    you reproject" without a request that fails. Probing is done by import, not by
    running an op — cheap, and it cannot have side effects.
    """
    def importable(module: str) -> bool:
        import importlib.util
        return importlib.util.find_spec(module) is not None

    version = None
    try:
        import s3dgraphy
        version = getattr(s3dgraphy, "__version__", None)
    except Exception:  # pragma: no cover
        pass
    return Health(
        version=__version__,
        s3dgraphy=version,
        speaks=_speaks(),
        capabilities={
            "validate": True,
            "export_ttl": importable("rdflib"),
            "reproject": importable("pyproj"),
            "resolve_authority": bool(em.authority_facets()),
            # LE DUE LETTURE DELLA STANZA SENZA SOCKET (17 ott 2026), annunciate
            # perché StratiField sceglie la modalità smartphone prima di
            # provarle. Il feed vale solo dove il registro dura: senza, ogni
            # domanda riceverebbe `no_durable_log`, e annunciare una porta che
            # risponde sempre di no è un 501 travestito.
            "room_document_read": True,
            "room_ops_feed": oplog_module.journal_for(
                snapshot_store(), "esempio") is not None,
            # LE POSIZIONI VIAGGIANO NELLE STANZE (23 ott 2026): il socket
            # inoltra e tiene i frame `layout` (Matrix e interno dei gruppi);
            # ogni stanza lo dice anche in `host_info.layout`
            "room_layout": True,
            # …e i gruppi chiusi con loro (`folded`, 23 ott 2026: aprire un
            # gruppo lo apre a tutti), detto in `host_info.layout_folded`
            "room_layout_folded": True,
            # …e i gruppi di layout (`groups`, 29 dic 2026: gruppo per gruppo,
            # sciogliere va detto), detto in `host_info.layout_groups`
            "room_layout_groups": True,
            # IL BIGLIETTO DEL COLLEGAMENTO (1 gen 2027): `POST
            # /v1/rooms/{id}/ws-ticket`, poi `…/ws?ticket=`. Una pagina che non
            # vede questa parola usa `?token=`, che resta aperto.
            "ws_ticket": True,
            # «APRI CON EMSTUDIO» DURA FINCHÉ SI LAVORA (1 gen 2027): la porta
            # della stanza rinnova la sessione nata dal biglietto d'ingresso a
            # passi di dieci minuti, fino a otto ore dall'ingresso; ogni passo
            # arriva come frame `session_renewed`, e `host_info.session` dice
            # il passo e il tetto (le capacità qui sono solo sì o no)
            "handoff_renewal": True,
            # I RISCONTRI SULL'AI (1 gen 2027): `POST /v1/ai-feedback`; quali
            # meccanismi il nodo raccoglie adesso lo dice `GET /v1/node`
            "ai_feedback": True,
            # CHI TIENE UN `.blend` (31 ott 2026, MICRO-BLEND-OFFICINA-2): il
            # verbo `hold` e il frame `holds`; detto anche in `host_info.holds`
            "room_holds": True,
            # IL PROSSIMO NUMERO LIBERO, TENUTO DA PARTE (30 nov 2026): il
            # verbo `number` sul filo, `POST /v1/rooms/{id}/numbers` in REST —
            # StratiField parla REST, EMStudio e Blender il filo
            "room_numbers": True,
            # QUALI MODELLI OFFRE QUESTO NODO (30 nov 2026): l'elenco con i
            # nomi è `GET /v1/models`, col token; i soli ruoli stanno sulla
            # pubblica `GET /v1/node`. Falso quando il nodo non dichiara
            # nessun elenco: annunciare una porta che risponde sempre vuota
            # è un 501 travestito.
            "node_models": bool(models_module.describe()["offered"]),
            # GLI ERRORI DEGLI STRUMENTI, COL CONSENSO (MICRO-DTC9): il
            # dettaglio — giorni, campi, tetti — è in `tool_errors`
            "tool_errors": _tool_reports_open(),
            # IL MIO ACCOUNT QUI (1 gen 2027, MICRO-angolo-4, `app/my_account.py`):
            # `GET`/`PATCH /v1/me/profile` ovunque; l'immagine dove c'è Pillow;
            # la propria password dove il nodo dà password sue e sa provarle
            "my_account": True,
            "my_account_picture": _my_account_module.pillow_ok(),
            "my_account_password": _my_account_module.password_door(),
        },
        # read at call time: the constant is defined with the ops door below
        limits={"ops_batch_max": OPS_BATCH_MAX,
                "layout_frame_max_bytes": _ws._layout_limits()["frame_max_bytes"],
                "layout_frames_per_window": _ws._layout_limits()["frames_per_window"],
                "layout_window_seconds": int(_ws._layout_limits()["window_seconds"])},
        auth=authenticator.settings.describe(),
        profile=_profile(),
        kind=node_kind_module.kind(),
        custody=(_PERSONAL_CUSTODY if _profile() == "personal" else ""),
        snapshot_store=snapshot_describe(snapshot_store()),
        asset_store=asset_describe(ASSET_STORE),
        acl_store=acl_describe(ACL_STORE),
        asset_homes_store=_homes_said(),
        digest_rights_store=_rights_photo_said(),
        corpus_store=corpus_describe(CORPUS_STORE),
        room_store=room_describe(rooms().rooms_store),
        invite_store=invite_describe(INVITE_STORE),
        operators=ops.describe(),
        blend_backup_store=backup_describe(BACKUPS.blobs, BACKUPS.register),
        rooms=len(rooms().rooms()),
        # LETTO, non bussato: la bussata è all'avvio e su richiesta. Vedi
        # `REACHABILITY` e `app/reach.py`.
        reachability=REACHABILITY.as_dict(),
        keeping=_keeping_health(),
        oplog=_oplog_health(),
        conversations=_conversations_health(),
        room_reads=_room_reads_health(),
        tool_errors=_tool_errors_said(),
    )


def _room_faults():
    """The faults of the rooms of this node's registry (MICRO-DTC6) — or an
    empty book, for a registry that keeps none (a stand-in in a test)."""
    faults = getattr(rooms(), "faults", None)
    if faults is None:
        from .room_faults import RoomFaults
        faults = RoomFaults()
    return faults


def _room_reads_health() -> Dict[str, Any]:
    """`/v1/health`'s line on the rooms that do not read: a state and a number,
    never a name (MICRO-DTC6)."""
    count = _room_faults().count()
    # MICRO-RIP2: and how many files a repair keeps closed — a number, no names
    held = len(_repair_book().held())
    from .room_sweep import SWEEP
    # MICRO-DTC7: and where the start-up round is — numbers, never names
    return {"state": "degraded" if count or held else "ok", "unreadable": count,
            "held_files": held, "sweep": SWEEP.said()}


def _conversations_health() -> Dict[str, Any]:
    """Quante stanze vive hanno una conversazione, e quanto è lunga.

    Contato sulle stanze VIVE come `keeping` e `oplog`: una stanza che nessuno
    ha aperto in questo processo non ha un documento in memoria da contare, e
    aprirle tutte per rispondere a `/health` sarebbe un carico che un
    HEALTHCHECK ogni pochi secondi farebbe diventare un problema.

    `in_documents` è il confine della pubblicazione, guardato invece che
    promesso: conta i messaggi che hanno perso il marcatore di volatilità, cioè
    quelli che un salvataggio scriverebbe nell'em.json. Oggi è zero per
    costruzione, e il giorno che non lo fosse si vede qui.
    """
    live = [_ws.ROOMS.peek(room_id) for room_id in _ws.ROOMS.rooms()]
    reports = [(room.room_id, chat.summary(room.document))
               for room in live if room]
    parlanti = [(rid, rep) for rid, rep in reports if rep["messages"]]
    return {
        "rooms_live": len(reports),
        "rooms_with_a_conversation": len(parlanti),
        "messages": sum(rep["messages"] for _rid, rep in parlanti),
        "retracted": sum(rep["retracted"] for _rid, rep in parlanti),
        # il confine, guardato
        "in_documents": sum(rep["in_the_document"] for _rid, rep in reports),
    }


def _oplog_health() -> Dict[str, Any]:
    """Cosa il registro tiene, e per quante stanze.

    Contato sulle stanze VIVE, come `keeping`: sono le uniche che hanno un
    registro aperto in questo processo. Il numero che conta per un operatore è
    **fin dove si può guardare indietro**, e quello lo dice `reaches_back_to`
    della stanza più povera — perché è quella che si arrende per prima.
    """
    esempio = oplog_module.journal_for(snapshot_store(), "esempio")
    live = [_ws.ROOMS.peek(rid) for rid in _ws.ROOMS.rooms()]
    diari = [(room.room_id, room.journal) for room in live
             if room and room.journal is not None]
    voci = sum(len(diario) for _rid, diario in diari)
    piu_povera = None
    for rid, _diario in diari:
        room = _ws.ROOMS.peek(rid)
        arriva = room.replay_reaches() if room else None
        if arriva and (piu_povera is None or arriva > piu_povera[1]):
            piu_povera = (rid, arriva)
    return {
        "durable": esempio is not None,
        "describe": oplog_module.describe(esempio),
        "keep_per_room": oplog_module.KEEP_OPS,
        "rooms_with_a_log": len(diari),
        "entries": voci,
        # la stanza che guarda MENO indietro: è quella che rifiuterà per prima
        "shortest_memory": ({"room": piu_povera[0],
                             "reaches_back_to": piu_povera[1]}
                            if piu_povera else None),
    }


def _keeping_health() -> Dict[str, Any]:
    """Quante stanze vive hanno lavoro non tenuto, e la peggiore.

    **`at_risk` non è «unsaved > 0»**, ed è la distinzione che rende il numero
    leggibile: una stanza con qualcuno dentro che sta scrivendo ha sempre
    qualcosa di non tenuto per qualche secondo, ed è il funzionamento normale.
    Una stanza con lavoro non tenuto e **nessuno dentro** è lavoro lasciato per
    terra — la forma esatta in cui è sparita la scheda del 25 settembre.

    Contare solo la prima farebbe un allarme che suona sempre; contare solo la
    seconda nasconderebbe il picco di una raffica. Ci sono tutte e due.
    """
    live = [_ws.ROOMS.peek(room_id) for room_id in _ws.ROOMS.rooms()]
    reports = [(room.room_id, room.keeping()) for room in live if room]
    unsaved = [(rid, rep) for rid, rep in reports if rep["unsaved_ops"]]
    abandoned = [(rid, rep) for rid, rep in unsaved if rep["at_risk"]]
    worst = max(unsaved, key=lambda pair: pair[1]["unsaved_ops"],
                default=None)
    return {
        "policy": {"after_ops": _ws.KEEPER.after_ops,
                   "after_quiet_seconds": _ws.KEEPER.after_quiet},
        "rooms_live": len(reports),
        "rooms_with_unsaved_ops": len(unsaved),
        # …e queste sono quelle su cui un operatore deve guardare due volte
        "rooms_at_risk": [rid for rid, _ in abandoned],
        "worst": ({"room": worst[0], **worst[1]} if worst else None),
    }


# ── BUSSARE A CIÒ CHE SI DICHIARA ────────────────────────────────────────────
#
# Tutto quello che `health()` elenca sopra è una lettura della configurazione.
# Questa parte è la sola che tocca qualcosa, e sta separata perché ha un costo:
# `app/reach.py` spiega perché non gira sull'healthcheck.

#: L'ultima bussata di QUESTO processo. Non condivisa fra repliche: «tu ci
#: arrivi?» ha una risposta per processo, e metterla in comune ne farebbe una
#: media di due misure diverse.
REACHABILITY = reach_module.Reachability()


def _homes_now() -> Any:
    from . import asset_homes
    return asset_homes.ASSET_HOMES


def _homes_said() -> str:
    from . import asset_homes
    return asset_homes.describe(asset_homes.ASSET_HOMES)


def _rights_photo_said() -> str:
    from . import digest_rights
    return digest_rights.describe(digest_rights.photo())


def _probe_for(store: Any):
    """La prova giusta per lo store che c'è — o `None`, che vuol dire spento.

    La scelta è sul TIPO e non su una stringa di configurazione: è la stessa
    ragione per cui questa parte esiste. Uno store in memoria non ha niente da
    raggiungere, e dirlo `off` è la regola di casa (*assente = funzione
    spenta*), non un guasto mascherato.
    """
    name = type(store).__name__
    if name.startswith("InMemory"):
        return None
    if hasattr(store, "_client") and hasattr(store, "bucket"):
        return reach_module.probe_s3(store)
    # Postgres PRIMA della directory: lo store dei documenti ha anche una
    # directory (`journal_root`, l'oplog), e sondare quella direbbe «raggiunto»
    # di una casa che non è dove stanno i documenti.
    if hasattr(store, "pool") and hasattr(store, "dsn"):
        return reach_module.probe_postgres(store)
    root = getattr(store, "root", None)
    if root is not None:
        return reach_module.probe_directory(str(root))
    return None


def knock(why: str) -> reach_module.Reachability:
    """Bussa a ogni dipendenza dichiarata e AGGIORNA il registro del processo.

    Una sola funzione per l'avvio e per la richiesta: due implementazioni di
    «cosa siamo andati a toccare» sarebbero due elenchi che si allontanano, ed
    è la specie di difetto che questa funzione è nata per chiudere.
    """
    settings = authenticator.settings
    jwks = getattr(settings, "jwks_uri", "")
    knocks = [
        reach_module.knock("snapshot_store", snapshot_describe(snapshot_store()),
                           _probe_for(snapshot_store())),
        reach_module.knock("room_store", room_describe(rooms().rooms_store),
                           _probe_for(rooms().rooms_store)),
        reach_module.knock("acl_store", acl_describe(ACL_STORE),
                           _probe_for(ACL_STORE)),
        reach_module.knock("asset_homes_store", _homes_said(),
                           _probe_for(_homes_now())),
        reach_module.knock("invite_store", invite_describe(INVITE_STORE),
                           _probe_for(INVITE_STORE)),
        reach_module.knock("asset_store", asset_describe(ASSET_STORE),
                           _probe_for(ASSET_STORE)),
        reach_module.knock("corpus_store", corpus_describe(CORPUS_STORE),
                           _probe_for(CORPUS_STORE)),
        reach_module.knock("blend_backup_store",
                           backup_describe(BACKUPS.blobs, BACKUPS.register),
                           _probe_for(BACKUPS.blobs)),
        # L'IDENTITY PROVIDER, che è l'unica dipendenza il cui silenzio rende
        # inutile tutto il resto: senza JWKS nessun token si verifica.
        reach_module.knock("auth", settings.describe(),
                           reach_module.probe_jwks(jwks) if jwks else None),
    ]
    REACHABILITY.at = knocks[0].at
    REACHABILITY.why = why
    REACHABILITY.knocks = knocks
    return REACHABILITY




# ── assets (the other half of what a room provides) ──────────────────────────
#
# A room gives a graph and the BYTES its assertions point at. Everything here is
# transport: the store decides what a reference is (the digest of the content),
# and this decides who may ask. No logic, per rule 1 — there is nothing to
# compute about a blob beyond hashing it, and the hashing is the store's.


class AssetInfo(BaseModel):
    ref: str
    sha256: str
    media_type: str
    size: int
    #: False when these exact bytes were already there. Content-addressing makes
    #: dedup automatic; SAYING it lets a client show "already published".
    created: bool = True
    #: who uploaded — the TOKEN's identity, never a field the client filled in
    author: Optional[str] = None
    #: THE room these bytes belong to (F1: one home). Not the room of this
    #: request when the same bytes were already at home elsewhere: they were
    #: not given a second home, and «Move here» is the gesture that moves them
    home: Optional[str] = None


@v1.put("/rooms/{room_id}/asset", summary="Store a file in a room, addressed by its content", response_model=AssetInfo, tags=["assets"])
async def put_asset(room_id: str, request: Request, response: Response,
                    media_type: str = Query(default="application/octet-stream",
                                            description="the MIME type of the bytes"),
                    expected_sha256: Optional[str] = Query(
                        default=None,
                        description="the digest the client computed: the upload "
                                    "is refused (422) if the bytes that arrived "
                                    "are not these")) -> AssetInfo:
    """Publish bytes into a room's store; the reference is their digest.

    The body is the raw bytes (not multipart): an asset is one object, and a
    form wrapper would only add a boundary to parse. Re-uploading the same bytes
    is not an error and not a duplicate — it is the same object, and the answer
    says `created: false`.

    **Streamed** (U1, 3 October 2026). It used to be `await request.body()`: a
    2 GB file was a 2 GB `bytes` in this process. Now the body goes chunk by
    chunk into a file beside the upload sessions, hashed on the way, and the
    file is handed to the store (`put_file`: a rename on a directory store, a
    multipart `upload_file` on S3). The answer is the same as before, byte
    for byte, for a small body and a big one.

    `expected_sha256` (query) or the `X-EM-Expected-SHA256` header: what the
    client says it sent. A mismatch is **422** and nothing is stored — the
    bytes were damaged on the way, and storing them under their own (wrong)
    digest would make the client's resource node point at nothing.

    For files that may not make it in one go, the resumable door is
    `POST /v1/rooms/{room_id}/uploads` (below). Either way, a client asks
    `HEAD /v1/rooms/{room_id}/asset/sha256:<hex>` FIRST: 200 means the room
    already has these bytes and nothing needs sending.
    """
    from . import uploads

    # DEPRECATED, and said in the answer rather than only in a manual.
    # Its successor takes the bytes AND the record that describes them
    # (`app/objects.py`); this one takes bytes alone, from anybody with a
    # token. Measured in VERSIONS, not in months: announced in 1.6, gone
    # in 1.8 — a date would be a promise about calendars, a version is a
    # promise about this software.
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = (
        f'</v1/rooms/{room_id}/objects>; rel="successor-version"')
    response.headers["X-EM-Removed-In"] = "1.8"

    # The token BEFORE the body: a refused caller must not cost a disk write.
    principal = authenticator.require_token(request)
    author = None if principal.get("em_dev_mode") else identity_of(principal)
    wanted = expected_sha256 or request.headers.get("x-em-expected-sha256")
    expected = uploads.normalise_sha256(wanted) if wanted else None
    if wanted and expected is None:
        raise HTTPException(status_code=400,
                            detail=f"expected_sha256 is not a sha256: {wanted!r}")

    temp = uploads.SESSIONS.temp_file()
    hasher = hashlib.sha256()
    try:
        size, _over = await uploads.receive_stream(request.stream(), temp,
                                                   hasher=hasher)
        if not size:
            raise HTTPException(status_code=400,
                                detail="empty body: nothing to store")
        digest = hasher.hexdigest()
        if expected and digest != expected:
            raise HTTPException(
                status_code=422,
                detail=f"the bytes that arrived are sha256:{digest}, not the "
                       f"sha256:{expected} the client declared — nothing was "
                       f"stored; send them again")
        info = await _store_file(temp, digest, size, media_type)
    finally:
        uploads.SESSIONS.drop_temp(temp)
    home = _record_home(info["ref"], room_id, author)
    return AssetInfo(**info, author=author, home=home)


class AssetReferenceIn(BaseModel):
    #: the file inside the project tree of this personal node
    path: str
    sha256: Optional[str] = None
    media_type: str = "application/octet-stream"


@v1.post("/rooms/{room_id}/asset-reference", summary="On a personal node, put a project's file in the room by reference", response_model=AssetInfo, tags=["assets"])
async def put_asset_reference(room_id: str, body: AssetReferenceIn,
                              request: Request) -> AssetInfo:
    """N2 · «Upload to the room» on a PERSONAL node: the file of the project's
    tree is registered BY REFERENCE (sha256 + path) and no byte is copied —
    the node's storage does not grow; the folder tree keeps the file. Refused
    (409) on a node that keeps the bytes: upload them there."""
    from starlette.concurrency import run_in_threadpool
    from .assets import ReferenceAssetStore

    principal = authenticator.require_token(request)
    author = None if principal.get("em_dev_mode") else identity_of(principal)
    store = ASSET_STORE
    if not isinstance(store, ReferenceAssetStore):
        raise HTTPException(status_code=409,
                            detail="this node keeps the bytes it is given: upload the "
                                   "file (PUT …/asset), a reference is for a personal node")
    try:
        info = await run_in_threadpool(store.register, body.path, body.sha256, body.media_type)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"no such file: {exc}") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    home = _record_home(info["ref"], room_id, author)
    return AssetInfo(**{k: v for k, v in info.items() if k in AssetInfo.model_fields},
                     author=author, home=home)


async def _store_file(path: pathlib.Path, digest: str, size: int,
                      media_type: str) -> Dict[str, Any]:
    """Hand a file to the asset store without reading it into memory — in a
    worker thread, because a store write (a rename, a multipart upload to S3)
    blocks, and an event loop blocked for the length of a 2 GB upload is a
    relay that stops relaying for everybody else in every room."""
    from starlette.concurrency import run_in_threadpool

    store = ASSET_STORE
    put_file = getattr(store, "put_file", None)
    if put_file is not None:
        return await run_in_threadpool(put_file, path, digest, size, media_type)
    # a store without the capability: correct, only heavy
    return await run_in_threadpool(lambda: store.put(path.read_bytes(), media_type))


def _record_home(ref: str, room_id: str, author: Optional[str]) -> Optional[str]:
    """Remember the room these bytes came in through, and who brought them — the
    D-C gate's answer for an asset no graph cites yet (`app/asset_homes.py`).
    Recorded on EVERY upload, dedup included: whoever sends the same bytes has
    proved they hold them and may read them back. The FIRST room is their home,
    and a later room is not a second one (F1): → the home."""
    from . import asset_homes
    # An ORPHAN (a deleted room's asset) uploaded again into a room that is
    # one is relinked — no longer an orphan, this room its home. Into a name
    # no room answers to, it stays an orphan: nobody has taken it back.
    try:
        revive = _room_is_there(room_id)
    except Exception:  # noqa: BLE001 — a store that will not say: keep the mark
        revive = False
    return asset_homes.ASSET_HOMES.record(ref, room_id, author, revive=revive)


def _home_of(ref: str) -> Optional[str]:
    from . import asset_homes
    try:
        return asset_homes.ASSET_HOMES.home(_digest_of(ref))
    except Exception:  # noqa: BLE001 — unread record: no home known
        return None


# ── F1 · one home per file: «Move here» ─────────────────────────────────────
#
# E.D., 3 October 2026, evening: «un file sta in UNA stanza; se serve altrove si
# SPOSTA di stanza (con i diritti della stanza nuova), mai condiviso tra
# stanze». A «Bring into a room» that finds a file already at home elsewhere
# (HEAD answers `X-EM-Home-Room`) asks here first — which rooms cite it, what
# becomes of them — and then, on an explicit yes, moves it: the home and so the
# rights change, the bytes do not travel again. The rooms whose graphs cite it
# keep their nodes, which now point at bytes kept in another room: a reference,
# readable to whoever is a participant of the new home.
#
# WHO MAY MOVE (D4, decided by E.D. 4 Oct 2026, and said in the refusal): ONE
# person who is the **owner of the room the file leaves** — moving takes the
# bytes away from that room's participants, and an admin hands out roles but
# does not decide what the room keeps — **and an editor or above of the room it
# goes to**, the same right as uploading there. Until 4 Oct an admin of the
# room left could move too. Dev mode has no identities and may.


class AssetHomeIn(BaseModel):
    #: the home the client SAW when it asked: a move against a stale view is a
    #: 409, not a silent move of something that has moved since
    from_room: Optional[str] = None
    #: the explicit yes — after reading the rooms that cite the file
    confirm: bool = False


class AssetHomeOut(BaseModel):
    sha256: str
    #: THE room the bytes belong to; None when unknown or from before the rule
    home: Optional[str] = None
    #: rooms recorded before the one-home rule, with no single home among them
    legacy_homes: List[str] = Field(default_factory=list)
    #: True when `home` is the room of this request
    here: bool = False
    #: the rooms whose graphs cite the digest: `{room, your_role}`
    citing_rooms: List[Dict[str, Any]] = Field(default_factory=list)
    #: the citing rooms that hold — or would hold — a reference, not the file
    references: List[str] = Field(default_factory=list)
    can_move: bool = False
    why_not: str = ""
    moved: bool = False
    previous: Optional[str] = None
    moves: List[Dict[str, Any]] = Field(default_factory=list)


async def _asset_home_view(room_id: str, ref: str, request: Request
                           ) -> AssetHomeOut:
    """What the home is, who cites the file, and whether THIS caller may move
    it here. Refused (403) to somebody who may not read the bytes either: the
    home and the citing rooms are facts about a file they cannot see."""
    from . import asset_homes

    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400, detail=f"not an asset reference: {ref!r}")
    if ASSET_STORE.head(ref) is None:
        raise HTTPException(status_code=404, detail=f"no asset {ref}")
    principal = authenticator.require_token(request)
    dev_mode = bool(principal.get("em_dev_mode")) or not authenticator.settings.enforcing
    me = None if dev_mode else identity_of(principal)
    digest = _digest_of(ref)
    record = asset_homes.ASSET_HOMES
    home = record.home(digest)
    legacy = record.legacy_homes(digest)
    uploaders = record.homes(digest)

    async def role(room: str):
        if dev_mode:
            return Role.OWNER
        try:
            return await _role_without_bootstrap(room, me, request)
        except Exception:  # noqa: BLE001 — a room that will not read grants nothing
            return None

    sources = [home] if home else legacy
    if not dev_mode:
        knows = bool(me and any(me in (who or []) for who in uploaders.values()))
        for room in sources:
            if knows:
                break
            knows = (await role(room)) is not None
        if not knows and sources:
            raise HTTPException(
                status_code=403,
                detail=f"this file is kept in the room {', '.join(sources)}: only "
                       f"its participants, or whoever uploaded it, may ask where "
                       f"it lives")

    citing: List[Dict[str, Any]] = []
    for candidate in await _rooms_holding(digest):
        try:
            said = await _asset_rights(candidate, ref)
        except Exception:  # noqa: BLE001 — listed as unreadable, not dropped
            citing.append({"room": candidate, "your_role": None, "unreadable": True})
            continue
        if said is None:
            continue
        mine = await role(candidate)
        citing.append({"room": candidate,
                       "your_role": mine.value if mine is not None else None})

    can, why = True, ""
    if home == room_id:
        can, why = False, "the file is already at home in this room"
    else:
        here = await role(room_id)
        if here is None or not here.can_write:
            can, why = False, (f"moving a file into {room_id} takes editor or above "
                               f"there")
        for room in sources:
            if not can:
                break
            there = await role(room)
            if there is not Role.OWNER:
                can, why = False, (f"the file is kept in {room}: only its owner may "
                                   f"move it out — the move takes it away from that "
                                   f"room's participants")
    return AssetHomeOut(
        sha256=f"sha256:{digest}", home=home, legacy_homes=legacy,
        here=home == room_id,
        citing_rooms=citing,
        references=[c["room"] for c in citing if c["room"] != room_id],
        can_move=can, why_not=why, moves=record.moves(digest))


@v1.get("/rooms/{room_id}/asset-home/{ref}", summary="Where a file lives, which rooms cite it, and what you may do", response_model=AssetHomeOut,
        tags=["assets"])
async def get_asset_home(room_id: str, ref: str, request: Request) -> AssetHomeOut:
    """Where this file lives, which rooms' graphs cite it, and whether you may
    move it into this room — the question «Move here» asks before the yes.

    `references` names the rooms that would hold a reference after the move
    (every citing room but this one): there the file becomes «in another room»,
    and whoever is not a participant of this room will not see its bytes."""
    await _room_to_read(room_id)
    return await _asset_home_view(room_id, ref, request)


@v1.post("/rooms/{room_id}/asset-home/{ref}", summary="Make this room the file's only home (no bytes travel)", response_model=AssetHomeOut,
         tags=["assets"])
async def move_asset_home(room_id: str, ref: str, body: AssetHomeIn,
                          request: Request) -> AssetHomeOut:
    """«Move here»: this room becomes the file's ONLY home. No bytes travel.

    Needs `confirm: true` (400 otherwise, with the rooms that cite it) and the
    `from_room` the caller saw (409 when the home changed since). Moving to the
    room that is already home is a no-op answered 200 with `moved: false`."""
    from datetime import datetime, timezone
    from . import asset_homes

    view = await _asset_home_view(room_id, ref, request)
    if view.here:
        return view
    if (body.from_room or None) != (view.home or None):
        raise HTTPException(
            status_code=409,
            detail=f"the file's home is {view.home or 'not recorded'}, not "
                   f"{body.from_room or 'none'}: ask again before moving it")
    if not view.can_move:
        raise HTTPException(status_code=403, detail=view.why_not)
    if not body.confirm:
        raise HTTPException(
            status_code=400,
            detail=("say confirm: the file leaves "
                    f"{view.home or ', '.join(view.legacy_homes) or 'no room'}; "
                    "the graphs of " + (", ".join(view.references) or "no other room")
                    + " will hold a reference, and whoever is not a participant of "
                    f"{room_id} will not see its bytes"))
    principal = authenticator.require_token(request)
    by = None if principal.get("em_dev_mode") else identity_of(principal)
    done = asset_homes.ASSET_HOMES.move(
        _digest_of(ref), room_id, by,
        at=datetime.now(timezone.utc).replace(microsecond=0).isoformat())
    after = await _asset_home_view(room_id, ref, request)
    after.moved = True
    after.previous = done["previous"]
    return after


# ── resumable uploads (U1) ─────────────────────────────────────────────────
#
# For a file that may not arrive in one go — a 2 GB scan over a site's Wi-Fi, a
# folder of raw photographs. The shape is tus's, without the library: declare
# the size, send pieces at an offset, ask the offset after a cut. The partial
# file on disk is the whole state (`app/uploads.py`), so a server restart
# resumes as well as a client one.
#
# The client's order, the one EMStudio and EMtools follow:
#
#   1. HEAD /v1/rooms/{room}/asset/sha256:<hex>   200 → done, nothing to send
#   2. POST /v1/rooms/{room}/uploads {size, sha256, media_type} → upload_id
#   3. PATCH …/uploads/{id}  Upload-Offset: n   <raw piece>   → {offset}
#      …repeated; after a cut: HEAD …/uploads/{id} → Upload-Offset, go on
#   4. the PATCH that brings offset to size answers {complete: true, asset}


class UploadIn(BaseModel):
    size: int = Field(gt=0, description="the whole file's length in bytes")
    sha256: Optional[str] = Field(
        default=None, description="the whole file's digest (`<hex>` or "
                                  "`sha256:<hex>`): checked at completion")
    media_type: str = Field(default="application/octet-stream")


class UploadOut(BaseModel):
    upload_id: str
    room_id: str
    size: int
    #: how many bytes the server HAS — the offset of the next PATCH
    offset: int
    media_type: str
    sha256: Optional[str] = None
    created_at: Optional[str] = None
    #: True on the PATCH that delivered the last byte, with the stored asset
    complete: bool = False
    asset: Optional[AssetInfo] = None


def _upload_out(record: Dict[str, Any], **extra: Any) -> UploadOut:
    return UploadOut(**{k: record.get(k) for k in (
        "upload_id", "room_id", "size", "offset", "media_type", "sha256",
        "created_at")}, **extra)


def _caller_of_upload(request: Request) -> tuple:
    principal = authenticator.require_token(request)
    dev_mode = bool(principal.get("em_dev_mode"))
    return (None if dev_mode else identity_of(principal)), dev_mode


def _session_for(room_id: str, upload_id: str, request: Request) -> Dict[str, Any]:
    """The session — if it is THIS caller's, in THIS room. Anything else is a
    404, not a 403: an upload id is somebody's half-sent file, and confirming
    that it exists to somebody else would be telling them so."""
    from . import uploads

    who, dev_mode = _caller_of_upload(request)
    record = uploads.SESSIONS.get(upload_id)
    if (record is None or record.get("room_id") != room_id
            or (not dev_mode and record.get("author") != who)):
        raise HTTPException(status_code=404, detail=f"no upload {upload_id!r} here")
    return record


@v1.post("/rooms/{room_id}/uploads", summary="Start a resumable upload of a large file", response_model=UploadOut, status_code=201,
         tags=["assets"])
async def start_upload(room_id: str, body: UploadIn, request: Request) -> UploadOut:
    """Open a resumable upload. Nothing is stored until the last byte arrives
    and its sha256 checks out; the same door rules as `PUT …/asset` (a token —
    the uploader is the token's identity, recorded for D-C)."""
    from . import uploads

    who, _dev = _caller_of_upload(request)
    declared = None
    if body.sha256:
        declared = uploads.normalise_sha256(body.sha256)
        if declared is None:
            raise HTTPException(status_code=422,
                                detail=f"sha256 is not a sha256: {body.sha256!r}")
    record = uploads.SESSIONS.create(room_id=room_id, size=body.size,
                                     media_type=body.media_type,
                                     sha256=declared, author=who)
    return _upload_out(record)


# GET and HEAD registered apart, each with its own operationId: one
# `api_route` for both gave FastAPI one id for two operations (it warned
# «Duplicate Operation ID», 18 Nov 2026), and a generated client trips on it.
@v1.api_route("/rooms/{room_id}/uploads/{upload_id}", summary="How far a resumable upload has got", methods=["GET"], operation_id="upload_status_v1_rooms__room_id__uploads__upload_id__get",
              tags=["assets"], response_model=UploadOut)
@v1.api_route("/rooms/{room_id}/uploads/{upload_id}", summary="How far a resumable upload has got", methods=["HEAD"], operation_id="upload_status_v1_rooms__room_id__uploads__upload_id__head",
              tags=["assets"], response_model=UploadOut)
async def upload_status(room_id: str, upload_id: str, request: Request):
    """Where an upload is: `Upload-Offset` (and `Upload-Length`) in the headers
    — the question a client asks after a cut, before sending the next piece.
    GET adds the same as JSON."""
    record = _session_for(room_id, upload_id, request)
    headers = {"Upload-Offset": str(record["offset"]),
               "Upload-Length": str(record["size"]), "Cache-Control": "no-store"}
    if request.method == "HEAD":
        return Response(status_code=200, headers=headers)
    return JSONResponse(_upload_out(record).model_dump(), headers=headers)


@v1.patch("/rooms/{room_id}/uploads/{upload_id}", summary="Send the next piece of a resumable upload", response_model=UploadOut,
          tags=["assets"])
async def continue_upload(room_id: str, upload_id: str, request: Request):
    """Append one piece. `Upload-Offset` must be where the server IS.

    * offset ≠ the server's → **409**, with the server's offset in the body and
      in `Upload-Offset`: the client resumes from there, no guessing;
    * a piece that would go past the declared size → **413**, and nothing past
      the size is written;
    * another PATCH on the same upload still running → **409** (two writers
      appending to one file would interleave their bytes);
    * the client goes away in the middle → whatever arrived is kept: the next
      HEAD says how much;
    * the piece that completes the file → the whole file is hashed, checked
      against the declared sha256 (mismatch → **422** and the upload is
      DISCARDED: those bytes are not the file, and resuming them would only
      finish the wrong thing), stored with `put_file`, recorded as the room's
      (D-C), and the answer is `complete: true` with the `asset`.
    """
    from starlette.concurrency import run_in_threadpool
    from starlette.requests import ClientDisconnect

    from . import uploads

    record = _session_for(room_id, upload_id, request)
    raw = request.headers.get("upload-offset")
    try:
        claimed = int(str(raw).strip())
    except (TypeError, ValueError):
        raise HTTPException(status_code=400,
                            detail="send the piece's position as `Upload-Offset: "
                                   "<bytes already on the server>`") from None
    if not uploads.SESSIONS.claim(upload_id):
        return JSONResponse(status_code=409, headers={
            "Upload-Offset": str(record["offset"])}, content={
            "detail": "another piece of this upload is being written right now",
            "offset": record["offset"]})
    try:
        record = uploads.SESSIONS.get(upload_id) or record   # the offset NOW
        offset, size = int(record["offset"]), int(record["size"])
        if claimed != offset:
            return JSONResponse(status_code=409, headers={
                "Upload-Offset": str(offset)}, content={
                "detail": f"the server has {offset} bytes of this upload, not "
                          f"{claimed}: resume from {offset}",
                "offset": offset})
        part = uploads.SESSIONS.part(upload_id)
        over = False
        try:
            _written, over = await uploads.receive_stream(
                request.stream(), part, append=True, limit=size - offset)
        except ClientDisconnect:
            # the bytes that arrived are on disk; there is nobody to answer
            raise HTTPException(status_code=400,
                                detail="the client went away mid-piece") from None
        record = uploads.SESSIONS.get(upload_id) or record
        offset = int(record["offset"])
        headers = {"Upload-Offset": str(offset), "Upload-Length": str(size)}
        if over:
            return JSONResponse(status_code=413, headers=headers, content={
                "detail": f"the piece goes past the declared size ({size} bytes):"
                          f" the server kept the first {offset}",
                "offset": offset})
        if offset < size:
            return JSONResponse(_upload_out(record).model_dump(), headers=headers)

        # ── the last byte: verify, store, remember the room ─────────────────
        digest = await run_in_threadpool(uploads.sha256_of_file, part)
        declared = record.get("sha256")
        if declared and digest != declared:
            uploads.SESSIONS.drop(upload_id)
            raise HTTPException(
                status_code=422,
                detail=f"the {size} bytes received are sha256:{digest}, not the "
                       f"declared sha256:{declared} — the upload was discarded; "
                       f"start a new one")
        info = await _store_file(part, digest, size, record["media_type"])
        home = _record_home(info["ref"], room_id, record.get("author"))
        uploads.SESSIONS.drop(upload_id)
        asset = AssetInfo(**info, author=record.get("author"), home=home)
        return JSONResponse(_upload_out(record, complete=True,
                                        asset=asset).model_dump(),
                            headers=headers)
    finally:
        uploads.SESSIONS.release(upload_id)


@v1.delete("/rooms/{room_id}/uploads/{upload_id}", summary="Abandon a resumable upload",
        responses={204: {"description": "the upload is gone"}}, status_code=204,
           tags=["assets"])
async def abandon_upload(room_id: str, upload_id: str, request: Request) -> Response:
    """Give up an upload: the partial bytes are deleted. Idempotent only for
    the owner of the session — anybody else gets the 404 they would get for an
    id that never existed."""
    from . import uploads

    _session_for(room_id, upload_id, request)
    uploads.SESSIONS.drop(upload_id)
    return Response(status_code=204)


def _byte_range(header: Optional[str], size: int):
    """`Range` → `None` (send it all), `(start, end)` inclusive, or `"416"`.

    ONE interval only, in its three shapes: `bytes=a-b`, `bytes=a-`,
    `bytes=-n`. The choices, each one the RFC 9110 option that costs nothing
    to get right:

    * **several intervals → the whole file (200)**, not a multipart answer: no
      reader in this ecosystem asks for one (the `.3tz` plugin asks one range
      at a time), and `multipart/byteranges` is a body format nobody here
      would parse — a 200 is a correct answer to any Range;
    * a header that does not parse, or another unit, is IGNORED (200), which
      is what the RFC says a server does with a Range it does not understand;
    * an interval that starts at or past the end, or a `-0` suffix, is
      **unsatisfiable (416)**; an end past the end is clipped to it.
    """
    if not header:
        return None
    unit, _, spec = header.strip().partition("=")
    if unit.strip().lower() != "bytes" or not spec or "," in spec:
        return None
    first, dash, last = spec.strip().partition("-")
    if not dash:
        return None
    first, last = first.strip(), last.strip()
    try:
        if not first:                                   # bytes=-n: the tail
            n = int(last)
            if n <= 0 or size == 0:
                return "416"
            return (max(0, size - n), size - 1)
        start = int(first)
        end = int(last) if last else None
    except ValueError:
        return None
    if start < 0 or (end is not None and end < start):
        return None
    if start >= size:
        return "416"
    return (start, size - 1 if end is None else min(end, size - 1))


# GET and HEAD registered apart, each with its own operationId: one
# `api_route` for both gave FastAPI one id for two operations (it warned
# «Duplicate Operation ID», 18 Nov 2026), and a generated client trips on it.
@v1.api_route("/rooms/{room_id}/asset/{ref:path}", summary="Download an asset of a room (Range requests welcome)",
        responses={200: {"description": "the bytes, with license and author in the headers"}, 206: {"description": "a byte range"}, 403: {"description": "the graph does not let you have it (yet)"}, 404: {"description": "no such bytes on this node — or not yet: `state: in_transit` in the body (X-EM-State on HEAD) names the node and room they are coming from"}}, methods=["GET"], operation_id="get_asset_v1_rooms__room_id__asset__ref__get",
              tags=["assets"])
@v1.api_route("/rooms/{room_id}/asset/{ref:path}", summary="Download an asset of a room (Range requests welcome)",
        responses={200: {"description": "the bytes, with license and author in the headers"}, 206: {"description": "a byte range"}, 403: {"description": "the graph does not let you have it (yet)"}, 404: {"description": "no such bytes on this node — or not yet: `state: in_transit` in the body (X-EM-State on HEAD) names the node and room they are coming from"}}, methods=["HEAD"], operation_id="get_asset_v1_rooms__room_id__asset__ref__head",
              tags=["assets"])
async def get_asset(room_id: str, ref: str, request: Request) -> Response:
    """Fetch an asset by reference — if the graph says you may have it yet.

    The caller can verify what it got: the reference IS the digest.

    **The store consults the graph; it does not duplicate it.** An asset's
    embargo is stated in the document (on its `ResourceNode`, or on the DTC
    chunk that produced it) and read here through
    `s3dgraphy.api.asset_rights` — never cached, because an embargo lives in a
    text people edit and a remembered copy is wrong the first time somebody
    changes their mind.

    The rule, and it is the study's rule applied one level down: while an
    embargo is running, these bytes are for the people who are working on them —
    **editor and above**. A viewer or an anonymous caller gets **403 with the
    date**, not a 404: pretending the file does not exist would be a lie the
    caller can disprove by asking again in March.

    The two embargoes COMPOUND, and the more restrictive wins: a room under a
    study-level embargo already refuses at the door, and an asset may be
    embargoed inside a study that is not.

    An asset the graph says nothing about is no longer served to any token:
    since D-C (3 October 2026) bytes with no licence declared are for the
    participants of the rooms that hold them — see `_participants_gate`.

    **HEAD and Range** (2026-10-24). EMStudio reads a `.3tz` from its END, one
    tile at a time, and this route used to answer 200 with every byte to a
    Range and 405 to a HEAD — 199 MB for TempluMare where 175 KB would do.
    Now:

    * **HEAD** is this same function: same gates, same headers
      (`Content-Length` the size, `Accept-Ranges: bytes`), no body. Whoever may
      not have the bytes gets the GET's refusal, not a hint;
    * **one interval** → 206 with `Content-Range`, read from the store with a
      ranged read (`read_range`: an S3 ranged GET on the bucket, a seek on disk);
      out of the file → 416 with `Content-Range: bytes */<size>`; several →
      200 with everything (see `_byte_range`);
    * **If-Range** with anything but this ETag → 200 with everything.

    The gates run BEFORE the range is looked at, so an embargo answers the same
    to a request for the whole file and to one for 22 bytes of it.
    """
    return await _serve_asset(room_id, ref, request)


async def _in_transit_404(room_id: Optional[str], ref: str, request: Request
                          ) -> Optional[Response]:
    """**In viaggio si dice** (E.D., 27 dic 2026, domanda 2). Un file che la
    stanza cita e i cui byte sono ancora al nodo che l'ha mandata «solo il
    grafo» (politica 4) resta 404 — il byte qui non c'è, e il codice di stato
    non mente — ma il corpo dice che cosa succede, con un campo che uno
    strumento riconosce senza leggere la prosa:

        {"detail": "...", "state": "in_transit", "room": <la stanza che aspetta>,
         "home": {"node": <chi li ha>, "room": <la loro stanza là>, "since": ...}}

    La testa (HEAD) non ha corpo: lo stesso nelle intestazioni `X-EM-State`,
    `X-EM-From-Node`, `X-EM-From-Room`, `X-EM-Since`.

    Lo legge chi ha un ruolo nella stanza che aspetta i byte (la stanza della
    rotta, o una qualunque delle stanze che li aspettano per la rotta senza
    stanza): nomina un nodo e una stanza, e a chi non è di quella stanza il 404
    di sempre non insegna niente. None: il 404 di sempre — anche per un file
    davvero mancante, trattenuto o nel cestino, che restano come sono."""
    from . import asset_homes
    try:
        if asset_homes.ASSET_HOMES.in_trash(ref):
            return None
        marks = asset_homes.ASSET_HOMES.away(ref)
    except Exception:  # noqa: BLE001 — a record that will not read: the plain 404
        return None
    if not marks:
        return None
    for waiting in ([room_id] if room_id is not None else sorted(marks)):
        mark = marks.get(waiting)
        if not mark:
            continue
        try:
            _acl, _room, role, _who = await _acting_role(waiting, request)
        except HTTPException:
            continue
        except Exception:  # noqa: BLE001 — a room that will not read: not told
            continue
        if role is None:
            continue
        node, there, since = (str(mark.get("node") or ""), mark.get("home") or None,
                              str(mark.get("since") or ""))
        where = f"«{node}»" + (f" (room «{there}» there)" if there else "")
        body = {"detail": (f"{ref} is on its way, not lost: the room «{waiting}» cites it and "
                           f"its bytes are still at {where}"
                           + (f" since {since}" if since else "")
                           + ". They arrive with the next full delivery; ask again then"),
                "state": "in_transit", "room": waiting,
                "home": {"node": node, "room": there, "since": since}}
        headers = {"X-EM-State": "in_transit", "X-EM-From-Node": node}
        if there:
            headers["X-EM-From-Room"] = str(there)
        if since:
            headers["X-EM-Since"] = since
        if request.method == "HEAD":
            return Response(status_code=404, headers=headers)
        return JSONResponse(status_code=404, content=body, headers=headers)
    return None


async def _serve_asset(room_id: Optional[str], ref: str, request: Request) -> Response:
    """The body of `GET …/asset/{ref}` — and of `GET /v1/assets/{ref}`, which
    names no room (`room_id` None): the same three gates, in the same order,
    asked of every room that holds the digest, as «my files» does (MICRO-DTC2).
    No rule of its own."""
    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {ref!r} "
                                   f"(expected 'sha256:<hex>')")
    # Existence from the store's HEAD, not its GET: the bytes are moved only
    # after the gates, and only the ones asked for.
    meta = ASSET_STORE.head(ref)
    if meta is None:
        told = await _in_transit_404(room_id, ref, request)
        if told is not None:
            return told
        raise HTTPException(status_code=404, detail=f"no asset {ref}")
    if room_id is not None:
        try:
            await _room_to_read(room_id)  # a room never created: 404, not opened
        except RoomUnreadable:
            # a FILE is asked: the sentence of DTC6, without the room's name
            raise _repairing() from None
        except HTTPException as exc:
            if exc.status_code == 503:
                raise _repairing() from None
            raise

    # THE NAMED ROOM FIRST, then everybody else — because the store is shared.
    #
    # Measured, and it was a hole big enough to make the rest theatre: the same
    # digest requested through a DIFFERENT room came back 200, since the embargo
    # is stated in the graph of the room that holds the picture and the asset
    # store is not partitioned by room. A gate you get past by typing another
    # room name is not a gate.
    citing: Dict[str, Dict[str, Any]] = {}
    rights = await _rights_seen_anywhere(room_id, ref, request, citing=citing)
    if room_id is None and rights is None and citing:
        # No door named: the statement to REPORT (licence, authors in the
        # headers) is the home's when its graph speaks, else the first citing
        # room's. Reporting only — every citing room has already been asked
        # about an embargo, and the licence gate reads them all.
        home_said = citing.get(_home_of(ref) or "")
        rights = home_said if home_said is not None else next(iter(citing.values()))
    # …AND THE RESIDENT CORPUS. This is the hole that was measured: the licence
    # was declared in a corpus, and a corpus StratiGraph Server does not hold cannot make
    # anything bite. The register speaks about the BYTES, so it speaks whatever
    # room the caller came through.
    rights = await _corpus_gate(ref, request, door=room_id, room_rights=rights)
    # …AND THE ROOM'S OWN DEFAULT (D-C): no licence said anywhere → the people
    # of the rooms that hold these bytes, and nobody else.
    await _participants_gate(room_id, ref, request, rights=rights, citing=citing)

    etag = f'"{ref}"'
    headers = {"ETag": etag, "Accept-Ranges": "bytes"}
    # F1 · where these bytes LIVE. Said to whoever passed the gates, so a «Bring
    # into a room» that asks HEAD learns, with the same question, that the file
    # is at home in another room and can offer to move it instead of sending it
    home_room = _home_of(ref)
    if home_room:
        headers["X-EM-Home-Room"] = home_room
    # The licence TRAVELS WITH THE BYTES. Not enforcement — a share-alike cannot
    # be imposed by an HTTP header, and pretending otherwise would be worse than
    # saying nothing. What this does is remove the excuse: whoever downloads
    # this file has been told, in the same breath, what they may do with it.
    if rights:
        headers["X-EM-License"] = str(rights.get("license_effective") or "")
        if rights.get("license_is_default"):
            headers["X-EM-License-Default"] = "true"
        if rights.get("embargo"):
            headers["X-EM-Embargo"] = str(rights["embargo"])
        authors = [a.get("orcid") or a.get("name") for a in rights.get("authors") or []]
        if authors:
            headers["X-EM-Author"] = ", ".join(str(a) for a in authors if a)

    media_type = str(meta.get("media_type") or "application/octet-stream")
    size = int(meta.get("size") or 0)
    if request.method == "HEAD":
        # an explicit Content-Length: Starlette would otherwise count the
        # empty body and say 0
        return Response(content=b"", media_type=media_type,
                        headers={**headers, "Content-Length": str(size)})

    wanted = _byte_range(request.headers.get("range"), size)
    if_range = request.headers.get("if-range")
    if wanted is not None and if_range is not None and if_range.strip() != etag:
        wanted = None                       # the file changed since: all of it
    if wanted == "416":
        return Response(status_code=416, media_type=media_type,
                        headers={**headers, "Content-Range": f"bytes */{size}"})
    if wanted is not None:
        start, end = wanted
        reader = getattr(ASSET_STORE, "read_range", None)
        if reader is not None:
            part = reader(ref, start, end - start + 1)
        else:                               # a store that cannot seek
            whole = ASSET_STORE.get(ref)
            part = None if whole is None else whole[start:end + 1]
        if part is None:
            raise HTTPException(status_code=404, detail=f"no asset {ref}")
        return Response(content=part, status_code=206, media_type=media_type,
                        headers={**headers,
                                 "Content-Range": f"bytes {start}-{end}/{size}"})

    data = ASSET_STORE.get(ref)
    if data is None:                        # gone between the HEAD and now
        raise HTTPException(status_code=404, detail=f"no asset {ref}")
    return Response(content=data, media_type=media_type, headers=headers)


# THE PUBLIC ADDRESS OF AN ASSET (MICRO-DTC3, E.D. 25 Dec 2026, decision 4 of
# the first study): the node's, not the store's. A graph that cites
# `…/v1/assets/sha256:<hex>` keeps working when the bytes change bucket — the
# address is the digest, and the key in the store is the node's business.
@v1.api_route("/assets/{ref:path}", summary="Download an asset by its digest, through no room (Range requests welcome)",
              responses={200: {"description": "the bytes, with license and author in the headers"}, 206: {"description": "a byte range"}, 403: {"description": "no room holding it lets you have it (yet)"}, 404: {"description": "no such bytes on this node — or not yet: `state: in_transit` in the body (X-EM-State on HEAD) names the node and room they are coming from"}},
              methods=["GET"], operation_id="get_asset_by_digest_v1_assets__ref__get",
              tags=["assets"])
@v1.api_route("/assets/{ref:path}", summary="Download an asset by its digest, through no room (Range requests welcome)",
              responses={200: {"description": "the bytes, with license and author in the headers"}, 206: {"description": "a byte range"}, 403: {"description": "no room holding it lets you have it (yet)"}, 404: {"description": "no such bytes on this node — or not yet: `state: in_transit` in the body (X-EM-State on HEAD) names the node and room they are coming from"}},
              methods=["HEAD"], operation_id="get_asset_by_digest_v1_assets__ref__head",
              tags=["assets"])
async def get_asset_by_digest(ref: str, request: Request) -> Response:
    """The bytes of `sha256:<hex>`, if a room that holds them lets you have them.

    **The same gate as `GET /v1/rooms/{room}/asset/{ref}`**, with no door
    named: every room whose graph cites the digest is asked about an embargo
    (editor and above there, or 403); the resident corpus is asked the same;
    then the room's default (D-C) — a licence said anywhere publishes the
    bytes, otherwise the caller must be a participant of their HOME room, or
    have brought them, or be named as their author. Bytes with no home known
    and cited by nobody have no room to be a participant of: only a licence,
    an author or the depositor opens them (the room route would let the door's
    participants in; here there is no door).

    HEAD, one Range (206), 416 and If-Range exactly as the room route: the
    gates run before the range is looked at.
    """
    return await _serve_asset(None, ref, request)


# ── the `.blend` safety archive (opaque, on demand, never publishable) ───────
#
# A different thing from the assets above, and the difference is the point. An
# asset is PUBLISHED: content-addressed, citable, served under the rights the
# graph declares. A `.blend` snapshot is KEPT: opaque, in its own namespace,
# readable only by the person who kept it, cited by nothing. See
# `app/blend_backups.py` for why the shared data is not versioned here and why
# the `backup` note does not go into the resident corpus.


class BlendBackupOut(BaseModel):
    """One snapshot, as its owner sees it."""

    sha256: str
    size: int
    label: str = ""
    #: the `.blend`'s own name, for recognising a snapshot months later
    filename: str = ""
    #: `backup` (yours only) or `package` (the scene for a computer with no
    #: cache: everybody in the room reads it) — see `blend_backups.KINDS`
    kind: str = "backup"
    #: whose it is — the TOKEN's identity, never a field the client filled in
    orcid: Optional[str] = None
    created_at: str = ""
    #: when these same bytes were last archived again, and how many times. A
    #: fact, not a rewrite: `created_at` never moves.
    last_seen: str = ""
    seen: int = 1
    #: False when this snapshot was already kept HERE — dedup, said out loud
    created: bool = True
    #: …and whether bytes were actually written. Not the same question: the store
    #: is node-wide, so the same `.blend` kept in two rooms is two snapshots of
    #: one object. Conflating the two reported "already kept" for a snapshot
    #: somebody had just taken (measured).
    stored_bytes: bool = True
    detail: str = ""
    #: the DTC-shaped note: a distinct event («somebody kept a working file»),
    #: explicitly not a derivation producing a scientific product
    dtc: Dict[str, Any] = Field(default_factory=dict)


async def _backup_door(room_id: str, request: Request) -> tuple:
    """(orcid, dev_mode) for somebody archiving in this room, or a refusal.

    **Fail-closed, and stricter than an upload.** Publishing an asset needs a
    token; keeping a backup needs a token AND a role that can write here — a
    room you may only read is not a room you may store your working files in.
    Dev mode has no identities, so it reads every author's records and says so
    (`all_authors`), rather than pretending a nobody owns them.
    """
    _acl, _room, role, who = await _acting_role(room_id, request)
    if role is None or not role.can_write:
        raise HTTPException(
            status_code=403,
            detail="keeping a .blend snapshot in this room needs editor or "
                   "above: it is your working file, but it is their room")
    dev_mode = who is None and not authenticator.settings.enforcing
    return who, dev_mode


class NumberReservation(BaseModel):
    """Un numero tenuto da parte per una persona, finché non lo usa."""

    kind: str = Field(description="il codice dell'unità: US, USM, USN…")
    area: str = Field(default="", description="l'area in cui vale questo numero")
    number: int
    #: l'ORCID di chi l'ha chiesto — dal token, mai dal corpo
    person: str
    display: str = ""
    #: secondi dell'epoca: le legge una persona su un altro computer
    since: float
    expires: float


class NumbersOut(BaseModel):
    room: str
    reservations: List[NumberReservation] = Field(default_factory=list)
    ttl_seconds: int = numbers_module.TTL_SECONDS


class NumberIn(BaseModel):
    action: str = Field(description="next | take | release")
    kind: str
    area: str = ""
    #: obbligatorio per `take` e `release`; per `next` lo decide il nodo
    number: Optional[int] = None
    force: bool = False


class NumberOut(BaseModel):
    ok: bool
    changed: bool = False
    reservation: Optional[NumberReservation] = None
    #: perché no, in una frase
    reason: Optional[str] = None
    #: chi lo tiene, quando è di un altro
    holder: Optional[NumberReservation] = None
    #: l'unità che quel numero già nomina, quando è nata
    unit: Optional[str] = None


class AssetWithdrawn(BaseModel):
    """Che cosa ne è stato dei byte di una foto ritirata."""

    ref: str
    #: True quando i byte erano lì e adesso sono nel cestino
    withdrawn: bool
    #: le stanze che ancora nominano il digest: vuoto, se il ritiro è passato
    still_cited_by: List[str] = Field(default_factory=list)
    #: il deposito è un cestino: fino a questa data si riprendono
    purge_after: Optional[str] = None
    #: chi aveva mandato il file, quando il nodo lo sa
    uploaded_by: List[str] = Field(default_factory=list)


@v1.delete("/rooms/{room_id}/asset/{ref:path}",
           summary="Withdraw a photograph's bytes from this room (into the trash)",
           response_model=AssetWithdrawn, tags=["assets"])
async def withdraw_asset(room_id: str, ref: str, request: Request
                         ) -> AssetWithdrawn:
    """Ritira i byte di una foto mandata per errore — **dalla parte del nodo**.

    ════════════════════════════════════════════════════════════════════════════
    ## PERCHÉ QUESTA PORTA ESISTE (E.D. e la chat di StratiField, 23 dic 2026)

    StratiField sa ritirare una foto: svuota i campi, toglie il nodo, scrive un
    `retract_photo` nella DTC, e poi vorrebbe togliere i byte. Il punto in cui
    non può decidere da solo è l'ultimo: un asset è indirizzato dal suo
    CONTENUTO, quindi la stessa fotografia mandata in due stanze dello stesso
    nodo è **un solo oggetto**, e StratiField vede una stanza sola. Togliere i
    byte perché questa stanza non li vuole più li toglierebbe anche all'altra,
    in silenzio — che è il guasto peggiore di tutta la faccenda.

    Chi può contare le stanze è soltanto il nodo. Perciò conta lui, e perciò
    toglie lui: una lettura che il client poi usa per decidere lascerebbe
    aperta la finestra fra la domanda e il gesto, e metterebbe la decisione
    dalla parte sbagliata del confine.

    ## CHE COSA RIFIUTA

    **Un digest che qualcuno ancora nomina.** Qualunque stanza, questa
    compresa, e il corpus residente: la lista torna nella risposta ed è anche
    il rimedio — si stacca lì, che è una modifica a un grafo, reversibile e
    senza toccare i byte, e si richiede. Il ritiro di StratiField stacca prima
    e chiede dopo, che è l'ordine giusto.

    **Una mano che non ha il diritto.** Serve editor o più nella stanza; owner
    e admin ritirano le foto di chiunque, un editor soltanto quelle che ha
    mandato lui (E.D., 23 dic 2026). Il nodo sa chi ha mandato un file perché
    lo registra quando arriva.

    ## E CHE COSA NON FA

    **Non toglie per sempre.** Mette nel cestino, e il cestino si riprende
    finché il nodo non lo vuota (trenta giorni). Un gesto in campo, fatto su un
    telefono con il sole negli occhi, non deve poter cancellare niente per
    davvero: togliere per sempre resta il secondo gesto di un operatore, su
    `DELETE /v1/admin/assets/{ref}`.
    """
    from . import access
    from . import asset_homes as _homes_module

    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {ref!r} "
                                   f"(expected 'sha256:<hex>')")
    _acl, _room, role, who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=access.http_refusal_code(who),
                            detail="not your room")
    if not role.can_write:
        raise HTTPException(
            status_code=403,
            detail="withdrawing a photograph takes editor or above in this room")

    homes = _homes_module.ASSET_HOMES
    digest = _digest_of(ref)
    mandata_da = sorted({
        chi for stanza, chie in (homes.homes(digest) or {}).items()
        for chi in (chie or []) if chi})
    # OWNER E ADMIN RITIRANO LE FOTO ALTRUI; un editor le sue. Il nodo sa chi
    # ha mandato un file; quando non lo sa, un editor non indovina al posto suo.
    if not role.at_least(Role.ADMIN):
        mia = bool(who and who in mandata_da)
        if not mia:
            raise HTTPException(
                status_code=403,
                detail=("this photograph was sent by somebody else"
                        + (f" ({', '.join(mandata_da)})" if mandata_da else
                           " — or by somebody this node did not record")
                        + ": an editor withdraws their own, the room's owner or "
                          "an admin withdraws anyone's"))

    meta = ASSET_STORE.head(ref)
    if meta is None:
        # già tolti, o mai arrivati: non è un errore, è un'altra notizia
        return AssetWithdrawn(ref=ref, withdrawn=False, uploaded_by=mandata_da)

    chi_nomina = _who_mentions(ref)
    if _is_named(chi_nomina):
        dove = ", ".join(chi_nomina["rooms"]) or "—"
        raise HTTPException(
            status_code=409,
            detail=(f"these bytes are still named and stay where they are. "
                    f"Rooms: {dove}"
                    + (". And the resident corpus documents them"
                       if chi_nomina["corpus"] else "")
                    + _protected_clause(chi_nomina)
                    + ". A photograph is named by its content, so withdrawing it "
                      "here would take it from every record that points at it: "
                      "detach it there first — that is a change to a graph, "
                      "reversible, and it does not touch the bytes."))

    nel_cestino = homes.in_trash(ref)
    if nel_cestino:
        return AssetWithdrawn(
            ref=ref, withdrawn=False, uploaded_by=mandata_da,
            purge_after=trash_module.purge_after(nel_cestino.get("trashed_at")))
    from .rooms import now_iso as _now_iso
    quando = _now_iso()
    homes.trash(ref, {"trashed_at": quando, "trashed_by": who,
                      "media_type": str(meta.get("media_type") or ""),
                      "size": int(meta.get("size") or 0)})
    logging.getLogger("stratigraph.assets").info(
        "asset %s withdrawn from room %s by %s", ref, room_id, who or "dev")
    return AssetWithdrawn(ref=ref, withdrawn=True, uploaded_by=mandata_da,
                          purge_after=trash_module.purge_after(quando))


class NodeForgotten(BaseModel):
    """Che cosa il registro non dice più."""

    node_id: str
    #: quante righe del registro parlavano di quel nodo e non ci sono più
    dropped: int
    #: chi aveva firmato quelle righe, come il registro le aveva timbrate
    author: Optional[str] = None
    #: il punto oltre il quale nessuno rigioca: chi ha un cursore più vecchio
    #: rilegge il documento
    compacted_upto: Optional[str] = None


@v1.post("/rooms/{room_id}/forget/{node_id}",
         summary="Forget what a removed node used to say (rewrites the room's journal)",
         response_model=NodeForgotten, tags=["rooms"])
async def forget_node(room_id: str, node_id: str, request: Request
                      ) -> NodeForgotten:
    """Dimentica quello che un nodo **già tolto** diceva.

    ════════════════════════════════════════════════════════════════════════════
    ## IL GUASTO CHE CHIUDE (E.D., 23 dicembre 2026)

    La stanza scrive ogni operazione nel suo registro **intera**, contenuto
    compreso. Perciò una foto ritirata smette di esserci nel documento e
    continua a esserci nel registro, leggibile da chiunque abbia un cursore
    vecchio, finché la riga non esce dalla finestra dei diecimila: «non c'è
    più» e «c'è stata» insieme, che per una foto mandata per errore è troppo.

    ## PERCHÉ SI PUÒ TOGLIERE

    Il registro non è l'archivio: l'archivio è il grafo, più la DTC. Il
    registro è un **recupero** per chi è stato via dieci minuti. Togliere
    righe di lì non perde storia, toglie una copia di lavoro — e il punto di
    compattazione va avanti, così chi arriva con un cursore più vecchio
    rilegge il documento invece di rigiocare un registro con un buco.

    ## PERCHÉ SI CHIEDE, INVECE DI SCATTARE DA SOLO

    La tentazione è farlo partire a ogni `remove_node`, ed è la scelta
    sbagliata: un nodo tolto durante una normale sessione di lavoro è storia
    che serve — all'annulla, alla fusione fra due copie, a capire cosa è
    successo. Dimenticare è un gesto, e lo si chiede.

    ## CHE COSA RIFIUTA

    **Un nodo ancora vivo nella stanza.** Prima si toglie dal documento, poi si
    dimentica: l'ordine contrario lascerebbe un nodo la cui nascita nessuno
    può più rigiocare. È l'ordine in cui StratiField già lavora.

    **Una mano che non ha il diritto.** Editor o più; owner e admin dimenticano
    i nodi di chiunque, un editor soltanto quelli che ha firmato lui — e la
    firma si legge nel registro, che è l'unico posto dove quel nome è ancora
    scritto quando il documento non ce l'ha più.
    """
    from . import access

    _acl, room, role, who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=access.http_refusal_code(who),
                            detail="not your room")
    if not role.can_write:
        raise HTTPException(
            status_code=403,
            detail="forgetting what a node said takes editor or above in this room")

    vivo = any(str(n.get("id")) == node_id
               for grafo in (room.document.get("graphs") or {}).values()
               for n in (grafo.get("nodes") or []))
    if vivo:
        raise HTTPException(
            status_code=409,
            detail=(f"'{node_id}' is still in this room: remove it first and "
                    f"then ask to forget it. The other order would leave a node "
                    f"whose birth nobody can replay."))

    journal = getattr(room, "journal", None)
    if journal is None:
        # uno store in memoria non ha un registro durevole: non c'è niente da
        # dimenticare, e dirlo è diverso dal fare finta di averlo fatto
        return NodeForgotten(node_id=node_id, dropped=0)

    firmato_da = None
    for operazione in journal.mentions(node_id):
        firmato_da = operazione.get("author") or (
            ((operazione.get("node") or {}).get("data") or {}).get("created_by")
            if isinstance(operazione.get("node"), dict) else None)
        if firmato_da:
            break
    if not role.at_least(Role.ADMIN):
        if not (who and firmato_da and who == str(firmato_da)):
            raise HTTPException(
                status_code=403,
                detail=("those lines were signed by somebody else"
                        + (f" ({firmato_da})" if firmato_da else
                           " — or by somebody the journal did not record")
                        + ": an editor forgets their own, the room's owner or "
                          "an admin forgets anyone's"))

    from .rooms import now_iso as _ora
    reso = journal.forget_node(node_id, at=_ora())
    logging.getLogger("stratigraph.rooms").info(
        "room %s forgot %s (%d journal lines) for %s",
        room_id, node_id, reso["dropped"], who or "dev")
    return NodeForgotten(node_id=node_id, dropped=int(reso["dropped"]),
                         author=reso.get("author"),
                         compacted_upto=journal.compacted_upto())


@v1.get("/rooms/{room_id}/numbers", summary="The numbers kept aside in this room", response_model=NumbersOut, tags=["rooms"])
async def room_numbers(room_id: str, request: Request) -> NumbersOut:
    """Le prenotazioni vive della stanza, visibili a tutti quelli che ci stanno
    dentro — come le prese dei `.blend`: «2042 tenuta da ‹persona› dalle ‹ora›».

    Scadute e consumate spariscono qui, alla lettura: una prenotazione il cui
    numero è ormai il nome di un'unità ha fatto il suo mestiere."""
    _acl, room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403,
                            detail=f"the numbers of {room_id} are told to the "
                                   f"people of that room")
    alive = numbers_module.RESERVATIONS.alive(room_id, getattr(room, "document", None))
    return NumbersOut(room=room_id,
                      reservations=[NumberReservation(**r) for r in alive])


@v1.post("/rooms/{room_id}/numbers", summary="Ask for the next free number, or keep one aside", response_model=NumberOut, tags=["rooms"])
async def room_number_action(room_id: str, request: Request,
                             body: NumberIn = Body(...)) -> NumberOut:
    """`next` · `take` · `release` — il nodo propone un numero e lo tiene da
    parte; l'unità la crea chi scava, con la sua operazione firmata.

    **Il server non crea unità e non scrive nomi**: prenota numeri (regola del
    12 novembre — nessun numero si assegna in silenzio). La prenotazione dura
    24 ore e si consuma da sé quando l'unità con quel numero nasce.

    Editor o più per prenotare; un lettore vede l'elenco e non prende niente.
    `release` lo fa chi tiene il numero, oppure con `force` chi amministra la
    stanza."""
    _acl, room, role, who = await _acting_role(room_id, request)
    if role is None or not getattr(role, "can_write", False):
        raise HTTPException(
            status_code=403,
            detail=f"keeping a number aside in {room_id} takes editor or above: "
                   f"a reader sees the list")
    try:
        got = numbers_module.RESERVATIONS.ask(
            room_id, str(body.action or ""), kind=body.kind, area=body.area,
            number=body.number, person=str(who or ""), display=str(who or ""),
            document=getattr(room, "document", None), force=bool(body.force),
            may_manage=bool(role and role.can_manage))
    except numbers_module.NumberError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return NumberOut(
        ok=bool(got.get("ok")), changed=bool(got.get("changed")),
        reservation=NumberReservation(**got["reservation"]) if got.get("reservation") else None,
        reason=got.get("reason"),
        holder=NumberReservation(**got["holder"]) if got.get("holder") else None,
        unit=got.get("unit"))


@v1.put("/rooms/{room_id}/blend-backup", summary="Keep a snapshot of a working Blender file", response_model=BlendBackupOut,
        tags=["assets"])
async def archive_blend(room_id: str, request: Request,
                        label: str = Query(default="", description="what this snapshot is"),
                        filename: str = Query(default="", description="the .blend's own name"),
                        kind: str = Query(default="backup",
                                          description="backup (yours only) or "
                                                      "package (the scene for the room)")
                        ) -> BlendBackupOut:
    """Keep the posted bytes as an opaque snapshot of a working file.

    Deliberate, not automatic: there is no save hook and there will not be one —
    a backup that happens on every save is a quota, not a safety net. The daily
    versioning of a `.blend` stays on the modeller's disk; this is the copy that
    survives the disk.

    Idempotent by content. The same `.blend` archived twice is **one** object and
    one record: the answer says `created: false` and the record's `seen` goes up,
    while `created_at` and the label stay the first ones — a backup whose date
    moves is not a backup.
    """
    who, dev_mode = await _backup_door(room_id, request)
    data = await request.body()
    if not data:
        raise HTTPException(status_code=400,
                            detail="empty body: there is no snapshot in zero bytes")
    try:
        record = BACKUPS.archive(room_id, data, orcid=who, label=label,
                                filename=filename, kind=kind)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BlendBackupOut(**{k: v for k, v in record.items() if k != "room_id"})


@v1.get("/rooms/{room_id}/blend-backups", summary="Your Blender snapshots in this room, newest first", response_model=List[BlendBackupOut],
        tags=["assets"])
async def list_blend_backups(room_id: str, request: Request
                             ) -> List[BlendBackupOut]:
    """The snapshots YOU kept in this room, newest first.

    Only your own. Being an editor of the room is what let you archive; it does
    not make somebody else's working file yours to read — a `.blend` in progress
    is not documentation of the study, and the register is per-author for the same
    reason a room's member list is not public.
    """
    who, dev_mode = await _backup_door(room_id, request)
    return [BlendBackupOut(**{k: v for k, v in record.items()
                              if k != "room_id"}, created=False)
            for record in BACKUPS.mine(room_id, orcid=who,
                                       all_authors=dev_mode)]


@v1.get("/rooms/{room_id}/blend-backup/{sha256}", summary="One Blender snapshot back, byte for byte",
        responses={200: {"description": "the exact bytes of the snapshot", "content": {"application/x-blender": {}}}}, tags=["assets"])
async def restore_blend(room_id: str, sha256: str, request: Request) -> Response:
    """The exact bytes back. Verify them: the name IS the digest.

    404 for a snapshot that is not yours, deliberately — "you did not keep this"
    and "nobody kept this" are the same answer to the person asking, and telling
    a caller which digests exist would turn a register they may not read into one
    they can probe.
    """
    who, dev_mode = await _backup_door(room_id, request)
    data = BACKUPS.fetch(room_id, sha256, orcid=who, all_authors=dev_mode)
    if data is None:
        raise HTTPException(status_code=404,
                            detail=f"no snapshot {sha256} kept by you in this room")
    return Response(content=data, media_type=BLEND_MEDIA_TYPE,
                    headers={"ETag": f'"{str(sha256).lower()}"',
                             "X-EM-Opaque-Backup": "true"})


async def _package_door(room_id: str, request: Request) -> None:
    """Reading a scene package needs a role in the room — ANY role: a package is
    kept for the others (B1, E.D. 3 Oct 2026). Keeping one is the backup door's
    rule: editor or above."""
    _acl, _room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403,
                            detail="the scene packages of this room are for "
                                   "the people working in it")


@v1.get("/rooms/{room_id}/blend-packages", summary="The Blender scene packages of a room, newest first", response_model=List[BlendBackupOut],
        tags=["assets"])
async def list_blend_packages(room_id: str, request: Request
                              ) -> List[BlendBackupOut]:
    """The scene packages kept in this room, by anybody, newest first: the
    starting point for a computer that has no cache of the scene yet."""
    await _package_door(room_id, request)
    return [BlendBackupOut(**{k: v for k, v in record.items()
                              if k != "room_id"}, created=False)
            for record in BACKUPS.packages(room_id)]


@v1.get("/rooms/{room_id}/blend-package/{sha256}", summary="One Blender scene package, byte for byte",
        responses={200: {"description": "the exact bytes of the package"}}, tags=["assets"])
async def fetch_blend_package(room_id: str, sha256: str, request: Request
                              ) -> Response:
    """The exact bytes of a scene package of this room. Verify them: the name IS
    the digest."""
    await _package_door(room_id, request)
    data = BACKUPS.fetch_package(room_id, sha256)
    if data is None:
        raise HTTPException(status_code=404,
                            detail=f"no scene package {sha256} in this room")
    return Response(content=data, media_type=BLEND_MEDIA_TYPE,
                    headers={"ETag": f'"{str(sha256).lower()}"',
                             "X-EM-Opaque-Backup": "true"})


# ── the gates asked thousands of times: one memory per QUESTION (MICRO-DTC2) ──
#
# `GET /v1/me/files` asks the three gates of `GET …/asset/{ref}` for every file
# on the node — 10 000 of them on the test node of point 8. Each gate re-reads
# the same things every time: the rooms holding a digest (a walk of every room
# per file), the caller's role in each room, the resident register. The RULE
# is not changed by remembering those facts for the length of one question;
# what would change it is remembering them ACROSS questions, which nobody does:
# the memory is a `ContextVar` set by the listing and gone when it returns.
#
# `as_someone` answers «could THIS person read it?» (`…/files/{sha}/readers`):
# the identity the gates read is theirs, and their role is READ, never claimed.

import contextvars as _contextvars

_GATE_MEMO: "_contextvars.ContextVar[Optional[_GateMemo]]" = _contextvars.ContextVar(
    "stratigraph_gate_memo", default=None)


class _GateMemo:
    def __init__(self, *, person: Optional[str] = None, as_someone: bool = False) -> None:
        self.person = person
        self.as_someone = as_someone
        self.roles: Dict[Any, Any] = {}
        self.door_roles: Dict[str, Any] = {}
        self.found: Dict[str, Any] = {}
        self.entries: Dict[str, Optional[Dict[str, Dict[str, Any]]]] = {}
        self.candidates: List[str] = []
        self._order: Dict[str, int] = {}
        self._by_digest: Dict[str, List[str]] = {}
        self._always: List[str] = []
        self._corpus: Any = None
        self.ready = False

    def knows(self, room_id: Optional[str]) -> bool:
        return self.ready and room_id in self.found

    def room(self, room_id: str):
        found = self.found.get(room_id)
        if isinstance(found, BaseException):
            raise found
        return found

    def holding(self, digest: str) -> List[str]:
        wanted = _digest_of(digest)
        rooms_ = list(self._by_digest.get(wanted, [])) + self._always
        return sorted(dict.fromkeys(rooms_), key=lambda r: self._order.get(r, 0))

    def corpus_rights(self, digest: str) -> Optional[Dict[str, Any]]:
        if isinstance(self._corpus, BaseException):
            raise self._corpus
        return _fresh_verdict((self._corpus or {}).get(_digest_of(digest)))

    def unread_rooms(self) -> List[str]:
        return sorted(r for r, f in self.found.items() if isinstance(f, BaseException))


async def _gate_memo_prepare(memo: _GateMemo) -> _GateMemo:
    """Read, once, what the gates will ask again and again: every room this
    instance holds (the same list `_rooms_holding` walks), its index entry, and
    the register's statements. Off the event loop where it walks documents."""
    from .digest_index import _scan

    registry = rooms()
    live = registry.rooms()
    store = snapshot_store()
    try:
        stored = [r for r in (store.rooms() if hasattr(store, "rooms") else [])
                  if r not in live]
    except Exception:  # noqa: BLE001 — as `_rooms_holding`
        stored = []
    memo.candidates = list(live) + stored
    memo._order = {r: i for i, r in enumerate(memo.candidates)}
    for room_id in memo.candidates:
        try:
            memo.found[room_id] = await registry.find(room_id)
        except Exception as exc:  # noqa: BLE001 — kept, and raised where asked
            memo.found[room_id] = exc

    def walk():
        entries: Dict[str, Any] = {}
        for room_id, room in memo.found.items():
            if room is None or isinstance(room, BaseException):
                entries[room_id] = None
                continue
            entries[room_id] = DIGEST_INDEX._entry(room_id, room)
        try:
            corpus: Any = _scan(RESIDENT.read())
        except Exception as exc:  # noqa: BLE001 — fail-closed where asked
            corpus = exc
        return entries, corpus

    entries, memo._corpus = await asyncio.to_thread(walk)
    memo.entries = entries
    for room_id in memo.candidates:
        found = memo.found.get(room_id)
        if found is None:
            continue                        # no room: it says nothing
        entry = entries.get(room_id)
        if isinstance(found, BaseException) or entry is None:
            memo._always.append(room_id)    # unread: asked, and it answers 503
            continue
        for digest in entry:
            memo._by_digest.setdefault(digest, []).append(room_id)
    memo.ready = True
    return memo


async def _file_verdict(door: Optional[str], ref: str, request: Request
                        ) -> Dict[str, Any]:
    """The three gates of `GET …/asset/{ref}`, in the same order, turned from a
    refusal into an answer: `open`, `embargo` (refused by an embargo, step one
    or two), `refused` (the room's default, D-C) or `unread` (a 503: a document
    or a register that will not read — in doubt, refused). No rule of its own."""
    citing: Dict[str, Dict[str, Any]] = {}
    try:
        rights = await _rights_seen_anywhere(door, ref, request, citing=citing)
        rights = await _corpus_gate(ref, request, door=door, room_rights=rights)
    except HTTPException as exc:
        return {"verdict": "embargo" if exc.status_code == 403 else "unread",
                "rights": None, "citing": citing}
    try:
        await _participants_gate(door, ref, request, rights=rights, citing=citing)
    except HTTPException as exc:
        return {"verdict": "refused" if exc.status_code == 403 else "unread",
                "rights": rights, "citing": citing}
    return {"verdict": "open", "rights": rights, "citing": citing}


async def _room_to_read(room_id: str):
    """The room a READ names — or 404, with nothing opened and nothing kept.

    A HEAD, a GET, a manifest, a «where does this file live» are questions; the
    answer to a question about a room that was never created is «there is no
    such room», not an empty working copy built on the way and kept until the
    process ends (measured 15 Oct 2026, see `RoomRegistry.find`). Rooms are
    born by `POST /v1/rooms`, or by a session that writes."""
    try:
        room = await rooms().find(room_id)
    except RoomUnreadable:
        raise                  # said by its handler (MICRO-DTC8, point 3)
    except Exception as exc:  # noqa: BLE001 — fail-closed, as `_asset_rights`
        raise HTTPException(
            status_code=503,
            detail=f"cannot tell whether the room {room_id!r} exists right now: "
                   f"its store will not read ({type(exc).__name__})") from None
    if room is None:
        raise HTTPException(status_code=404, detail=f"no room {room_id!r} here")
    return room


async def _asset_rights(room_id: str, ref: str) -> Optional[Dict[str, Any]]:
    """What this room's graph says about these bytes, or None for "nothing".

    **FAIL-CLOSED.** There are three outcomes and only two of them are answers:

    * *(i)* the graph was read and says nothing about this digest → `None`, and
      the caller serves the bytes. No regression: an asset with no DTC behaves
      exactly as it always has;
    * *(ii)* the graph was read and states an embargo → the rights, and the
      caller applies the gate;
    * *(iii)* **the graph could not be read at all** → this raises, and the
      caller answers 503. It used to return `None` here, which meant "nothing
      said", which meant *serve* — so a room whose document was corrupt, or a
      store that was briefly unreachable, published every embargoed file in it.

    (iii) is the whole point of this function existing separately: whether an
    asset is embargoed is **unknowable without the graph**, so "I cannot read
    the graph" must not be allowed to answer the question. The failure of a
    store is a reason to say *not now*, never a reason to say *yes*.

    A room nobody has ever written is case (i), not (iii): it has no document
    in which an embargo could be hiding. It is answered WITHOUT opening it
    (`find`): measured on 15 Oct 2026, the working copy a HEAD built here for a
    room not created yet stayed in memory, hid the sections `POST /v1/rooms`
    then wrote, and was saved over them at shutdown. The routes that NAME such
    a room answer 404 before getting here (`_room_to_read`).
    """
    memo = _GATE_MEMO.get()
    if memo is not None and memo.knows(room_id):
        # A LIST asking thousands of times (MICRO-DTC2): the same room, the same
        # index entry, read once for the whole question — same rule, same facts
        room = memo.room(room_id)          # re-raises what the store raised
        if room is None:
            return None
        entry = memo.entries.get(room_id)
        if entry is not None:
            return _fresh_verdict(entry.get(_digest_of(ref)))
        return em.asset_rights(room.document, ref)
    room = await rooms().find(room_id)     # may raise: the store is not here
    if room is None:
        return None
    known, rights = await DIGEST_INDEX.rights_async(room_id, room, _digest_of(ref))
    if known:
        # …from the index, which is rebuilt the moment the room's document
        # changes (`Room.revision`) rather than on a timer. What is cached is
        # what the GRAPH SAYS; whether the embargo is running is computed from
        # today's date every time it is asked, below.
        return _fresh_verdict(rights)
    return em.asset_rights(room.document, ref)


def _fresh_verdict(rights: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Re-decide `embargo_active` NOW, on cached facts.

    The date is the one part of the answer that changes without anybody writing
    anything: an embargo that ends tomorrow is over tomorrow, and an index that
    stored the verdict would go on refusing the file until somebody edited the
    graph. So the FACTS are cached and the VERDICT is not.
    """
    if not rights:
        return rights
    try:
        from s3dgraphy.study import embargo_active
    except ImportError:  # pragma: no cover — the library is a hard dep
        return rights
    return {**rights, "embargo_active": embargo_active(rights.get("embargo"))}


async def _rights_seen_anywhere(room_id: str, ref: str, request: Request,
                                citing: Optional[Dict[str, Dict[str, Any]]] = None
                                ) -> Optional[Dict[str, Any]]:
    """The rights to REPORT, having refused if any room forbids this caller.

    Asks the named room first — it is the one the caller meant, and its answer
    is the one whose licence belongs in the headers. Then, only if nothing has
    refused yet, the other rooms this instance holds, because a digest is
    content and the same picture can be cited in several studies; an embargo
    stated in one of them is stated about these bytes.

    Raises 403 (embargoed, and this caller is not editor+ **there** — the role
    is resolved in the room that made the statement, which is the room that can
    grant it) or 503 (a document that will not read: see `_asset_rights`).

    The declared cost: on a big instance this reads every room's document. It is
    bounded by the rooms one instance owns, and a deployment that minds can pass
    the room explicitly. Correct-and-slow beats fast-and-bypassable.

    `citing`, when given, is filled with `{room: rights}` for the rooms whose
    graph DOES mention the digest — the walk already reads them, and the D-C
    gate needs exactly that («whose participants may read these bytes», «did
    any of them publish it») — so it is collected here rather than walked twice.
    """
    # MICRO-RIP2 · A FILE A REPAIR KEPT CLOSED stays closed, for everybody,
    # until a person decides: the repair lost what said who may read it.
    if _repair_book().is_held(_digest_of(ref)):
        raise _repairing()
    first: Optional[Dict[str, Any]] = None
    checked: List[str] = []
    # `room_id` None (MICRO-DTC2, «my files»): no door was named — every room
    # holding the digest is asked, as always, and none of them is «first»
    for candidate in ([room_id] if room_id else []) + [
            r for r in await _rooms_holding(_digest_of(ref)) if r != room_id]:
        try:
            rights = await _asset_rights(candidate, ref)
        except Exception as exc:  # noqa: BLE001 — case (iii), fail-closed
            # THE GATE DOES NOT CHANGE (MICRO-DTC6): still 503, still no bytes.
            # What changes is who learns it: the operator, at once, with the
            # room's name (`room_faults`); the person asking, a sentence they
            # can act on — without the name of a room that may not be theirs.
            _room_faults().failed(candidate, exc, origin="document")
            raise _repairing() from None
        _room_faults().read(candidate)
        # MICRO-DTC8 · reading this room may have just found that what said
        # who may read this file does not read: closed, from this request on
        if _repair_book().is_held(_digest_of(ref)):
            raise _repairing()
        checked.append(candidate)
        if citing is not None and rights is not None:
            citing[candidate] = rights
        if candidate == room_id:
            first = rights
        if not rights or not rights.get("embargo_active"):
            continue
        role = await _role_in_room(candidate, request)
        if role is not None and role.can_write:
            continue
        raise HTTPException(
            status_code=403,
            detail=f"this asset is under embargo until {rights.get('embargo')} "
                   f"— until then it is readable by the people working on the "
                   f"study (editor and above)")
    return first


#: What somebody asking for a file hears while a room of this node does not
#: read (MICRO-DTC6): understandable, true (the bytes ARE here — the 404 comes
#: before), and without the name of the broken room.
#: In the two languages the node's people read, in one `detail`: the desks show
#: `detail` as it comes.
REPAIRING = ("This node is repairing its data: the file is here, try again later. "
             "(Part of the documentation that says who may read it will not read "
             "right now, and a file is not served until it can be checked.) — "
             "Questo nodo sta riparando i suoi dati: il file c'è, riprova più tardi.")


def _repairing() -> HTTPException:
    return HTTPException(status_code=503, detail=REPAIRING,
                         headers={"Retry-After": "300",
                                  "X-EM-Repairing": "true"})


async def _corpus_gate(ref: str, request: Request, *, door: Optional[str],
                       room_rights: Optional[Dict[str, Any]]
                       ) -> Optional[Dict[str, Any]]:
    """Apply — and report — what the RESIDENT CORPUS says about these bytes.

    The register is per-instance and content-addressed, so it speaks about the
    file rather than about a room: whichever door the caller came through, a
    licence declared in the documentation is the licence of these bytes, and an
    embargo declared there is an embargo on them.

    **FAIL-CLOSED, like the room walk**: a corpus store that will not read raises
    503. "I cannot read the documentation" must not be allowed to answer "yes" —
    that was the bug `_asset_rights` was rewritten to remove, and a second reader
    with the opposite reflex would put it back.

    **Who overrides an embargo**: editor and above **in the room the request came
    through** — the door is the room the caller is working in, and it is the room
    that can grant them the role. When no room is named (a IIIF request with no
    `?room=`) the rooms citing the digest are asked instead; when nothing cites it
    at all, an embargoed file is refused to everybody until the date passes,
    because there is no room in which anybody could be its editor. (Dev mode has
    no identities and lets everything through, as everywhere else.)

    Returns the rights to REPORT: the room's statement where it made one, filled
    in from the corpus where it did not, and the **more restrictive** embargo of
    the two — the same compounding rule the two embargo levels already follow.
    """
    try:
        memo = _GATE_MEMO.get()
        corpus_rights = (memo.corpus_rights(_digest_of(ref)) if memo is not None
                         and memo.ready else RESIDENT.rights_for(_digest_of(ref)))
    except Exception as exc:  # noqa: BLE001 — fail-closed, exactly like a room
        raise HTTPException(
            status_code=503,
            detail=f"cannot verify this asset's rights right now: the resident "
                   f"documentation will not read ({type(exc).__name__}). The bytes "
                   f"are not served until it does — an embargo that cannot be read "
                   f"is not an embargo that can be ignored.") from None
    if not corpus_rights:
        return room_rights

    if corpus_rights.get("embargo_active"):
        allowed = False
        if not authenticator.settings.enforcing:
            allowed = True                     # dev mode has no identities
        else:
            # WHOSE FILE IT IS, first: the people named as its authors are the
            # ones the embargo is protecting, not the ones it is protecting the
            # file from. Refusing them their own photograph while it is under
            # study would be the gate working against the person it works for.
            me = _identity_of(request)
            authors = {str(a.get("orcid") or "").strip()
                       for a in corpus_rights.get("authors") or []}
            if me and me in authors:
                allowed = True
            # …then a room where the caller may WRITE — resolved WITHOUT the
            # owner bootstrap.
            #
            # Measured: naming a room nobody had ever created got 200, because a
            # room with no owner makes the first authenticated arrival its OWNER
            # (`ws.authorize`) — so a viewer walked around a corpus embargo by
            # inventing a room name in the URL. Same shape as the room-shopping
            # hole `_rights_seen_anywhere` exists for, one level up. Reading the
            # grants without claiming any is the precise fix: an invented room has
            # no ACL and its empty document names no owner, so it grants nothing,
            # while a real editor of a room that was never saved still gets in.
            candidates = ([door] if door else []) \
                + [r for r in await _rooms_holding(_digest_of(ref)) if r != door]
            for candidate in [c for c in candidates if c and not allowed]:
                role = await _role_without_bootstrap(candidate, me, request)
                if role is not None and role.can_write:
                    allowed = True
                    break
        if not allowed:
            raise HTTPException(
                status_code=403,
                detail=f"this asset is under embargo until "
                       f"{corpus_rights.get('embargo')} — until then it is "
                       f"readable by the people working on the study (editor and "
                       f"above)")
    return _combine_rights(room_rights, corpus_rights)


async def _participants_gate(room_id: str, ref: str, request: Request, *,
                             rights: Optional[Dict[str, Any]],
                             citing: Dict[str, Dict[str, Any]]) -> None:
    """D-C · bytes nobody has published are for the people of their room.

    Decided by E.D. on 3 October 2026, measured the same day on the dev node: an
    asset uploaded to a room with no rights on its resource node was served to
    ANY authenticated caller holding its digest — `viewer`, member of nothing,
    got 200. A digest is not a secret (it travels in manifests and documents),
    so that was publication by default. The default is now the room:

    * **a licence said anywhere** — on the resource, through its DTC chain, or
      in the resident corpus — publishes the bytes: served to whoever has a
      token, as before. The licence is the act of publishing; the embargo, if
      any, has already been judged above;
    * otherwise the caller must be a **participant** (viewer and above) of a
      room that holds these bytes: one whose graph cites the digest, or one the
      bytes were uploaded through (`asset_homes`). A PUBLIC study's room grants
      `viewer` to everybody, so its files stay public — `access.role_of`'s rule,
      not a second one here;
    * **whoever uploaded them** may read them back, and so may their declared
      authors — the gate protects the bytes for those people, not from them;
    * bytes with NO known home at all (uploaded before the register existed, and
      cited by no graph) fall back to the room the request came through: the
      only home anybody can name. Its participants pass; nobody else.

    Roles are resolved WITHOUT the owner bootstrap (`_role_without_bootstrap`):
    a room name typed into the URL must not become a role on the way to a file —
    the same hole `_corpus_gate` closed one level up.

    Dev mode has no identities and passes, as everywhere else. Anonymous callers
    never reach here: the `/v1` router refuses them with 401 first.
    """
    if not authenticator.settings.enforcing:
        return
    def _published(said: Optional[Dict[str, Any]]) -> bool:
        return bool(said and said.get("license")
                    and not said.get("license_is_default"))

    # the door's statement (with the corpus folded in), or ANY citing room's:
    # a licence is about the bytes, so it publishes them whichever room the
    # caller came through — the same reasoning that makes an embargo compound
    if _published(rights) or any(_published(r) for r in citing.values()):
        return
    me = _identity_of(request)
    if me:
        authors = {str(a.get("orcid") or "").strip()
                   for a in (rights or {}).get("authors") or []}
        if me in authors:
            return
    from . import asset_homes
    try:
        homes = asset_homes.ASSET_HOMES.homes(_digest_of(ref))
        home = asset_homes.ASSET_HOMES.home(_digest_of(ref))
    except Exception:  # noqa: BLE001 — a record that will not read: no home known
        homes, home = {}, None
    if me and any(me in (who or []) for who in homes.values()):
        return
    # F1 · ONE home: when the record names it, its participants and nobody
    # else's — a graph in another room that cites these bytes holds a reference
    # to them, not a key. Without a recorded home (bytes from before the rule),
    # the old reading: the citing rooms and the rooms they came in through.
    rooms_of_the_bytes = ([home] if home else
                          list(dict.fromkeys(list(citing) + list(homes))))
    if not rooms_of_the_bytes and room_id:
        rooms_of_the_bytes = [room_id]       # no home known: the door is the home
    # (no door named — «my files», MICRO-DTC2 — and no home known: nobody's
    # room to be a participant of; only a licence, an author or the depositor)
    for candidate in rooms_of_the_bytes:
        try:
            role = await _role_without_bootstrap(candidate, me, request)
        except Exception:  # noqa: BLE001 — a room that will not read grants nothing
            role = None
        if role is not None:
            return
    raise HTTPException(
        status_code=403,
        detail=("these bytes have no licence declared, so they are visible only "
                "to the participants of the room that holds them "
                f"({', '.join(rooms_of_the_bytes)}). Ask its owner to add you, "
                "or declare a licence on the resource to publish them."))


def _combine_rights(room: Optional[Dict[str, Any]],
                    corpus: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Two statements about one file, reported as one answer.

    The room is the more specific speaker (it is the study the caller opened), so
    what it SAID wins; what it left unsaid the corpus fills in — which is the
    whole point, because "nothing said" is exactly what the file corpus used to
    leave behind. The **embargo compounds**: the later date wins, because a file
    freed in one place and embargoed in another is embargoed.
    """
    if not corpus:
        return room
    if not room:
        return corpus
    out = dict(room)
    if not out.get("license"):
        for key in ("license", "license_effective", "license_is_default"):
            if corpus.get(key) not in (None, ""):
                out[key] = corpus[key]
    if not out.get("authors") and corpus.get("authors"):
        out["authors"] = corpus["authors"]
    mine, theirs = str(out.get("embargo") or ""), str(corpus.get("embargo") or "")
    if theirs and theirs > mine:      # ISO dates compare as strings
        out["embargo"] = corpus["embargo"]
        out["embargo_active"] = corpus.get("embargo_active")
    if not out.get("via") and corpus.get("via"):
        out["via"] = corpus["via"]
    return out


def _digest_of(ref: str) -> str:
    return str(ref).rsplit(":", 1)[-1].lower()


async def _role_in_room(room_id: str, request: Request):
    """The caller's role here, from an OPTIONAL token.

    Optional because an asset URL is fetched by things that cannot log in, and
    because a public study's assets are public. No token is not an error at this
    point — it simply resolves to whatever a stranger gets, which the embargo
    rule then judges.
    """
    memo = _GATE_MEMO.get()
    if memo is not None:
        if memo.as_someone:
            # somebody else's role, READ and never claimed: the owner bootstrap
            # is for a person opening a room, not for a question about them
            return await _role_without_bootstrap(room_id, memo.person, request)
        if room_id not in memo.door_roles:
            memo.door_roles[room_id] = await _role_in_room_now(room_id, request)
        return memo.door_roles[room_id]
    return await _role_in_room_now(room_id, request)


async def _role_in_room_now(room_id: str, request: Request):
    header = request.headers.get("authorization") or ""
    token = request.query_params.get("token")
    claims: Dict[str, Any] = {}
    if not authenticator.settings.enforcing:
        claims = {"em_dev_mode": True}
    elif header.lower().startswith("bearer ") or token:
        try:
            claims = (authenticator.require_token(request)
                      if header.lower().startswith("bearer ")
                      else authenticator.verify(str(token).strip()))
        except Exception:  # noqa: BLE001 — a bad token is simply not an identity
            claims = {}
    orcid = None if claims.get("em_dev_mode") else identity_of(claims)
    room = await rooms().find(room_id)
    if room is None:                    # no room, no role — and none opened
        return None
    return authorize(room, orcid, dev_mode=bool(claims.get("em_dev_mode")))


# ── the RESIDENT DTC corpus (the documentation this instance can enforce from) ─
#
# The hole it closes was measured on 17 Aug: an asset whose licence lived in a
# per-project corpus FILE was served with `x-em-license: null`, because the
# enforcement reads the rights out of a document StratiGraph Server holds and a file on a
# laptop is not one. Give the corpus a residence and the rights bite (see
# `app/corpus.py` for why it is one per instance and not one per room).
#
# Transport only, per rule 1: the three acts are `s3dgraphy`'s
# (`bucket_acquisition` / `declare_derivation` / `enrich_asset_dtc`) — the same
# protocol EMStudio and EMtools perform — and the merge is the container's.


class CorpusOut(BaseModel):
    """The corpus, or the slice of it that was asked for."""

    #: the em.json graph section, marked `em_collection: DTCCorpus`
    graph: Dict[str, Any] = Field(default_factory=dict)
    #: sha256 over the canonical JSON of the WHOLE corpus. The version is what
    #: the corpus says, not how many times somebody saved — so a client can tell
    #: "nothing changed" without diffing, and a slice still reports the version
    #: of the register it came out of.
    version: str = ""
    nodes: int = 0
    edges: int = 0
    #: True when `sha256=` narrowed the answer — a client that asked for four
    #: digests and got four nodes should not have to guess whether that is the
    #: whole register.
    sliced: bool = False
    #: where the documentation lives, in the words `/v1/health` uses
    store: str = ""


class CorpusAct(BaseModel):
    """One documentation act to append. `act` picks which, the rest is its body.

    Deliberately ONE endpoint with a named act rather than three routes: the
    three are the same kind of statement about the same register, they are all
    idempotent, and a client that performs two of them in a row should not have
    to learn two shapes.
    """

    act: str = Field(description="resource | acquisition | derivation | attribution | description")
    #: acquisition: the files (ids **or** digests) and how the lot is described
    resources: Optional[List[str]] = None
    acquisition_id: Optional[str] = None
    name: Optional[str] = None
    dtc_kind: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None
    #: derivation: what came out, and what went in (an acquisition counts as one)
    output: Optional[str] = None
    inputs: Optional[List[str]] = None
    tool: Optional[str] = None
    process_id: Optional[str] = None
    #: resource: a file the register should know about — `checksum` is the door,
    #: and for a RESIDENT one StratiGraph Server checks its own store before believing it
    media_type: Optional[str] = None
    residency: Optional[str] = None
    url: Optional[str] = None
    url_type: Optional[str] = None
    scope: Optional[str] = None
    size: Optional[int] = None
    #: resource: the stamp bound to this object (D5), `sha256:<hex>`
    dtc_stamp: Optional[str] = None
    #: attribution: whose file this is and what may be done with it
    checksum: Optional[str] = None
    author: Optional[str] = None
    author_name: Optional[str] = None
    license: Optional[str] = None
    embargo: Optional[str] = None
    reason: Optional[str] = None
    at: Optional[str] = None
    #: description (25 Dec 2026): the words a file is searched by — `name` is
    #: its title, this its description. One entry per digest, on the resource.
    description: Optional[str] = None


class CorpusAppendOut(BaseModel):
    act: str
    #: whatever the library reported — ids, counts, the missing references it
    #: refused to invent, its warnings. Passed through verbatim: this is a thin
    #: adapter, and summarising a report is how a caller stops being able to see
    #: that three of its four files were not there.
    report: Dict[str, Any] = Field(default_factory=dict)
    version: str = ""
    #: who signed the act — the TOKEN's identity, never a field in the body
    by: Optional[str] = None


@v1.get("/corpus", summary="The node's documentation corpus: the slice a study needs", response_model=CorpusOut, tags=["corpus"], responses={
    403: {"description": "the WHOLE register is a curation read; ask for a slice"},
})
def get_corpus(
    request: Request,
    sha256: Optional[List[str]] = Query(
        default=None,
        description="one or more digests: the answer is the part of the corpus "
                    "that speaks about those files (repeat the parameter, or "
                    "pass a comma-separated list). WITHOUT this the whole "
                    "register is asked for, which is a curation read"),
) -> CorpusOut:
    """The instance's documentation — the slice a study needs, or (for a curator)
    the whole thing.

    A study cites a handful of assets out of a register that may hold thousands,
    so the slice is not an optimisation: sending the whole corpus to draw four
    nodes is what would make the resident corpus unusable for the client it
    exists for. The slice keeps the chain around those files (the acquisition
    that brought them in, the transformation that made them, their rights) —
    reached by walking the DTC edges, because an acquisition without its licence
    node would answer the rights question wrongly.

    **The slice is open to any authenticated caller; the WHOLE register is not.**
    A digest is a citation — asking about a file you hold is the register's
    purpose. The lot is something else: the provenance of every study on this
    instance, which is a curation read (`app/corpus.py` says who, and why the
    default is off). The refusal names the remedy rather than returning an empty
    answer, because "you got nothing" and "there is nothing" must not look alike.
    """
    digests: List[str] = []
    for raw in sha256 or []:
        digests.extend(part.strip() for part in str(raw).split(",") if part.strip())
    if not digests:
        principal = authenticator.require_token(request)
        dev_mode = bool(principal.get("em_dev_mode"))
        who = None if dev_mode else identity_of(principal)
        if not may_read_whole(who, dev_mode=dev_mode):
            raise HTTPException(status_code=403, detail=whole_read_refusal())
    section = RESIDENT.read_slice(digests or None)
    whole = RESIDENT.read()
    return CorpusOut(
        graph=section, version=canonical_digest(whole),
        nodes=len(section.get("nodes") or []),
        edges=len(section.get("edges") or []),
        sliced=bool(digests), store=corpus_describe(CORPUS_STORE))


class NeighbourhoodOut(BaseModel):
    """The DTC neighbourhood of one asset — its story, not the register."""

    #: the digest that was asked about, echoed so an answer is self-describing
    sha256: str
    #: the node the walk started from, or None when the corpus never heard of
    #: these bytes. Not an empty neighbourhood: «I do not know this file» and
    #: «this file has no story» are different answers.
    start: Optional[str] = None
    #: the ceiling that was in force, and whether it bit
    hops: int = 0
    truncated: bool = False
    #: which nodes were left unexpanded when it did — said, because a walk that
    #: stopped and did not say so is a walk whose answer looks complete
    frontier: List[str] = Field(default_factory=list)
    #: one card per node reached, each with its `context`: the author, the
    #: licence, the embargo that hang off THAT node
    nodes: List[Dict[str, Any]] = Field(default_factory=list)
    #: the chain edges inside the neighbourhood
    edges: List[Dict[str, Any]] = Field(default_factory=list)
    #: the corpus version this answer came out of, as the slice already reports
    version: str = ""


@v1.get("/corpus/neighbourhood", summary="What made a file, and what it went on to make", response_model=NeighbourhoodOut, tags=["corpus"])
def corpus_neighbourhood(
    request: Request,
    sha256: str = Query(description="the asset's digest — what a store browser "
                                    "has in its hand"),
    hops: int = Query(default=0, ge=0, le=20,
                      description="how far along the chain to walk; 0 means the "
                                  "library's own default, which is a safety net "
                                  "rather than a filter"),
) -> NeighbourhoodOut:
    """What made this file, what it went on to make, and through which events.

    **The browser gets the neighbourhood, never the register.** That is the same
    rule `GET /v1/corpus` already enforces — a whole read is curation, a slice by
    digest is an ordinary gesture — and here it is not even a rule to enforce:
    the answer is bounded by construction. The walk follows only the three DTC
    chain edges (`dtc_had_input`, `dtc_had_output`, `dtc_derived_from`), and
    anything reached by a `has_*` is an ATTRIBUTE of the node it hangs off rather
    than a place to continue from.

    Which is why there is no list of node types not to cross, and no ceiling on a
    node's degree: degree changes by itself as the data grows, so the same
    question would answer differently in March and in July. A new kind of context
    — a site, a campaign, a funding body — is non-traversable **by
    construction**, because it is not one of the three edges. Nothing to update.

    The traversal itself is s3Dgraphy's (`s3dgraphy.dtc.neighbourhood`): the
    vocabulary and the walk belong to the library, where EMStudio and EMtools
    reach them too. This route reads the corpus once per version (see
    `ResidentCorpus.graph`) and hands the graph over.
    """
    from s3dgraphy.dtc import neighbourhood_of_digest
    from s3dgraphy.dtc.neighbourhood import DEFAULT_HOPS

    authenticator.require_token(request)      # a digest is a citation; a name is not
    digest = str(sha256 or "").strip()
    if not digest:
        raise HTTPException(status_code=400,
                            detail="ask about a digest: sha256=<the asset's hash>")
    graph, version = RESIDENT.graph()
    answer = neighbourhood_of_digest(graph, digest,
                                     hops=hops or DEFAULT_HOPS)
    return NeighbourhoodOut(sha256=digest, version=version, **answer)


@v1.post("/corpus/append", summary="One documentation act on the node's corpus", response_model=CorpusAppendOut, tags=["corpus"])
async def append_corpus(request: Request,
                        act: CorpusAct = Body(...)) -> CorpusAppendOut:
    """Perform one documentation act on the resident corpus.

    **Who may**: any authenticated caller (the router's dependency). The corpus
    is the register of what this instance's rooms are made of, and a person who
    can log in and upload bytes can say where they came from — while the
    ATTRIBUTOR is taken from the token, so nobody signs a statement in somebody
    else's name. A finer rule (a role over the register) is a decision about
    curation, not a line of code, and it is not invented here.

    **…except `description`** (E.D., 25 Dec 2026), which changes the words
    every room reads for one file: editor or above in the file's HOME room,
    whoever brought the bytes in, or one of its declared authors — the gates
    that already exist (`asset_homes`, the register's authors,
    `_role_without_bootstrap`), and nobody else. The text before is kept,
    with who changed it and when.

    Idempotent, like the acts themselves: the same acquisition twice is one lot,
    and a client that retries after a timeout does not double anything.
    """
    from starlette.concurrency import run_in_threadpool

    who = _caller(request)
    if str(act.act).strip().lower() == "description":
        await _may_describe(str(act.checksum or ""), who, request)
    # A RESIDENT file is one this instance HOLDS. Checking it here is what makes
    # the register a description of the store rather than of somebody's intention:
    # a digest nobody uploaded would sit in the corpus carrying a licence for
    # bytes that are not there, and the asset gate would look it up for ever.
    if str(act.act).strip().lower() == "resource":
        residency = (act.residency or "resident").strip().lower()
        ref = str(act.checksum or "")
        if residency == "resident":
            if not asset_ref_valid(ref):
                raise HTTPException(
                    status_code=400,
                    detail=f"not an asset reference: {ref!r} (expected "
                           f"'sha256:<hex>')")
            if ASSET_STORE.head(ref) is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"no asset {ref} in this instance's store: register a "
                           f"file after uploading it (or declare it "
                           f"`residency: reference` if the bytes live elsewhere)")
    payload = act.model_dump(exclude_none=True)
    payload.pop("only_if_empty", None)       # the server's flag, never a caller's
    try:
        report, version = await run_in_threadpool(
            RESIDENT.append, act.act, payload, author=who)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except LookupError as exc:
        # the library's way of saying "that file is not in here"
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if str(act.act).strip().lower() == "description" and (report or {}).get("changed"):
        from . import objects as objects_module
        objects_module._note_words(str(act.checksum), report, who, via="act")
    return CorpusAppendOut(act=act.act, report=report, version=version, by=who)


async def _may_describe(ref: str, who: Optional[str], request: Request) -> None:
    """Who may change a file's words: editor+ in its home room, whoever brought
    it, one of its authors. Dev mode has no identities and passes, as
    everywhere. In doubt, no."""
    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {ref!r} "
                                   f"(expected 'sha256:<hex>')")
    if not authenticator.settings.enforcing:
        return
    me = _identity_of(request)
    if not me:
        raise HTTPException(status_code=403,
                            detail="changing a file's words takes an identity")
    from . import asset_homes
    try:
        homes = asset_homes.ASSET_HOMES.homes(_digest_of(ref))
        home = asset_homes.ASSET_HOMES.home(_digest_of(ref))
    except Exception:  # noqa: BLE001 — a record that will not read grants nothing
        homes, home = {}, None
    if any(me in (people or []) for people in homes.values()):
        return
    try:
        rights = RESIDENT.rights_for(_digest_of(ref)) or {}
    except Exception:  # noqa: BLE001 — unread register: no author known
        rights = {}
    if me in {str(a.get("orcid") or "").strip() for a in rights.get("authors") or []}:
        return
    if home:
        try:
            role = await _role_without_bootstrap(home, me, request)
        except Exception:  # noqa: BLE001 — a room that will not read grants nothing
            role = None
        if role is not None and role.can_write:
            return
    raise HTTPException(
        status_code=403,
        detail=("a file's title and description are changed by an editor (or "
                "above) of the room it lives in"
                + (f" ({home})" if home else "")
                + ", by whoever brought it, or by one of its authors: the words "
                  "are one for every room that reads them"))


@v1.post("/corpus/merge", summary="Fold a project's file corpus into the node's corpus", response_model=CorpusAppendOut, tags=["corpus"])
def merge_corpus_endpoint(request: Request,
                          graph: Dict[str, Any] = Body(...)) -> CorpusAppendOut:
    """Fold a project's **file** corpus into the resident one — the promote path.

    Offline is not a lesser mode: a study documented on a laptop carries its DTC
    inside its own em.json, and joining a room must bring that documentation with
    it. Additive and per-UUID (`s3dgraphy.api.merge_corpus`, the container's own
    merge), so promoting twice does not duplicate and two people who photographed
    the same stone end up with one entry.

    The body is the corpus **member section** (`{graph_id, nodes, edges, data}`),
    or a container from which it is taken.
    """
    who = _caller(request)
    section = graph
    if isinstance(graph, dict) and isinstance(graph.get("graphs"), dict):
        section = next((g for g in graph["graphs"].values()
                        if isinstance(g, dict)
                        and em.is_dtc_corpus(g)), None)
        if section is None:
            raise HTTPException(
                status_code=400,
                detail="this container has no DTC corpus member: nothing to merge "
                       "(a member is a corpus by its `data.em_collection` marker, "
                       "not by being called `dtc`)")
    if not isinstance(section, dict) or "nodes" not in section:
        raise HTTPException(status_code=400,
                            detail="expected a corpus graph section with `nodes`")
    report, version = RESIDENT.merge(section, author=who)
    return CorpusAppendOut(act="merge", report=report, version=version, by=who)


# ── IIIF · the authorisation the image server does not have ───────────────────
#
# Cantaloupe reads the S3 bucket by sha256 and StratiGraph Server is NOT in the path of a pixel.
# Taking the canvas out of the manifest withholds the digest — which is real,
# because the manifest is where a digest comes from — but somebody who already
# has the hex reaches the image directly. That is the hole this closes.
#
# The shape: the proxy in front of the image server asks StratiGraph Server first
# (`forward_auth`), for every `/iiif/*` request. StratiGraph Server stays the authority —
# it is the process that can read the graph, resolve the room's ACL and apply
# exactly the rule the asset route applies. Cantaloupe keeps knowing nothing
# about rights, which is right: an image server should serve images.
#
# The alternative was a Cantaloupe DELEGATE script (Ruby, calling back here).
# Rejected for two reasons: it puts a second implementation of the rule in a
# second language inside a component whose job is not authorisation, and it is
# invisible to anybody reading the routing — the place people look when they ask
# "who can reach this". `forward_auth` is one stanza in the file that already
# decides what reaches what.

@v1_public.get("/iiif-authz", summary="May the caller of this image request have it? (asked by the image proxy)", tags=["iiif"], responses={
    200: {"description": "let it through"},
    403: {"description": "under embargo for this caller"},
    503: {"description": "the rights cannot be read right now"},
})
async def iiif_authz(request: Request, response: Response,
                     token: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    """May the caller of THIS image request have it? For a proxy to ask.

    Answers about the request the proxy is holding, which it hands over in the
    headers it copies (`X-Forwarded-Uri` / `X-Original-Uri`): the IIIF
    identifier is the bare sha256, so the digest is in the path. No body, no
    guessing — the same digest the asset route would be asked for.

    **The same rule as `get_asset`, from the same code.** While an embargo runs
    the image is for editor and above; everybody else gets 403. Two rules for
    one question would be one rule and one bug.

    Unauthenticated by design: it is a question about somebody ELSE's request,
    and the answer for a caller with no token is exactly the answer a caller
    with no token should get.
    """
    digest = _digest_from_iiif_path(
        request.headers.get("x-forwarded-uri")
        or request.headers.get("x-original-uri")
        or request.query_params.get("uri") or "")
    if not digest:
        # Nothing that looks like a digest: this is not an image request we can
        # judge (`info.json` of something else, a static asset). Letting it
        # through is correct — the gate exists for images, and refusing what it
        # cannot read would break the image server for everything else.
        response.headers["X-EM-Authz"] = "not-an-image-request"
        return {"ok": True, "reason": "no digest in the request"}

    # The SAME walk the asset route uses, and deliberately the same function:
    # two implementations of "may this person see this picture" would be one
    # rule and one bug, and the bug would be the one nobody tested.
    room_id = (request.query_params.get("room")
               or request.headers.get("x-em-room") or "").strip()
    if room_id:
        await _rights_seen_anywhere(room_id, digest, request)
        checked = 1
    else:
        rooms_to_ask = await _rooms_holding(digest)
        checked = len(rooms_to_ask)
        for candidate in rooms_to_ask:
            await _rights_seen_anywhere(candidate, digest, request)
    # …and the resident documentation, ONCE and even when no room mentions this
    # picture at all: an image published from the register is still an image the
    # register can embargo, and a gate that only looked at rooms would let it
    # through precisely when nobody had opened the study.
    await _corpus_gate(digest, request, door=room_id or None, room_rights=None)
    response.headers["X-EM-Authz"] = "ok"
    return {"ok": True, "digest": digest, "rooms_checked": checked}


def _digest_from_iiif_path(path: str) -> Optional[str]:
    """The sha256 out of a IIIF URL, or None.

    `/iiif/3/<identifier>/full/max/0/default.jpg` — and the identifier is the
    bare hex, because that is what Cantaloupe uses as the object key (measured,
    the night the `sha256%3A` form 404'd). Anything else in that position is not
    ours to judge.
    """
    import re
    import urllib.parse

    for part in urllib.parse.unquote(path).split("/"):
        candidate = part.rsplit(":", 1)[-1]
        if re.fullmatch(r"[0-9a-f]{64}", candidate.lower()):
            return candidate.lower()
    return None


def _identity_of(request: Request) -> Optional[str]:
    """The caller's ORCID from an OPTIONAL token, or None. Never an error: an
    asset URL is fetched by things that cannot log in, and a stranger is a valid
    answer to "who is this"."""
    memo = _GATE_MEMO.get()
    if memo is not None and memo.as_someone:
        return memo.person                  # «could THEY read it?» (…/readers)
    header = request.headers.get("authorization") or ""
    token = request.query_params.get("token")
    claims: Dict[str, Any] = {}
    try:
        if header.lower().startswith("bearer "):
            claims = authenticator.require_token(request)
        elif token:
            claims = authenticator.verify(str(token).strip())
    except Exception:  # noqa: BLE001 — a bad token is simply not an identity
        claims = {}
    if claims.get("em_dev_mode"):
        return None
    return identity_of(claims)


async def _role_without_bootstrap(room_id: str, orcid: Optional[str],
                                  request: Request):
    """The caller's role in a room, READING the grants and claiming none.

    `ws.authorize` also performs the owner bootstrap — the first authenticated
    arrival in an unowned room becomes its owner — which is right when somebody
    opens a room they made and wrong as an authorisation check: it turns a room
    name typed into a URL into a role. This is the read-only half: the ACL as
    stored, plus the owner the STUDY declares, and nothing written back.
    """
    from . import access

    memo = _GATE_MEMO.get()
    if memo is not None:
        key = (room_id, orcid)
        if key not in memo.roles:
            memo.roles[key] = await _role_without_bootstrap_now(room_id, orcid)
        return memo.roles[key]
    return await _role_without_bootstrap_now(room_id, orcid)


async def _role_without_bootstrap_now(room_id: str, orcid: Optional[str]):
    from . import access

    memo = _GATE_MEMO.get()
    room = (memo.room(room_id) if memo is not None and memo.knows(room_id)
            else await rooms().find(room_id))
    if room is None:                    # a name typed into a URL: nobody here
        return None
    acl = load_acl(room_id)
    if acl.owner is None:
        declared = access.owner_from_document(room.document)
        if declared:
            acl = Acl(owner=declared, members=acl.as_dict().get("members"),
                      groups=acl.as_dict().get("groups"))
    return access.role_of(acl, orcid, room.visibility, embargo=room.embargo,
                          groups_of=groups().expander())


async def _rooms_holding(digest: str) -> List[str]:
    """Which rooms might have something to say about this digest.

    A IIIF request carries no room — the identifier is the content itself — so
    the question is asked of every room this instance holds. That is honest for
    a single-instance deployment and it is stated as a limit for a sharded one:
    a room owned by another replica cannot be consulted from here, and the
    remedy is the `?room=` the proxy can be told to pass.

    Live rooms first, then whatever the store has: a room that is open is a room
    somebody is working in, and its document is the most recent.
    """
    memo = _GATE_MEMO.get()
    if memo is not None and memo.ready:
        return memo.holding(digest)
    live = rooms().rooms()
    store = snapshot_store()
    stored = []
    try:
        stored = [r for r in (store.rooms() if hasattr(store, "rooms") else [])
                  if r not in live]
    except Exception:  # pragma: no cover — a store that cannot list is not fatal
        stored = []
    candidates = list(live) + stored
    # …and the INDEX narrows it. Only the rooms that mention this digest are
    # worth reading; the rest cannot have anything to say about it. A room the
    # index has not read is kept in the list — "not read" must never pass for
    # "says nothing", which is the difference between an index and a hole.
    # Off the event loop: a stale room is rebuilt by walking its document, and
    # a walk held here used to stop the whole node (see `digest_index`).
    registry = rooms()
    return await DIGEST_INDEX.rooms_for_async(
        digest, [(room_id, registry.peek(room_id)) for room_id in candidates])


# ── IIIF: the manifest of a room's image or document ──────────────────────────

# ── URL topology · one house for internal↔public ─────────────────────────────
#
# Every service→service URL in this deployment has TWO forms, and confusing them
# fails opaquely — a 403, an empty body, a mixed-content block. The pairs are
# listed once in `docs/URL-TOPOLOGY.md`; the rule is one line:
#
#     StratiGraph Server SPEAKS on the internal form and WRITES the public form into the
#     documents it serves.
#
# `EM_IIIF_PUBLIC` is what goes into a manifest (other people's viewers fetch
# it, so it must name a host they can reach). `EM_IIIF_INTERNAL` is how this
# process reaches the same image server to read `info.json` — inside a compose
# network `localhost` is StratiGraph Server itself, so using the public form here
# measures nothing and every canvas silently gets a placeholder size.
#
# The older `EM_IIIF_BASE` / `EM_IIIF_INTERNAL_BASE` spellings are still read, in
# that order: one setting with two names and a precedence, never two settings
# that will one day disagree.
#
# And the rule has a HARD half, which is the one a request can attack:
#
#     the address StratiGraph Server DIALS comes only from the CONFIG.
#
# A request parameter may, at most, change the URL WRITTEN INTO the document it
# gets back. Never the outgoing call. The two are easy to conflate because they
# name the same service — that conflation is exactly what `?image_base=` did
# (`internal = IIIF_INTERNAL or base`, so a deployment with no IIIF configured
# dialled whatever host the caller named), and it is why this is now stated
# rather than assumed. `_measure_images` refuses an unconfigured base for the
# same reason: no address is a fact to report, not a gap for a caller to fill.
def _env_url(*names: str) -> str:
    for name in names:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value.rstrip("/")
    return ""


IIIF_PUBLIC = _env_url("EM_IIIF_PUBLIC", "EM_IIIF_BASE")
IIIF_INTERNAL = _env_url("EM_IIIF_INTERNAL", "EM_IIIF_INTERNAL_BASE") or IIIF_PUBLIC

#: Kept as the old name so nothing else in this module has to change spelling.
IIIF_BASE = IIIF_PUBLIC
IIIF_INTERNAL_BASE = IIIF_INTERNAL


# On the router WITHOUT the blanket auth dependency, and doing the check itself:
# a viewer cannot set a header, so the token has to be allowed in the query — and
# a router-level dependency refuses the request before the handler can look.
@v1_public.get("/rooms/{room_id}/iiif/{target_id}/manifest", summary="The IIIF manifest of one item of a room", tags=["iiif"])
async def iiif_manifest(room_id: str, target_id: str, request: Request,
                        response: Response,
                        image_base: Optional[str] = Query(default=None),
                        token: Optional[str] = Query(default=None)
                        ) -> Dict[str, Any]:
    """A IIIF Presentation 3 manifest for an image or a document in this room.

    The graph is the source and the manifest is a view of it — built by
    `s3dgraphy.api.iiif_manifest`, because that is where the logic belongs
    (rule #1). What StratiGraph Server adds is the two things a library must not do:

    * it knows the deployment's **public** Image API base;
    * it can **fetch `info.json`** to learn each image's pixel size. A library
      that made HTTP calls would be untestable and would break offline; a server
      that refused to would emit canvases with placeholder dimensions.

    **Public or restricted, per STUDY** (the tiers of D2.2 §3.4). A room whose
    document says `header.visibility: "public"` is the *dissemination* tier —
    validated work, meant to be read by anybody — so its manifest is served
    **without a token**: that is what publishing means. Anything else is
    in-progress and stays behind the token, which is also the DEFAULT, because a
    study served too openly cannot be un-served.

    What the gate actually protects is worth stating, because it is not obvious:
    the image service (Cantaloupe) has no auth of its own, but an image is
    addressed by its **sha256**, and the only place a digest comes from is the
    graph. **The manifest is the capability.** Refuse it and a restricted study's
    assets are unguessable; serve it and you have published them — which is why
    the decision lives with the study rather than in a config file.

    The token may arrive in the header (a program) or in the query (a VIEWER):
    Mirador fetches this URL itself and cannot be asked to set a header, and
    refusing the query would mean no IIIF viewer could open one of our manifests.
    """
    # …and a viewer fetching from its own origin needs CORS. Read-only, and only
    # on this route: a manifest exists to be fetched by other people's software.
    response.headers["Access-Control-Allow-Origin"] = "*"
    base = (image_base or IIIF_PUBLIC).rstrip("/")
    if not base:
        raise HTTPException(
            status_code=503,
            detail="this deployment has no IIIF image service configured: set "
                   "EM_IIIF_PUBLIC (e.g. https://host/iiif/3) or pass "
                   "?image_base=. A manifest pointing at nothing would look "
                   "like a broken image rather than a missing service.")

    room = await _room_to_read(room_id)
    if not room.is_public:
        _authorise_manifest(request, token)
    graph, warnings = _room_graph(room)
    # SPEAK on the internal form, WRITE the public one into the document.
    #
    # `?image_base=` chooses what goes INTO the manifest — a caller staging a
    # different public host, for instance. It must NOT change how this process
    # dials the image server: the internal address is a property of the
    # deployment, not of the request. Getting that backwards is how a manifest
    # asked for over https ended up with placeholder canvas sizes, because the
    # server tried to reach itself through the public name.
    #
    # CONFIG ONLY — and no `or base` fallback. With one, a deployment that has
    # no IIIF configured would dial whatever host the caller put in
    # `?image_base=`: the request would be choosing where the server connects,
    # which is the thing this must never allow. Unconfigured means unmeasured;
    # the canvases then carry no size and the library says so.
    sizes = _measure_images(graph, IIIF_INTERNAL) if IIIF_INTERNAL else {}
    try:
        # The whole DOCUMENT goes in, not just the graph: the rights of an image
        # may be stated on a DTC chunk in another section of the container, and a
        # manifest that read only the active graph would publish an embargoed
        # picture because the embargo was written next door.
        manifest = em.iiif_manifest(graph, target_id, image_base=base,
                                    manifest_id=str(request.url).split("?")[0],
                                    sizes=sizes, document=room.document)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if warnings:
        manifest.setdefault("em:warnings", []).extend(warnings)
    return manifest


def _authorise_manifest(request: Request, token: Optional[str]) -> None:
    """Bearer header, or `?token=` — the manifest is read by viewers."""
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer ") or not token:
        authenticator.require_token(request)
        return
    if not authenticator.settings.enforcing:
        return
    try:
        authenticator.verify(token.strip())
    except HTTPException:
        raise
    except Exception as exc:                                   # noqa: BLE001
        raise HTTPException(status_code=401,
                            detail=f"token refused: {exc}") from None


def _room_graph(room: Any):
    """The room's ACTIVE graph, loaded through the library's own reader."""
    document = room.document
    graphs = document.get("graphs") or {}
    graph_id = document.get("active_graph_id") or next(iter(graphs), None)
    if not graph_id:
        raise HTTPException(status_code=404,
                            detail=f"room {room.room_id!r} holds no graph yet")
    graph, warnings = em.load_emjson({"header": document.get("header", {}),
                                      "graph": graphs[graph_id]})
    return graph, list(warnings)


def _measure_images(graph: Any, base: str) -> Dict[str, Any]:
    """Ask the image server how big each image actually is.

    One `info.json` per image, and a failure is not fatal: an image the service
    cannot answer for gets no entry, and the library then says so in the
    manifest rather than pretending. A missing size costs an aspect ratio; a
    failed request must not cost the whole manifest.

    `base` is the INTERNAL address and comes from the config — the guard below
    is the second lock on the same door as the caller's: this function must not
    become the place where a request-supplied host gets dialled just because
    somebody passed it in one day.
    """
    import json as _json
    import urllib.error
    import urllib.request

    from s3dgraphy.iiif import image_identifier, is_image

    if not base:
        return {}
    sizes: Dict[str, Any] = {}
    for node in graph.nodes:
        if getattr(node, "node_type", "") != "resource" or not is_image(node):
            continue
        identifier = image_identifier(node)
        if not identifier:
            continue
        try:
            with urllib.request.urlopen(f"{base}/{identifier}/info.json",
                                        timeout=4) as answer:
                info = _json.loads(answer.read())
            sizes[node.node_id] = (int(info["width"]), int(info["height"]))
        except (urllib.error.URLError, KeyError, ValueError, OSError):
            continue
    return sizes


# ── photogrammetry: a cluster of photographs becomes a placed model ───────────
#
# The connector's HTTP face. Everything it DECIDES is s3Dgraphy's (the two modes,
# the refusals, the shape of the provenance); what is here is the staging, the
# out-of-band run and the landing — see `app/photogrammetry.py`.
#
# Two endpoints and no more: start a job, poll it. A reconstruction is minutes,
# so a synchronous answer would be a request something drops halfway.


class GCPPoint(BaseModel):
    """One ground control point, as a client states it."""

    id: str
    #: [x, y, z] in the set's CRS
    world: List[float]
    #: where it was SEEN: [{"image": "IMG_0042.JPG", "pixel": [x, y]}, …]. The
    #: image names are the resources' names in the room — that is how a pixel
    #: finds its photograph.
    observations: List[Dict[str, Any]] = Field(default_factory=list)
    uncertainty: Optional[float] = None


class GCPSetIn(BaseModel):
    points: List[GCPPoint] = Field(default_factory=list)
    #: `EPSG:32633`, a proj string, or null for a site-local grid. Absolute mode
    #: REFUSES null: registration into an unnamed frame is not absolute.
    crs: Optional[str] = None
    id: Optional[str] = None
    name: str = "Ground control points"


class PlacementComponentIn(BaseModel):
    """Da dove viene una componente della collocazione, secondo chi chiama.

    IL CHIAMANTE SA COSE CHE IL MOTORE NON SA (E.D., 25 dic 2026): una distanza
    presa con la rotella, il GPS delle foto, la gravità dell'IMU, la bussola.
    Sono misure, e vanno nel grafo come `prior` col nome del sensore. I nomi
    ammessi sono quelli che s3Dgraphy dichiara (il modulo SKOS em-placement),
    letti dalla libreria perché un secondo elenco scritto qui un giorno direbbe
    una cosa diversa.
    """

    model_config = ConfigDict(extra="forbid")

    origin: str
    #: facoltativo, e solo accanto a un `prior`
    sensor: Optional[str] = None

    @model_validator(mode="after")
    def _known_to_the_library(self) -> "PlacementComponentIn":
        from . import photogrammetry as pg

        _components, origins, sensors = pg.placement_words()
        if self.origin == "control":
            raise ValueError(
                "`control` is the engine's word: control points travel in "
                "`gcps` and the engine resolves what they fix. A caller "
                "declares `prior` (with the sensor that measured it) or "
                "`arbitrary`")
        if self.origin not in origins:
            raise ValueError(f"{self.origin!r} is not an origin of a "
                             f"placement: one of {', '.join(origins)}")
        if self.sensor and self.origin != "prior":
            raise ValueError(f"a sensor says where a `prior` comes from, and "
                             f"this component is {self.origin!r}")
        if self.sensor and self.sensor not in sensors:
            raise ValueError(f"{self.sensor!r} is not a sensor this node "
                             f"knows: one of {', '.join(sensors)}")
        return self


class PlacementIn(BaseModel):
    """Le quattro componenti, ognuna facoltativa — ciò che non si dice resta
    quello che il motore ha risolto nel suo modo."""

    model_config = ConfigDict(extra="forbid")

    #: la scala: una distanza misurata, una scansione LiDAR
    scale: Optional[PlacementComponentIn] = None
    #: l'orizzontamento, le rotazioni su X e Y: la gravità di un IMU
    levelling: Optional[PlacementComponentIn] = None
    #: l'orientamento, la rotazione su Z: una bussola
    orientation: Optional[PlacementComponentIn] = None
    #: la posizione, XYZ: il GNSS delle foto
    position: Optional[PlacementComponentIn] = None


class PhotogrammetryIn(BaseModel):
    room_id: str
    #: the cluster: an acquisition (crmdig:D12), a single resource, or a unit
    #: with photographs on it. All three are real records, so all three are read.
    cluster: str
    #: what is being reconstructed — usually the stratigraphic unit. The model is
    #: linked to it so the assembly does not have to guess. A LIST is accepted
    #: (23 Dec 2026): a series shot over several units makes ONE model, linked
    #: to each of them.
    subject: Optional[Union[str, List[str]]] = None
    #: `local` (scaled and oriented in a site frame — honestly NOT
    #: georeferenced) or `absolute` (registered against control points).
    mode: str = "local"
    gcps: Optional[GCPSetIn] = None
    #: what the CALLER knows about the placement and the engine cannot: a
    #: measured distance, the photographs' GNSS, an IMU's gravity, a compass.
    #: Per component an origin and, optionally, the sensor behind it. What the
    #: control points resolve stays `control` all the same.
    placement: Optional[PlacementIn] = None
    #: passed to the engine verbatim, over the connector's own defaults
    options: Dict[str, Any] = Field(default_factory=dict)


#: What this connector calls itself ON THE WIRE. A client filters by `source`,
#: so «where did this operation come from» must be a word and not a guess — and
#: one word, named here, rather than a literal at the call site.
CONNECTOR_SOURCE = "photogrammetry"
#: How long the thread waits for the event loop to apply, keep and announce. A
#: delta is a few dozen operations plus one snapshot write, so a minute is
#: generous — and BOUNDED, which is the point: a thread blocked forever on a loop
#: that died is a job that never reports either way.
APPLY_DEADLINE = 60.0


class PhotogrammetryJob(BaseModel):
    job_id: str
    room_id: str
    status: str
    mode: str
    author: Optional[str] = None
    created_at: float
    finished_at: Optional[float] = None
    #: the ENGINE's id for the run. The one durable handle: this process's job
    #: registry is in memory, so after a restart this is how a run is found.
    task_uuid: Optional[str] = None
    progress: float = 0.0
    image_count: int = 0
    detail: str = ""
    error: Optional[str] = None
    result: Dict[str, Any] = Field(default_factory=dict)


@v1.post("/photogrammetry", summary="Reconstruct a set of photographs into a placed 3D model", response_model=PhotogrammetryJob,
         status_code=202, tags=["photogrammetry"])
async def start_photogrammetry(request: Request,
                               ask: PhotogrammetryIn = Body(...)
                               ) -> PhotogrammetryJob:
    """Reconstruct a cluster of photographs into a placed 3D model.

    **Who may**: editor and above in the room. A reconstruction WRITES — a
    resource, a genesis event, a placement — so it is gated exactly as any other
    write is, and by the same resolution the WebSocket door uses.

    **202, with a job id.** The engine takes minutes on a small unit and longer
    on a large one; poll `GET /v1/photogrammetry/{job_id}`. What comes back when
    it is done is not a file to download but the IDS of what appeared in the
    graph — the bytes are in the room's store, behind the same gate every other
    asset is behind.

    Refused before a job id is handed out (400): an unknown mode, `absolute`
    without control points, with fewer than three points seen on the photographs
    or without a CRS, control points in `local` mode — s3Dgraphy's own refusals,
    asked with a stand-in model before the engine is called. 404: a cluster this
    node cannot fully stage. Refused after, and reported on the job: the engine
    being down, a run that fails, an archive with no model in it.

    The placement declares its four components (scale, levelling, orientation,
    position): `arbitrary` in `local` mode — bare ODM measures none of them —
    and `control` in `absolute`. A caller who knows more says so in
    `placement`: per component an `origin` (`prior` or `arbitrary`) and the
    `sensor` behind a prior (`lidar`, `imu_gravity`, `compass`, `gnss`,
    `measured_distance`) — a measured distance scales a model, the
    photographs' GNSS places it. What the control points resolve stays
    `control`, and a declaration set aside for that reason is named in the
    job's warnings. An origin or sensor the library does not know is a 422
    that lists the ones that are. The job's `result.placement` and
    `result.sensors` say what was finally written, and `result.metric`
    follows the scale: measured by control points OR declared by the caller.

    **What the model becomes** (s3Dgraphy dev238, E.D. 23 Dec 2026): one
    campaign document for the series, the photographs as its files and the
    units pointing at it (`has_documentation`). Placed (`absolute`) it is a
    representation model of the units, of the document and of the epoch that
    covers the date of the shots (or a new «Stato attuale»); not placed
    (`local`, bare ODM) it stays a file of the document — no RM, no epoch, no
    transform. `result.landing`, `document_id`, `rm_id`, `epoch_id`;
    `result.acquired` and `acquired_from` (`field`, `exif` or `series`). A
    unit named and not in the room gets no edge and is named in
    `result.missing_subjects` and the warnings; without `subject`, the units
    the series itself names.
    """
    from . import photogrammetry as pg

    if not pg.configured():
        raise HTTPException(
            status_code=503,
            detail="this node has no photogrammetric engine: set NODEODM_URL "
                   "to the engine's address (the dev stack runs one as `nodeodm`)")
    _acl, room, role, who = await _acting_role(ask.room_id, request)
    if role is None or not role.can_write:
        raise HTTPException(
            status_code=403,
            detail="building a model in this room needs editor or above: it "
                   "writes a resource, a genesis event and a placement")
    if who is None and authenticator.settings.enforcing:
        # belt and braces: the contract's core refuses an unattributed write, and
        # a 500 from inside a thread is a worse place to learn it
        raise HTTPException(status_code=403,
                            detail="a model with nobody's name on it is a record "
                                   "nobody can defend: log in")

    job = pg.JOBS.new(ask.room_id, author=who, mode=ask.mode,
                      auth=signature_auth(authenticator.require_token(request)))

    # THE LOOP, TAKEN HERE, while we are still on it. The applier below runs on a
    # daemon thread, and a thread cannot find the running loop by asking (there
    # is none on that thread) — so it is captured at the moment the job starts,
    # which is the moment this endpoint is on the loop.
    loop = asyncio.get_running_loop()

    def _apply(the_job: "pg.Job", run: Dict[str, Any]) -> None:
        """The thread's half: turn the delta into operations and HAND THEM OVER.
        
        It does NOT touch the room. `room.lock` is an `asyncio.Lock` and this is a
        thread, so a lock taken here excludes nobody — and `em.apply_op` and
        `em.compact` walk the same nested structures the event loop is mutating
        for whoever is editing. Measured consequence, before this: the ops landed
        in memory, the store held nothing, nobody in the room was told, and the
        job said `done` with a count that confirmed it.
        """
        ops = pg.delta_to_ops(run.get("delta") or {})
        the_job.result["ops"] = len(ops)
        if not ops:
            the_job.result["ops_applied"] = 0
            return
        # …and WAITS for the loop, because the job's status has to mean something:
        # `done` after a save that never happened is the failure this repair is
        # about. A timeout or an exception propagates to `photogrammetry.py`,
        # which already reports which half landed.
        future = asyncio.run_coroutine_threadsafe(
            _ws.apply_from_connector(room, ops, source=CONNECTOR_SOURCE,
                                     author=the_job.author, auth=the_job.auth),
            loop)
        outcome = future.result(timeout=APPLY_DEADLINE)
        the_job.result["ops_applied"] = outcome["applied"]
        if outcome.get("refused"):
            # NAMED, not swallowed: an idempotent re-run is not a fault, and a
            # refusal that is one has to be readable on the job.
            the_job.result["refused"] = outcome["refused"]
        if outcome.get("kept"):
            the_job.result["kept_at"] = (outcome["kept"] or {}).get("at")

    try:
        pg.start(job, document=room.document, cluster_ref=ask.cluster,
                 subject_id=ask.subject,
                 gcps_payload=(ask.gcps.model_dump() if ask.gcps else None),
                 fetch=ASSET_STORE.get,
                 publish=ASSET_STORE.put,
                 apply_delta=_apply,
                 options=dict(ask.options or {}),
                 placement=(ask.placement.model_dump(exclude_none=True)
                            if ask.placement else None))
    except pg.StagingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:            # a control point that controls nothing
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return PhotogrammetryJob(**job.as_dict())


@v1.get("/photogrammetry/{job_id}", summary="How a photogrammetry job is going", response_model=PhotogrammetryJob,
        tags=["photogrammetry"])
async def photogrammetry_job(job_id: str, request: Request) -> PhotogrammetryJob:
    """Where a reconstruction is now.

    Gated by the ROOM the job is in, not by who started it: a run is a fact
    about the study, and an editor who arrives after their colleague went home
    needs to know whether the model is coming.

    A job this process has forgotten (a restart) is a 404 — and the run may
    still be alive on the engine. That is the declared limit of an in-memory
    registry, and the `task_uuid` on the record is what survives it.
    """
    from . import photogrammetry as pg

    from . import access

    job = pg.JOBS.get(job_id)
    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"no job {job_id} on this node. A restart forgets jobs; the "
                   f"run itself may still be on the engine.")
    _acl, _room, role, _who = await _acting_role(job.room_id, request)
    if role is None:
        raise HTTPException(status_code=access.http_refusal_code(_who),
                            detail="not your room")
    return PhotogrammetryJob(**job.as_dict())


# ── the placement: a declared placement promotes a document to an RM ─────────
#
# MICRO «la collocazione promuove a RM» (29 Dec 2026; E.D. 26 Dec 23:05 and 27
# Dec 00:12). The door for whoever does not have the room's graph open —
# StratiField, any REST caller; EMStudio writes the same thing into the live
# graph itself, and the two give the same RM and the same transform. The judge
# is s3Dgraphy's `space_admission`; what is here is the reading of the room, the
# shape of the declaration and the write — see `app/placement.py`.


class PlacementDeclaredIn(PlacementComponentIn):
    """One component of a placement by hand: its origin and, for a `prior`, what
    it rests on — a sensor, or the words of whoever places it (E.D., 27 Dec
    2026: a placement by hand is a measure when the person says what they
    relied on, and those words are kept). The same fields as EMStudio's
    `Declared` (`place-model.ts`)."""

    #: `model` — it matches a model or a survey already placed (which: `on`);
    #: `known` — «I know where it is» (how: `how`)
    rests: Optional[str] = None
    #: with `rests: model`, the id of the node it matches, in this room
    on: Optional[str] = None
    #: the person's words, kept as written in the transform's description
    how: Optional[str] = None

    @model_validator(mode="after")
    def _rests_on_a_prior(self) -> "PlacementDeclaredIn":
        from . import placement as pl

        if self.rests is not None and self.rests not in pl.RESTS:
            raise ValueError(f"{self.rests!r}: a component rests on "
                             f"{' or '.join(pl.RESTS)}")
        if (self.rests or self.on) and self.origin != "prior":
            raise ValueError("what a component rests on details a `prior`, and "
                             f"this one is {self.origin!r}")
        if self.on and self.rests != "model":
            raise ValueError("`on` names the model it matches: `rests` `model`")
        return self


class PlacementComponentsIn(BaseModel):
    """The four components. One not said is «I don't know» — a placement made
    again inherits nothing from the one before (E.D., 25 Dec 2026)."""

    model_config = ConfigDict(extra="forbid")

    scale: Optional[PlacementDeclaredIn] = None
    levelling: Optional[PlacementDeclaredIn] = None
    orientation: Optional[PlacementDeclaredIn] = None
    position: Optional[PlacementDeclaredIn] = None


class PlacementNumbersIn(BaseModel):
    """The similarity: what a `RegistrationTransformNode` holds."""

    model_config = ConfigDict(extra="forbid")

    #: 3×3, row-major; identity when absent
    rotation: Optional[List[List[float]]] = None
    #: [x, y, z]; the origin when absent
    translation: Optional[List[float]] = None
    #: a positive number; 1 when absent
    scale: Optional[float] = None
    #: the frame it lands in; null = a site-local frame (EMStudio writes null)
    crs: Optional[str] = None
    rms: Optional[float] = None
    residuals: Optional[Dict[str, float]] = None


class PlacementAskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: the 3D model of the document; needed only when it holds more than one
    model_id: Optional[str] = None
    components: PlacementComponentsIn = Field(default_factory=PlacementComponentsIn)
    transform: PlacementNumbersIn = Field(default_factory=PlacementNumbersIn)
    #: an EpochNode id, or a payload for a new one (`promote_model_to_rm`).
    #: Absent: an RM that exists keeps its epoch; a new one gets the epoch
    #: covering the document's date, or a new «Stato attuale»
    epoch: Optional[Union[str, Dict[str, Any]]] = None
    #: an RM that is in the Space, placed again without what it needs, leaves
    #: it (it stays in the graph): said, not discovered — false is a 409
    leaves_view: bool = False


class PlacementOut(BaseModel):
    #: the judge's: `admitted`, `refused` (`unsaid` never: a placement is given)
    verdict: str
    #: `georeferenced` or `local`, and the georeference's state and EPSG
    system: Optional[str] = None
    state: Optional[str] = None
    epsg: Optional[int] = None
    #: `placed` (four measured) or `local` (a local system)
    placement: Optional[str] = None
    #: `[{component, origin, why}]` — `origin` null = not declared
    missing: List[Dict[str, Any]] = Field(default_factory=list)
    signals: List[Dict[str, Any]] = Field(default_factory=list)
    #: the judge's sentence
    message: Optional[str] = None
    written: bool
    #: will whoever draws show it in the Space
    shown: bool
    placed: Optional[bool] = None
    created: Optional[bool] = None
    document_id: str
    model_id: str
    rm_id: Optional[str] = None
    transform_id: Optional[str] = None
    #: the same placement as one written before, while another is in force:
    #: a copy `<rm>-registration-<n>`, born now, so it is the one in force
    #: (as EMStudio's «Go back to this one»)
    chosen_again: bool = False
    epoch_id: Optional[str] = None
    #: who placed it and when: the transform's birth stamps
    placed_by: Optional[str] = None
    placed_at: Optional[str] = None
    #: the transform's description: what each component rests on
    words: str
    why: Optional[str] = None
    warnings: List[str] = Field(default_factory=list)
    ops_applied: int = 0
    refused: List[Dict[str, Any]] = Field(default_factory=list)
    #: the judge's whole answer (`space_admission`)
    admission: Dict[str, Any] = Field(default_factory=dict)


@v1.post("/rooms/{room_id}/documents/{document_id}/placement",
         summary="Place a document's 3D model: the judge decides whether it becomes a representation model",
         response_model=PlacementOut, tags=["photogrammetry"])
async def place_document(room_id: str, document_id: str, request: Request,
                         response: Response,
                         ask: PlacementAskIn = Body(...)) -> PlacementOut:
    """Declare the placement of a document's 3D model; s3Dgraphy judges it.

    **Who may**: editor and above, as every write.

    **The components** — `scale`, `levelling`, `orientation`, `position` —
    each with its `origin` (`prior` or `arbitrary`; `control` stays the
    engine's) and, for a `prior`, the `sensor` (`lidar`, `imu_gravity`,
    `compass`, `gnss`, `measured_distance`) or what it rests on: `rests`
    `model` with `on` (the node it matches), or `known`, and the person's
    words in `how`. A `prior` with no sensor and no words is a 422. The words
    are kept in the transform's `description`. A component not said is «I
    don't know»: nothing is inherited from the placement before.

    **The judge is `s3dgraphy.api.space_admission`.** A georeferenced study
    takes the four components measured; a study that is not georeferenced is a
    local system — scale and levelling measured, orientation and position
    measured or declared `arbitrary`.

    * admitted → **201** with a new representation model (`rm_id_for` the
      model), its epoch, the transform; **200** when the RM was there and is
      placed again. `placed_by`, `placed_at`.
    * refused, no RM yet → **422**, nothing written: the document stays a
      document. `detail` carries `verdict`, `system`, `missing`, `message`.
    * refused, the RM there → **409** unless `leaves_view` is true; with it,
      **200**: the new transform is written and is the one in force, the RM
      stays in the graph with all its links and is no longer shown.

    An RM with no registration transform at all is never judged: this door is
    not the way to it, and nothing here changes how it is shown.
    """
    from . import placement as pl

    _acl, room, role, who = await _acting_role(room_id, request)
    if role is None or not role.can_write:
        raise HTTPException(status_code=403,
                            detail="placing a model in this room needs editor or "
                                   "above: it writes a placement and may write a "
                                   "representation model")
    if who is None and authenticator.settings.enforcing:
        raise HTTPException(status_code=403,
                            detail="a placement with nobody's name on it is a "
                                   "record nobody can defend: log in")
    from s3dgraphy.editorial import now_iso

    declared = {c: v for c, v in
                ask.components.model_dump(exclude_none=True).items() if v}
    try:
        out, ops, graph_id = pl.plan(
            room.document, document_id, declared=declared,
            numbers=ask.transform.model_dump(), model_id=ask.model_id,
            epoch=ask.epoch, author=who, at=now_iso(),
            leaves_view=ask.leaves_view)
    except pl.PlacementError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from None
    outcome = await _ws.apply_from_connector(
        room, ops, source=pl.PLACEMENT_SOURCE, graph_id=graph_id, author=who,
        auth=signature_auth(authenticator.require_token(request)))
    out["ops_applied"] = outcome.get("applied", 0)
    out["refused"] = outcome.get("refused") or []
    if out.get("created"):
        response.status_code = 201
    return PlacementOut(**out)


# ── projection: a trace drawn on a photograph becomes a proposal in 3D ───────
#
# The same two-door shape as photogrammetry — start, poll — and a third that
# answers the question StratiField and EMStudio actually ask: «what proposals
# are there for US 1337?». That one reads the node's own index and not the job
# registry, because a proposal has to survive a restart.
#
# What comes back is a PROPOSAL. Accepting it, and so creating the extractor,
# stays a gesture of EMStudio; this node writes nothing into the room.


class ProjectionIn(BaseModel):
    room_id: str
    #: the reconstruction this projects onto: a photogrammetry job of this node.
    #: From it the node finds the bare mesh and the cameras it deposited.
    reconstruction: Optional[str] = None
    #: …or the two pieces, named outright. This is the road a Metashape project
    #: takes: a mesh and an `em-camera-set` already in the room's store.
    mesh: Optional[str] = None
    cameras: Optional[str] = None
    #: `annotation_region` nodes of the room, `geometry_kind: region2d`, each on
    #: a photograph. Their points are fractions of the side (0–1).
    traces: List[str] = Field(default_factory=list)
    #: photograph (resource id, or the file's name) → a black and white PNG in
    #: the store: a correction made in the field, or a mask that was kept.
    masks: Dict[str, str] = Field(default_factory=dict)
    #: the unit these traces are about. Reported as written; if absent, the node
    #: says it is absent and does not invent one.
    unit: Optional[str] = None
    #: `vote`, `min_views`, `face_rule` (the library's own: 0.5 · 3 · majority)
    params: Dict[str, Any] = Field(default_factory=dict)
    #: the projection this one corrects — keep, discard, correct, as a new run
    revises: Optional[str] = None


class ProjectionJob(BaseModel):
    """The same shape a photogrammetry job has, on purpose: one «job» for the
    two connectors, so a client that follows one already follows the other."""

    job_id: str
    room_id: str
    status: str
    author: Optional[str] = None
    created_at: float
    finished_at: Optional[float] = None
    progress: float = 0.0
    image_count: int = 0
    detail: str = ""
    error: Optional[str] = None
    result: Dict[str, Any] = Field(default_factory=dict)


class ProjectionList(BaseModel):
    room_id: str
    unit: Optional[str] = None
    durable: str
    proposals: List[Dict[str, Any]] = Field(default_factory=list)


def _projection_inputs(ask: ProjectionIn) -> Tuple[bytes, bytes]:
    """The bare mesh and the cameras, as bytes, or a 404 that says what is missing.

    THE BARE MESH, not the glb: ODM's glb is Draco-compressed, the library does
    not read it, and it has fewer faces (480 033 against 584 043 on Ilici), so
    the face indices would not line up.
    """
    from . import photogrammetry as pg

    riferimenti = {"mesh": ask.mesh, "cameras": ask.cameras}
    if not (riferimenti["mesh"] and riferimenti["cameras"]) and ask.reconstruction:
        job = pg.JOBS.get(ask.reconstruction)
        if job is None:
            raise HTTPException(
                status_code=404,
                detail=f"no reconstruction {ask.reconstruction} on this node. "
                       f"A restart forgets jobs, and the link from a model to "
                       f"the mesh and cameras beside it is not in the graph "
                       f"yet — name `mesh` and `cameras` outright.")
        for uscita in job.result.get("outputs") or []:
            if uscita.get("role") in riferimenti and not riferimenti[uscita["role"]]:
                riferimenti[uscita["role"]] = uscita.get("sha256")
    mancano = [k for k, v in riferimenti.items() if not v]
    if mancano:
        raise HTTPException(
            status_code=404,
            detail="this projection has no " + " and no ".join(mancano)
                   + ": name them, or give a `reconstruction` this node made "
                     "with the camera poses in its archive")
    fuori = {}
    for ruolo, ref in riferimenti.items():
        blob = ASSET_STORE.get(ref)
        if blob is None:
            raise HTTPException(status_code=404,
                                detail=f"the {ruolo} ({ref}) is not in this node's store")
        fuori[ruolo] = blob
    return fuori["mesh"], fuori["cameras"]


@v1.post("/projections", summary="Project traces drawn on photographs onto the model",
         response_model=ProjectionJob, status_code=202, tags=["photogrammetry"])
async def start_projection(request: Request,
                           ask: ProjectionIn = Body(...)) -> ProjectionJob:
    """Carry a trace drawn on a photograph onto the model, and onto the others.

    **Who may**: editor and above in the room — the same gate as a
    reconstruction, even though nothing is written into the graph, because what
    comes out is a proposal that carries this node's name and somebody's.

    **202, with a job id**; poll `GET /v1/projections/{job_id}`. What lands in
    the room's store is the region (a `.ply`), its record (`em-region`) and one
    mask for every oriented photograph in which the region can be seen — each
    one saying whether it comes from a person or from the model.

    **Keep, discard, correct** is a NEW projection with `revises`: the kept and
    corrected photographs come back in `masks`, the discarded ones stay out. An
    empty mask is a vote against («I see that point, and it is outside»), so a
    photograph nobody has looked at belongs outside `masks`, not inside it empty.

    `501` on a node without the library, `409` while another projection runs.
    """
    from . import projection as pj

    manca = pj.missing_library()
    if manca:
        raise HTTPException(status_code=501, detail=manca)
    _acl, room, role, who = await _acting_role(ask.room_id, request)
    if role is None or not role.can_write:
        raise HTTPException(
            status_code=403,
            detail="projecting a trace in this room needs editor or above: the "
                   "proposal that comes out carries somebody's name")
    if who is None and authenticator.settings.enforcing:
        raise HTTPException(status_code=403,
                            detail="a proposal with nobody's name on it is a "
                                   "record nobody can defend: log in")
    if not ask.traces and not ask.masks:
        raise HTTPException(status_code=400,
                            detail="a projection needs at least one trace or one mask")
    mesh, cameras = _projection_inputs(ask)

    job = pj.JOBS.new(ask.room_id, author=who, mode="projection",
                      auth=signature_auth(authenticator.require_token(request)))
    try:
        pj.start(job, mesh=mesh, cameras=cameras, document=room.document,
                 traces=list(ask.traces), masks=dict(ask.masks or {}),
                 params=dict(ask.params or {}), unit=ask.unit, revises=ask.revises,
                 publish=ASSET_STORE.put, fetch=ASSET_STORE.get)
    except pj.PlanError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return ProjectionJob(**{k: v for k, v in job.as_dict().items()
                            if k in ProjectionJob.model_fields})


@v1.get("/projections/{job_id}", summary="How a projection is going",
        response_model=ProjectionJob, tags=["photogrammetry"])
async def projection_job(job_id: str, request: Request) -> ProjectionJob:
    """Where a projection is now. Gated by the ROOM, like a reconstruction.

    A job this process has forgotten (a restart) is a 404 — but the PROPOSAL it
    made is not lost: it is in the room's list, which reads the node's index.
    """
    from . import access
    from . import projection as pj

    job = pj.JOBS.get(job_id)
    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"no projection {job_id} on this node. A restart forgets "
                   f"jobs; the proposals themselves are in "
                   f"GET /v1/rooms/{{room_id}}/projections.")
    _acl, _room, role, _who = await _acting_role(job.room_id, request)
    if role is None:
        raise HTTPException(status_code=access.http_refusal_code(_who),
                            detail="not your room")
    return ProjectionJob(**{k: v for k, v in job.as_dict().items()
                            if k in ProjectionJob.model_fields})


@v1.get("/rooms/{room_id}/projections", summary="The proposals made for this room's units",
        response_model=ProjectionList, tags=["photogrammetry"])
async def room_projections(room_id: str, request: Request,
                           unit: Optional[str] = None) -> ProjectionList:
    """What this node has proposed, newest first — and it survives a restart.

    Read by whoever can read the room. `unit` filters by the unit's name AS
    WRITTEN: «US 1337» and «us1337» are two strings, and deciding here that they
    are the same thing would be deciding in place of whoever is digging.
    """
    from . import access
    from . import projection as pj

    _acl, _room, role, who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=access.http_refusal_code(who),
                            detail="not your room")
    return ProjectionList(room_id=room_id, unit=unit,
                          durable=pj.describe(pj.INDEX),
                          proposals=pj.proposals(room_id, unit))


# ── validate ──────────────────────────────────────────────────────────────────

@v1.post("/validate", summary="Check a document's format, and count what it holds", tags=["graph"])
def validate(doc: Dict[str, Any] = Body(..., description="an em.json document")
             ) -> Dict[str, Any]:
    """Header/format conformance plus stats — `api.validate`.

    The load warnings travel in the RESPONSE rather than to a log: they are about
    the caller's document, and a service that keeps them to itself makes the client
    guess why a graph behaves oddly.
    """
    graph, warnings = _load(doc)
    report = em.validate(graph)
    return {"ok": True, "report": report, "warnings": list(warnings)}


# ── RDF / CIDOC projection ────────────────────────────────────────────────────

@v1.post("/export-ttl", summary="Export a graph as Linked Data (Turtle)", tags=["graph"],
         responses={200: {"content": {"text/turtle": {}}}})
def export_ttl(doc: Dict[str, Any] = Body(..., description="an em.json document"),
               base_uri: Optional[str] = Query(None)) -> Response:
    """em.json → Turtle (`api.project_ttl`), as `text/turtle`.

    Same media type and same `Content-Disposition` as em-bridge, so a browser that
    downloads from the sidecar downloads identically from here. 501 without rdflib.

    The file says in its first lines which s3dgraphy wrote it, and that it must
    be read with 1.6.0.dev252 or later (`ttl_head`); `X-S3dgraphy-Version` says
    the same to a program. After those comment lines the triples are the
    library's, byte for byte.
    """
    graph, _warnings = _load(doc)
    try:
        ttl = em.project_ttl(graph, base_uri=base_uri)
    except em.MissingDependency as exc:
        raise _missing_dependency(exc, "TTL export", "rdflib") from exc
    except Exception as exc:
        raise HTTPException(status_code=500,
                            detail=f"TTL export failed: {exc}") from exc
    graph_id = (doc.get("graph") or {}).get("graph_id") or "graph"
    filename = f"{graph_id}.ttl".replace("/", "_")
    written_by = _s3dgraphy_version()
    return Response(
        content=ttl_head(written_by) + ttl,
        media_type="text/turtle",
        headers={"Content-Disposition": f'attachment; filename="{filename}"',
                 "X-S3dgraphy-Version": written_by},
    )


#: DA QUALE VERSIONE SI LEGGE BENE IL TURTLE DI QUESTO NODO (allineamento alla
#: dev253). La dev252 cambia l'RDF: `is_after` e `has_same_time` fra le genesi
#: (MICRO-CID5), `changed_from` come E93 (CID6), le coordinate nell'ordine del
#: registro EPSG (CRS2). Una libreria fino alla dev251 legge il file NUOVO e
#: perde quelle tre relazioni e scambia le coordinate SENZA DIRLO — e una
#: perdita silenziosa è il difetto peggiore che ci sia. La libreria non scrive
#: nel Turtle con quale versione è stato scritto; il file lo dice qui, in testa,
#: come commento (le triple sono quelle della libreria, byte per byte).
TTL_READ_FROM = "1.6.0.dev252"


def _s3dgraphy_version() -> str:
    import s3dgraphy
    return str(getattr(s3dgraphy, "__version__", "") or "unknown")


def ttl_head(written_by: str) -> str:
    """Le righe di commento in testa al Turtle di `/v1/export-ttl`."""
    return (f"# Written by s3dgraphy {written_by} through StratiGraph Server "
            f"{__version__} (POST /v1/export-ttl).\n"
            f"# Read it with s3dgraphy {TTL_READ_FROM} or later: a reader up to "
            f"1.6.0.dev251 loses is_after,\n"
            f"# has_same_time and changed_from and swaps the coordinates, "
            f"without saying so.\n")


# ── coordinate reprojection ───────────────────────────────────────────────────

class ReprojectRequest(BaseModel):
    """One point or many, exactly as em-bridge accepts them."""
    x: Optional[float] = None
    y: Optional[float] = None
    points: Optional[List[List[float]]] = None
    epsg_source: int
    epsg_target: int = 4326


@v1.post("/reproject", summary="Move coordinates from one reference system to another", tags=["geo"])
def reproject(req: ReprojectRequest) -> Dict[str, Any]:
    """EPSG → EPSG via `api.reproject_many` (pyproj).

    The batch form builds ONE transformer, which is why a footprint should be sent
    as `points` rather than as five requests. 501 without pyproj — and the caller
    is then expected to refuse honestly rather than guess, which is what EMStudio's
    map does.
    """
    if req.points is not None:
        if not req.points:
            raise HTTPException(status_code=400,
                               detail="'points' must be a non-empty list of [x, y]")
        if len(req.points) > 512:
            # A footprint is a handful of corners. The cap stops this becoming a
            # projection service by accident.
            raise HTTPException(status_code=400,
                                detail="at most 512 points per request")
        try:
            pts = [(float(p[0]), float(p[1])) for p in req.points]
        except (TypeError, ValueError, IndexError) as exc:
            raise HTTPException(
                status_code=400,
                detail="each point must be an [x, y] pair of numbers") from exc
    elif req.x is None or req.y is None:
        raise HTTPException(status_code=400,
                            detail="send {x, y} or {points: [[x, y], …]}")
    else:
        pts = [(req.x, req.y)]

    try:
        out = em.reproject_many(pts, req.epsg_source, req.epsg_target)
    except em.MissingDependency as exc:
        raise _missing_dependency(exc, "reprojection", "pyproj (the [geo] extra)") from exc
    except ValueError as exc:
        # An unknown EPSG, or a point outside the frame's domain: the client asked
        # something impossible and should hear which.
        raise HTTPException(status_code=400, detail=f"reproject failed: {exc}") from exc

    payload: Dict[str, Any] = {
        "ok": True,
        "epsg_source": req.epsg_source,
        "epsg_target": req.epsg_target,
        "points": [[x, y] for x, y in out],
    }
    if req.points is None:
        x, y = out[0]
        # Named axes for the single-point form, so no caller has to remember
        # whether [0] was the longitude (it is).
        if req.epsg_target == 4326:
            payload["lon"], payload["lat"] = x, y
        else:
            payload["x"], payload["y"] = x, y
    return payload


# ── authority resolution ──────────────────────────────────────────────────────

def _resolve_authority(term: str, facet: str) -> Dict[str, Any]:
    facets = em.authority_facets()
    if not facets:
        raise HTTPException(status_code=501,
                            detail="authority resolver unavailable in this build")
    if (facet or "").upper() not in facets:
        raise HTTPException(
            status_code=400,
            detail=f"unknown facet {facet!r}; expected one of {sorted(facets)}")
    return {"ok": True, "term": term, "facet": facet.upper(),
            "candidates": em.resolve_authority(term, facet)}


@v1.get("/resolve-authority", summary="Look a term up in an authority (a thesaurus, a gazetteer)", tags=["authority"])
def resolve_authority_get(term: str = Query(...), facet: str = Query(...)
                          ) -> Dict[str, Any]:
    """Ranked offline authority candidates. GET, for a link or a curl."""
    return _resolve_authority(term, facet)


class AuthorityRequest(BaseModel):
    term: str
    facet: str


@v1.post("/resolve-authority", summary="Look several terms up in an authority at once", tags=["authority"])
def resolve_authority_post(req: AuthorityRequest) -> Dict[str, Any]:
    """The same op as POST — em-bridge offers both verbs and so does this."""
    return _resolve_authority(req.term, req.facet)


# ── who may work in a room (P5 · access control) ──────────────────────────────
#
# The relay enforces the roles; these routes are how they get handed out. They
# are deliberately small: an ACL is a map from ORCID to role, and every rule
# beyond that lives in `access.py::may_assign`, in one place, so a refusal here
# and a refusal at the door cannot disagree.
#
# Every refusal is a **403 with the reason**. "Forbidden" on its own is what
# makes people file bugs against a working access-control system.

class MemberIn(BaseModel):
    role: str = Field(description="viewer · editor · admin · owner")


class MemberOut(BaseModel):
    orcid: str
    role: str


class GroupGrantOut(BaseModel):
    """A GROUP's grant in this room's ACL — the other half of the access list.

    Half an ACL shown as if it were the whole one is the failure that looks like
    a success: somebody looks at the panel, does not see the team, and adds six
    people by hand who already had the role.
    """
    group_id: str
    role: str
    #: the group's human name, from the registry — absent when the registry has
    #: no such group any more, which is a fact worth showing rather than hiding:
    #: a grant to a group nobody can enumerate grants nothing to anybody.
    name: Optional[str] = None
    #: how many ORCIDs the registry has in it. `None` when the group is unknown.
    members: Optional[int] = None


class Members(BaseModel):
    room: str
    owner: Optional[str] = None
    members: List[MemberOut] = Field(default_factory=list)
    #: …AND THE GROUPS, because `role_for` reads both and a panel that showed
    #: only one would be describing an access list that does not exist.
    groups: List[GroupGrantOut] = Field(default_factory=list)
    #: what the CALLER may do here — so a UI can draw the right buttons without
    #: a second request, and without guessing from the absence of an error
    your_role: Optional[str] = None


def _members_view(room_id: str, acl: Acl, role: Optional[Role]) -> Members:
    """The access list as one answer — people AND groups.

    ONE derivation, and it is the point of the helper rather than tidiness: this
    shape was built inline in four places (the GET, the two member writes, and
    now the group writes). Adding groups to four sites is how one of them keeps
    answering with half the ACL — and a panel reading that site would show a room
    with no team in it while the team is working in it.
    """
    known = groups().all()
    grants = []
    for gid, granted in sorted(acl.groups.items()):
        group = known.get(gid)
        grants.append(GroupGrantOut(
            group_id=gid, role=granted.value,
            name=group.name if group else None,
            members=len(group.members) if group else None))
    return Members(room=room_id, owner=acl.owner,
                   members=[MemberOut(orcid=k, role=v.value)
                            for k, v in sorted(acl.members.items())],
                   groups=grants,
                   your_role=role.value if role else None)


async def _acting_role(room_id: str, request: Request) -> tuple:
    """(acl, room, the caller's role) — or a 403 saying why not.

    Resolved exactly the way the WebSocket door resolves it (same `authorize`),
    because two implementations of "who are you here" is one more than the
    number that can stay right.
    """
    principal = authenticator.require_token(request)
    dev_mode = bool(principal.get("em_dev_mode"))
    # LA STESSA LETTURA DELLA PORTA WEBSOCKET, non una sua copia: la copia
    # che stava qui saltava `ORCID`, e un realm che scrive la chiave in
    # maiuscolo avrebbe dato due identità alla stessa persona — una per il
    # socket e una per il REST, cioè due ruoli nella stessa stanza.
    orcid = None if dev_mode else _ws._identity(principal)
    # un token di sessione nato da un biglietto vale per la SUA stanza (11 dic)
    suo = principal.get("em_room")
    if suo and suo != room_id:
        raise HTTPException(status_code=403,
                            detail="this session token belongs to another room")
    # A READ never opens a room that does not exist (see `_room_to_read`); a
    # write opens it, e aprirla è crearla — quindi vale la politica di creazione
    # del nodo, come per `POST /v1/rooms` e come per la porta del socket
    # (9 dic 2026, prova PT30: due porte sulla stessa stanza, una sola con la
    # serratura).
    if request.method not in ("GET", "HEAD") and not rooms().exists(room_id):
        refusal = people_module.may_create(principal, "a room")
        if refusal:
            raise HTTPException(status_code=403, detail=refusal)
    room = (await _room_to_read(room_id)
            if request.method in ("GET", "HEAD") else await rooms().get(room_id))
    role = authorize(room, orcid, dev_mode=dev_mode)
    return load_acl(room_id), room, role, orcid


@v1.get("/rooms/{room_id}/members", summary="Who is in a room, and with which role", response_model=Members, tags=["access"])
async def list_members(room_id: str, request: Request) -> Members:
    """Who may work in this room. Owner and admins only.

    Not public, and not for editors either: a membership list is a list of the
    people working on an unpublished study, which is somebody's business rather
    than everybody's.
    """
    acl, _room, role, _who = await _acting_role(room_id, request)
    if role is None or not role.can_manage:
        raise HTTPException(status_code=403,
                            detail="reading the member list needs admin or owner")
    return _members_view(room_id, acl, role)


class RoomPersonOut(BaseModel):
    """Un iD della stanza, il nome che il nodo gli sa mettere accanto, e se è
    verificato. Niente ruolo e niente gruppo: quelli sono la lista degli
    accessi, e la legge chi amministra la stanza (`GET …/members`)."""

    orcid: str
    #: dal registro delle persone del nodo. **Assente** quando il registro non
    #: ha un nome per questo iD: non si indovina, e l'iD non si traveste da nome
    name: Optional[str] = None
    #: E.D., 26 dic 2026 — `orcid` · `attested` · `unverified` · `corrected` ·
    #: `unknown` (iD che il registro non conosce). Un nome `unverified` si
    #: mostra marcato ovunque compaia
    verification: str = "unknown"
    #: solo quando `verification` è `corrected`: l'iD giusto (E.D., 28 dic 2026)
    corrected_to: Optional[str] = None
    #: VERO: ha oggi un accesso alla stanza (proprietario, membro, o in un
    #: gruppo che ne ha uno). FALSO: non ce l'ha più, ma ha lasciato timbri qui
    #: o è autore di operazioni del registro della stanza
    member: bool = True


class RoomPeopleOut(BaseModel):
    """Chi c'è e chi c'è stato, coi nomi (MICRO «i nomi dei membri», 28 dic
    2026): la stanza riaperta giorni dopo, dove di un autore assente restava
    soltanto l'iD."""

    room: str
    people: List[RoomPersonOut] = Field(default_factory=list)
    #: presente solo quando l'indice dei timbri non si è lasciato leggere: la
    #: lista ha allora i soli membri di oggi, e lo dice invece di tacerlo
    stamps_unread: Optional[str] = None
    #: lo stesso, per il registro delle operazioni della stanza: presente solo
    #: quando non si è lasciato leggere, e la lista ne è priva
    operations_unread: Optional[str] = None


@v1.get("/rooms/{room_id}/people", summary="The names of the people of a room (members only)",
        response_model=RoomPeopleOut, response_model_exclude_none=True, tags=["access"])
async def room_people(room_id: str, request: Request) -> RoomPeopleOut:
    """I nomi di chi lavora nella stanza e di chi ci ha lasciato timbri.

    **Solo per chi è membro**: un accesso dato a lui (proprietario, membro) o a
    un suo gruppo. Una stanza pubblica fa leggere a tutti, ma non fa membro
    nessuno: chi la guarda da fuori qui è rifiutato. Ogni persona torna con iD,
    nome e stato di verifica, e `member` dice se ha ancora un accesso — nessun
    ruolo, nessun gruppo. Chi non è più membro c'è se ha lasciato timbri o
    firmato operazioni del registro della stanza. Nessuna scrittura: né nel
    grafo né nel registro.
    """
    acl, _room, role, who = await _acting_role(room_id, request)
    registry_groups = groups()
    dev_mode = who is None and role is not None and role.value == "owner"
    if role is None or (not dev_mode
                        and acl.role_for(who, groups_of=registry_groups.expander()) is None):
        raise HTTPException(status_code=403,
                            detail="the names of a room's people are read by its members")
    current: set = set(acl.members)
    if acl.owner:
        current.add(acl.owner)
    known_groups = registry_groups.all()
    for gid in acl.groups:
        group = known_groups.get(gid)
        if group is not None:
            current |= {m for m in group.members if m}
    from . import stamp_index
    unread = None
    try:
        authors = {people_module.normalize(b) for b in stamp_index.depositors(room_id)}
    except Exception as exc:  # noqa: BLE001 — said in the answer, not swallowed
        authors, unread = set(), f"the stamp index cannot be read: {exc}"
    ops_unread = None
    try:
        authors |= {people_module.normalize(a) for a in _operation_authors(room_id)}
    except Exception as exc:  # noqa: BLE001 — said in the answer, not swallowed
        ops_unread = f"the room's log of operations cannot be read: {exc}"
    authors.discard(None)
    register = people_module.registry().all()
    trusted = people_module.trusted_node_names()

    def _vista(orcid: str) -> RoomPersonOut:
        person = register.get(orcid)
        state = people_module.verification(person, trusted=trusted)
        return RoomPersonOut(orcid=orcid, name=(person.name or None) if person else None,
                             verification=state,
                             corrected_to=person.corrected_to if state == "corrected" else None,
                             member=orcid in current)

    # un insieme, quindi una voce sola per chi è membro, ha timbrato e ha operato
    return RoomPeopleOut(room=room_id,
                         people=[_vista(o) for o in sorted(current | authors)],
                         stamps_unread=unread, operations_unread=ops_unread)


def _operation_authors(room_id: str) -> set:
    """Chi firma le operazioni del registro della stanza (E.D., 28 dic 2026):
    l'`author` che il relay timbra su ogni operazione, o per una nascita il
    `created_by` del nodo (`oplog._firma`). Il registro durevole accanto al
    documento, più la finestra in memoria della stanza aperta; un iD che non è
    un iD lo scarta chi chiama. Quello che il registro ha già potato
    (`KEEP_OPS`) o dimenticato (`forget_node`) non c'è più, e qui non torna."""
    live = rooms().peek(room_id)
    journal = getattr(live, "journal", None) if live is not None else None
    if journal is None:
        journal = oplog_module.journal_for(snapshot_store(), room_id)
    ops = list(journal.read()) if journal is not None else []
    if live is not None:
        ops += list(getattr(live, "oplog", []) or [])
    return {oplog_module._firma(op) for op in ops if isinstance(op, dict)} - {None}


@v1.put("/rooms/{room_id}/members/{orcid}", summary="Give someone a role in a room, or hand the room to a new owner", response_model=Members, tags=["access"])
async def set_member(room_id: str, orcid: str, body: MemberIn,
                     request: Request) -> Members:
    """Give somebody a role — or move the room to a new owner.

    `owner` is a **transfer**, not a second owner: a room has one, the previous
    owner is left as an admin (losing the room should not lock the person who
    built it out of it), and only the owner may do it.
    """
    acl, room, role, _who = await _acting_role(room_id, request)
    wanted = parse_role(body.role)
    if wanted is None:
        raise HTTPException(status_code=400,
                            detail=f"unknown role {body.role!r}: "
                                   f"expected viewer, editor, admin or owner")
    target = orcid.strip()
    current = acl.members.get(target) or (Role.OWNER if acl.owner == target else None)
    refusal = may_assign(role, current, wanted)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)

    if wanted is Role.OWNER:
        previous = acl.owner
        acl.owner = target
        acl.members.pop(target, None)
        acl.granted_here(target)
        if previous and previous != target:
            acl.members[previous] = Role.ADMIN
            acl.granted_here(previous)
        # the study carries its owner too (that is where an owner belongs), so
        # the header follows the ACL rather than drifting behind it
        header = room.document.setdefault("header", {})
        if isinstance(header, dict):
            header["owner"] = target
    else:
        if acl.owner == target:
            raise HTTPException(
                status_code=403,
                detail="the owner cannot be demoted; transfer the room first")
        acl.members[target] = wanted
        # a role given HERE: not absent any more, and this node's own grant
        # (it stops following the node it arrived from, 1 Jan 2027)
        acl.granted_here(target)
    save_acl(room_id, acl)
    return _members_view(room_id, acl, role)


# ── GIVING A ROLE TO A TEAM ───────────────────────────────────────────────────
#
# The half-built collective, measured: `Acl` holds `groups: {name → role}`,
# `role_for` reads them through the `groups_of` seam, the registry `/v1/groups`
# names teams and their members — and NOTHING wrote a group into a room's ACL.
# The comment above the registry says «the grant stays in each room's ACL» and
# nothing put it there. You could name a team; you could not give it a role.
#
# Not blocking — six people are added by hand — but it is why twelve does not
# scale, and the ACL was already waiting for it.
class GroupGrantIn(BaseModel):
    role: str = Field(description="viewer, editor or admin — never owner")


def _group_grant_refusal(wanted: Optional[Role]) -> Optional[str]:
    """Why a group may not hold this role, or None.

    A GROUP CANNOT BE OWNER, and it is not a preference. `role_for` returns the
    STRONGEST grant, so a group holding `owner` would make every one of its
    members an owner — while `acl.owner` (and `header.owner`, which follows it)
    goes on naming one person or nobody. The room would have an «owner» field
    that lies, and the transfer (`PUT …/members/{orcid}` with `owner`, which is a
    transfer because «a room has one») would not know whom to take it from.
    """
    if wanted is Role.OWNER:
        return ("a group cannot be the owner: a room has exactly one, and the "
                "transfer takes it from that person and gives it to another. A "
                "group holding `owner` would make every member an owner while "
                "`acl.owner` still named one person — a room whose owner field "
                "lies. Give the group `admin` if the team should manage the "
                "room, and transfer the room to a PERSON.")
    return None


@v1.put("/rooms/{room_id}/groups/{group_id}", summary="Give a team a role in a room", response_model=Members,
        tags=["access"])
async def set_room_group(room_id: str, group_id: str, body: GroupGrantIn,
                         request: Request) -> Members:
    """Give a team a role in this room.

    THE SAME POLICY AS A PERSON, through the same function. `may_assign` takes
    (actor, the target's current role, the new role) and its rules apply here
    unchanged — the «current role» is what the group holds in this ACL today. A
    second rule written by hand would be a second access policy, which is the one
    that diverges on a Tuesday.
    """
    acl, _room, role, _who = await _acting_role(room_id, request)
    wanted = parse_role(body.role)
    if wanted is None:
        raise HTTPException(status_code=400,
                            detail=f"unknown role {body.role!r}: "
                                   f"expected viewer, editor or admin")
    refusal = _group_grant_refusal(wanted)
    if refusal:
        raise HTTPException(status_code=409, detail=refusal)

    target = group_id.strip()
    if not target:
        raise HTTPException(status_code=400, detail="a group id is not empty")
    # A GRANT TO A GROUP NOBODY CAN ENUMERATE GRANTS NOTHING, and saying so at
    # the moment of writing beats a panel that shows a team with no members and
    # a room where nobody arrived. The registry is readable by any authenticated
    # caller (a team's name is not a secret), so this is not a permission leak.
    if groups().get(target) is None:
        raise HTTPException(
            status_code=404,
            detail=(f"there is no group {target!r} on this node, so the grant "
                    f"would resolve to nobody. Create it first (PUT /v1/groups/"
                    f"{target}) — or check the spelling against GET /v1/groups."))

    current = acl.groups.get(target)
    refusal = may_assign(role, current, wanted)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    acl.groups[target] = wanted
    save_acl(room_id, acl)
    return _members_view(room_id, acl, role)


@v1.delete("/rooms/{room_id}/groups/{group_id}", summary="Take a team's role in a room away", response_model=Members,
           tags=["access"])
async def remove_room_group(room_id: str, group_id: str,
                            request: Request) -> Members:
    """Take a team's role away. Removing a grant that is not there is not an
    error — the requested state (this team has no role here) is what results,
    which is the same reasoning `remove_member` already follows.

    A group whose registry entry is GONE can still be revoked: the grant is in
    the ACL, and refusing to clean up an ACL because the registry moved on would
    leave a room with a grant nobody can remove.
    """
    acl, _room, role, _who = await _acting_role(room_id, request)
    target = group_id.strip()
    refusal = may_assign(role, acl.groups.get(target), None)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    acl.groups.pop(target, None)
    save_acl(room_id, acl)
    return _members_view(room_id, acl, role)


@v1.delete("/rooms/{room_id}/members/{orcid}", summary="Take a person out of a room", response_model=Members,
           tags=["access"])
async def remove_member(room_id: str, orcid: str, request: Request) -> Members:
    """Revoke a role. Removing somebody who has none is not an error — the
    requested state (this person has no grant here) is the state that results."""
    acl, _room, role, who = await _acting_role(room_id, request)
    target = orcid.strip()
    if acl.owner == target:
        raise HTTPException(status_code=403,
                            detail="the owner cannot be removed; transfer the "
                                   "room to somebody else first")
    refusal = may_assign(role, acl.members.get(target), None)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    # …and REMEMBERED (1 Jan 2027): the absence travels with the room, so the
    # node that receives it takes the person out too (`_receive_room`)
    acl.take_out(target, by=who)
    save_acl(room_id, acl)
    return _members_view(room_id, acl, role)


# ── the room register: a room is a PLACE, and a place can be listed ──────────
#
# A room used to exist only as a side effect: somebody connected, and a container
# with that name was found or invented. You could not name one, list one, or
# invite anybody to one. The durable record (`rooms.RoomDescriptor`) fixes that
# and stays THIN — `{room_id, title, container_refs, created_by, created_at}` —
# with two consequences visible in the API below:
#
# * `members` in a response is **projected from the ACL**, never stored in the
#   record. One membership truth, and it is `access.py`'s;
# * `container_refs` is a LIST, because a room is a workspace that references
#   1..N containers, while a *study* is the published unit the Catalog cites. A
#   room with one reference behaves exactly as it always did.


class RoomRefIn(BaseModel):
    room_id: str = Field(description="the id this room is reachable by")
    title: str = Field(default="", description="what people call it")
    container_refs: List[str] = Field(
        default_factory=list,
        description="the em.json containers it works on (default: the room id)")
    graphs: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="G2 · the sections of the study the room is born with, "
                    "EMPTY: `{graph_id, name, data}` for each graph and for the "
                    "shelf. The content comes afterwards as operations, each "
                    "naming its graph. Absent: one empty graph named after the "
                    "room, as before.")
    active_graph_id: Optional[str] = Field(
        default=None, description="which of `graphs` is in front")


#: G2 · how many sections a room may be born with. A study with more graphs
#: than this is not a case anybody has: the largest measured (Templu Mare, 5
#: Oct 2026) has two and a shelf.
ROOM_BIRTH_SECTIONS_MAX = 64


def _born_with(body: "RoomRefIn", room_id: str) -> Optional[Dict[str, Any]]:
    """The empty container a room is born with when its creator names the
    study's sections, or None (then `rooms._empty_container`, as before).

    SECTIONS, NOT CONTENT. Content enters a room only as operations (the five
    verbs and their merge); a section with nodes in it would be a sixth door.
    What is declared here is what an operation cannot say: that a graph exists,
    its name and its header — the shelf marker among them.
    """
    if not body.graphs:
        return None
    if len(body.graphs) > ROOM_BIRTH_SECTIONS_MAX:
        raise HTTPException(
            status_code=413,
            detail=f"{len(body.graphs)} sections, and a room is born with at "
                   f"most {ROOM_BIRTH_SECTIONS_MAX}")
    graphs: Dict[str, Any] = {}
    for item in body.graphs:
        gid = str((item or {}).get("graph_id") or "").strip()
        if not gid:
            raise HTTPException(status_code=400,
                                detail="every section a room is born with needs "
                                       "its graph_id")
        if gid in graphs:
            raise HTTPException(status_code=400,
                                detail=f"the graph {gid!r} is named twice")
        if item.get("nodes") or item.get("edges"):
            raise HTTPException(
                status_code=400,
                detail=f"the section {gid!r} is not empty: a room is born with "
                       f"its sections, and their content comes as operations")
        section: Dict[str, Any] = {"graph_id": gid,
                                   "name": str(item.get("name") or gid),
                                   "nodes": [], "edges": []}
        if isinstance(item.get("data"), dict):
            section["data"] = dict(item["data"])
        graphs[gid] = section
    active = body.active_graph_id if body.active_graph_id in graphs else next(iter(graphs))
    return {"header": {"format": "em.json", "version": "1.0"},
            "graphs": graphs, "active_graph_id": active}


class RoomOut(BaseModel):
    room_id: str
    title: str
    container_refs: List[str]
    created_by: Optional[str] = None
    created_at: Optional[str] = None
    archived_at: Optional[str] = None
    #: nel cestino da quando, da chi, e fino a quando (poi il nodo lo vuota)
    trashed_at: Optional[str] = None
    trashed_by: Optional[str] = None
    purge_after: Optional[str] = None
    #: True when nobody declared this room: it predates the register and is
    #: described from its name alone. Said out loud rather than hidden, because
    #: "this room has no record" is a real state during a migration.
    implicit: bool = False
    #: PROJECTED from the ACL. Not stored here — see the note above.
    owner: Optional[str] = None
    members: List[MemberOut] = Field(default_factory=list)
    #: group → role in this room (a team's grant), projected like the members
    groups: Dict[str, str] = Field(default_factory=dict)
    #: what the CALLER may do here, so a UI draws the right buttons without a
    #: second request
    your_role: Optional[str] = None
    #: containers this room points at that the snapshot store does not have.
    #: REPORTED, never raised: a workspace whose container was moved still exists,
    #: and the honest answer is the name of what is missing.
    missing_refs: List[str] = Field(default_factory=list)
    #: G2 · the sections the room was born with, when its creator named them:
    #: the graphs an operation may name from the first one on.
    born_with: List[str] = Field(default_factory=list)


def _describe_room(descriptor: RoomDescriptor, *, role: Optional[Role] = None,
                   with_members: bool = True) -> RoomOut:
    """One room, described. The ACL is read HERE and projected — the record has
    no idea who the members are, which is what keeps it from disagreeing."""
    acl = load_acl(descriptor.room_id)
    members: List[MemberOut] = []
    if with_members:
        members = [MemberOut(orcid=k, role=v.value)
                   for k, v in sorted(acl.members.items())]
    return RoomOut(
        room_id=descriptor.room_id, title=descriptor.title,
        container_refs=list(descriptor.container_refs),
        created_by=descriptor.created_by, created_at=descriptor.created_at,
        archived_at=descriptor.archived_at, implicit=descriptor.implicit,
        trashed_at=descriptor.trashed_at, trashed_by=descriptor.trashed_by,
        purge_after=trash_module.purge_after(descriptor.trashed_at),
        owner=acl.owner, members=members,
        groups={k: v.value for k, v in sorted(getattr(acl, "groups", {}).items())}
        if with_members else {},
        your_role=getattr(role, "value", None),
        missing_refs=rooms().missing_refs(descriptor))


def _caller_identity(request: Request) -> tuple:
    """`(orcid, dev_mode)` from the token — the same three-line resolution
    `_acting_role` uses, factored out for the routes that must NOT materialise a
    live room just to answer a question about the register.

    NOT called `_caller`: this module already has one of those (further down, the
    corpus's), which returns just the ORCID. Two functions with one name is a
    collision the interpreter resolves silently and in whichever order the file
    happens to be written — caught here before it shipped, by reading the corpus
    endpoint rather than by a failing test.
    """
    principal = authenticator.require_token(request)
    dev_mode = bool(principal.get("em_dev_mode"))
    orcid = None if dev_mode else identity_of(principal)
    return orcid, dev_mode


@v1.get("/rooms", summary="The rooms you have a role in", response_model=List[RoomOut], tags=["rooms"])
async def list_rooms(request: Request) -> List[RoomOut]:
    """The rooms this caller has a grant in.

    **A listing is not a discovery service.** What comes back is what the ACL
    grants — owner, member, or a group they are in — and NOT every public room on
    the instance: a public study is readable by anybody who has its name, which is
    a different statement from "here is everything this server holds". In dev mode
    (no OIDC, no identities) everything is listed, for the same reason `authorize`
    makes dev mode owner: there is nobody to distinguish.

    **Declared rooms, and the implicit rooms with a RECORDED ACL** (2026-10-03).
    Measured on the dev node: `scavo-2026`, opened in EMStudio by name, had its
    owner written into its ACL by the door (`authorize` → `claim_owner`) and was
    still absent from its owner's list — because this walked the register only.
    A person who entered a room must find it in «Le tue». So the ACL store is
    walked too, and a room found only there comes back with `implicit: true`.

    **…and only when its container exists** (2026-10-06). An ACL alone is not a
    room: the door writes one for whoever asks for a name, and on 5 October this
    listing brought back 42 such rooms, 38 with no container, many archived by
    the person a moment before. An implicit room is listed when the snapshot
    store holds its container and no record exists; a room with a record —
    archived included — is listed once, as its record says.

    What is still NOT invented: a room that exists only as a snapshot, with no
    ACL. Nobody has a recorded grant in it, so listing it would be a guess about
    who it belongs to; the first authenticated entry writes the ACL, and from
    then on it is here.

    **How a client splits the list** — no second field needed: `your_role ==
    "owner"` is «Le tue», any other role is «Condivise con te» (the role is the
    one to show beside it). `owner` is there too, but comparing ORCIDs on the
    client is the thing `your_role` exists to spare it.

    Dev mode lists the ACL'd implicit rooms as well, as `owner` like the rest:
    the rule is «a room with a record», and the ACL is a record in both modes.
    (In dev mode the door writes no bootstrap, so in practice this adds only
    rooms whose ACL somebody wrote with a token.)
    """
    orcid, dev_mode = _caller_identity(request)
    expander = groups().expander()
    out: List[RoomOut] = []
    registry = rooms()

    def _role_here(room_id: str) -> Optional[Role]:
        if dev_mode:
            return Role.OWNER
        return load_acl(room_id).role_for(orcid, groups_of=expander)

    declared = registry.declared()
    for descriptor in declared:
        if descriptor.trashed_at:         # nel cestino: non è fra le tue
            continue
        role = _role_here(descriptor.room_id)
        if role is None:
            continue
        # the member list is for admins; a listing shows the room, not the team
        out.append(_describe_room(descriptor, role=role,
                                  with_members=bool(role and role.can_manage)))

    # `_ws.ACL_STORE`, never the imported name: tests replace the store on the
    # module, and the binding made at import would keep the old one.
    acl_ids = getattr(_ws.ACL_STORE, "ids", None)
    if callable(acl_ids):
        seen = {d.room_id for d in declared}
        known = registry.containers()
        for room_id in acl_ids():
            if room_id in seen:
                continue
            # an ACL alone is not a room: the container must exist, and a room
            # with a record is never listed implicit (see `listable_implicit`)
            if not registry.listable_implicit(room_id, known):
                continue
            role = _role_here(room_id)
            if role is None:
                continue
            descriptor = registry.descriptor(room_id)    # implicit: from its name
            out.append(_describe_room(descriptor, role=role,
                                      with_members=bool(role.can_manage)))
    return out


def _refuse_a_second_live_copy(primary: str, room_id: str) -> None:
    """409 when `primary` is already the live graph of another room.

    One question, asked in one place by both doors that bring a room into
    being — `POST /v1/rooms` and the delivery from a peer (`POST /v1/sync/room`):
    «one room, one live graph» does not become negotiable because the room
    arrived from another node."""
    taken = rooms().room_already_on(primary, except_room=room_id)
    if taken:
        raise HTTPException(
            status_code=409,
            detail=(f"the graph {primary!r} is already the live copy of the room "
                    f"{taken!r} — one room, one live graph. Enter {taken!r} to "
                    f"work on it, or create a room of your own with its own "
                    f"container."))


@v1.post("/rooms", summary="Create a room", response_model=RoomOut, status_code=201, tags=["rooms"])
async def create_room(body: RoomRefIn, request: Request) -> RoomOut:
    """Declare a room. It exists from here: empty, listable, nobody connected.

    Whoever creates it is its **owner**, written into the ACL — the same place
    every other grant lives. An identity is required for exactly that reason: a
    room owned by nobody is a room nobody can hand out access to (which is the
    hole `access.claim_owner` exists to patch for rooms that predate this).
    """
    orcid, dev_mode = _caller_identity(request)
    room_id = body.room_id.strip()
    if not room_id or any(c in room_id for c in "/\\ "):
        raise HTTPException(status_code=400,
                            detail="a room id is one path segment, no spaces")
    if not rooms().descriptor(room_id).implicit:
        raise HTTPException(status_code=409,
                            detail=f"room {room_id!r} is already declared")
    if not orcid and not dev_mode:
        raise HTTPException(
            status_code=401,
            detail="creating a room needs an identity: its creator is its owner")
    # ── WHO MAY CREATE (E.D., 30 Oct 2026) ───────────────────────────────────
    # A person starts as a user; creating a room needs the node editor profile
    # (`people.py`). `EM_CREATE_POLICY=anyone` keeps the older behaviour.
    if not dev_mode:
        refusal = people_module.may_create(authenticator.require_token(request), "a room")
        if refusal:
            raise HTTPException(status_code=403, detail=refusal)

    # ── UNA STANZA, UN GRAFO VIVO ─────────────────────────────────────────────
    #
    # The design note's rule that does not negotiate, and nothing enforced it
    # until this was measured on 6 September 2026: a second room pointing at the
    # first's container was accepted, opened the first's graph, took its own
    # operations, and saved — leaving two files each declaring to hold the same
    # graph, divergent, with nothing saying which one it is. A fork that never
    # declared itself, and the note says a fork is legal precisely WHEN it says so.
    #
    # Refused, and the sentence names the room to enter instead: the point of the
    # rule is that the live copy has one address, so being told that address is
    # the whole remedy. (`primary_ref` is what becomes the live document; a second
    # reference the session does not edit is not a second table.)
    refs = [str(r) for r in (body.container_refs or [room_id]) if str(r)]
    _refuse_a_second_live_copy(refs[0] if refs else room_id, room_id)

    born = _born_with(body, room_id)
    descriptor = rooms().create(room_id, title=body.title,
                               container_refs=body.container_refs or None,
                               created_by=orcid)
    if orcid:
        acl = load_acl(room_id)
        if not acl.owner:
            acl.owner = orcid
            save_acl(room_id, acl)
    # Described BEFORE the sections are written: `missing_refs` is the answer to
    # «had this room anything to lose?», which a client reads to decide whether
    # to seed it — and the sections are ours, not somebody's work.
    described = _describe_room(descriptor, role=Role.OWNER)
    if born is not None and descriptor.primary_ref in described.missing_refs:
        rooms().store.put(descriptor.primary_ref, born)
        described.born_with = list(born["graphs"])
        # …and a working copy opened before the birth (a session that came in
        # first) would hide these sections and be saved over them: dropped, so
        # the next opening reads them — unless somebody is in it or it holds
        # work not yet saved, which are not ours to throw away.
        stale = rooms().peek(room_id)
        if stale is not None and not stale.sockets and not stale.unsaved:
            rooms().forget(room_id)
    return described


@v1.get("/rooms/{room_id}", summary="One room: its title, its containers, its state", response_model=RoomOut, tags=["rooms"])
async def get_room(room_id: str, request: Request) -> RoomOut:
    """One room's record. Needs a role — the same door as everything else.

    Note what this does NOT do: it does not open the room. A record can be read
    without materialising a working copy, which is what makes the register usable
    from a list view.
    """
    _acl, _room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403, detail="not a member of this room")
    return _describe_room(rooms().descriptor(room_id), role=role,
                          with_members=bool(role.can_manage))


# ── COSA SA DIRE UNA STANZA DI SÉ ────────────────────────────────────────────
#
# Le letture della stanza, e nient'altro: `app/roomview.py` non scrive, non tiene un
# indice e non conosce HTML. La pagina la fa StratiField; qui vivono i fatti.
#
# LA QUINTA C'È DAL 3 OTTOBRE: `/changes`. Fino al 28 settembre il registro
# delle operazioni viveva in memoria e moriva col processo, e questo commento
# spiegava perché la quinta risposta non si poteva dare. Da allora il registro
# dura (`app/oplog.py`) e «cosa è cambiato da quando non guardavo» è
# `GET …/changes`, letta e mai rigiocata, col suo confine dichiarato.
#
# E DAL 17 OTTOBRE LA STANZA SI LEGGE ANCHE SENZA SOCKET: `GET …/document` (il
# documento e il cursore dallo stesso istante) e `GET …/ops?after=` (le
# operazioni dopo un cursore sul numero d'arrivo, non sul `ts`). Quelle due non
# sono domande di chi guarda: sono la porta REST del replay, per il telefono.


class RoomWho(BaseModel):
    #: Ogni voce porta il suo `state` — `in` oppure `quiet` con `quiet_since` e
    #: `silent_for`. Un roster che sa dire solo sì o no dice «c'è» di chi è in
    #: galleria da tre minuti, e quella è una bugia su cui qualcuno decide se
    #: aspettare.
    seated: List[Dict[str, Any]] = Field(default_factory=list)
    wrote_recently: List[Dict[str, Any]] = Field(default_factory=list)
    #: IL TERZO STATO: chi era seduto e non c'è più, con l'ora e con `was_quiet`
    #: — «ha chiuso» e «la rete ha ceduto» sono due uscite diverse. In memoria e
    #: limitata: si perde al riavvio, come la presenza che spiega.
    left: List[Dict[str, Any]] = Field(default_factory=list)
    recent_after: Optional[str] = None
    #: Le soglie con cui `quiet` è stato deciso. Un giudizio senza il suo
    #: criterio non si può contestare.
    beat: Dict[str, Any] = Field(default_factory=dict)
    counts: Dict[str, int] = Field(default_factory=dict)


class RoomWaiting(BaseModel):
    subject: Optional[str] = None
    units: List[Dict[str, Any]] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=dict)
    oldest: Optional[str] = None
    #: se `oldest` viene da un orologio DI CAMPO o dal timbro del nodo. Il
    #: secondo si muove quando qualcuno tocca un altro campo dello stesso nodo,
    #: e un debito che ringiovanisce è un debito che si rimanda.
    oldest_from_field_clock: bool = False
    by_model: Dict[str, int] = Field(default_factory=dict)
    #: IL DEBITO DI SPECIE PEGGIORE. Un campo non validato è un'affermazione di
    #: cui nessuno risponde ancora; un documento non salvato è un'affermazione
    #: che può smettere di esistere. Sta qui perché questo è il posto dei debiti.
    unsaved: Dict[str, Any] = Field(default_factory=dict)


class RoomStatistics(BaseModel):
    nodes: int = 0
    edges: int = 0
    units: int = 0
    by_node_type: Dict[str, int] = Field(default_factory=dict)
    by_edge_type: Dict[str, int] = Field(default_factory=dict)
    by_epoch: List[Dict[str, Any]] = Field(default_factory=list)
    by_author: Dict[str, int] = Field(default_factory=dict)
    validation: Dict[str, int] = Field(default_factory=dict)
    #: LA METÀ UTILE. Un elenco di lavori da fare travestito da numeri.
    holes: Dict[str, Any] = Field(default_factory=dict)


class RoomOperators(BaseModel):
    operators: List[Dict[str, Any]] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=dict)


class RoomChanges(BaseModel):
    """Cosa è cambiato dopo un istante — **letto** dal registro, mai rigiocato.

    I due confini viaggiano sempre, anche quando la risposta è completa: chi
    guarda deve poter sapere fin dove questa stanza sa guardare indietro senza
    doverlo dedurre da un elenco corto.
    """

    since: Optional[str] = None
    #: fin dove il registro arriva a LEGGERE. `None` = questa stanza non ha un
    #: registro durevole, e allora non sa guardare indietro oltre il processo.
    readable_from: Optional[str] = None
    #: …e fin dove si potrebbe RIGIOCARE, che è più vicino: oltre la
    #: compattazione le operazioni si raccontano e non si riapplicano.
    replayable_from: Optional[str] = None
    durable: bool = False
    operations: int = 0
    by_author: Dict[str, int] = Field(default_factory=dict)
    by_verb: Dict[str, int] = Field(default_factory=dict)
    units: List[Dict[str, Any]] = Field(default_factory=list)
    #: VERO quando è stato chiesto `detail=1`: ogni unità porta anche nome e
    #: tipo, l'unità proprietaria se è una proprietà, i campi toccati e i
    #: rapporti per esteso.
    detail: bool = False
    #: …e il prezzo di quella risoluzione, detto invece che scoperto: i nomi
    #: vengono dal documento com'è ADESSO, non da com'era allora.
    names_are_current: bool = False
    #: `{iD: nome}` per gli autori di cui il nodo sa il nome. Chi non c'è, non
    #: si conosce: l'iD resta in `by_author` e basta.
    people: Dict[str, str] = Field(default_factory=dict)
    oldest: Optional[str] = None
    newest: Optional[str] = None
    #: FALSO quando il cursore è più vecchio di `readable_from`, o quando non
    #: c'è cursore. Un elenco corto che sembra completo è la bugia peggiore che
    #: questa rotta potrebbe dire.
    complete: bool = True
    #: PERCHÉ non è completa, e sono due frasi diverse: `pruned` = c'erano e
    #: sono state buttate; `began` = il registro comincia lì e non ha buttato
    #: niente, quindi prima di quel punto questo server non SA. «Ho dimenticato»
    #: e «non ho mai saputo» si riparano in modi diversi.
    horizon: Optional[str] = None
    truncated: bool = False


async def _reader(room_id: str, request: Request):
    """La porta di queste quattro: **essere della stanza**, e basta.

    Non `can_manage`, come per la lista dei membri: quella è un elenco di
    persone e sono affari di chi governa. Questi sono fatti sul lavoro in
    corso, e chi lavora in una stanza ha diritto di sapere com'è messa — anzi è
    esattamente la persona per cui esistono.
    """
    _acl, room, role, who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403, detail="not a member of this room")
    return room, who


@v1.get("/rooms/{room_id}/who", summary="Who is in the room now, and who wrote recently", response_model=RoomWho, tags=["rooms"])
async def room_who(room_id: str, request: Request,
                   since: str = Query(default="", description=
                                      "ISO instant: writers after it. Empty "
                                      "means the list is empty and says so")
                   ) -> RoomWho:
    """Chi c'è dentro adesso — e, separatamente, chi ha scritto di recente.

    **Due liste che non si fondono.** Un corrispondente non è seduto:
    pyarchinit-mini consegna a raffiche e se ne va, StratiField in trincea può
    essere offline da un'ora e aver scritto dieci minuti fa. Una lista sola
    mentirebbe in tutte e due le direzioni.

    `since` è del chiamante e non ha un default: «le ultime 24 ore» sarebbe una
    politica inventata qui. Senza, `wrote_recently` è vuota e `recent_after` è
    `null`, che è come si legge «non l'ho chiesto».
    """
    room, _who = await _reader(room_id, request)
    return RoomWho(**roomview.who_is_here(room, recent_after=since or None))


@v1.get("/rooms/{room_id}/waiting", summary="What waits for a signature: fields a model composed, not yet validated", response_model=RoomWaiting, tags=["rooms"])
async def room_waiting(room_id: str, request: Request,
                       mine: bool = Query(default=False, description=
                                          "only units this caller wrote")
                       ) -> RoomWaiting:
    """Cosa aspetta una firma: i campi composti da un modello e non validati.

    Un debito che si conta si paga; uno nascosto è una palude.

    `mine=true` restringe alle unità che il chiamante ha creato o modificato —
    la differenza fra «cosa aspetta qualcuno» e «cosa aspetta **me**». In dev
    mode non c'è un chiamante, e allora `mine` non ha nessuno da filtrare: la
    risposta lo dice tornando `subject: null` invece di fingere una vista
    personale.

    Non c'è una chiave `refused`, e la ragione sta nella docstring di
    `roomview.waiting_for`: i rifiuti non sono registrati da nessuna parte, e
    una lista sempre vuota si leggerebbe come «nessun rifiuto».

    C'è invece `unsaved`, dal 26 settembre: quante operazioni sono state
    applicate dopo l'ultimo salvataggio. È il debito peggiore che una stanza
    possa avere, perché gli altri aspettano una firma e questo aspetta di non
    sparire.
    """
    room, who = await _reader(room_id, request)
    return RoomWaiting(unsaved=roomview.unsaved_work(room),
                       **roomview.waiting_for(
                           room.document, subject=(who if mine else None)))


@v1.get("/rooms/{room_id}/statistics", summary="What the room holds: nodes, edges, epochs, gaps", response_model=RoomStatistics,
        tags=["rooms"])
async def room_statistics(room_id: str, request: Request) -> RoomStatistics:
    """Com'è fatto il grafo di questa stanza — e cosa gli manca.

    Non «quanti siti»: quella è la domanda di un catalogo. Per tipo di nodo,
    per epoca, per autore, per stato di validazione — e i **buchi**, che sono
    la parte su cui si agisce.

    Contato sul grafo a ogni richiesta, senza indice. Misurato sulla stanza più
    grande del nodo (`sarmizegetusa`, 1845 nodi e 5650 archi): **2,4 ms**. Il
    numero sta qui perché è l'argomento contro la cache.
    """
    room, _who = await _reader(room_id, request)
    return RoomStatistics(**roomview.statistics(room.document))


@v1.get("/rooms/{room_id}/operators", summary="Who has written in this room", response_model=RoomOperators,
        tags=["rooms"])
async def room_operators(room_id: str, request: Request) -> RoomOperators:
    """Chi ha scritto in questa stanza, quanto, quali campi, quando, con cosa.

    In pyarchinit la stessa tabella si deduce da una colonna di testo scritta a
    mano. Qui è una lettura di ciò che il grafo già sa, con identità che un
    token ha verificato — la funzione si guadagna senza scrivere un modello.

    Lo strumento viene da `data.origin` **se c'è**; se non c'è, `tools_unknown`
    lo conta invece di attribuire il lavoro a un attrezzo plausibile.
    """
    room, _who = await _reader(room_id, request)
    return RoomOperators(**roomview.operators(room.document))


@v1.get("/rooms/{room_id}/changes", summary="What changed since an instant — counted, not replayed", response_model=RoomChanges, tags=["rooms"])
async def room_changes(room_id: str, request: Request,
                       since: str = Query(
                           default="",
                           description="ISO instant. Empty means «I have "
                                       "never looked»: the answer is the "
                                       "boundaries, not everything."),
                       detail: bool = Query(
                           default=False,
                           description="Resolve the identifiers against the "
                                       "document as it is NOW: the unit's "
                                       "name and type, the unit a property "
                                       "belongs to, which fields changed and "
                                       "to what, and relationships in words. "
                                       "The answer says so with "
                                       "`names_are_current`.")
                       ) -> RoomChanges:
    """Cosa è cambiato in questa stanza da quando non guardavi.

    **Letto dal registro, mai rigiocato**, e la differenza non è lessicale: la
    parte di registro più vecchia della compattazione non si può riapplicare
    — riapplicarla resusciterebbe un arco il cui tombstone è stato buttato — e
    si può leggere benissimo. Questa rotta legge.

    Il confine viaggia con la risposta: `readable_from` dice fin dove la stanza
    sa guardare indietro, e `complete: false` dice che il cursore è più vecchio
    di quel punto. Un elenco corto che sembra completo sarebbe la stessa
    famiglia di difetti di `ws.py:387`.

    Nessun indice: si legge il registro e si contano le righe con `ts > since`.
    Chi vuole controllare un numero apre lo stesso file.
    """
    room, _who = await _reader(room_id, request)
    return RoomChanges(**roomview.changes_since(room, since or None,
                                                detail=detail))


class RoomDocument(BaseModel):
    """Il documento della stanza com'è adesso, e il cursore da cui ripartire.

    Stesso documento della frame `snapshot` del socket, chat compresa: chi è
    nella stanza vede quello che vedrebbe dal socket. Il confine della
    pubblicazione (`document_view`) è un'altra porta.
    """

    room_id: str
    #: `"<epoca>:<seq>"`, opaco: da passare così com'è a `GET …/ops?after=`.
    #: `null` quando la stanza non ha un registro durevole (store in memoria).
    cursor: Optional[str] = None
    taken_at: str
    role: str
    can_write: bool
    gc_watermark: Optional[str] = None
    graph_id: Optional[str] = None
    doc: Dict[str, Any] = Field(default_factory=dict)


class RoomOpsFeed(BaseModel):
    """Le operazioni arrivate dopo un cursore, o un rifiuto che dice perché.

    Un rifiuto è un **200 con `granted: false`** e non porta mai un `cursor`:
    l'unico modo di averne uno nuovo è rileggere il documento (`resync`).
    """

    room_id: str
    granted: bool
    after: Optional[str] = None
    cursor: Optional[str] = None
    count: int = 0
    has_more: bool = False
    #: `{graph_id, op}`, la forma di una frame `op` del socket
    operations: List[Dict[str, Any]] = Field(default_factory=list)
    #: solo nei rifiuti: `no_cursor`, `no_durable_log`, `unknown_cursor`,
    #: `incomplete`, `unsafe`
    reason: Optional[str] = None
    detail: Optional[str] = None
    resync: Optional[str] = None
    #: `pruned` o `began`, per `incomplete`
    horizon: Optional[str] = None
    compacted_upto: Optional[str] = None


@v1.get("/rooms/{room_id}/document", summary="The room's document now, with the cursor to resume from", tags=["rooms"],
        response_model=RoomDocument,
        responses={403: {"description": "not a member of this room"},
                   404: {"description": "no such room, or no such graph"}})
async def room_document(room_id: str, request: Request,
                        graph_id: Optional[str] = Query(
                            default=None,
                            description="one graph of the container only "
                                        "(the phone that does not need the "
                                        "whole study). Absent: all of it.")
                        ) -> Response:
    """Il documento della stanza, e il cursore da cui riprendere — senza socket.

    È la prima metà della porta REST della stanza (`docs/REST-API.md`): chi
    lavora dal telefono apre con questa, scrive con `POST …/ops`, e alla
    ripresa chiede `GET …/ops?after=<cursor>`.

    **IL DOCUMENTO E IL CURSORE ESCONO DALLO STESSO ISTANTE.** Dal ritorno di
    `_acting_role` in poi il gestore non attraversa nessun `await`: il
    cursore si legge e il documento si serializza in un tratto sincrono, e la
    risposta è una `Response` con i byte già pronti, non un modello che
    FastAPI serializzerebbe dopo. Le scritture della stanza
    (`apply_from_connector`, il socket) sono codice sincrono fra `apply` e
    `record`, quindi un tratto sincrono non cade in mezzo a una. Se cadesse
    fra `apply` e `record` di una via che avesse un `await` lì in mezzo, il
    documento conterrebbe un'operazione che il cursore non ha ancora contato:
    il feed la ridarebbe, ed è innocuo (le operazioni sono idempotenti). Il
    verso pericoloso — un cursore più avanti del documento — non può
    succedere, perché il registro si scrive dopo l'applicazione.

    Porta: **essere della stanza**, a qualunque ruolo (`_reader`). `role` e
    `can_write` viaggiano con la risposta, così il client sa se può scrivere
    prima di provarci.
    """
    import json as _json
    from .rooms import now_iso
    _acl, room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403, detail="not a member of this room")
    # ── da qui, nessun await ─────────────────────────────────────────────
    doc = room.document
    section_key = None
    if graph_id:
        section_key = room._section_id(graph_id)
        if section_key is None:
            raise HTTPException(status_code=404,
                                detail=f"this room has no graph {graph_id!r}")
        doc = {**{k: v for k, v in room.document.items() if k != "graphs"},
               "graphs": {section_key: room.document["graphs"][section_key]}}
    cursor = room.journal.cursor() if room.journal is not None else None
    body = _json.dumps({
        "room_id": room.room_id, "cursor": cursor, "taken_at": now_iso(),
        "role": role.value, "can_write": bool(role.can_write),
        "gc_watermark": room.compacted_upto,
        "graph_id": section_key, "doc": doc}, ensure_ascii=False)
    return Response(content=body.encode("utf-8"),
                    media_type="application/json")


@v1.get("/rooms/{room_id}/ops", summary="The operations that arrived after a cursor (the REST replay)", response_model=RoomOpsFeed, tags=["rooms"],
        responses={403: {"description": "not a member of this room"},
                   404: {"description": "no such room"}})
async def room_ops_feed(room_id: str, request: Request,
                        after: str = Query(
                            default="",
                            description="the cursor from GET …/document or "
                                        "from the last page of this feed. "
                                        "Empty: refused with `no_cursor`."),
                        limit: int = Query(
                            default=roomview.FEED_LIMIT_DEFAULT, ge=1,
                            description="operations per page; at most "
                                        "ops_batch_max from /v1/health")
                        ) -> RoomOpsFeed:
    """Le operazioni arrivate dopo il cursore, in ordine di ARRIVO al server.

    È il replay del socket, per chi non tiene il socket aperto. Ogni voce ha la
    forma di una frame `op` (`{graph_id, op}`), così un client ha un lettore
    solo per le due porte.

    **Il cursore è un numero d'arrivo, non un orologio** (`app/oplog.py`):
    un telefono che consegna alle 11:05 il lavoro delle 10 arriva dopo il
    cursore di chi ha letto alle 11:00, e chi ha letto lo riceve. Un cursore
    sul `ts` dell'operazione — quello del socket — non lo vedrebbe mai.

    **Il proprio lavoro torna nel feed**: il cursore non avanza con le proprie
    scritture, e le operazioni appena mandate con `POST …/ops` tornano qui con
    quelle degli altri. Sono idempotenti; un cursore spostato avanti da sé
    salterebbe ciò che altri hanno scritto nel frattempo.

    **Un rifiuto è un 200 con `granted: false`**, e non porta un cursore. I
    motivi e la regola di `unsafe` sono scritti in
    `roomview.operations_after`. In tutti i casi il rimedio è uno:
    `GET …/document`, poi ri-applicare la propria coda non confermata.

    `limit` ha lo stesso tetto di `POST …/ops` (`OPS_BATCH_MAX`), per la
    stessa ragione; con `has_more` si riprende da `cursor`.
    """
    room, _who = await _reader(room_id, request)
    if limit > OPS_BATCH_MAX:
        raise HTTPException(
            status_code=413,
            detail=f"{limit} operations in one page, and this node serves "
                   f"{OPS_BATCH_MAX}: ask for fewer and follow `has_more`.")
    return RoomOpsFeed(**roomview.operations_after(room, after or None,
                                                   limit=limit))


class RoomChat(BaseModel):
    """Cosa ci siamo detti in questa stanza, in ordine.

    **Non attraversa il confine della pubblicazione**, e non per una politica di
    questa rotta: i messaggi portano il marcatore di volatilità del contratto
    s3Dgraphy, quindi `document_view` — cioè l'em.json che un salvataggio scrive
    — non li contiene, e nemmeno gli archi che li toccano. Chi legge qui sta
    dentro la stanza; chi legge un documento pubblicato non vede niente di
    questo.
    """

    messages: List[Dict[str, Any]] = Field(default_factory=list)
    #: quanti in tutto e quanti ritrattati — un messaggio ritrattato RESTA
    #: nell'elenco, senza il testo: sparire senza dirlo lascia un buco che
    #: sembra un errore di lettura
    total: int = 0
    retracted: int = 0
    voices: List[str] = Field(default_factory=list)
    first: Optional[str] = None
    last: Optional[str] = None


@v1.get("/rooms/{room_id}/chat", summary="What was said in the room, in order", response_model=RoomChat, tags=["rooms"])
async def room_chat(room_id: str, request: Request) -> RoomChat:
    """La conversazione della stanza — letta dagli orologi, non dal registro.

    L'ordine sta in `data.created_at`, che lo snapshot porta con sé: quindi
    sopravvive a un riavvio, e sopravvive alla finestra del registro. Il
    registro ha diecimila operazioni per stanza; una conversazione non ha una
    finestra, e costruirle l'ordine sul registro avrebbe promesso una memoria
    che a un certo punto smette.

    **Non c'è la rotta gemella che scrive**, ed è deliberato: `test_write_paths`
    tiene le vie di scrittura a due, e un messaggio è un'operazione `add_node`
    sul socket che c'è già — dove l'autore lo mette il token e la data la mette
    il relay.
    """
    room, _who = await _reader(room_id, request)
    detti = chat.conversation(room.document)
    riassunto = chat.summary(room.document)
    return RoomChat(messages=detti, total=riassunto["messages"],
                    retracted=riassunto["retracted"],
                    voices=riassunto["voices"],
                    first=riassunto["first"], last=riassunto["last"])


# ── THE REST DOOR FOR OPERATIONS ─────────────────────────────────────────────
#
# Not a new capability: `ws.apply_from_connector` has done the work since 9
# September, and the comment above it says why it exists — «a connector written
# next month gets the lock, the save and the announcement by calling this». This
# is that connector's door, and the second caller of that function.
#
# WHY A DOOR AT ALL, when there is a socket. A socket is a POSTURE: you take a
# seat, you are in the roster, your selection is other people's business, and
# you are expected to still be there in a minute. pyarchinit-mini is not that —
# it is a CORRESPONDENT. It has a site's stratigraphy on disk and wants to hand
# it over, once, and hear what landed. Holding a WebSocket open to deliver
# twelve units would be building a posture the caller does not have, and every
# such client would have to implement the handshake, the presence and the
# reconnect to say one sentence.

#: What this door calls itself ON THE WIRE. `source` names the PRODUCER of a
#: message — `em-server` for the relay's own words, `emstudio` for the editor,
#: `photogrammetry` for the reconstruction connector. Here the producer is
#: whoever posted, and this server does not know who that is beyond their
#: identity; what it does know is the door they came through. So the word names
#: the door.
#:
#: NOT `CONNECTOR_SOURCE`, which is the string `"photogrammetry"`: a client
#: filtering by source would see a stratigraphic delivery labelled as a
#: reconstruction.
#:
#: And NOT taken from the request. A caller-chosen `source` is a caller-chosen
#: provenance, which is the same class of statement as a caller-chosen `author`
#: — and that one the server already refuses.
REST_OPS_SOURCE = "rest"

#: How many operations one request may carry. MEASURED, because the constraint
#: is not the bytes: `apply_from_connector` holds `room.lock` for the WHOLE
#: batch, so a long batch is a room frozen for everybody editing in it — and
#: `room.apply` is O(n) in the graph's size. Timed on this machine, one
#: `add_node` at a time, on a graph that grows underneath:
#:
#:      graph      per op
#:        100      27 µs
#:       1000      49 µs
#:       2000      93 µs
#:       5000     208 µs
#:      10000     436 µs
#:
#: so the lock is held for roughly N × f(graph), not for N. A thousand
#: operations cost ~93 ms on a two-thousand-node study and ~2 s on a
#: ten-thousand-node one — which is the honest statement: this cap bounds one
#: factor of a product, and the other factor belongs to whoever owns the study.
#:
#: A THOUSAND is chosen to sit above the real unit of work and below the point
#: where the hold becomes visible. The unit of work is a site: pyarchinit-mini's
#: own tutorial database holds 60 stratigraphic units and 187 relationships,
#: i.e. a few hundred operations for a whole excavation, so one site is one
#: request. Anything larger is a caller that should be paging, and a 413 tells
#: them so.
OPS_BATCH_MAX = int(os.environ.get("OPS_BATCH_MAX") or "1000")


class OpsIn(BaseModel):
    """A batch of CRDT operations, and optionally which section they belong to."""

    ops: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="CRDT operations, in the wire's own shape. `author` is "
                    "ignored if present: the server writes the caller's.")
    graph_id: Optional[str] = Field(
        default=None,
        description="which graph of the container. Absent means the active one.")


class OpsOut(BaseModel):
    applied: int
    #: Named individually, because a caller has to be able to tell an operation
    #: that was refused for being stale from one that was refused for being
    #: malformed — the first is normal, the second is a bug at their end.
    refused: List[Dict[str, Any]] = Field(default_factory=list)
    #: What the snapshot store kept, or null when nothing applied and so nothing
    #: was written.
    kept: Optional[Dict[str, Any]] = None
    #: Per field, where a value that had a clock LOST — the earlier value
    #: overwritten by this batch, or this batch's value refused — with whose it
    #: was (`winner`, `loser`) and `loser_value`. s3Dgraphy's decision, carried
    #: out of the process since 17 October 2026; empty when nobody lost
    #: anything. Optional for a client: an old one ignores it.
    conflicts: List[Dict[str, Any]] = Field(default_factory=list)


@v1.post("/rooms/{room_id}/ops", summary="Write graph operations into a room, over HTTP", response_model=OpsOut, tags=["rooms"])
async def apply_ops(room_id: str, body: OpsIn, request: Request) -> OpsOut:
    """Hand a batch of graph operations to a room, over HTTP.

    **Who may**: editor and above, resolved by the same `_acting_role` the
    WebSocket door and the photogrammetry door use — because two
    implementations of «who are you here» is one more than the number that can
    stay right.

    **The author is the caller's identity, always.** An `author` in the payload
    is dropped (`apply_from_connector` pops it): an author nobody verified is
    not an author.

    **A REFUSAL IS NOT AN ERROR.** An operation that is stale, or that has
    already been applied, comes back inside `refused` on a **200**. This is the
    one design decision in this endpoint worth arguing, so here is the argument:
    a 4xx tells a client to change something and try again, and a CRDT client
    that retries a refused operation will be refused again for ever — the
    refusal IS the convergent answer. The status code answers «did the room
    hear you», and the body answers «what did it do about it».

    **413 above `OPS_BATCH_MAX`**, and the constant carries the measurement.
    """
    _acl, room, role, who = await _acting_role(room_id, request)
    if role is None or not role.can_write:
        raise HTTPException(
            status_code=403,
            detail="writing operations into this room needs editor or above: "
                   "it changes the graph everybody else is reading")
    if who is None and authenticator.settings.enforcing:
        # The same belt and braces as the photogrammetry door, and the same
        # reason: the contract's core refuses an unattributed write, and a 500
        # from deeper in is a worse place to learn it.
        raise HTTPException(status_code=403,
                            detail="operations with nobody's name on them are a "
                                   "record nobody can defend: log in")

    if not body.ops:
        # Nothing to do, and nothing wrong with asking. Not a 400: an adapter
        # that produced no operations because a site has no units has behaved
        # correctly, and a client should not have to special-case the empty
        # delivery.
        return OpsOut(applied=0, refused=[], kept=None)
    if len(body.ops) > OPS_BATCH_MAX:
        raise HTTPException(
            status_code=413,
            detail=f"{len(body.ops)} operations in one request, and this node "
                   f"accepts {OPS_BATCH_MAX}. The limit is the room's lock: the "
                   f"batch is applied under it, so a long batch is a room frozen "
                   f"for everybody editing in it. Send it in parts — the "
                   f"operations are idempotent, so parts are safe.")

    outcome = await _ws.apply_from_connector(
        room, body.ops, source=REST_OPS_SOURCE,
        graph_id=body.graph_id, author=who,
        auth=signature_auth(authenticator.require_token(request)))
    return OpsOut(**outcome)


class ArchiveIn(BaseModel):
    archived: bool = Field(default=True,
                           description="false brings the room back")


@v1.post("/rooms/{room_id}/archive", summary="Archive a room, or bring it back", response_model=RoomOut, tags=["rooms"])
async def archive_room(room_id: str, body: ArchiveIn,
                       request: Request) -> RoomOut:
    """Mark a room archived, or bring it back. Owner and admin only.

    **Not a deletion, and there is no deletion.** A room whose container was
    moved, or whose dig is over for the season, is marked — it stays listed, it
    keeps its title, its creator and its references, and it says when it was
    archived. A sweep that removed such rooms would be a policy nobody wrote
    down, running on a schedule; `GET /v1/rooms` already reports what is
    dangling (`missing_refs`), and what to do about it is a person's call.
    """
    _acl, _room, role, _who = await _acting_role(room_id, request)
    if role is None or not role.can_manage:
        raise HTTPException(status_code=403,
                            detail="archiving a room needs admin or owner")
    registry = rooms()
    descriptor = registry.descriptor(room_id)
    if descriptor.implicit:
        if not body.archived:
            raise HTTPException(
                status_code=404,
                detail=f"room {room_id!r} has no record and is not archived: "
                       f"there is nothing to bring back")
        # A room listed as implicit is archived like any other, and stays so.
        # Until 6 October 2026 this was a 404 ("declare it first"): the person
        # archived, the room had no mark to keep, and the next listing showed it
        # again. Declared as itself — the same thing the operator's door does,
        # and what the implicit descriptor already says — then marked.
        registry.declare(descriptor)
    return _describe_room(registry.archive(room_id, archived=body.archived),
                          role=role, with_members=True)

# ── deleting a room (MICRO «spazio 3D 2», Parte 6 — E.D., 16 Oct 2026) ───────
#
# Until today there was no deletion, on purpose: archiving is a mark, and
# «Deletion, if it is ever wanted, is a separate act with a separate name and a
# confirmation» (`RoomRegistry.archive`). This is that act, with those three
# properties:
#
# * **its own name and its own door** — `DELETE /v1/rooms/{id}`, for the room's
#   OWNER and the NODE OPERATOR (`app/operators.py`) only. A room admin hands
#   out roles; whether the room exists at all is not theirs to decide;
# * **a confirmation**, the room id repeated in the body (`{"confirm": id}`),
#   the same typed confirmation the operator's archive asks;
# * **the bytes stay.** Assets are content-addressed and shared across rooms
#   (`app/assets.py`): they may have other roads, be reused or filtered. What the
#   room leaves behind is written down instead — an asset no other room holds
#   becomes an ORPHAN in its `asset_homes` record, with the date and the room it
#   came from, listed by `GET /v1/admin/assets/orphans` and deleted, one at a
#   time and by a person, through `DELETE /v1/admin/assets/{ref}`.
#
# A read never opens a room (`_room_to_read`), and neither does this: the room
# is found from the DURABLE facts (its record, its container), never through
# `rooms().get`, so a ghost working copy built by a read in another build is
# neither what makes a room deletable nor something left behind.


class RoomDeleteIn(BaseModel):
    #: the room id, typed again. Missing or different → 400: a DELETE that a
    #: stray click or a wrong row can send is not consent.
    confirm: str = Field(default="", description="the room id, repeated")
    #: False (il default): nel cestino, da cui si riprende per 30 giorni.
    #: True: via davvero — solo per una stanza che è GIÀ nel cestino.
    for_good: bool = Field(default=False, description=(
        "remove for good a room that is already in the trash; without it the "
        "room goes into the trash"))


class RoomDeletedAsset(BaseModel):
    """One asset the room held, and what became of it — never deleted."""

    ref: str
    #: True when no other room holds it and the corpus does not document it:
    #: it is in `GET /v1/admin/assets/orphans` from now
    orphan: bool = False
    #: the other rooms that still cite it (graph) or hold it (upload)
    still_held_by: List[str] = Field(default_factory=list)
    in_corpus: bool = False
    #: whether the asset store holds the bytes at all (a cited, missing asset
    #: is reported and never made an orphan: there is nothing to keep)
    present: bool = True


class RoomDeleted(BaseModel):
    room_id: str
    deleted_at: str
    deleted_by: Optional[str] = None
    #: `owner` or `operator` — which of the two doors let the caller through
    deleted_as: str
    #: True when every piece below went; False → `errors` says which did not
    complete: bool = True
    errors: List[str] = Field(default_factory=list)
    #: what went, piece by piece
    removed: Dict[str, Any] = Field(default_factory=dict)
    #: containers this room named that another room still names: kept
    containers_kept: List[str] = Field(default_factory=list)
    #: the assets the room held — all of them KEPT in the store
    assets: List[RoomDeletedAsset] = Field(default_factory=list)
    orphaned: List[str] = Field(default_factory=list)
    #: `.blend` backups/packages: the room's register goes, the blobs stay
    blend_blobs_kept: List[str] = Field(default_factory=list)
    #: True: è nel cestino, non cancellata — si riprende con
    #: `POST /v1/rooms/{id}/restore` fino a `purge_after`
    in_trash: bool = False
    purge_after: Optional[str] = None


def _room_is_there(room_id: str, known: Optional[set] = None) -> bool:
    """A room by its DURABLE facts: a record, or its container in the store.
    A working copy in memory is not one — it is what a read used to leave."""
    registry = rooms()
    if not registry.descriptor(room_id).implicit:
        return True
    return registry.has_container(room_id, known)


def _cited_in_rooms(exclude: Optional[str] = None) -> Dict[str, set]:
    """digest → the rooms whose graph cites it: every room's stored document
    AND its live working copy, which may cite what is not saved yet."""
    registry = rooms()
    cited: Dict[str, set] = {}
    for room_id in sorted(_room_ids()):
        if room_id == exclude:
            continue
        found = _digests_in(snapshot_store().get(
            registry.descriptor(room_id).primary_ref))
        live = registry.peek(room_id)
        if live is not None:
            found |= _digests_in(live.document)
        for ref in found:
            cited.setdefault(ref, set()).add(room_id)
    return cited


def _corpus_digests() -> Optional[set]:
    """What the resident corpus documents — or None when it will not read,
    and then nothing may be called an orphan (fail closed, as `_who_mentions`)."""
    try:
        return _digests_in(RESIDENT.read())
    except Exception:  # noqa: BLE001
        return None


def _delete_piece(errors: List[str], what: str, fn, *args):
    """One store's part of the deletion; a failure is SAID, the rest goes on."""
    try:
        return fn(*args)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{what}: {type(exc).__name__}: {exc}")
        return None


@v1.delete("/rooms/{room_id}", summary="Put a room in the trash — or, from the trash, delete it (its assets stay, as orphans)", response_model=RoomDeleted, tags=["rooms"],
           responses={400: {"description": "confirmation missing or different"},
                      403: {"description": "neither the owner nor an operator"},
                      404: {"description": "no such room"},
                      409: {"description": "somebody is connected to the room"}})
async def delete_room(room_id: str, request: Request,
                      body: Optional[RoomDeleteIn] = Body(default=None),
                      bulk: bool = Query(default=False, description=(
                          "the explicit confirmation an operation in bulk "
                          "needs (over 20 rooms in an hour)"))
                      ) -> RoomDeleted:
    """Delete a room — its record, members, invitations, group grants, pending
    uploads, op-log, working copy and container — and **keep its assets**.

    Who: the room's **owner**, or the node's **operator**. Anybody else is 403,
    a room admin included. The body must repeat the id: `{"confirm": "<id>"}`
    (400 otherwise). A room nobody declared and with no container is 404 —
    a working copy in memory does not make it one, and none is opened here.
    A room with somebody connected is 409: their session would write the
    document back the moment they leave; they leave first.

    What is kept, and said in the answer: the assets (an asset no other room
    holds becomes an orphan, `GET /v1/admin/assets/orphans`), a container
    another room still names, and the `.blend` blobs (their register goes).
    """
    from . import access as access_module
    from . import asset_homes
    from . import uploads
    from .rooms import now_iso

    principal = authenticator.require_token(request)
    dev_mode = bool(principal.get("em_dev_mode"))
    orcid = None if dev_mode else _ws._identity(principal)
    registry = rooms()
    descriptor = registry.descriptor(room_id)
    live = registry.peek(room_id)
    try:
        there = _room_is_there(room_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=503,
            detail=f"cannot tell whether the room {room_id!r} exists right now: "
                   f"its store will not read ({type(exc).__name__})") from None
    if not there:
        # a ghost (an empty copy a read built, before 16 Oct): not a room, and
        # not left behind either, if nobody is in it and it holds nothing
        if live is not None and not live.sockets and not live.unsaved:
            registry.forget(room_id)
        raise HTTPException(status_code=404, detail=f"no room {room_id!r} here")

    # ── who: the owner, or the node's operator ───────────────────────────────
    acl = load_acl(room_id)
    owner = acl.owner
    if not owner:
        document = (live.document if live is not None
                    else snapshot_store().get(descriptor.primary_ref))
        owner = access_module.owner_from_document(document)
    is_owner = dev_mode or bool(
        orcid and owner and access_module._norm(orcid) == access_module._norm(owner))
    is_operator = ops.is_operator(principal)
    if not (is_owner or is_operator):
        raise HTTPException(
            status_code=403,
            detail=("deleting a room is for its owner or for the node's "
                    "operator — a room admin hands out roles, but whether the "
                    "room exists is not theirs to decide. Archiving "
                    "(POST …/archive) is the reversible gesture."))
    confirm = (body.confirm if body is not None else "") or ""
    if confirm != room_id:
        raise HTTPException(
            status_code=400,
            detail=(f"confirm the deletion by naming the room: send "
                    f'{{"confirm": "{room_id}"}}. A room is deleted with its '
                    f"members, invitations and history; its assets stay."))
    if live is not None and live.sockets:
        raise HTTPException(
            status_code=409,
            detail=(f"{len(live.sockets)} connection(s) are open on this room: "
                    f"a session that leaves after the deletion would write the "
                    f"document back. Leave the room (all of its sessions), then "
                    f"delete it."))

    # ── IL CESTINO (E.D., 31 ott 2026) ───────────────────────────────────────
    #
    # Il primo DELETE mette nel cestino: un segno sul registro, la copia di
    # lavoro salvata e chiusa, tutto il resto dov'era. Il secondo, con
    # `for_good`, fa quello che prima faceva il primo — e solo su una stanza
    # che nel cestino c'è già: cancellare davvero sono due gesti, sempre.
    who_key = orcid or "dev"
    for_good = bool(body is not None and body.for_good)
    as_ = "owner" if is_owner else "operator"
    if not for_good:
        if descriptor.trashed_at:
            return RoomDeleted(room_id=room_id, deleted_at=descriptor.trashed_at,
                               deleted_by=descriptor.trashed_by, deleted_as=as_,
                               in_trash=True, purge_after=trash_module.purge_after(
                                   descriptor.trashed_at))
        over = trash_module.BULK.over(who_key, rooms=1)
        if over and not bulk:
            raise HTTPException(status_code=409, detail=over)
        if live is not None:
            if live.unsaved:
                # quello che non era ancora salvato va nel cestino con lei —
                # salvato da `ws.py`, l'unico che scrive una stanza
                await _ws.keep_before_trash(live)
            async with live.lock:
                if live.sockets:
                    raise HTTPException(status_code=409,
                                        detail="somebody entered the room meanwhile: "
                                               "they leave first")
                _ws.KEEPER.forget(room_id)
                _ws.WATCHER.forget(room_id)
                live.unsaved = 0
                registry.forget(room_id)
        marked = registry.trash(room_id, by=orcid)
        trash_module.BULK.count(who_key, rooms=1)
        import logging
        logging.getLogger("stratigraph.rooms").info(
            "room %s put in the trash by %s (%s)", room_id, orcid or "dev", as_)
        return RoomDeleted(room_id=room_id, deleted_at=marked.trashed_at or "",
                           deleted_by=orcid, deleted_as=as_, in_trash=True,
                           purge_after=trash_module.purge_after(marked.trashed_at))
    if not descriptor.trashed_at:
        raise HTTPException(
            status_code=409,
            detail=(f"the room {room_id!r} is not in the trash. Deleting for "
                    f"good is the second of two gestures: put it in the trash "
                    f"first (the same call without for_good)."))
    over = trash_module.BULK.over(who_key, rooms=1)
    if over and not bulk:
        raise HTTPException(status_code=409, detail=over)
    trash_module.BULK.count(who_key, rooms=1)
    return await _purge_room(room_id, orcid=orcid, as_=as_)


async def _purge_room(room_id: str, *, orcid: Optional[str],
                      as_: str) -> RoomDeleted:
    """Via davvero: record, membri, inviti, registro delle operazioni,
    contenitore. Chiamata dal secondo DELETE e dal nodo che vuota il cestino.
    Gli asset restano (orfani, se nessun altro li tiene)."""
    from . import asset_homes
    from . import uploads
    from .rooms import now_iso

    registry = rooms()
    descriptor = registry.descriptor(room_id)
    live = registry.peek(room_id)
    acl = load_acl(room_id)
    is_owner = as_ == "owner"
    at = now_iso()
    errors: List[str] = []
    removed: Dict[str, Any] = {}

    # ── 1 · the working copy: stopped, never saved ───────────────────────────
    live_document = None
    if live is not None:
        async with live.lock:
            if live.sockets:                 # somebody came in meanwhile
                raise HTTPException(status_code=409,
                                    detail="somebody entered the room meanwhile: "
                                           "they leave first")
            _ws.KEEPER.forget(room_id)
            _ws.WATCHER.forget(room_id)
            live_document = live.document
            live.unsaved = 0                  # nothing for a late timer to keep
            registry.forget(room_id)
    DIGEST_INDEX.forget(room_id)
    removed["working_copy"] = live is not None

    # ── 2 · what the room holds, and who else holds it — asked BEFORE ────────
    refs = list(descriptor.container_refs or [room_id])
    held: set = set(_digests_in(live_document))
    for ref in refs:
        held |= _digests_in(_delete_piece(errors, f"read container {ref}",
                                          snapshot_store().get, ref))
    homes = asset_homes.ASSET_HOMES
    try:
        for key in homes.digests():
            if room_id in homes.rooms_of(key):
                held.add(f"sha256:{key}")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"asset homes: {type(exc).__name__}: {exc}")
    cited_elsewhere = _cited_in_rooms(exclude=room_id)
    corpus = _corpus_digests()
    known = registry.containers()

    # ── 3 · the room's own state, store by store ─────────────────────────────
    others = [d for d in registry.declared() if d.room_id != room_id]
    gone, kept = [], []
    for ref in refs:
        named_elsewhere = any(ref in d.container_refs for d in others) or (
            ref != room_id and (registry.rooms_store.get(ref)
                                or _ws.ACL_STORE.get(ref)))
        if named_elsewhere:
            kept.append(ref)
            continue
        delete = getattr(snapshot_store(), "delete", None)
        if delete is None:
            errors.append(f"container {ref}: this snapshot store cannot delete")
            continue
        if _delete_piece(errors, f"container {ref}", delete, ref) is not None:
            gone.append(ref)
    removed["containers"] = gone
    journal = oplog_module.journal_for(snapshot_store(), room_id)
    removed["oplog"] = bool(journal is not None and journal.path.is_file())
    if journal is not None:
        _delete_piece(errors, "oplog", journal.forget)
    removed["invites"] = len(_delete_piece(errors, "invites", invites().list,
                                           room_id) or [])
    for what, store in (("record", registry.rooms_store),
                        ("acl", _ws.ACL_STORE), ("invite_store", INVITE_STORE)):
        delete = getattr(store, "delete", None)
        if delete is None:
            errors.append(f"{what}: this store cannot delete")
            continue
        done = _delete_piece(errors, what, delete, room_id)
        if what != "invite_store":
            removed[what] = bool(done)
    removed["members"] = len(acl.members)
    removed["group_grants"] = len(acl.groups)
    pending = _delete_piece(errors, "uploads", uploads.SESSIONS.for_room,
                            room_id) or []
    for upload_id in pending:
        _delete_piece(errors, f"upload {upload_id}", uploads.SESSIONS.drop,
                      upload_id)
    removed["uploads"] = len(pending)
    blend_records = _delete_piece(errors, "blend register",
                                  BACKUPS.register.records, room_id) or []
    delete = getattr(BACKUPS.register, "delete", None)
    if blend_records and delete is not None:
        _delete_piece(errors, "blend register", delete, room_id)
    removed["blend_records"] = len(blend_records)
    # MICRO-LF2 · [scelta] the pinned versions go with the room: deleting a
    # room for good is the second of two gestures, and a pin nobody can see
    # nor delete any more would protect its files for ever
    from . import pinned as _pinned
    removed["pinned_versions"] = _delete_piece(
        errors, "pinned versions", lambda: _pinned.pins().forget_room(room_id)) or 0

    # ── 4 · the assets: kept, and the ones nobody holds now are orphans ──────
    out_assets: List[RoomDeletedAsset] = []
    orphaned: List[str] = []
    for ref in sorted(held):
        try:
            meta = ASSET_STORE.head(ref)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"asset {ref}: {type(exc).__name__}: {exc}")
            meta = None
        holders = set(cited_elsewhere.get(ref, set()))
        try:
            recorded = homes.rooms_of(ref)
        except Exception:  # noqa: BLE001
            recorded = []
        holders |= {r for r in recorded
                    if r != room_id and _room_is_there(r, known)}
        in_corpus = corpus is None or ref in corpus
        orphan = bool(meta is not None and not holders and not in_corpus)
        mark = None
        if orphan:
            mark = {"orphaned_at": at, "origin_room": room_id,
                    "deleted_by": orcid,
                    "media_type": str(meta.get("media_type") or ""),
                    "size": int(meta.get("size") or 0)}
        if mark is not None or room_id in recorded:
            successor = next((r for r in recorded if r in holders), None)
            _delete_piece(errors, f"asset home {ref}",
                          lambda: homes.release_room(ref, room_id, orphan=mark,
                                                     successor=successor,
                                                     by=orcid, at=at))
        if orphan:
            orphaned.append(ref)
        out_assets.append(RoomDeletedAsset(
            ref=ref, orphan=orphan, still_held_by=sorted(holders),
            in_corpus=bool(corpus is not None and ref in corpus),
            present=meta is not None))

    import logging
    logging.getLogger("stratigraph.rooms").info(
        "room %s deleted by %s (%s): %d asset(s) kept, %d orphaned%s",
             room_id, orcid or "dev", "owner" if is_owner else "operator",
             len(out_assets), len(orphaned),
             f"; errors: {errors}" if errors else "")
    return RoomDeleted(
        room_id=room_id, deleted_at=at, deleted_by=orcid,
        deleted_as="owner" if is_owner else "operator",
        complete=not errors, errors=errors, removed=removed,
        containers_kept=kept, assets=out_assets, orphaned=orphaned,
        blend_blobs_kept=sorted({str(r.get("sha256")) for r in blend_records
                                 if r.get("sha256")}))


# ── IL CESTINO: riprendere, vedere, vuotare (E.D., 31 ott 2026) ──────────────


@v1.post("/rooms/{room_id}/restore", summary="Take a room back from the trash", response_model=RoomOut, tags=["rooms"],
         responses={403: {"description": "neither the owner nor an operator"},
                    404: {"description": "no such room in the trash"},
                    409: {"description": "its graph is now another room's"}})
async def restore_room(room_id: str, request: Request) -> RoomOut:
    """Fuori dal cestino, com'era: membri, inviti, storia, contenitore.
    La riprende chi poteva cancellarla — il proprietario o l'operatore."""
    from . import access as access_module

    principal = authenticator.require_token(request)
    dev_mode = bool(principal.get("em_dev_mode"))
    orcid = None if dev_mode else _ws._identity(principal)
    registry = rooms()
    descriptor = registry.descriptor(room_id)
    if not descriptor.trashed_at:
        raise HTTPException(status_code=404,
                            detail=f"no room {room_id!r} in the trash here")
    owner = load_acl(room_id).owner
    is_owner = dev_mode or bool(
        orcid and owner and access_module._norm(orcid) == access_module._norm(owner))
    if not (is_owner or ops.is_operator(principal)):
        raise HTTPException(status_code=403, detail=(
            "a room comes back from the trash through its owner or the node's "
            "operator"))
    return _describe_room(registry.restore(room_id), role=Role.OWNER if is_owner else None)


class TrashedAsset(BaseModel):
    ref: str
    media_type: str = ""
    size: int = 0
    trashed_at: str = ""
    trashed_by: Optional[str] = None
    purge_after: Optional[str] = None


class TrashOut(BaseModel):
    #: i giorni che un oggetto passa nel cestino prima che il nodo lo vuoti
    days: int
    rooms: List[RoomOut] = Field(default_factory=list)
    assets: List[TrashedAsset] = Field(default_factory=list)
    #: le soglie oltre le quali un'operazione in blocco chiede conferma
    bulk_rooms: int
    bulk_bytes: int


def _trashed_assets() -> List[TrashedAsset]:
    from . import asset_homes
    out = []
    for key, mark in asset_homes.ASSET_HOMES.trashed().items():
        out.append(TrashedAsset(
            ref=f"sha256:{key}", media_type=str(mark.get("media_type") or ""),
            size=int(mark.get("size") or 0),
            trashed_at=str(mark.get("trashed_at") or ""),
            trashed_by=mark.get("trashed_by"),
            purge_after=trash_module.purge_after(mark.get("trashed_at"))))
    return sorted(out, key=lambda a: (a.trashed_at, a.ref))


@v1.get("/admin/trash", summary="What is in the trash, and until when (operators)", response_model=TrashOut, tags=["node"])
async def list_trash(request: Request) -> TrashOut:
    """Le stanze e i file nel cestino, dal più vecchio, con la data in cui il
    nodo li vuoterà da sé."""
    _require_operator(request)
    return TrashOut(
        days=trash_module.TRASH_DAYS,
        rooms=[_describe_room(d, with_members=False)
               for d in rooms().trashed()],
        assets=_trashed_assets(),
        bulk_rooms=trash_module.BULK_ROOMS, bulk_bytes=trash_module.BULK_BYTES)


async def empty_due_trash(now=None) -> Dict[str, List[str]]:
    """Il nodo vuota il cestino: SOLO quello che ci sta da più di TRASH_DAYS
    giorni. È l'unica cancellazione che il nodo fa da sé, ed è quella decisa
    il 31 ottobre: trenta giorni, poi via. Un errore su un oggetto non ferma
    gli altri; si annota e si riprova al giro dopo."""
    import logging
    from . import asset_homes
    log_ = logging.getLogger("stratigraph.trash")
    done: Dict[str, List[str]] = {"rooms": [], "assets": [], "errors": []}
    for descriptor in rooms().trashed():
        if not trash_module.due(descriptor.trashed_at, now):
            continue
        try:
            await _purge_room(descriptor.room_id, orcid=None, as_="operator")
            done["rooms"].append(descriptor.room_id)
        except Exception as exc:  # noqa: BLE001
            done["errors"].append(f"room {descriptor.room_id}: {exc}")
    homes = asset_homes.ASSET_HOMES
    due_now = {k: m for k, m in homes.trashed().items()
               if trash_module.due(m.get("trashed_at"), now)}
    # the rooms' histories asked ONCE for every file due (MICRO-LF2): one
    # question to the documents' table, not one per file; unread → each file
    # asks again on its own, and fails closed there
    from . import pinned as _pinned
    try:
        history = _pinned.history_citations(
            snapshot_store(), [f"sha256:{k}" for k in due_now]) if due_now else {}
    except Exception:  # noqa: BLE001
        history = None
    for key, mark in due_now.items():
        ref = f"sha256:{key}"
        try:
            who = _who_mentions(ref, history=history)
            if _is_named(who):
                # nel frattempo qualcuno lo cita di nuovo: torna fuori
                homes.untrash(ref)
                continue
            ASSET_STORE.delete(ref)
            homes.forget(ref)
            done["assets"].append(ref)
        except Exception as exc:  # noqa: BLE001
            done["errors"].append(f"asset {ref}: {exc}")
    if done["rooms"] or done["assets"] or done["errors"]:
        log_.info("trash emptied: %d room(s), %d asset(s)%s",
                  len(done["rooms"]), len(done["assets"]),
                  f"; errors: {done['errors']}" if done["errors"] else "")
    return done


async def _trash_sweeper() -> None:
    """Un giro ogni sei ore, il primo cinque minuti dopo l'avvio."""
    import asyncio
    await asyncio.sleep(300)
    while True:
        try:
            await empty_due_trash()
        except Exception as exc:  # noqa: BLE001
            import logging
            logging.getLogger("stratigraph.trash").warning(
                "trash: the sweep failed: %s", exc)
        await asyncio.sleep(6 * 3600)



async def _sync_partial_sweeper(first: Optional[float] = None,
                                every: Optional[float] = None) -> None:
    """I mezzi file vecchi della sincronizzazione, senza che nessuno bussi: il
    primo giro `SYNC_PARTIAL_SWEEP_FIRST` secondi dopo l'avvio (mai in mezzo
    all'accensione), poi ogni `SYNC_PARTIAL_SWEEP_EVERY`. Il giro gira in un
    thread (è una lettura di cartella e qualche unlink, ma su una scheda SD
    lenta non tiene fermo il ciclo degli eventi), e un mezzo file che si sta
    scrivendo non lo tocca: `SyncPartials.sweep` salta quelli `claim`ati."""
    import asyncio
    import logging
    from . import uploads
    await asyncio.sleep(uploads.SYNC_PARTIAL_SWEEP_FIRST if first is None else first)
    while True:
        try:
            await asyncio.to_thread(uploads.sweep_round)
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("stratigraph.sync").warning(
                "half-arrived files: the sweep failed: %s", exc)
        await asyncio.sleep(uploads.SYNC_PARTIAL_SWEEP_EVERY if every is None else every)


# ── the invite link ──────────────────────────────────────────────────────────
#
# The link is the invitation, the ORCID is the identity, the ACL is the role.
# See `app/invites.py` for why each of the three does exactly one job.


class InviteIn(BaseModel):
    role: str = Field(default="viewer", description="viewer or editor")
    #: how long the link lives. 0 or null = no expiry, which a caller has to ask
    #: for rather than get by forgetting.
    ttl_seconds: Optional[int] = Field(default=None)
    max_uses: Optional[int] = Field(default=None)


class InviteOut(BaseModel):
    token_id: str
    room_id: str
    role: str
    state: str
    created_by: Optional[str] = None
    created_at: Optional[str] = None
    expires_at: Optional[int] = None
    max_uses: Optional[int] = None
    uses: int = 0
    revoked_at: Optional[str] = None
    accepted_by: List[str] = Field(default_factory=list)
    #: the token, **only in the answer that created it**. It is not stored (the
    #: record keeps a sha256), so this is the one moment it exists to be copied.
    token: Optional[str] = None


class JoinIn(BaseModel):
    token: str


class JoinOut(BaseModel):
    room_id: str
    title: str
    role: str
    #: True when the ACL already granted this person as much or more, and the
    #: invitation therefore changed nothing. An invite never demotes.
    already_had: bool = False


def _invite_out(invite: Any, *, token: Optional[str] = None) -> InviteOut:
    return InviteOut(**invite.as_public(), token=token)


@v1.post("/rooms/{room_id}/invites", summary="Create an invitation link to a room", response_model=InviteOut, status_code=201,
         tags=["rooms"])
async def create_invite(room_id: str, body: InviteIn,
                        request: Request) -> InviteOut:
    """Mint a shareable link that offers a role in this room.

    Who may do it: `may_assign`, unchanged — whoever could not grant the role by
    hand cannot grant it by URL either (`invites.offerable`). And a link may only
    ever carry `viewer` or `editor`: an owner or an admin is somebody a person
    hands the room to.
    """
    _acl, _room, role, who = await _acting_role(room_id, request)
    wanted = parse_offer(body.role)
    if wanted is None:
        raise HTTPException(status_code=400,
                            detail=f"unknown role {body.role!r}: expected "
                                   f"viewer or editor")
    refusal = offerable(role, wanted)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    ttl = body.ttl_seconds
    invite, token = invites().mint(
        room_id, wanted, created_by=who,
        ttl_seconds=(ttl if ttl else None) if ttl is not None else None,
        max_uses=body.max_uses)
    return _invite_out(invite, token=token)


@v1.get("/rooms/{room_id}/invites", summary="The invitation links of a room", response_model=List[InviteOut], tags=["rooms"])
async def list_invites(room_id: str, request: Request) -> List[InviteOut]:
    """Which links are out there, and in what state. Admin and owner only — a
    list of invitations is a list of who was asked to join an unpublished study.

    No secrets in the answer: the store never had them.
    """
    _acl, _room, role, _who = await _acting_role(room_id, request)
    if role is None or not role.can_manage:
        raise HTTPException(status_code=403,
                            detail="reading the invitations needs admin or owner")
    return [_invite_out(invite) for invite in invites().list(room_id)]


@v1.delete("/rooms/{room_id}/invites/{token_id}", summary="Revoke an invitation link", response_model=InviteOut,
           tags=["rooms"])
async def revoke_invite(room_id: str, token_id: str,
                        request: Request) -> InviteOut:
    """Stop a link. The record stays, marked `revoked`: an invitation that was
    live is a thing that happened, and deleting the row would erase the answer."""
    _acl, _room, role, _who = await _acting_role(room_id, request)
    if role is None or not role.can_manage:
        raise HTTPException(status_code=403,
                            detail="revoking an invitation needs admin or owner")
    invite = invites().revoke(room_id, token_id)
    if invite is None:
        raise HTTPException(status_code=404,
                            detail=f"no invitation {token_id!r} in this room")
    return _invite_out(invite)


# ── WHO SEES THE STUDY: its visibility and its embargo, in its header ───────
#
# C1 of MICRO-DOVE-LAVORI (5 Oct 2026): «Create a collaborative room…» in EM
# Tools asks three things — the name, who takes part, who sees — and the third
# has no door until now. `Room.visibility` and `Room.embargo` READ the header
# of the study (`rooms.py`); nothing wrote it but a file somebody prepared. The
# room's managers (admin, owner) write it here; the document is kept at once.

class StudyAccessIn(BaseModel):
    visibility: Optional[str] = Field(
        default=None, description="restricted (the default) or public")
    #: an ISO date; "" clears it; absent leaves it as it is
    embargo: Optional[str] = Field(default=None)


class StudyAccessOut(BaseModel):
    room_id: str
    visibility: str
    embargo: Optional[str] = None


def _study_access(room_id: str, room) -> StudyAccessOut:
    header = room.document.get("header") or {}
    embargo = header.get("embargo") or header.get("embargo_until") or None
    return StudyAccessOut(room_id=room_id, visibility=room.visibility,
                          embargo=str(embargo) if embargo else None)


@v1.get("/rooms/{room_id}/study-access", summary="Who may see the study: visibility and embargo", response_model=StudyAccessOut,
        tags=["access"])
async def get_study_access(room_id: str, request: Request) -> StudyAccessOut:
    """Who sees this study: its visibility and its embargo. Any role."""
    _acl, room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403, detail="you have no role in this room")
    return _study_access(room_id, room)


@v1.put("/rooms/{room_id}/study-access", summary="Change who may see the study", response_model=StudyAccessOut,
        tags=["access"])
async def set_study_access(room_id: str, body: StudyAccessIn,
                           request: Request) -> StudyAccessOut:
    """Write who sees the study into its header: admin and owner only, the same
    managers who hand out roles. `restricted` stays the default and anything
    else than `public` is refused, not guessed."""
    _acl, room, role, _who = await _acting_role(room_id, request)
    if role is None or not role.can_manage:
        raise HTTPException(status_code=403,
                            detail="who sees the study is decided by its admin or owner")
    visibility = None
    if body.visibility is not None:
        visibility = str(body.visibility).strip().lower()
        if visibility not in ("restricted", "public"):
            raise HTTPException(status_code=400,
                                detail=f"unknown visibility {body.visibility!r}: "
                                       f"expected restricted or public")
    embargo = None if body.embargo is None else str(body.embargo).strip()
    if embargo:
        import datetime as _dt
        try:
            _dt.date.fromisoformat(embargo[:10])
        except ValueError:
            raise HTTPException(status_code=400,
                                detail=f"the embargo {embargo!r} is not a date "
                                       f"(YYYY-MM-DD)") from None
    await _ws.keep_study_access(room, visibility=visibility, embargo=embargo)
    return _study_access(room_id, room)


@v1.post("/join", summary="Accept an invitation link and enter the room", response_model=JoinOut, tags=["rooms"])
async def join_by_link(body: JoinIn, request: Request) -> JoinOut:
    """Accept an invitation: the link says which room, the token says who invited
    you, and **the ORCID has to be yours**.

    The three refusals, and they are three different sentences on purpose:

    * **no identity** → 401. A link is not a credential; it opens a door that
      still asks who you are. (Dev mode has no identities at all, so there is
      nobody to write into an ACL — it is refused there too, which is the honest
      answer rather than granting an anonymous editor.)
    * **the link is not live** → 403 with the state: not valid, revoked, expired,
      used up. Not 404: whether a token exists is not something a caller who
      guessed one should learn.
    * **it worked** → the role is WRITTEN INTO THE ACL and the answer says what
      it is. From then on the ACL is the only thing anybody reads.

    And it never demotes: somebody who is already an editor keeps editing after
    following a viewer link. An invitation is an offer of access, not a statement
    about what somebody's access should be reduced to.
    """
    orcid, dev_mode = _caller_identity(request)
    if not orcid:
        raise HTTPException(
            status_code=401,
            detail=("an invitation opens the door; you still have to say who you "
                    "are. Log in with ORCID and follow the link again."
                    if not dev_mode else
                    "this instance has no identities (dev mode, no OIDC): there "
                    "is nobody to add to the room's access list"))
    invite, refusal = invites().resolve(body.token)
    if invite is None:
        raise HTTPException(status_code=403, detail=refusal or "not a valid invitation")

    offered = parse_offer(invite.role) or Role.VIEWER
    acl = load_acl(invite.room_id)
    held = acl.role_for(orcid, groups_of=groups().expander())
    already = held is not None and held.rank >= offered.rank
    if not already:
        acl.members[orcid] = offered
        # a role given HERE, by an invitation of this node: it stops following
        # the node it arrived from, and the person is no longer absent (1 Jan
        # 2027 — measured: the provenance stayed, and the next delivery would
        # have put the role back to what the sender said)
        acl.granted_here(orcid)
        save_acl(invite.room_id, acl)
    invites().record_use(invite, orcid)
    descriptor = rooms().descriptor(invite.room_id)
    return JoinOut(room_id=invite.room_id, title=descriptor.title,
                   role=(held or offered).value if already else offered.value,
                   already_had=already)


# ── the NODE's scope: everything, for whoever looks after the node ───────────
#
# Two scopes on one contract, and the split is the point:
#
#   owner-scope     `/v1/rooms/…`        — my room, gated by my role IN it
#   operator-scope  `/v1/admin/…`        — every room, gated by a capability
#                                          granted OUTSIDE every room
#
# The endpoints below add no policy of their own: they read the same registry,
# the same ACLs and the same asset store the room routes read, and they call the
# same `RoomRegistry.archive`. What they add is REACH — and the price of reach is
# a capability an owner cannot give themselves (`app/operators.py`).
#
# Console-ready on purpose: plain JSON, one request per panel, because both faces
# consume it — the node console shipped in `app/node_admin/` and whatever an
# operator writes in a terminal.


def _require_operator(request: Request) -> Optional[str]:
    """The caller, if they may act on the node. 403 with the remedy otherwise."""
    principal = authenticator.require_token(request)
    if not ops.is_operator(principal):
        raise HTTPException(status_code=403, detail=ops.refusal())
    if principal.get("em_dev_mode"):
        return None
    return identity_of(principal)


class NodeWhoAmI(BaseModel):
    operator: bool
    orcid: Optional[str] = None
    #: how this node recognises one — so the console can say what is missing
    #: rather than showing an empty page
    capability: str = ""
    auth: str = ""


class StorageRoom(BaseModel):
    room_id: str
    #: digests this room's document points at
    assets: int = 0
    #: …and how many of those the asset store actually holds
    present: int = 0
    missing: List[str] = Field(default_factory=list)
    declared: bool = False
    archived_at: Optional[str] = None
    missing_refs: List[str] = Field(default_factory=list)
    #: bytes of the files present (30 Oct 2026: the console shows space, not
    #: only counts). A file shared by two rooms counts in both.
    bytes: int = 0


class BlockedReturn(BaseModel):
    """An archived room whose graph a live room has taken meanwhile.

    The state that WILL produce a 409 the next time somebody tries to bring the
    archived room back — and an operator should learn it from the report, not from
    somebody else's refusal. Everything needed to act is here: which room is
    asleep, which graph it still claims as its own, and who is on it now.
    """
    room_id: str
    graph: str
    taken_by: str


class StorageOut(BaseModel):
    asset_store: str
    snapshot_store: str
    room_store: str
    #: every digest the store holds that no room's document mentions. An orphan
    #: is not deleted here: it is NAMED, and what to do about it is a decision.
    orphan_assets: List[str] = Field(default_factory=list)
    #: …and the same discipline for a lifecycle knot: NAMED, never untied here.
    #: Untying it means either moving somebody's room to another container or
    #: taking a graph off a live room, and neither is a report's business.
    blocked_returns: List[BlockedReturn] = Field(default_factory=list)
    rooms: List[StorageRoom] = Field(default_factory=list)
    #: what a stranger WITHOUT A KEY can do with the asset bucket, measured at
    #: start (MICRO-DTC3): `{private, anonymous_read, anonymous_list, detail,
    #: checked_at, endpoint, bucket, required}`. The bucket is private by rule;
    #: `private: false` here means every byte is readable around the gate.
    #: None when the store is not a bucket (a directory, memory).
    bucket_privacy: Optional[Dict[str, Any]] = None


@v1.get("/admin/whoami", summary="Am I an operator of this node?", response_model=NodeWhoAmI, tags=["node"])
async def node_whoami(request: Request) -> NodeWhoAmI:
    """Am I an operator? Answered WITHOUT a 403, because the console asks this
    before it draws anything: a page that shows an error where it could show
    "you are not an operator, here is who grants it" teaches people to reload."""
    principal = authenticator.require_token(request)
    is_op = ops.is_operator(principal)
    who = None if principal.get("em_dev_mode") else identity_of(principal)
    return NodeWhoAmI(operator=is_op, orcid=who, capability=ops.describe(),
                      auth=authenticator.settings.describe())


# ══════════════════════════════════════════════════════════════════════════════
# THE PEOPLE OF THE NODE — the console's «Persone» (E.D., 30 October 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# Who the node knows, with which profile, and whether they can sign in in the
# field. Operators only, like the rest of `/v1/admin`. The rules are in
# `app/people.py` (profiles) and `app/keycloak_admin.py` (accounts, passwords).

class KeycloakFacts(BaseModel):
    exists: Optional[bool] = None
    enabled: Optional[bool] = None
    orcid_linked: Optional[bool] = None
    password: Optional[bool] = None


class PersonOut(BaseModel):
    orcid: str
    name: str = ""
    #: `super` · `creator` · `user`
    profile: str = "user"
    #: where the profile comes from: `deployment` (realm role or EM_OPERATORS —
    #: shown, not changed here), `register` (the console), `default`
    profile_source: str = "default"
    test: bool = False
    #: in the node's register (`people.json`)
    registered: bool = False
    #: in the accredited list file (`EM_ACCREDITED_FILE`)
    listed: bool = False
    rooms: int = 0
    rooms_owned: List[str] = Field(default_factory=list)
    groups: List[str] = Field(default_factory=list)
    added_by: Optional[str] = None
    added_at: Optional[str] = None
    #: E.D., 26 Dec 2026 — `orcid` (verified with ORCID on this node) ·
    #: `attested` (a node on the trust list says so: `verified_by`) ·
    #: `unverified` (nobody did: shown wherever the name appears) · `corrected`
    #: (the iD was wrong: `corrected_to`) · `unknown` (not in the register)
    verification: str = "unknown"
    verified_by: Optional[str] = None
    verified_at: Optional[str] = None
    #: added knowingly without a network («I know who this is, I cannot
    #: verify»), by whom and when — history, kept after the attestation
    unverified_declared: bool = False
    unverified_at: Optional[str] = None
    #: on an institutional node: the field node that presented this iD, and
    #: when (the panel says both beside the click that reconciles them)
    presented_by: Optional[str] = None
    presented_at: Optional[str] = None
    #: E.D., 29 Dec 2026 — how the field added them (`field_code` | `by_hand`),
    #: who on the field declared the iD and when: shown beside the click
    presented_how: Optional[str] = None
    presented_declared_by: Optional[str] = None
    presented_declared_at: Optional[str] = None
    corrected_to: Optional[str] = None
    #: E.D., 28 Dec 2026 — where the name comes from: `orcid` (kept from an
    #: ORCID sign-in, refreshed by the next) · `hand` (written in the console:
    #: no sign-in overwrites it) · null (before 28 Dec 2026, a package, the
    #: accredited list: a sign-in fills it only when empty)
    name_from: Optional[str] = None
    #: the entry was created by an ORCID sign-in, not by a person: it keeps the
    #: name and nothing else (not accredited, not «on the node»)
    added_at_sign_in: Optional[str] = None
    #: UTENTE DI COLLAUDO (E.D., 1 gen 2027, `app/trial.py`): segnato dal gestore
    #: (`trial`: `{at, by, why}`), o un iD di prova, che lo è per definizione
    #: (`trial: {"by_definition": true}`). Password più corta, e su un
    #: istituzionale la porta della password per lui soltanto
    trial_user: bool = False
    trial: Optional[Dict[str, Any]] = None
    #: il minimo della password di QUESTA persona: quello del nodo, o quello
    #: del campo per un utente di collaudo (`field_entry.min_length_for`)
    password_min_length: int = 8
    #: IL NOME CHE VIAGGIA COME PROPOSTA (1 gen 2027, `app/travelling.py` §5):
    #: il nome che ORCID dà a questa persona su un altro nodo, in attesa del
    #: gesto del gestore — `{name, current, source: "orcid", from, at,
    #: arrived_at, waiting, door: {name, new_words, lost_words, it, en},
    #: same_name: null | {reason: "same_name", people, it, en}}`. null: nessuna
    name_proposal: Optional[Dict[str, Any]] = None
    #: la proposta che il gestore ha lasciato, e che non torna finché il nome
    #: non cambia ancora: `{name, at, by}`
    name_left: Optional[Dict[str, Any]] = None
    keycloak: Optional[KeycloakFacts] = None
    notes: List[str] = Field(default_factory=list)


class PeopleOut(BaseModel):
    people: List[PersonOut] = Field(default_factory=list)
    #: how the server reaches Keycloak, or why it cannot
    keycloak: str = ""
    keycloak_ready: bool = False
    #: `editors` or `anyone`
    create_policy: str = "editors"
    test_people: bool = False
    you: Optional[str] = None
    #: how many people in each state of `PersonOut.verification`
    verification: Dict[str, int] = Field(default_factory=dict)
    #: quanti utenti di collaudo (E.D., 1 gen 2027): lo stesso numero della carta
    trial_users: int = 0
    #: the sentence the register says beside a person not verified: it
    #: discourages, it does not forbid (E.D., 26 Dec 2026)
    unverified_note: str = people_module.UNVERIFIED_NOTE


class PersonIn(BaseModel):
    name: Optional[str] = None
    profile: Optional[str] = Field(default=None, description="super · creator · user")
    #: «I know who this is, there is no network, I cannot verify» (E.D., 26 Dec
    #: 2026). The person is registered as not verified, said in the answer, and
    #: reconciled at the first contact with the institutional node. Ignored, with
    #: a note, for somebody already verified or attested.
    unverified: bool = Field(default=False, description=(
        "true: added knowingly without a network — not verified, discouraged, "
        "never forbidden"))


class PasswordIn(BaseModel):
    password: str
    temporary: bool = True


class PersonRemoved(BaseModel):
    orcid: str
    removed: bool
    rooms_left: List[str] = Field(default_factory=list)
    #: rooms this person OWNS: not touched — they need a new owner (rescue)
    rooms_owned: List[str] = Field(default_factory=list)
    groups_left: List[str] = Field(default_factory=list)
    keycloak: str = ""
    #: still in the accredited list file, which the console does not edit
    still_listed: bool = False


def _all_acls() -> Dict[str, Acl]:
    ids = set(_room_ids())
    lister = getattr(ACL_STORE, "ids", None)
    if callable(lister):
        try:
            ids |= set(lister())
        except Exception:  # noqa: BLE001 — a listing that fails lists less
            pass
    return {room_id: load_acl(room_id) for room_id in sorted(ids)}


def _listed_ids() -> frozenset:
    try:
        return accredited_module.accredited_ids() or frozenset()
    except (OSError, accredited_module.AccreditedListError):
        return frozenset()


def _deployment_profile(orcid: str) -> Optional[str]:
    if orcid in set(ops.operators()):
        return "super"
    return None


def _person_view(orcid: str, person: Optional["people_module.Person"], acls: Dict[str, Acl],
                 group_map: Dict[str, Any], listed: frozenset,
                 trusted: Optional[frozenset] = None) -> PersonOut:
    rooms_in = 0
    owned: List[str] = []
    for room_id, acl in acls.items():
        if acl.owner == orcid:
            owned.append(room_id)
            rooms_in += 1
        elif orcid in acl.members:
            rooms_in += 1
    in_groups = sorted(g.id for g in group_map.values() if g.has(orcid))
    deployment = _deployment_profile(orcid)
    if deployment:
        profile, source = deployment, "deployment"
    elif person is not None:
        profile, source = person.profile, "register"
    else:
        profile, source = "user", "default"
    return PersonOut(
        orcid=orcid, name=(person.name if person else ""), profile=profile,
        profile_source=source, test=bool(person and person.test) or people_module.is_test_orcid(orcid),
        registered=person is not None, listed=orcid in listed, rooms=rooms_in,
        rooms_owned=sorted(owned), groups=in_groups,
        added_by=person.added_by if person else None,
        added_at=person.added_at if person else None,
        verification=people_module.verification(person, trusted=trusted),
        verified_by=person.verified_by if person else None,
        verified_at=person.verified_at if person else None,
        unverified_declared=bool(person and person.unverified_at),
        unverified_at=person.unverified_at if person else None,
        presented_by=person.presented_by if person else None,
        presented_at=person.presented_at if person else None,
        presented_how=person.presented_how if person else None,
        presented_declared_by=person.presented_declared_by if person else None,
        presented_declared_at=person.presented_declared_at if person else None,
        corrected_to=person.corrected_to if person else None,
        name_from=person.name_from if person else None,
        added_at_sign_in=person.added_at_sign_in if person else None,
        trial_user=people_module.is_trial_user(person),
        trial=_trial_view(person),
        password_min_length=(field_entry_module.FIELD_MIN_LENGTH
                             if people_module.is_trial_user(person)
                             else field_entry_module.min_length()),
        name_proposal=_name_proposal_view(person),
        name_left=({"name": person.name_left, "at": person.name_left_at, "by": person.name_left_by}
                   if person is not None and person.name_left else None))


def _name_proposal_view(person: Optional["people_module.Person"]) -> Optional[Dict[str, Any]]:
    if person is None or not person.name_proposal:
        return None
    from . import travelling as travelling_module
    return travelling_module.proposal_view(person)


def _trial_view(person: Optional["people_module.Person"]) -> Optional[Dict[str, Any]]:
    if not people_module.is_trial_user(person):
        return None
    if person.trial_at:
        return {"at": person.trial_at, "by": person.trial_by, "why": person.trial_why,
                "by_definition": people_module.is_test_orcid(person.orcid)}
    return {"by_definition": True}


def _super_count(register: Dict[str, Any]) -> int:
    supers = {o for o, p in register.items() if p.profile == "super"}
    supers |= set(ops.operators())
    return len(supers)


class NameOut(BaseModel):
    """Un iD e il nome che il nodo gli sa mettere accanto. Niente altro."""

    orcid: str
    #: vuoto quando il nodo non sa chi sia: **non si indovina**, e un elenco
    #: con un nome vuoto è più utile di uno che travesta l'iD da nome.
    name: str = ""
    #: il nodo lo conosce davvero (registro o lista degli accreditati)
    known: bool = False
    #: E.D., 26 dic 2026 — se l'iD è verificato, come lo dice il registro:
    #: `orcid` · `attested` · `unverified` · `corrected` · `unknown`. Una firma
    #: di una persona `unverified` vale come le altre, e chi la mostra lo dice
    verification: str = "unknown"
    #: l'iD era sbagliato ed è stato corretto in questo: la firma resta
    #: com'era, e chi la legge sa a chi va
    corrected_to: Optional[str] = None


class NamesOut(BaseModel):
    """I nomi che il nodo sa dire.

    Serve a due cose che fino a oggi costringevano a digitare un iD a mano o a
    mostrarlo tale e quale: offrire il responsabile in un elenco invece di
    farlo scrivere, e scrivere «Enzo Cocca» dove c'era `0000-0003-…`.

    **Solo nomi.** Niente profili, niente ruoli, niente appartenenze: quelle
    stanno in `/v1/admin/people` e le vede un operatore. Qui c'è il minimo che
    serve a non far leggere un numero a un essere umano.
    """

    people: List[NameOut] = Field(default_factory=list)
    #: VERO quando la domanda era «questi iD», falso quando era «chi conosci»
    asked: bool = False


@v1.get("/people", summary="The names this node can put to an iD",
        response_model=NamesOut, tags=["node"])
def node_names(request: Request,
               ids: str = Query(default="",
                                description="iD separati da virgola. Vuoto: "
                                            "l'elenco di chi il nodo conosce, "
                                            "per offrirlo invece di farlo "
                                            "digitare.")) -> NamesOut:
    """Chi è, dietro un iD.

    Chiesta da chi mostra le persone e non le amministra: la linguetta «da
    quando non guardavi», un elenco da cui scegliere il responsabile di un
    deposito, pyArchInit che da `/changes` riceve degli iD e vorrebbe scrivere
    dei nomi (Enzo Cocca, 30 nov 2026: «per i colleghi oggi ho solo l'ORCID»).

    **Serve un token**, perché un elenco di nomi è un dato personale e non una
    vetrina. Un iD che il nodo non conosce torna con il nome vuoto e
    `known: false`, invece di sparire dall'elenco: chi ha chiesto dieci iD
    deve riaverne dieci, o dovrebbe indovinare quale è caduto.
    """
    _caller(request)
    register = people_module.registry().all()
    trusted = people_module.trusted_node_names()

    def _vista(orcid: str) -> NameOut:
        person = register.get(orcid)
        return NameOut(orcid=orcid, name=(person.name if person else ""),
                       known=bool(person) or orcid in _listed_ids(),
                       verification=people_module.verification(person, trusted=trusted),
                       corrected_to=person.corrected_to if person else None)

    chiesti = [people_module.normalize(x) or x.strip()
               for x in (ids or "").split(",") if x.strip()]
    if chiesti:
        return NamesOut(people=[_vista(o) for o in chiesti], asked=True)
    tutti = sorted(set(register) | set(_listed_ids()))
    return NamesOut(people=[_vista(o) for o in tutti if o])


@v1.get("/admin/people", summary="Everybody this node knows, with their profile (operators)",
        response_model=PeopleOut, tags=["node"])
def node_people(request: Request, keycloak: bool = False) -> PeopleOut:
    """The people of the node: the register, the accredited list, the operators
    the deployment names, and everybody who holds a role in a room or a group.
    `?keycloak=true` adds what Keycloak knows of each (one more call each)."""
    caller = _require_operator(request)
    register = people_module.registry().all()
    acls = _all_acls()
    group_map = groups().all()
    listed = _listed_ids()
    everybody: set = set(register) | set(listed) | set(ops.operators())
    for acl in acls.values():
        if acl.owner:
            everybody.add(acl.owner)
        everybody |= set(acl.members)
    for g in group_map.values():
        everybody |= set(g.members)
    kc = keycloak_admin.admin()
    trusted = people_module.trusted_node_names()
    out = [_person_view(o, register.get(o), acls, group_map, listed, trusted)
           for o in sorted(x for x in everybody if x)]
    if keycloak and kc.configured():
        for p in out:
            p.keycloak = KeycloakFacts(**kc.facts(p.orcid))
            if p.keycloak.orcid_linked and p.verification in ("unverified", "unknown"):
                p.verification = "orcid"
    counts: Dict[str, int] = {}
    for p in out:
        counts[p.verification] = counts.get(p.verification, 0) + 1
        if p.verification == "unverified":
            p.notes.append("not verified: see unverified_note")
    return PeopleOut(people=out, keycloak=kc.describe(), keycloak_ready=kc.configured(),
                     create_policy=people_module.create_policy(),
                     test_people=people_module.test_people_allowed(), you=caller,
                     verification=counts,
                     trial_users=sum(1 for p in out if p.trial_user))


@v1.put("/admin/people/{orcid}", summary="Add a person by ORCID, or change their name or profile (operators)",
        response_model=PersonOut, tags=["node"])
def node_put_person(orcid: str, body: PersonIn, request: Request) -> PersonOut:
    """Add a person to the node, or change them. The profile is chosen
    explicitly; a person added without one is a `user`.

    Refused: an iD that is not one (check digit); a test iD on a node without
    test people; a change to the caller's OWN profile (the capability is not
    self-granted); demoting the last super-administrator; changing a profile
    the deployment fixes (EM_OPERATORS, realm roles)."""
    caller = _require_operator(request)
    key = people_module.valid_orcid(orcid)
    if not key:
        # the check digit comes first: an iD shaped like a test one but with a
        # wrong digit is a wrong iD, and saying "turn on test people" would send
        # the reader to fix the node instead of the iD.
        normalised = accredited_module.normalize(orcid)
        shaped_like_a_test_iD = bool(normalised) and people_module.is_test_orcid(
            normalised) and accredited_module.check_digit_ok(normalised)
        detail = ("test iDs (0000-0000-…) are accepted only on a node with test people "
                  "(EM_ALLOW_TEST_PEOPLE)") if shaped_like_a_test_iD else (
                      f"{orcid!r} is not an ORCID iD (check digit)")
        raise HTTPException(status_code=400, detail=detail)
    if body.profile is not None and body.profile not in people_module.PROFILES:
        raise HTTPException(status_code=400, detail="profile is one of: super, creator, user")
    reg = people_module.registry()
    register = reg.all()
    existing = register.get(key)
    current = _deployment_profile(key) or (existing.profile if existing else "user")
    wanted = body.profile or current
    if body.profile is not None and wanted != current:
        if caller and key == caller:
            raise HTTPException(status_code=403, detail=(
                "your own profile is changed by another super-administrator: the "
                "capability to look after a node is never self-granted"))
        if _deployment_profile(key):
            raise HTTPException(status_code=409, detail=(
                "this person's profile is set by the deployment (EM_OPERATORS or a "
                "realm role) and is changed there, not in the console"))
        if current == "super" and wanted != "super" and _super_count(register) <= 1:
            raise HTTPException(status_code=409, detail=(
                "this is the last super-administrator of the node: give the profile "
                "to somebody else first, or the node is left with nobody to look after it"))
    person = existing or people_module.Person(key, added_by=caller)
    if body.name is not None:
        # a name written here is a CORRECTION: no ORCID sign-in overwrites it
        person.name = body.name.strip()
        person.name_from = "hand"
        # il gestore ha scritto proprio il nome proposto: la proposta è fatta
        from . import travelling as travelling_module
        travelling_module.settle(person)
    if person.added_at_sign_in:
        # somebody who looks after the node wrote this entry: from now on it is
        # one of theirs, not only the trace of a sign-in
        person.added_at_sign_in = None
        if not person.added_by:
            person.added_by = caller
    person.profile = wanted
    person.test = people_module.is_test_orcid(key)
    trusted = people_module.trusted_node_names()
    before = people_module.verification(person, trusted=trusted)
    declared_now = False
    if body.unverified and before in ("orcid", "attested", "corrected"):
        declared_note = (f"already {before}"
                         + (f" (by «{person.verified_by}»)" if before == "attested" else "")
                         + ": the «not verified» mark is not set")
    else:
        declared_note = ""
        if body.unverified and not person.unverified_at:
            person.unverified_at = people_module._now()
            person.unverified_by = caller
            declared_now = True
    reg.put(person)
    view = _person_view(key, person, _all_acls(), groups().all(), _listed_ids(), trusted)
    if declared_note:
        view.notes.append(declared_note)
    if view.verification == "unverified":
        view.notes.append(people_module.UNVERIFIED_NOTE)
    kc = keycloak_admin.admin()
    if kc.configured():
        try:
            made = kc.ensure_user(key, person.name, test=person.test)
            view.notes.append("account created in Keycloak" if made["created"]
                              else "Keycloak account up to date")
            view.keycloak = KeycloakFacts(**kc.facts(key))
        except keycloak_admin.KeycloakError as exc:
            view.notes.append(f"Keycloak: {exc}")
    else:
        view.notes.append("Keycloak is not reachable from the server: the account is "
                          "created by dev-stack/accredit.sh")
    people_module.log_event("person.put", by=caller, orcid=key, profile=wanted,
                            **({"unverified": True} if declared_now else {}))
    return view


@v1.delete("/admin/people/{orcid}", summary="Take a person off the node (operators)",
           response_model=PersonRemoved, tags=["node"])
def node_remove_person(orcid: str, request: Request) -> PersonRemoved:
    """Take somebody off the node: out of the register, out of every room where
    they hold a role of their own, out of every group, and their Keycloak account
    disabled (not deleted — what they signed stays signed by their iD).

    Rooms they OWN are not touched and are listed: such a room needs a new owner,
    which is what `PUT /v1/admin/rooms/{id}/owner` is for."""
    caller = _require_operator(request)
    key = accredited_module.normalize(orcid) or ""
    if caller and key == caller:
        raise HTTPException(status_code=403, detail="you cannot take yourself off the node")
    reg = people_module.registry()
    register = reg.all()
    if _deployment_profile(key):
        raise HTTPException(status_code=409, detail=(
            "this person is an operator named by the deployment (EM_OPERATORS): "
            "they leave the node there, not in the console"))
    existing = register.get(key)
    if existing and existing.profile == "super" and _super_count(register) <= 1:
        raise HTTPException(status_code=409, detail="this is the last super-administrator of the node")
    removed = reg.remove(key)
    # il mio account qui (1 gen 2027): una persona tolta perde anche l'immagine
    from . import my_account as my_account_module
    if my_account_module.PICTURES.remove(key):
        people_module.log_event("person.picture_removed", by=caller, orcid=key)
    left, owned = [], []
    for room_id, acl in _all_acls().items():
        if acl.owner == key:
            owned.append(room_id)
        if key in acl.members:
            acl.take_out(key, by=caller)      # remembered: it travels (1 Jan 2027)
            save_acl(room_id, acl)
            left.append(room_id)
    gone_from = []
    registry_g = groups()
    for g in registry_g.all().values():
        if g.remove(key):
            registry_g.put(g)
            gone_from.append(g.id)
    kc = keycloak_admin.admin()
    kc_note = "Keycloak not reachable from the server: disable the account there"
    if kc.configured():
        try:
            kc_note = "account disabled" if kc.set_enabled(key, False) else "no Keycloak account"
        except keycloak_admin.KeycloakError as exc:
            kc_note = f"Keycloak: {exc}"
    people_module.log_event("person.remove", by=caller, orcid=key, rooms=left, groups=gone_from)
    return PersonRemoved(orcid=key, removed=removed or bool(left or gone_from),
                         rooms_left=left, rooms_owned=owned, groups_left=gone_from,
                         keycloak=kc_note, still_listed=key in _listed_ids())


@v1.post("/admin/people/{orcid}/password", summary="Set or reset a person's local password (operators)",
         tags=["node"])
def node_set_password(orcid: str, body: PasswordIn, request: Request) -> Dict[str, Any]:
    """The password for the field: the person signs in with their iD and this
    password when there is no network, and the node attests who they are.

    The rule (E.D., 26 Dec 2026, `people.password_way`): an iD ORCID verified on
    this node (the account is linked to the ORCID provider), OR one a node on the
    trust list attests (the register's `verified_by`), OR a person added
    knowingly without a network (`unverified`, discouraged and never forbidden:
    the answer says it) — or a test person on a node that allows them. When none
    holds, the refusal says what is missing and how to get it. The
    password is temporary unless told otherwise: Keycloak asks for a new one at
    the first sign-in. It is never logged and never returned.

    **An institutional node refuses** (E.D., 19 Dec 2026): the field password is
    the way in when there is no network, and a node that exists to be reachable
    under a public name has no reason to keep a second door. The entrance of
    such a node offers ORCID alone, and this route says the same thing with a
    sentence instead of a silence — an operator who tries deserves to be told
    where that password belongs, which is the field node.

    **…except to its TRIAL USERS** (E.D., 1 Jan 2027, `app/trial.py`): a node
    that stands in for an institutional one without being it — the Pi of the
    tests, where ORCID is not and will not be configured — gives a password to
    the people its manager marked as trial users (`POST
    /v1/admin/people/{orcid}/trial`), and to nobody else. It counts them and
    says so on its card (`trial`, `sign_in.regime: trial`), in its console and
    in its preflight. A trial user's password may be as short as the field's,
    on any node: the weak password belongs to the person, not to the node."""
    caller = _require_operator(request)
    key = accredited_module.normalize(orcid) or ""
    if not node_kind_module.gives_field_passwords() and not people_module.is_trial_user(
            people_module.registry().get(key)):
        raise HTTPException(status_code=409, detail=(
            "this node declares itself institutional, and an institutional node gives no "
            "field passwords: people log in with ORCID here. The field password belongs to "
            "the field node, which gives it to the people who leave for the campaign (People, "
            "on that node). If this node really is a field node, declare it: EM_NODE_KIND=field. "
            "If it only stands in for an institutional node (a test node without ORCID), mark "
            "the people who test it as trial users (POST /v1/admin/people/{orcid}/trial): the "
            "door opens for them only, and the node says so.").replace("{orcid}", key))
    problem = keycloak_admin.password_problem(body.password, orcid=key)
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    kc = keycloak_admin.admin()
    if not kc.configured():
        raise HTTPException(status_code=503, detail=(
            "Keycloak is not reachable from the server (EM_KC_ADMIN_URL and credentials): "
            "use dev-stack/offline-password.sh on the node"))
    try:
        user = kc.user(key)
        if user is None:
            raise HTTPException(status_code=404, detail=(
                f"{key} has no account on this node: add the person first (People)"))
        # the rule `dev-stack/offline-password.sh` shares (E.D., 26 Dec 2026):
        # ORCID here, OR attested by a trusted institutional node (read from
        # the register), OR added knowingly without a network — the last one
        # discouraged and never forbidden, and said in the answer
        way, why = people_module.password_way(key)
        if way is None and kc.linked_to_orcid(user["id"]):
            way = "orcid"
        if way is None:
            raise HTTPException(status_code=409, detail=why)
        kc.set_password(user["id"], body.password, temporary=body.temporary)
    except keycloak_admin.KeycloakError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    people_module.log_event("person.password", by=caller, orcid=key, temporary=body.temporary,
                            way=way)
    out: Dict[str, Any] = {"orcid": key, "password": "set", "temporary": body.temporary,
                           "way": way}
    if way == "declared":
        out["verification"] = "unverified"
        out["note"] = people_module.UNVERIFIED_NOTE
    return out


# ══════════════════════════════════════════════════════════════════════════════
# GLI UTENTI DI COLLAUDO (E.D., 1 gen 2027) — un segno sulla persona, non un modo
# ══════════════════════════════════════════════════════════════════════════════
#
# Le ragioni sono in `app/trial.py`. Qui il gesto: segnare una persona del
# registro come utente di collaudo, con un perché e la conferma nel corpo, e
# togliere il segno. Tutti e due restano nel registro degli eventi.


class TrialMarkIn(BaseModel):
    #: perché questa persona è un utente di collaudo («collaudo del Pi, gennaio
    #: 2027»): resta nel registro accanto al segno, e nel registro degli eventi
    why: str = ""
    #: la conferma esplicita, come `i_answer_for_this_id` per il codice
    #: d'iscrizione: senza, niente viene segnato. Su un istituzionale vero
    #: segnare un utente di collaudo apre una porta
    i_confirm_trial_user: bool = False


def _trial_answer(key: str, person: Optional["people_module.Person"]) -> Dict[str, Any]:
    view = _person_view(key, person, _all_acls(), groups().all(), _listed_ids(),
                        people_module.trusted_node_names())
    return {"person": view.model_dump(), "node": trial_module.card()}


@v1.post("/admin/people/{orcid}/trial", summary="Mark a person as a trial user (operators)",
         tags=["node"],
         responses={400: {"description": "no reason, or no explicit confirmation: nothing was marked"},
                    404: {"description": "the person is not in this node's register"},
                    409: {"description": "the iD was corrected: mark the right one"}})
def node_mark_trial_user(orcid: str, body: TrialMarkIn, request: Request) -> Dict[str, Any]:
    """Segna una persona come UTENTE DI COLLAUDO (E.D., 1 gen 2027).

    Tre conseguenze, e soltanto queste: la sua password può essere corta come
    quella del campo, su ogni nodo; su un istituzionale la porta della password
    si apre per lei (e per gli altri utenti di collaudo) soltanto; il nodo la
    conta e lo dice sulla carta, nella console, nel preflight, in
    `/v1/auth-config` e nel `host_info` delle stanze.

    Chiede un perché (`why`) e la conferma esplicita (`i_confirm_trial_user`).
    La persona deve essere nel registro (Persone → Aggiungi). Un iD di prova è
    utente di collaudo per definizione: la risposta lo dice e non scrive niente."""
    caller = _require_operator(request)
    key = accredited_module.normalize(orcid) or ""
    reg = people_module.registry()
    person = reg.get(key)
    if person is None:
        raise HTTPException(status_code=404, detail=(
            f"{key or orcid} is not in this node's register: add the person first (People, "
            f"PUT /v1/admin/people/{key or orcid}), then mark them"))
    if person.corrected_to:
        raise HTTPException(status_code=409, detail=(
            f"{key} was corrected to {person.corrected_to}: mark the right iD"))
    why = (body.why or "").strip()
    if not why:
        raise HTTPException(status_code=400, detail=(
            "say why this person is a trial user (`why`): it stays beside the mark. Nothing "
            "was marked"))
    if not body.i_confirm_trial_user:
        door = (" On this institutional node the mark opens the node's password door for "
                "this person." if node_kind_module.kind() == "institutional" else "")
        raise HTTPException(status_code=400, detail=(
            "marking a trial user needs an explicit confirmation (`i_confirm_trial_user`: "
            f"true): their password may be weak on purpose, and the node says so.{door} "
            "Nothing was marked"))
    out = _trial_answer(key, person)
    if people_module.is_test_orcid(key) and not person.trial_at:
        out["note"] = ("a test iD (0000-0000-…) is a trial user by definition: nothing was "
                       "written")
        return out
    before = person.trial_why if person.trial_at else None
    person.trial_at = people_module._now()
    person.trial_by = caller
    person.trial_why = why
    reg.put(person)
    people_module.log_event("person.trial_marked", by=caller, orcid=key, why=why,
                            node_kind=node_kind_module.kind(),
                            **({"before": before} if before else {}))
    out = _trial_answer(key, person)
    out["marked"] = True
    return out


@v1.delete("/admin/people/{orcid}/trial", summary="Remove the trial-user mark from a person (operators)",
           tags=["node"],
           responses={404: {"description": "the person is not in this node's register"},
                      409: {"description": "a test iD is a trial user by definition"}})
def node_unmark_trial_user(orcid: str, request: Request) -> Dict[str, Any]:
    """Toglie il segno di utente di collaudo (E.D., 1 gen 2027).

    Da quel momento la persona ha il minimo di password del nodo, e su un
    istituzionale la porta della password per lei si chiude: nel server (il
    nodo non le dà più una password) e nel realm — il server toglie la password
    dal suo account Keycloak, perché una password già data aprirebbe ancora la
    pagina del realm. Su un altro nodo la password resta, e la risposta dice
    che potrebbe essere più corta del minimo del nodo.

    Un iD di prova è utente di collaudo per definizione: si toglie la persona
    (`DELETE /v1/admin/people/{orcid}`)."""
    caller = _require_operator(request)
    key = accredited_module.normalize(orcid) or ""
    reg = people_module.registry()
    person = reg.get(key)
    if person is None:
        raise HTTPException(status_code=404, detail=f"{key or orcid} is not in this node's register")
    if people_module.is_test_orcid(key):
        raise HTTPException(status_code=409, detail=(
            f"{key} is a test iD, a trial user by definition: take the person off the node "
            f"(DELETE /v1/admin/people/{key})"))
    if not person.trial_at:
        out = _trial_answer(key, person)
        out["unmarked"] = False
        out["note"] = "this person was not marked as a trial user: nothing changed"
        return out
    person.trial_at = person.trial_by = person.trial_why = None
    reg.put(person)
    kc_note = ""
    if node_kind_module.kind() == "institutional":
        kc = keycloak_admin.admin()
        kc_note = ("Keycloak is not reachable from the server: remove this person's password "
                   "in the realm by hand, or it still opens the realm's page")
        if kc.configured():
            try:
                user = kc.user(key)
                gone = kc.remove_password(user["id"]) if user else 0
                kc_note = (f"password removed from the account ({gone})" if gone
                           else "no password on the account")
            except keycloak_admin.KeycloakError as exc:
                kc_note = (f"Keycloak: {exc} — remove this person's password in the realm by "
                           "hand, or it still opens the realm's page")
    else:
        kc_note = ("the password stays: it may be shorter than this node's minimum "
                   f"({field_entry_module.min_length()}), give a new one if it is")
    people_module.log_event("person.trial_unmarked", by=caller, orcid=key,
                            node_kind=node_kind_module.kind(), keycloak=kc_note)
    out = _trial_answer(key, person)
    out["unmarked"] = True
    out["keycloak"] = kc_note
    return out


# ══════════════════════════════════════════════════════════════════════════════
# WHAT EACH NODE HOLDS — the reconciliation, before anything moves (19 Dec 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# The algebra is in `app/reconcile.py`, with the reason it is a reconciliation
# and not a push. These are its two doors, and they are deliberately SYMMETRIC:
# the field node and the institutional node run the same server, so each can ask
# the other the same two questions, and neither needs to know which of them is
# "the centre". Nothing here transfers a byte — the doors that do already exist
# (`PUT …/asset`, the resumable uploads, `POST /v1/corpus/merge`, the ops feed).


class InventoryRow(BaseModel):
    ref: str
    #: whether THIS node holds the bytes, asked of the store and not of an index
    here: bool = False
    size: Optional[int] = None
    media_type: str = ""
    #: not here, and ON ITS WAY (policy 4, a room delivered «graph only"):
    #: `{node, home, since}` — which node holds the bytes now and in which of
    #: its rooms. None when the bytes are here or nobody announced them
    in_transit: Optional[Dict[str, Any]] = None


class RoomInventoryOut(BaseModel):
    room_id: str
    #: every asset the room's graph cites, in digest order
    assets: List[InventoryRow] = Field(default_factory=list)
    cited: int = 0
    #: how many of those this node actually holds
    here: int = 0
    #: cited and absent HERE — which may still be at the other node
    absent: int = 0
    #: of the absent ones, those announced in transit by the node that holds
    #: them (policy 4): absent here, not missing
    in_transit: int = 0
    bytes_here: int = 0
    taken_at: str = ""


class HeldIn(BaseModel):
    refs: List[str] = Field(default_factory=list)


class HeldOut(BaseModel):
    held: List[str] = Field(default_factory=list)
    missing: List[str] = Field(default_factory=list)
    asked: int = 0
    #: MICRO-DTC5, only on the signed door and only when asked: of the
    #: `(digest, stamp_sha256)` pairs in the question, the stamps kept here with
    #: the `(room, by)` of their deposits; of the digests in `words`, the keys of
    #: the history entries kept here. Absent from an older node's answer — which
    #: is how the asker knows the peer does not know the section.
    stamps: Optional[List[Dict[str, Any]]] = None
    words: Optional[Dict[str, List[str]]] = None
    #: policy 4, only on the signed door: of the `missing` digests, those a room
    #: of this node cites as IN TRANSIT (delivered «graph only», the bytes still
    #: at the sender). Absent when there are none, and from an older node
    awaited: Optional[List[str]] = None
    #: MICRO «un solo posto per fare coppia» (28 Dec 2026), only on the signed
    #: door and only when asked (`space: true`, the knock): how much room this
    #: node has for files, measured here — `assets.room_left`. Absent from an
    #: older node's answer, which is how the asker knows it is not known
    space: Optional[Dict[str, Any]] = None
    #: the clock of the field (28 Dec 2026): this node's time when it answered,
    #: to the millisecond, so that the asker can measure how far its own clock
    #: is from this one (`app/clock.py`). Always on the signed door; absent from
    #: an older node's answer, whose HTTP `Date` header says it to the second
    now: Optional[str] = None


@v1.get("/rooms/{room_id}/inventory", summary="Every asset this room cites, and which ones this node holds",
        response_model=RoomInventoryOut, tags=["assets"],
        responses={403: {"description": "not a member of this room"},
                   404: {"description": "no such room"}})
async def room_inventory(room_id: str, request: Request) -> RoomInventoryOut:
    """Che cosa serve a questa stanza, e che cosa di quello sta qui.

    È la metà locale della riconciliazione: l'altro nodo riceve questa lista,
    risponde con `POST /v1/admin/sync/held`, e la differenza è il lavoro.

    **Porta: essere della stanza, a qualunque ruolo** — la stessa di
    `GET …/document`, e per una ragione precisa: i digest qui elencati sono
    quelli che il documento della stanza già cita, quindi a chi può leggere il
    documento questa rotta non dice niente di nuovo. Fa una cosa sola in più:
    risparmia a un client di leggere un em.json intero per sapere di quali byte
    si parla, che su un collegamento da campo è la differenza fra qualche
    kilobyte e qualche megabyte.

    `here: false` **non** vuol dire perduto: vuol dire assente da questo nodo,
    e un file può legittimamente vivere sull'altro (`app/asset_homes.py`: un
    grafo che cita byte tenuti in un'altra stanza ne tiene un riferimento). Che
    cosa sia davvero perduto lo dice il confronto fra i due, non una metà.
    """
    from .rooms import now_iso
    _acl, room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403, detail="not a member of this room")
    rows = reconcile_module.inventory(_digests_in(room.document), ASSET_STORE.head)
    here = [r for r in rows if r["here"]]
    for r in rows:
        if not r["here"]:
            r["in_transit"] = _in_transit_here(r["ref"], room.room_id, held=False)
    return RoomInventoryOut(
        room_id=room.room_id,
        assets=[InventoryRow(**r) for r in rows],
        cited=len(rows), here=len(here), absent=len(rows) - len(here),
        in_transit=sum(1 for r in rows if r.get("in_transit")),
        bytes_here=sum(int(r["size"] or 0) for r in here),
        taken_at=now_iso())


# ══════════════════════════════════════════════════════════════════════════════
# THE FILES I HAVE A RIGHT TO, AND THE SEARCH BY DESCRIPTORS (MICRO-DTC2, 25 Dec)
# ══════════════════════════════════════════════════════════════════════════════
#
# The logic is in `app/my_files.py` (who may see what: the gates that exist) and
# `app/files_index.py` (the derived index of the words). These are the doors.


class FileCitation(BaseModel):
    room: str
    id: str
    name: str = ""


class FileAuthor(BaseModel):
    orcid: str = ""
    name: str = ""


class FileRow(BaseModel):
    digest: str
    title: str = ""
    description: str = ""
    filename: str = ""
    #: model, photo, document, data, other
    kind: str = "other"
    media_type: str = ""
    size: Optional[int] = None
    date: Optional[str] = None
    #: THE room these bytes live in (F1): one home per file
    home: Optional[str] = None
    study: str = ""
    site: str = ""
    #: the rooms THIS person can read that cite the file — never anybody else's
    rooms: List[str] = Field(default_factory=list)
    units: List[FileCitation] = Field(default_factory=list)
    documents: List[FileCitation] = Field(default_factory=list)
    authors: List[FileAuthor] = Field(default_factory=list)
    license: Optional[str] = None
    embargo: Optional[str] = None
    stamps: int = 0
    #: whether the stamps say the same thing (None with fewer than two)
    stamps_agree: Optional[bool] = None
    software: List[str] = Field(default_factory=list)
    technique: str = ""
    acquisition: str = ""
    #: the bytes are on THIS node (None: not asked — a closed row — or unknown)
    here: Optional[bool] = None
    #: False: a file under embargo that a room of yours cites, shown CLOSED
    may_open: bool = True
    #: where the words of the question were found
    matched: List[str] = Field(default_factory=list)
    score: Optional[int] = None


class FilesOut(BaseModel):
    scope: str
    room_id: Optional[str] = None
    q: str = ""
    terms: List[str] = Field(default_factory=list)
    sort: str = "date"
    order: str = "desc"
    limit: int = 50
    #: every file that answers the question, all pages — the ones you may read
    total: int = 0
    open: int = 0
    closed: int = 0
    by_kind: Dict[str, int] = Field(default_factory=dict)
    #: only the rooms you can read
    by_room: Dict[str, int] = Field(default_factory=dict)
    files: List[FileRow] = Field(default_factory=list)
    next_cursor: Optional[str] = None
    #: False: a room or the register did not read, and what only it could vouch
    #: for is not listed until it does
    complete: bool = True
    #: those of YOUR rooms that did not read
    unread_rooms: List[str] = Field(default_factory=list)
    note: str = ""
    index: Dict[str, Any] = Field(default_factory=dict)
    took_ms: int = 0
    taken_at: str = ""


def _files_query(q, kind, room, site, author, license, date_from, date_to,
                 without_description, sort, order, cursor, limit) -> Dict[str, Any]:
    return dict(q=q, kind=kind, room=room, site=site, author=author,
                license=license, date_from=date_from, date_to=date_to,
                without_description=without_description, sort=sort, order=order,
                cursor=cursor, limit=limit)


_FILES_RESPONSES = {400: {"description": "a cursor from another question"},
                    422: {"description": "a filter or an order that does not exist"}}


@v1.get("/me/files", summary="Every file you may read on this node, searchable by its descriptors",
        response_model=FilesOut, tags=["assets"], responses=_FILES_RESPONSES)
async def my_files(request: Request,
                   q: Optional[str] = Query(None, description="every word, accents and case ignored, also the start of a word"),
                   kind: Optional[str] = Query(None, description="model, photo, document, data, other"),
                   room: Optional[str] = Query(None, description="only the files of this room (one of yours)"),
                   site: Optional[str] = Query(None),
                   author: Optional[str] = Query(None, description="an iD ORCID, or words of a name"),
                   license: Optional[str] = Query(None),
                   date_from: Optional[str] = Query(None, description="YYYY-MM-DD"),
                   date_to: Optional[str] = Query(None, description="YYYY-MM-DD"),
                   without_description: bool = Query(False, description="only what still needs describing"),
                   sort: Optional[str] = Query(None, description="relevance (with q), date, name, size"),
                   order: Optional[str] = Query(None, description="asc or desc; each order has its natural one"),
                   cursor: Optional[str] = Query(None),
                   limit: int = Query(my_files_module.DEFAULT_LIMIT, ge=1, le=my_files_module.MAX_LIMIT)
                   ) -> FilesOut:
    """Tutto ciò che questa persona può leggere sul nodo, in una lista sola.

    «Può leggere» lo decidono i cancelli di `GET …/asset/{ref}` — embargo,
    registro, il default della stanza (D-C) — chiesti a ogni domanda e mai
    all'indice. Un file che non può leggere non compare e non è contato; un file
    sotto embargo citato in una sua stanza compare **chiuso**, con la data.
    Unità, documenti, siti e studi vengono solo dalle stanze che può leggere.
    Vedi `app/my_files.py`."""
    return FilesOut(**await my_files_module.listing(
        request, scope_room=None, **_files_query(
            q, kind, room, site, author, license, date_from, date_to,
            without_description, sort, order, cursor, limit)))


@v1.get("/rooms/{room_id}/files", summary="The files of a room you may read, searchable by their descriptors",
        response_model=FilesOut, tags=["assets"],
        responses={**_FILES_RESPONSES, 403: {"description": "not a member of this room"},
                   404: {"description": "no such room"}})
async def room_files(room_id: str, request: Request,
                     q: Optional[str] = Query(None),
                     kind: Optional[str] = Query(None),
                     room: Optional[str] = Query(None),
                     site: Optional[str] = Query(None),
                     author: Optional[str] = Query(None),
                     license: Optional[str] = Query(None),
                     date_from: Optional[str] = Query(None),
                     date_to: Optional[str] = Query(None),
                     without_description: bool = Query(False),
                     sort: Optional[str] = Query(None),
                     order: Optional[str] = Query(None),
                     cursor: Optional[str] = Query(None),
                     limit: int = Query(my_files_module.DEFAULT_LIMIT, ge=1, le=my_files_module.MAX_LIMIT)
                     ) -> FilesOut:
    """La stessa lista e la stessa forma di `GET /v1/me/files`, nel perimetro
    della stanza: i file che il suo grafo cita e quelli portati qui
    (`asset_homes`). Porta: un ruolo nella stanza; poi, file per file, i cancelli
    di `GET …/asset/{ref}` attraverso questa stanza."""
    return FilesOut(**await my_files_module.listing(
        request, scope_room=room_id, **_files_query(
            q, kind, room, site, author, license, date_from, date_to,
            without_description, sort, order, cursor, limit)))


class ReadersOut(BaseModel):
    room_id: str
    ref: str
    home: Optional[str] = None
    home_is_here: Optional[bool] = None
    cited_here: bool = False
    #: the NAMED participants (owner, members, members of granted groups)
    participants: int = 0
    #: how many of them could NOT open the file from this room — no names
    cannot_read: int = 0
    groups_not_counted: int = 0
    note: str = ""


@v1.get("/rooms/{room_id}/files/{sha}/readers", summary="How many participants of this room could not read a file from here",
        response_model=ReadersOut, tags=["assets"],
        responses={403: {"description": "not a member of this room"},
                   404: {"description": "not this room's file, and not one you may read"}})
async def room_file_readers(room_id: str, sha: str, request: Request) -> ReadersOut:
    """Un file ha una sola casa (la regola del 3 ottobre resta). Prima di
    metterlo nella scena di un'altra stanza, EMStudio chiede qui quanti dei
    partecipanti di questa stanza **non** potrebbero aprirlo da lì — un numero,
    senza nomi — per avvertire prima che un collega trovi un modello vuoto. Si
    segnala, non si blocca (E.D., 25 dic). Ogni partecipante è giudicato dagli
    stessi cancelli, con il suo ruolo letto e mai rivendicato."""
    return ReadersOut(**await my_files_module.readers(request, room_id, sha))


class ObjectAddressIn(BaseModel):
    #: how long it should last; held between 60 and 900 seconds
    seconds: Optional[int] = None


class ObjectAddressOut(BaseModel):
    ref: str
    url: str
    #: `store` — signed by the object store, the bytes never pass through the
    #: node; `node` — the node's own route, through the gate (`reason` says why)
    signed_by: str
    expires_in: Optional[int] = None
    expires_at: Optional[str] = None
    size: int = 0
    threshold: int = 0
    reason: str = ""


@v1.post("/rooms/{room_id}/objects/{sha}/address", summary="An address for a big open file that expires in minutes",
         response_model=ObjectAddressOut, tags=["assets"],
         responses={403: {"description": "not a member, or the file's gates refuse"},
                    404: {"description": "the bytes are not on this node"}})
async def object_address(room_id: str, sha: str, request: Request,
                         body: ObjectAddressIn = Body(default=ObjectAddressIn())
                         ) -> ObjectAddressOut:
    """Sul modello di `POST …/recordings/{sha}/address`: un indirizzo firmato
    dallo store, che scade in minuti, per un file **aperto** a chi lo chiede
    (gli stessi cancelli di `GET …/asset/{ref}`), **grosso**
    (`EM_SIGNED_ADDRESS_MIN_BYTES`, 32 MiB se non detto) e **mai sotto
    embargo**. Altrimenti — piccolo, sotto embargo, o uno store che non firma —
    l'indirizzo è quello del nodo, attraverso il cancello, e `reason` dice
    perché."""
    return ObjectAddressOut(**await my_files_module.address(
        request, room_id, sha, body.seconds))


@v1.post("/admin/sync/held", summary="Of these digests, which ones this node holds (operators)",
         response_model=HeldOut, response_model_exclude_none=True, tags=["node"])
async def sync_held(body: HeldIn, request: Request) -> HeldOut:
    """La domanda che un pari fa prima di mandare: «di questi, quali hai già?»

    Risponde sul POSSESSO e su niente altro — non in quale stanza, non chi li ha
    portati, non che cosa contengono — e la si può fare soltanto SAPENDO il
    digest, cioè avendo i byte o avendo letto un documento che li cita. Resta
    comunque dietro la porta degli operatori, perché è una domanda fra nodi e
    non fra persone, e perché un elenco di possessi è una cosa che un operatore
    decide di concedere a un pari, non una cosa che si lascia aperta.

    Idempotente per costruzione, e questo è il punto di tutto il disegno: si può
    rifare dopo ogni interruzione e la risposta è sempre quella vera, perché il
    nome del contenuto è il contenuto. Non c'è nessun registro dei trasferimenti
    da tenere onesto.
    """
    _require_operator(request)
    refs = [str(r).strip() for r in (body.refs or []) if str(r).strip()]
    if len(refs) > reconcile_module.MAX_REFS:
        raise HTTPException(status_code=413, detail=(
            f"{len(refs)} digests in one question: at most "
            f"{reconcile_module.MAX_REFS}. Ask in pages — the answer does not "
            "depend on the order, and two pages asked twice cost nothing."))
    answer = reconcile_module.held(refs, ASSET_STORE.head)
    return HeldOut(held=sorted(r for r, yes in answer.items() if yes),
                   missing=sorted(r for r, yes in answer.items() if not yes),
                   asked=len(answer))


class AssetsHeldRow(BaseModel):
    ref: str
    size: int = 0
    media_type: str = ""
    #: when the store check (`GET /v1/admin/store-check`) last read these
    #: bytes again and found them whole — None: not yet
    verified_at: Optional[str] = None


class AssetsHeldOut(BaseModel):
    #: held here, and you may read them: the node is one place they are
    held: List[AssetsHeldRow] = Field(default_factory=list)
    #: the node does not hold them (or they are in its trash: not a place)
    missing: List[str] = Field(default_factory=list)
    #: held, and the gate refuses you (an embargo, or the room's default) —
    #: what `HEAD /v1/assets/{ref}` would have said with a 403
    refused: List[str] = Field(default_factory=list)
    #: a document or a register that did not read: in doubt, not said
    unread: List[str] = Field(default_factory=list)
    #: not a `sha256:<hex>`
    invalid: List[str] = Field(default_factory=list)
    asked: int = 0
    checked_at: str = ""


@v1.post("/assets/held", summary="Of these digests, which ones this node holds for you",
         response_model=AssetsHeldOut, tags=["assets"],
         responses={413: {"description": "too many digests in one question"}})
async def assets_held(body: HeldIn, request: Request) -> AssetsHeldOut:
    """**«Quali di questi hai?»** (MICRO-LF2, punto 6) — per un elenco di
    impronte, a una persona: serve a EMStudio per dire in quanti luoghi sta
    ogni file.

    **Lo stesso cancello di sempre**: ogni impronta passa dai tre cancelli di
    `GET /v1/assets/{ref}` (le stanze che la citano, il corpus, il default
    della stanza), nello stesso ordine, letti una volta per tutto l'elenco
    come fa «i miei file». La risposta non dice più di quanto direbbe
    `HEAD /v1/assets/{ref}` file per file: tenuto e tuo (`held`, con la
    dimensione e quando la verifica del deposito l'ha riletto l'ultima
    volta), tenuto e non tuo (`refused`, il 403), non tenuto (`missing`, il
    404). Un file nel cestino conta come non tenuto [scelta]: fra trenta
    giorni non c'è più, e un luogo che sta per sparire non è un luogo.

    Perché una rotta nuova: `HEAD /v1/assets/{ref}` risponde un file alla
    volta (mille richieste per uno studio), `POST /v1/admin/sync/held` è dei
    nodi e degli operatori e non passa dal cancello, `GET /v1/me/files`
    elenca i file che si possono leggere ma non risponde a un elenco dato."""
    from . import asset_homes
    from . import store_check as _store_check
    from .rooms import now_iso
    refs = [str(r).strip() for r in (body.refs or []) if str(r).strip()]
    if len(refs) > reconcile_module.MAX_REFS:
        raise HTTPException(status_code=413, detail=(
            f"{len(refs)} digests in one question: at most "
            f"{reconcile_module.MAX_REFS}. Ask in pages."))
    out = AssetsHeldOut(asked=len(refs), checked_at=now_iso())
    wanted: List[str] = []
    for ref in dict.fromkeys(refs):
        if asset_ref_valid(ref.lower()):
            wanted.append(ref.lower())
        else:
            out.invalid.append(ref)
    homes = asset_homes.ASSET_HOMES
    metas: Dict[str, Any] = {}
    for ref in wanted:
        try:
            metas[ref] = ASSET_STORE.head(ref)
        except Exception:  # noqa: BLE001 — the store did not answer: in doubt
            metas[ref] = "unread"
    dates = await asyncio.to_thread(
        _store_check.CHECK.verified, [r for r in wanted if isinstance(metas[r], dict)])
    memo = _GateMemo()
    token = _GATE_MEMO.set(memo)
    try:
        await _gate_memo_prepare(memo)
        for n, ref in enumerate(wanted):
            if n and n % 200 == 0:
                await asyncio.sleep(0)
            meta = metas[ref]
            if meta == "unread":
                out.unread.append(ref)
                continue
            if meta is None:
                out.missing.append(ref)
                continue
            try:
                in_trash = homes.in_trash(ref)
            except Exception:  # noqa: BLE001
                out.unread.append(ref)
                continue
            if in_trash:
                out.missing.append(ref)
                continue
            try:
                verdict = await _file_verdict(None, ref, request)
            except HTTPException as exc:      # a file a repair keeps closed
                (out.refused if exc.status_code == 403 else out.unread).append(ref)
                continue
            state = verdict["verdict"]
            if state == "open":
                out.held.append(AssetsHeldRow(
                    ref=ref, size=int(meta.get("size") or 0),
                    media_type=str(meta.get("media_type") or ""),
                    verified_at=(dates.get(ref) or {}).get("verified_at")))
            elif state in ("embargo", "refused"):
                out.refused.append(ref)
            else:
                out.unread.append(ref)
    finally:
        _GATE_MEMO.reset(token)
    return out


class SyncPlanOut(BaseModel):
    room_id: str
    peer: str
    #: whether the peer answered at all. False: `why` says it in a sentence and
    #: the four families are empty, because a peer that did not answer is not a
    #: peer that holds nothing
    peer_reached: bool = False
    why: str = ""
    cited: int = 0
    #: this room's assets that are here and absent there — the work
    to_send: List[str] = Field(default_factory=list)
    #: there and absent here — the other direction of the same journey
    to_ask: List[str] = Field(default_factory=list)
    #: cited and held by NEITHER: a room talking about bytes that are gone
    nowhere: List[str] = Field(default_factory=list)
    both: List[str] = Field(default_factory=list)
    #: beside the four (policy 4): the cited files travelling between the two
    #: nodes — to send and announced in transit at the peer, or to ask and
    #: announced in transit here. Not a fifth family: they are still `to_send`
    #: or `to_ask`, because the bytes have not arrived
    in_transit: List[str] = Field(default_factory=list)
    #: how much the sending costs, from the heads that could say; a head with
    #: no size counts zero, so this is a floor and not a promise
    bytes_to_send: int = 0
    taken_at: str = ""


@v1.get("/rooms/{room_id}/sync-plan", summary="What this room would send to a peer, and what it would ask for",
        response_model=SyncPlanOut, tags=["assets"],
        responses={403: {"description": "not a member of this room"},
                   404: {"description": "no such room"}})
async def room_sync_plan(room_id: str, request: Request,
                         peer: str = Query(description="the name of a trusted node with an address")
                         ) -> SyncPlanOut:
    """Il piano, e **non muove niente**.

    Guardare prima di spostare è il punto: una sincronizzazione che parte e
    basta si giudica da quello che lascia dietro, mentre un piano si legge
    quando costa ancora zero. Qui si vedono le quattro famiglie — da mandare,
    da chiedere, in mano a tutti e due, e in mano a nessuno — e quanti byte
    pesa il lavoro, prima di decidere se farlo adesso, stanotte, o solo per il
    grafo.

    **`nowhere` è la famiglia per cui vale la pena aprire questa pagina.** Sono
    i digest che la stanza cita e che non ha né questo nodo né l'altro: non un
    guasto del trasferimento, ma una stanza che parla di byte spariti. Una
    sincronizzazione che li ignorasse copierebbe tutto correttamente e
    lascerebbe in piedi una bugia.

    **Porta: essere della stanza**, a qualunque ruolo, come per l'inventario.
    Chi chiama sceglie QUALE dei pari del gestore interrogare, mai dove andare:
    gli indirizzi li scrive l'operatore, e un nome che non è fra quelli non
    porta il nodo da nessuna parte.

    Un pari che non risponde lascia `peer_reached: false` e una frase in `why`,
    e le famiglie restano vuote — perché un pari muto non è un pari che non ha
    niente, e inventargli un inventario vuoto vorrebbe dire proporre di
    rimandargli tutto.
    """
    from .rooms import now_iso
    _acl, room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(status_code=403, detail="not a member of this room")
    rows = reconcile_module.inventory(_digests_in(room.document), ASSET_STORE.head)
    theirs, awaited, why = peers_module.ask_plan(peer, [r["ref"] for r in rows],
                                                 sender=node_name())
    if why:
        return SyncPlanOut(room_id=room.room_id, peer=peer, peer_reached=False, why=why,
                           cited=len(rows), taken_at=now_iso())
    four = reconcile_module.compare(rows, theirs)
    here_awaited = [r for r in four["to_ask"]
                    if _in_transit_here(r, room.room_id, held=False)]
    return SyncPlanOut(room_id=room.room_id, peer=peer, peer_reached=True,
                       cited=len(rows), **four,
                       in_transit=delivery_module.in_transit(four, awaited, here_awaited),
                       bytes_to_send=reconcile_module.bytes_to_move(rows, four["to_send"]),
                       taken_at=now_iso())


class PeerOut(BaseModel):
    name: str
    address: str = ""
    trusted: bool = True
    #: whether a root certificate was declared for this peer. The certificate
    #: itself is not secret, and is not echoed either: what an operator needs
    #: to know from a list is WHETHER one is there
    ca_declared: bool = False
    added_by: Optional[str] = None
    added_at: str = ""
    #: the twinning with this peer, when this node accepted its ticket:
    #: `{campaign_ends, ended, rooms, accepted_at, why}` — `ended` with the
    #: sentence once the campaign is over (E.D., 27 Dec 2026)
    twinning: Optional[Dict[str, Any]] = None


class PeerIn(BaseModel):
    address: str
    #: the peer's root certificate in PEM, for the ordinary case of a node that
    #: signs with its own certificate authority (D4.2 §6.5: a field network has
    #: no public domain). Empty: the system's trust store, as before
    ca: str = ""


@v1.get("/admin/peers", summary="The nodes this one knows how to reach (operators)",
        response_model=List[PeerOut], tags=["node"])
def list_peers(request: Request) -> List[PeerOut]:
    """Chi è fidato E ha un indirizzo. Sono due fatti distinti e si vedono
    distinti: un nodo di cui si conosce la chiave ma non la strada compare
    nella lista di fiducia e non qui."""
    _require_operator(request)
    known = peers_module.all()
    return [PeerOut(name=n, address=str(v.get("address") or ""),
                    trusted=transfer_module.is_trusted_node(n),
                    ca_declared=bool(v.get("ca")),
                    added_by=v.get("added_by"), added_at=str(v.get("added_at") or ""),
                    twinning=twinning_module.describe_peer(n))
            for n, v in sorted(known.items())]


@v1.put("/admin/peers/{name}", summary="Where a trusted node lives (operators)",
        response_model=PeerOut, tags=["node"])
def put_peer(name: str, body: PeerIn, request: Request) -> PeerOut:
    """Prima l'impronta, poi la strada: un indirizzo si registra solo per un
    nodo già fidato (`app/peers.py` dice perché).

    Con l'indirizzo si dichiara, quando serve, **la radice con cui verificare
    il suo certificato** (`ca`, in PEM). Non è un caso particolare: su una rete
    da campo non c'è un dominio pubblico e ogni nodo firma con la propria
    autorità (D4.2 §6.5), quindi due nodi che si parlano davvero sono quasi
    sempre due autorità diverse. Omessa, si usa il magazzino di radici del
    sistema, che è giusto per un nodo con un nome pubblico."""
    caller = _require_operator(request)
    try:
        got = peers_module.remember(name, body.address, caller, ca=body.ca)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return PeerOut(name=name, address=str(got["address"]), trusted=True,
                   ca_declared=bool(got.get("ca")),
                   added_by=got.get("added_by"), added_at=str(got.get("added_at") or ""))


class KnockResolution(BaseModel):
    host: str = ""
    #: the address is a number: nothing to resolve
    numeric: bool = False
    ok: bool = False
    addresses: List[str] = Field(default_factory=list)
    #: what the resolver answered, word for word, when it did not resolve
    error: str = ""


class KnockOut(BaseModel):
    name: str
    address: str = ""
    trusted: bool = False
    #: the peer answered, and took this node's signed question
    reached: bool = False
    #: why not, in a sentence — the same sentence the plan and the delivery say
    why: str = ""
    seconds: float = 0.0
    #: what resolving the address's host answered FROM THIS NODE (from inside
    #: its container, which is what calls): None when there is no address
    resolution: Optional[KnockResolution] = None
    #: what to do when the name does not resolve: the numeric address, or a
    #: name this machine can resolve
    hint: str = ""
    #: the estimate before a first descent (MICRO «un solo posto per fare
    #: coppia», 28 Dec 2026). `space`: how much room the PEER has for files,
    #: measured by the peer and said in its answer — `{known, where, free,
    #: total, why}`, `known: false` with the reason when it cannot say (a
    #: bucket, an older version); None when the peer was not reached
    space: Optional[Dict[str, Any]] = None
    #: the same, for THIS node: the files of a first descent land here
    space_here: Optional[Dict[str, Any]] = None
    #: the speed MEASURED with this peer — the last delivery or pull of at least
    #: a megabyte since this process started: `{bytes_per_second, bytes,
    #: seconds, at, room, direction}`. None when nothing was measured yet: the
    #: page then says the time is not known, never a number made up
    speed: Optional[Dict[str, Any]] = None
    #: the clock of the field (28 Dec 2026): this node's frame of time as this
    #: very knock measured it — `clock.declare`: how far this node's clock is
    #: from the peer's, when, and whether the window can trust it. None when
    #: the peer was not reached
    clock: Optional[Dict[str, Any]] = None


@v1.post("/admin/peers/{name}/knock", summary="Knock at a peer: does its name resolve, does it answer (operators)",
         response_model=KnockOut, tags=["node"])
async def knock_peer(name: str, request: Request) -> KnockOut:
    """La bussata di prova (il pannello «Sincronizzazione», 28 dic 2026): dopo
    la fiducia e l'indirizzo, la terza cosa del gemellaggio. Una domanda firmata
    a lista vuota — un viaggio, nessun file — e l'esito in una frase:
    raggiunto, oppure perché no.

    **Il nome che non si risolve si dice per nome** (il problema aperto della
    coppia: il Pi non risolve `mac-dev.local`): quale nome, che cosa ha
    risposto la risoluzione da questo nodo, e che si può scrivere l'indirizzo
    numerico. Non muove niente; scrive solo la misura dell'orologio (28 dic
    2026, `app/clock.py`): la risposta del pari porta la sua ora, e lo scarto
    fra i due orologi si registra con il momento in cui si è misurato."""
    from starlette.concurrency import run_in_threadpool
    _require_operator(request)
    from .assets import room_left
    told = await run_in_threadpool(peers_module.knock, name, sender=node_name())
    return KnockOut(**{**told, "resolution": (KnockResolution(**told["resolution"])
                                              if told.get("resolution") else None),
                       "space_here": room_left(ASSET_STORE), "speed": _sync_speed(name),
                       "clock": _clock_frame() if told.get("reached") else None})


@v1.delete("/admin/peers/{name}", summary="Forget where a node lives (operators)", tags=["node"])
def delete_peer(name: str, request: Request) -> Dict[str, Any]:
    _require_operator(request)
    return {"name": name, "forgotten": peers_module.forget(name)}


def _twinning_door(payload: Dict[str, Any]) -> None:
    """The end of the campaign, at the institutional node's doors (E.D., 27 Dec
    2026): a field twinned by a ticket is refused after the day its ticket
    names, with the sentence — never a silent failure. A node trusted by hand,
    without a ticket, has no such day."""
    ended = twinning_module.sender_ended(str(payload.get("from") or ""))
    if ended:
        raise HTTPException(status_code=403, detail=ended)


@v1_public.post("/sync/ask", summary="A trusted node asks which digests this one holds",
                response_model=HeldOut, response_model_exclude_none=True, tags=["node"],
                responses={403: {"description": "not signed by a node on the trust list"}})
async def sync_ask(body: Dict[str, Any]) -> HeldOut:
    """La stessa domanda di `POST /v1/admin/sync/held`, con un'altra porta.

    **Perché una porta diversa e non un secondo token.** Un pacchetto di
    persone lo porta una persona, che sa anche accedere; un nodo che chiede
    «di questi digest quali hai?» non ha nessuno che lo porti e nessuno che
    digiti una password. Tenere il token di un altro nodo dentro la
    configurazione vorrebbe dire custodire il segreto di qualcun altro, e
    questo nodo non lo fa. Allora parla la chiave che ha già: la busta è
    firmata Ed25519 e accettata solo se il nome che dichiara sta sulla lista
    di fiducia con quella chiave — lo stesso meccanismo dei pacchetti di
    persone, con una parola diversa dentro.

    Fuori da `/admin` di proposito: la porta **è** la firma, non il ruolo di
    chi chiama, e metterla dietro gli operatori significherebbe chiedere tutte
    e due le cose a chi ne ha una sola.

    **Niente difesa dal replay, e si dice perché.** Rimandare due volte la
    stessa busta ottiene due volte la stessa risposta su un possesso che il
    mittente conosceva già: non si muove niente, non si scopre niente. Le
    porte di consegna arrivate il 24 dic 2026 (`/v1/sync/bytes`, `…/corpus`,
    `…/room`) non ne hanno bisogno nemmeno loro, e `app/delivery.py` dice
    perché: una consegna non ordina niente, porta un contenuto che si verifica
    da sé (i byte sono il digest firmato; corpus e grafo si fondono in modo
    idempotente e commutativo).
    """
    good, why, payload = transfer_module.opened(body, reconcile_module.ASK)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    refs = [str(r).strip() for r in (payload.get("refs") or []) if str(r).strip()]
    if len(refs) > reconcile_module.MAX_REFS:
        raise HTTPException(status_code=413, detail=(
            f"{len(refs)} digests in one question: at most {reconcile_module.MAX_REFS}. "
            "Ask in pages — the answer does not depend on the order."))
    answer = reconcile_module.held(refs, ASSET_STORE.head)
    out = HeldOut(held=sorted(r for r, yes in answer.items() if yes),
                  missing=sorted(r for r, yes in answer.items() if not yes),
                  asked=len(answer), now=clock_module.now_iso())
    # the asker's clock, as its envelope says it: its declaration, with the trip
    # inside (`clock.heard`) — so this node knows whose hours come from that field
    try:
        clock_module.heard(str(payload.get("from") or ""), payload.get("made_at"))
    except Exception:  # noqa: BLE001 — a note that will not write does not refuse the question
        pass
    awaited = sorted(r for r in out.missing if _in_transit_here(r, None, held=False))
    out.awaited = awaited or None
    if payload.get("space") is True:
        from .assets import room_left
        out.space = room_left(ASSET_STORE)
    # the stamps and the words' history (MICRO-DTC5): asked beside the files,
    # answered on possession only — which stamps, which (room, person) pairs
    if "stamps" in payload or "words" in payload:
        from . import stamp_index
        pairs = list(payload.get("stamps") or [])
        digests = [str(d) for d in (payload.get("words") or [])]
        if len(pairs) > reconcile_module.MAX_REFS or len(digests) > reconcile_module.MAX_REFS:
            raise HTTPException(status_code=413, detail=(
                f"at most {reconcile_module.MAX_REFS} stamps and as many digests in one "
                "question: ask in pages"))
        out.stamps = stamp_index.held(pairs)
        out.words = stamp_index.word_keys(digests)
    return out


# ══════════════════════════════════════════════════════════════════════════════
# THE DRIVER — one node delivers to the other what it lacks (24 Dec 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# The reasons are in `app/delivery.py`: bytes → corpus → room, in that order and
# enforced by the room door; no register of transfers, because the state IS the
# difference between two inventories and is asked again when needed; the graph
# travels as a document and merges node by node with the library's CRDT.
#
# Three receiving doors, signed like `/v1/sync/ask` and beside it; one sending
# route per room (trigger policy 2, by hand); and the automatic round (policy 1),
# switched on and off by an operator.


#: The process log, and NOT a file of deliveries: a log line is something a
#: person reads afterwards, never something the driver consults to decide.
_sync_log = logging.getLogger("stratigraph.sync")


def _envelope_from_header(request: Request) -> Dict[str, Any]:
    import base64
    import json as _json
    raw = request.headers.get(delivery_module.ENVELOPE_HEADER) or ""
    try:
        return _json.loads(base64.b64decode(raw, validate=True).decode("utf-8"))
    except Exception:          # noqa: BLE001
        raise HTTPException(status_code=400, detail=(
            f"the bytes come with their signed envelope in {delivery_module.ENVELOPE_HEADER} "
            "(base64 of the JSON): it is missing or does not read")) from None


def _one_segment(room_id: str) -> str:
    room_id = str(room_id or "").strip()
    if not room_id or any(c in room_id for c in "/\\ "):
        raise HTTPException(status_code=400, detail="a room id is one path segment, no spaces")
    return room_id


@v1_public.post("/sync/bytes", summary="A trusted node delivers the bytes of one asset",
                tags=["node"],
                responses={403: {"description": "not signed by a node on the trust list"},
                           422: {"description": "the bytes are not the digest the envelope names"}})
async def sync_bytes(request: Request) -> Dict[str, Any]:
    """I byte di un file, consegnati da un pari. Il primo gradino dei tre.

    La busta firmata (nell'intestazione `X-EM-Envelope`) nomina il digest, la
    dimensione e la stanza; il corpo sono i byte. **Si accettano solo se sono
    esattamente quel digest**: l'indirizzamento per contenuto fa sì che una
    busta rubata non possa portare byte diversi da quelli che nomina.

    **Idempotente**: un digest che questo nodo tiene già risponde
    `stored: false` e non tocca lo store — consegnare due volte non è un
    errore e non duplica niente. La casa del file (`asset_homes`) è la stanza
    nominata nella busta, come per un caricamento: senza una persona, perché
    a portarlo è stato un nodo, e una lettura concessa a «chi l'ha portato»
    non si concede a un nome di nodo.
    """
    from . import uploads
    envelope = _envelope_from_header(request)
    good, why, payload = transfer_module.opened(envelope, delivery_module.BYTES)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    ref = str(payload.get("ref") or "")
    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400, detail=f"not an asset reference: {ref!r}")
    room_id = _one_segment(payload.get("room"))
    size = int(payload.get("size") or 0)
    media_type = str(payload.get("media_type") or "application/octet-stream")
    if ASSET_STORE.head(ref) is not None:
        _record_home(ref, room_id, None)
        _arrived(ref)
        return {"ref": ref, "stored": False, "already": True}
    temp = uploads.SESSIONS.temp_file()
    hasher = hashlib.sha256()
    try:
        got, over = await uploads.receive_stream(request.stream(), temp, hasher=hasher,
                                                 limit=size or None)
        digest = hasher.hexdigest()
        if over or got != size or f"sha256:{digest}" != ref:
            raise HTTPException(status_code=422, detail=(
                f"the {got} bytes received are sha256:{digest}, and the envelope names "
                f"{ref} of {size} bytes — nothing was stored; send them again"))
        info = await _store_file(temp, digest, got, media_type)
    finally:
        uploads.SESSIONS.drop_temp(temp)
    _record_home(ref, room_id, None)
    _arrived(ref)
    _sync_log.info("bytes from %s: %s (%d) for %s", payload.get("from"), ref, got, room_id)
    return {"ref": info["ref"], "stored": True, "size": got}


# ── the big files: a piece at a time, and resumed inside the file (28 Dec 2026) ─
#
# MICRO «i file grandi nella sincronizzazione». The door above takes a file in
# ONE request, and a line that drops at 6 GB of 6.58 starts again from zero.
# These two imitate the resumable uploads of a room (`…/uploads/{id}`), with
# the digest in place of a minted id and the signature in place of a token:
#
#   POST  /v1/sync/bytes/offset   {ref, size, room}      → {held, offset}
#   PATCH /v1/sync/bytes          envelope {…, offset}    <the bytes from offset>
#         offset ≠ the server's → 409 with the server's offset (body and
#         `Upload-Offset`); past the size → 413; the piece that completes the
#         file → sha256 checked (422 and the half file DISCARDED if it is not
#         the digest), stored, home recorded: `stored: true, complete: true`.
#
# A node older than this answers 404 to the question and 405 to the piece: the
# sender says so in a sentence and never writes anything through a door that
# does not know offsets. The half file lives beside the upload sessions
# (`uploads.SYNC_PARTIALS`); how long it is kept (by kind of node) and who
# cleans it (the doors, and `_sync_partial_sweeper` in the background): there.


async def _until_silence(chunks: Any, seconds: float):
    """The body of a piece, chunk by chunk — and `asyncio.TimeoutError` when no
    chunk comes for `seconds`. A line that drops in a field does not always
    close the connection: without this, the piece would hold its half file
    (`claim`) until TCP noticed, which can be hours, and every sender coming
    back would be told «being written»."""
    it = chunks.__aiter__()
    while True:
        try:
            chunk = await asyncio.wait_for(it.__anext__(), seconds)
        except StopAsyncIteration:
            return
        yield chunk


def _bytes_payload(payload: Dict[str, Any]) -> Tuple[str, str, int, str]:
    from . import uploads
    ref = str(payload.get("ref") or "")
    if not asset_ref_valid(ref) or uploads.normalise_sha256(ref) is None:
        raise HTTPException(status_code=400, detail=f"not a sha256 asset reference: {ref!r}")
    room_id = _one_segment(payload.get("room"))
    try:
        size = int(payload.get("size"))
    except (TypeError, ValueError):
        size = -1
    if size < 0:
        raise HTTPException(status_code=400, detail="the envelope names the file's size in bytes")
    media_type = str(payload.get("media_type") or "application/octet-stream")
    return ref, room_id, size, media_type


@v1_public.post("/sync/bytes/offset", summary="How much of one asset a trusted node has already delivered",
                tags=["node"],
                responses={403: {"description": "not signed by a node on the trust list"}})
async def sync_bytes_offset(body: Dict[str, Any]) -> Dict[str, Any]:
    """«Dove sei arrivato con questo file?» — la domanda prima di ogni invio a pezzi.

    `held: true` se il file è già qui (niente da mandare); altrimenti `offset`,
    i byte che di questo digest sono arrivati e restano su disco: chi manda
    riparte da lì. Un mezzo file dichiarato con un'altra dimensione si scarta
    (offset 0). La domanda pulisce i mezzi file più vecchi di `keeps_days`.
    """
    from . import uploads
    good, why, payload = transfer_module.opened(body, delivery_module.BYTES_AT)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    ref, _room, size, _media = _bytes_payload(payload)
    hex_digest = uploads.normalise_sha256(ref)
    partials = uploads.SYNC_PARTIALS
    partials.sweep()
    days = uploads.sync_partial_days()
    if ASSET_STORE.head(ref) is not None:
        partials.drop(hex_digest)
        return {"ref": ref, "held": True, "offset": size, "size": size, "keeps_days": days}
    return {"ref": ref, "held": False, "offset": partials.offset(hex_digest, size),
            "size": size, "keeps_days": days}


@v1_public.patch("/sync/bytes", summary="A trusted node delivers the next piece of one asset",
                 tags=["node"],
                 responses={403: {"description": "not signed by a node on the trust list"},
                            409: {"description": "not where this node is: resume from `offset`"},
                            413: {"description": "the piece goes past the declared size"},
                            422: {"description": "the whole file is not the digest: discarded"}})
async def sync_bytes_piece(request: Request):
    """Un pezzo dei byte di un file, a partire da `offset` — la porta degli
    upload riprendibili della stanza, per un pari.

    La busta firmata (in `X-EM-Envelope`) nomina digest, dimensione, stanza e
    `offset`; `Upload-Offset`, se c'è, deve dire lo stesso. Un pezzo che non
    parte da dove questo nodo è arrivato: **409** con l'offset vero. Un pezzo
    che va oltre la dimensione: **413**, e niente oltre la dimensione tocca il
    disco. Se la linea cade a metà del pezzo, i byte arrivati restano: la
    prossima domanda li conta. Il pezzo che completa il file: lo sha256 si
    controlla sul file intero (**422** e il mezzo file si scarta se non è il
    digest — finirlo finirebbe la cosa sbagliata), poi si conserva e si annota
    la casa, come la porta intera.
    """
    from starlette.concurrency import run_in_threadpool
    from starlette.requests import ClientDisconnect

    from . import uploads
    envelope = _envelope_from_header(request)
    good, why, payload = transfer_module.opened(envelope, delivery_module.BYTES_PIECE)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    ref, room_id, size, media_type = _bytes_payload(payload)
    try:
        claimed = int(payload.get("offset"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="the envelope names the piece's `offset`") from None
    said = request.headers.get("upload-offset")
    if said is not None and str(said).strip() != str(claimed):
        raise HTTPException(status_code=400, detail=(
            f"Upload-Offset says {said} and the signed envelope says {claimed}: they must agree"))
    hex_digest = uploads.normalise_sha256(ref)
    partials = uploads.SYNC_PARTIALS
    sender = str(payload.get("from") or "")
    if ASSET_STORE.head(ref) is not None:
        partials.drop(hex_digest)
        _record_home(ref, room_id, None)
        _arrived(ref)
        return {"ref": ref, "stored": False, "already": True, "offset": size, "size": size}
    if not partials.claim(hex_digest):
        here = partials.offset(hex_digest, size)
        return JSONResponse(status_code=409, headers={"Upload-Offset": str(here)}, content={
            "detail": f"another piece of {ref} is being written right now (it gives up after "
                      f"{peers_module.silence_seconds()} s of silence)",
            "offset": here, "busy": True})
    try:
        partials.sweep()
        offset = partials.offset(hex_digest, size)
        if claimed != offset:
            return JSONResponse(status_code=409, headers={"Upload-Offset": str(offset)}, content={
                "detail": f"this node has {offset} bytes of {ref}, not {claimed}: resume from {offset}",
                "offset": offset})
        if offset == 0:
            partials.open(hex_digest, size=size, media_type=media_type, room_id=room_id,
                          sender=sender)
        part = partials.part(hex_digest)
        # a piece that starts at 0 and ends the file carries its own hash: the
        # file need not be read again
        hasher = hashlib.sha256() if offset == 0 else None
        try:
            _written, over = await uploads.receive_stream(
                _until_silence(request.stream(), peers_module.silence_seconds()), part,
                append=True, hasher=hasher, limit=size - offset)
        except ClientDisconnect:
            raise HTTPException(status_code=400, detail="the sender went away mid-piece") from None
        except asyncio.TimeoutError:
            # a line that dropped without a word: what arrived is on disk, and
            # the half file is free again for the sender that comes back
            raise HTTPException(status_code=408, detail=(
                f"no byte for {peers_module.silence_seconds()} s: the piece stopped; ask the "
                "offset and go on")) from None
        offset = partials.offset(hex_digest, size)
        headers = {"Upload-Offset": str(offset), "Upload-Length": str(size)}
        if over:
            return JSONResponse(status_code=413, headers=headers, content={
                "detail": f"the piece goes past the declared size ({size} bytes): this node "
                          f"kept the first {offset}", "offset": offset})
        if offset < size:
            return JSONResponse(headers=headers, content={
                "ref": ref, "stored": False, "complete": False, "offset": offset, "size": size})

        # ── the last byte: verify, store, remember the room ─────────────────
        if hasher is not None:
            digest = hasher.hexdigest()
        else:
            digest = await run_in_threadpool(uploads.sha256_of_file, part)
        if digest != hex_digest:
            partials.drop(hex_digest)
            raise HTTPException(status_code=422, detail=(
                f"the {size} bytes received are sha256:{digest}, and the envelope names {ref} "
                "— the half file was discarded; send it again from 0"))
        await _store_file(part, digest, size, media_type)
        partials.drop(hex_digest)
    finally:
        partials.release(hex_digest)
    _record_home(ref, room_id, None)
    _arrived(ref)
    _sync_log.info("bytes from %s: %s (%d) for %s, in pieces", sender, ref, size, room_id)
    return JSONResponse(headers=headers, content={
        "ref": ref, "stored": True, "complete": True, "offset": size, "size": size})


@v1_public.post("/sync/corpus", summary="A trusted node delivers the corpus section of its assets",
                tags=["node"],
                responses={403: {"description": "not signed by a node on the trust list"}})
async def sync_corpus(body: Dict[str, Any]) -> Dict[str, Any]:
    """La sezione di corpus — diritti e provenienza — dei file appena arrivati.

    Fusa con la stessa fusione di `POST /v1/corpus/merge` (additiva, per UUID,
    idempotente). **L'attributore resta quello originale**: misurato il 24 dic
    2026 (`tests/test_il_merge_non_riattribuisce.py`), la fusione non scrive il
    nome di chi chiama dentro la provenienza — e qui chi chiama non è nemmeno
    una persona, è un nodo, quindi non c'è nessun nome da scrivere.

    **I timbri** (MICRO-DTC5) viaggiano nella stessa porta, in una sezione a sé
    (`stamps`, con `words`, la storia delle parole, e `room`), e di solito in
    una busta propria mandata **prima dei byte**: una busta può portare il
    registro, i timbri, o tutti e due. Mai fusi: ogni timbro va a
    `stamp_index.dissolve` con `via: sync:<nodo>` e i depositi d'origine, dopo
    che tutta la sezione è stata verificata (un timbro che non è lo sha256
    dichiarato, o che parla di un altro digest: 422, niente entra). Un timbro il
    cui oggetto non c'è ancora si accoglie e aspetta.

    **Da un pari vecchio**, che manda il timbro come oggetto e il legame
    `data.dtc_stamp` nel registro: dopo la fusione, i legami i cui byte sono nel
    bucket si sciolgono nell'indice come fa la migrazione
    (`stamp_index.dissolve_links`, `via: sync:<nodo>`); `links` nella risposta.
    """
    good, why, payload = transfer_module.opened(body, delivery_module.CORPUS)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    section = payload.get("section")
    has_stamps = "stamps" in payload or "words" in payload
    if section is None and not has_stamps:
        raise HTTPException(status_code=400, detail=(
            "expected a corpus section with `nodes`, a `stamps` section, or both"))
    if section is not None and (not isinstance(section, dict) or "nodes" not in section):
        raise HTTPException(status_code=400, detail="expected a corpus section with `nodes`")
    from starlette.concurrency import run_in_threadpool
    sender = str(payload.get("from") or "")
    out: Dict[str, Any] = {}
    if has_stamps:
        room = str(payload.get("room") or "").strip()
        try:
            out["stamps"] = await run_in_threadpool(
                lambda: delivery_module.receive_stamps(
                    payload.get("stamps"), payload.get("words"), sender=sender, room=room))
        except delivery_module.StampsRefused as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        _sync_log.info("stamps from %s: %s", sender, out["stamps"])
    if section is not None:
        report, version = await run_in_threadpool(lambda: RESIDENT.merge(section, author=None))
        out["report"], out["version"] = report, version
        from . import asset_homes, stamp_index
        out["links"] = await run_in_threadpool(
            lambda: stamp_index.dissolve_links(section, ASSET_STORE, asset_homes.ASSET_HOMES,
                                               via=f"sync:{sender or 'unknown'}"))
        _sync_log.info("corpus from %s: %d nodes", sender, len(section.get("nodes") or []))
    return out


@v1_public.post("/sync/access", summary="A trusted node delivers the people of its rooms, first",
                tags=["node"],
                responses={403: {"description": "not signed by a node on the trust list, or "
                                                "the campaign ended"},
                           413: {"description": "too many rooms in one envelope"}})
def sync_access(body: Dict[str, Any]) -> Dict[str, Any]:
    """La corsia degli accessi (E.D., 1 gen 2027): le persone di una o più stanze
    — proprietario, membri col ruolo, tolti — e niente altro.

    Parte per prima: il guidatore la manda all'inizio di ogni giro, prima dei
    byte, in ogni modo, e il giro automatico anche fuori dalla finestra. Un
    cambio d'accesso è minuscolo e riguarda la sicurezza; i byte sono
    giganteschi e riguardano la comodità.

    **Non rifiuta se qualcuno è nella stanza** (il contrario della porta del
    grafo): un ruolo tolto deve valere soprattutto mentre la persona lavora.
    **Non crea stanze**: una stanza che qui non c'è torna `missing` con la
    frase, e la porta la consegna vera. **Una regola sola**: la firma, la lista
    di fiducia e la fine della campagna delle altre porte, e la stessa
    `_merge_people` della porta della stanza — i ruoli arrivati da chi manda e
    non toccati qui lo seguono, quelli dati qui restano e si dicono.

    Risposta: `{rooms: [{room, taken, changed, people} | {room, taken: false,
    missing: true, why}]}`, una riga per stanza, nello stesso ordine."""
    good, why, payload = transfer_module.opened(body, delivery_module.ACCESS)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    sender = str(payload.get("from") or "")
    told = [r for r in (payload.get("rooms") or []) if isinstance(r, dict)]
    if len(told) > delivery_module.ACCESS_ROOMS_MAX:
        raise HTTPException(status_code=413, detail=(
            f"{len(told)} rooms in one envelope: at most {delivery_module.ACCESS_ROOMS_MAX}"))
    out: List[Dict[str, Any]] = []
    for item in told:
        try:
            room_id = _one_segment(item.get("room"))
        except HTTPException as exc:
            out.append({"room": str(item.get("room") or ""), "taken": False,
                        "why": str(exc.detail)})
            continue
        out.append(_take_access(room_id, item.get("acl"), sender=sender))
    return {"rooms": out}


@v1_public.post("/sync/room", summary="A trusted node delivers a room's graph, after its bytes",
                tags=["node"],
                responses={403: {"description": "not signed by a node on the trust list"},
                           409: {"description": "the graph cites bytes this node does not hold, "
                                                "or somebody is in the room"}})
async def sync_room(body: Dict[str, Any]) -> Dict[str, Any]:
    """Il grafo di una stanza — l'ultimo gradino, e la porta che fa rispettare l'ordine.

    **Rifiuta un documento che cita byte che qui non ci sono**, salvo quelli
    che chi manda dichiara assenti anche da sé (`absent`, i «nowhere»): una
    stanza che parla di file spariti si accetta e si dice, una stanza a cui
    mancano byte che l'altro nodo HA è una consegna fatta nell'ordine sbagliato.

    Una stanza che qui non c'è nasce col titolo e i contenitori di là, e il
    documento si scrive com'è. Una che c'è si fonde nodo per nodo
    (`delivery.merge_document`). Le persone (`_merge_people`): il proprietario
    e i membri che qui mancano arrivano a riempire — un ACL che qui ha già un
    proprietario non cambia proprietario, e un ruolo dato qui non si tocca,
    perché chi decide chi entra in una stanza di questo nodo è chi la gestisce
    qui; un ruolo ARRIVATO da chi manda e non toccato qui lo segue, in salita e
    in discesa, e così le sue assenze (1 gen 2027). Le stesse persone, prima
    dei byte e senza 409, viaggiano anche da sole: `POST /v1/sync/access`. I gruppi non
    viaggiano: un gruppo è di un nodo, e i pacchetti di persone (`transfer.py`)
    sono la strada per portarlo.

    **Una stanza con qualcuno dentro non si fonde** (409, «riprova»): chi è
    collegato riceve operazioni, non documenti, e un documento cambiato sotto
    i suoi piedi sarebbe una copia che diverge in silenzio. L'automatismo
    riprova al giro dopo; nessuno deve ricordarsi niente.
    """
    good, why, payload = transfer_module.opened(body, delivery_module.ROOM)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    return await _receive_room(payload, sender=str(payload.get("from") or ""))


async def _receive_room(payload: Dict[str, Any], *, sender: str,
                        excused: Iterable[str] = ()) -> Dict[str, Any]:
    """The room door's work, for a delivery that came in (`POST /v1/sync/room`)
    and for a room this node went to take (the pull, 27 Dec 2026). `excused`:
    digests the graph may cite without the bytes being here — in the pull, the
    files the peer withheld from this node (its decision, not a wrong order)."""
    room_id = _one_segment(payload.get("room"))
    document = payload.get("document")
    if not isinstance(document, dict) or not isinstance(document.get("graphs"), dict):
        raise HTTPException(status_code=400, detail="expected the room's em.json container")
    travelling = _in_transit_told(payload.get("in_transit"))
    absent = [str(r) for r in payload.get("absent") or []]
    cited = _digests_in(document)
    missing = delivery_module.cited_and_missing(cited, ASSET_STORE.head,
                                                absent + sorted(travelling) + list(excused))
    if missing:
        raise HTTPException(status_code=409, detail=(
            f"the graph cites {len(missing)} digest(s) this node does not hold and the "
            f"sender declared neither absent nor in transit (first: {missing[0]}): bytes "
            "first, then the graph — deliver the bytes and send the room again"))
    registry = rooms()
    descriptor = registry.descriptor(room_id)
    if descriptor.trashed_at:
        raise HTTPException(status_code=409, detail=(
            f"the room {room_id!r} is in this node's trash: restore it here first"))
    created = False
    if descriptor.implicit:
        refs = [str(r) for r in (payload.get("container_refs") or [room_id]) if str(r)]
        _refuse_a_second_live_copy(refs[0] if refs else room_id, room_id)
        descriptor = registry.create(room_id, title=str(payload.get("title") or room_id),
                                     container_refs=refs or None,
                                     created_by=payload.get("created_by"))
        created = True

    acl = load_acl(room_id)
    told = payload.get("acl") or {}
    acl_changed, people_report = _merge_people(acl, told, sender=sender)
    if acl_changed:
        save_acl(room_id, acl)
    _log_people(room_id, sender, people_report)

    primary = descriptor.primary_ref
    live = registry.peek(room_id)
    if live is not None and live.sockets:
        raise HTTPException(status_code=409, detail=(
            f"{len(live.sockets)} connection(s) are in the room {room_id!r}: a graph is not "
            "merged under people's feet. Try again when the room is empty"))
    if registry.store.get(primary) is None and (live is None or not live.unsaved):
        registry.store.put(primary, document)
        if live is not None:
            registry.forget(room_id)
        report: Dict[str, Any] = {"written": True,
                                  "added_graphs": sorted(document.get("graphs") or {})}
    else:
        merged = await _ws.merge_from_peer(await registry.get(room_id), document)
        if merged is None:
            raise HTTPException(status_code=409, detail=(
                f"somebody entered the room {room_id!r} meanwhile: try again"))
        report = {**merged, "written": False}
    marked, closed = _note_in_transit(room_id, cited, travelling, absent, sender=sender)
    _sync_log.info("room from %s: %s (created=%s, in transit %d)", sender,
                   room_id, created, marked)
    return {"room_id": room_id, "created": created, "acl_filled": acl_changed,
            "people": people_report,
            "absent": len(absent), "in_transit": marked, "in_transit_closed": closed,
            "report": report}


def _log_people(room_id: str, sender: str, report: Dict[str, Any]) -> None:
    if (report["role_changed"] or report["taken_out"] or report["kept"]
            or report["not_readded"]):
        _sync_log.info("room %s from %s: roles changed %s, people taken out %s, kept %s, "
                       "not re-added %s", room_id, sender,
                       [(c["orcid"], c["before"], c["after"]) for c in report["role_changed"]],
                       report["taken_out"], [k["orcid"] for k in report["kept"]],
                       report["not_readded"])


def _merge_people(acl: Acl, told: Dict[str, Any], *, sender: str
                  ) -> Tuple[bool, Dict[str, Any]]:
    """The people of a room that arrived, merged into this node's access list.
    → `(changed, report)`; the report goes back to the sender as `people`.

    **Presences fill**: an owner arrives when this node has none, a member when
    this node gives them no role — and the grant is marked as come from
    `sender` (`acl.arrived`).

    **Roles follow** (E.D., 1 Jan 2027: «aggiornare i ruoli sull'istituzionale
    se sul campo vengono modificati»). A member whose role here ARRIVED from
    `sender` and that nobody here touched since takes the role the sender
    declares now — up or down, reported in `role_changed` as `{orcid, before,
    after}`. Measured before: a role changed on the field stayed as it was on
    the institutional node, in silence, in both directions. The rule of
    provenance is the one of the absences: a role given HERE, or of before
    1 Jan 2027, is not touched and goes into `kept` with the reason and both
    roles (`role_here`, `role_there`) — better a role to fix by hand than a
    fusion that demotes the wrong person. The owner never changes.

    **Absences travel** (E.D., 1 Jan 2027). The sender names who it took out
    (`acl.removed`). A person taken out there is taken out HERE when, and only
    when, their grant here came from that same node with a delivery and nobody
    here touched it since. That is how «taken out» is told from «never known»,
    measured on the Pi of the tests: the field only names people it took out,
    so a person the institutional node added on its own is never named — and a
    person named whose grant here is this node's own (given here, or arrived
    before 1 Jan 2027, when nothing recorded where a grant came from) STAYS,
    and is reported in `kept` with the reason: better a person to take out by
    hand than a fusion that takes out the wrong one.

    **A person taken out HERE does not come back with a fill**: the one who
    manages the room on this node decides who enters it here. Reported in
    `not_readded`; a manager here gives the role again if it is wanted."""
    changed = False
    report: Dict[str, Any] = {"added": [], "role_changed": [], "taken_out": [], "kept": [],
                              "not_readded": []}
    if not acl.owner and told.get("owner"):
        acl.owner = str(told["owner"])
        acl.members.pop(acl.owner, None)
        acl.removed.pop(acl.owner, None)
        changed = True
    gone = told.get("removed") if isinstance(told.get("removed"), dict) else {}
    for orcid, role in (told.get("members") or {}).items():
        key = str(orcid)
        if not key or key == acl.owner or key in gone:
            continue
        parsed = parse_role(str(role))
        if parsed is None or parsed is Role.OWNER:      # a role this node does not know
            continue
        if key in acl.members:
            held = acl.members[key]
            if held == parsed:
                continue
            came_from = acl.arrived.get(key)
            if sender and came_from == sender:
                # ROLES FOLLOW (1 Jan 2027): it came from there, nobody here
                # touched it — the sender's word on it is still the word
                acl.members[key] = parsed
                report["role_changed"].append({"orcid": key, "before": held.value,
                                               "after": parsed.value})
                changed = True
            else:
                report["kept"].append({
                    "orcid": key, "role_here": held.value, "role_there": parsed.value,
                    "why": (f"{parsed.value} at «{sender or 'the sender'}», {held.value} kept "
                            f"here: their role here was given on this node or arrived from "
                            f"«{came_from}»" if came_from else
                            f"{parsed.value} at «{sender or 'the sender'}», {held.value} kept "
                            "here: this node does not know where their role came from (given "
                            "here, or arrived before 1 Jan 2027). A manager of the room here "
                            "changes it by hand if it must follow")})
            continue
        if key in acl.removed and not acl.removed[key].get("via"):
            report["not_readded"].append(key)
            continue
        acl.members[key] = parsed
        acl.removed.pop(key, None)
        if sender:
            acl.arrived[key] = sender
        report["added"].append(key)
        changed = True
    for orcid, note in gone.items():
        key = str(orcid)
        if not key or key == acl.owner:
            continue
        note = note if isinstance(note, dict) else {}
        if key not in acl.members:
            continue
        came_from = acl.arrived.get(key)
        if sender and came_from == sender:
            acl.take_out(key, by=note.get("by"), at=note.get("at"), via=sender)
            report["taken_out"].append(key)
            changed = True
        else:
            report["kept"].append({"orcid": key, "why": (
                f"taken out at «{sender or 'the sender'}», kept here: their role here was "
                f"given on this node or arrived from «{came_from}»" if came_from else
                f"taken out at «{sender or 'the sender'}», kept here: this node does not know "
                "where their role came from (given here, or arrived before 1 Jan 2027). "
                "A manager of the room here takes them out by hand if they must go")})
    return changed, report


# ── in transit (policy 4): announced by the sender, closed by the bytes ──────

def _in_transit_told(raw: Any) -> Dict[str, Dict[str, Any]]:
    """The `in_transit` list of a room delivery → ref → `{home, size, media_type}`.
    A plain digest is accepted too (no home said: the room it comes for)."""
    out: Dict[str, Dict[str, Any]] = {}
    for item in raw or []:
        entry = item if isinstance(item, dict) else {"ref": item}
        ref = str(entry.get("ref") or "").strip()
        if asset_ref_valid(ref):
            out[ref] = {"home": str(entry.get("home") or "") or None}
    return out


def _note_in_transit(room_id: str, cited: Iterable[str], travelling: Dict[str, Dict[str, Any]],
                     absent: List[str], *, sender: str) -> Tuple[int, int]:
    """After the room is in: mark the references in transit that are not here,
    and close those whose bytes are here or that the sender now says are gone.
    → (marked, closed). A failure of the record is said in the log and does
    not undo the delivery: the mark is a courtesy to whoever looks, never a gate."""
    from . import asset_homes
    from .rooms import now_iso
    homes = asset_homes.ASSET_HOMES
    marked = closed = 0
    gone = set(absent)
    try:
        for ref in sorted({str(r) for r in cited if r}):
            if ref in travelling and ASSET_STORE.head(ref) is None:
                homes.mark_away(ref, room_id, node=sender,
                                home=travelling[ref].get("home") or room_id, at=now_iso())
                marked += 1
            elif ASSET_STORE.head(ref) is not None or ref in gone:
                closed += int(homes.arrived(ref, room_id))
    except Exception as exc:  # noqa: BLE001
        _sync_log.warning("room %s from %s: the in-transit marks were not written: %s",
                          room_id, sender, exc)
    return marked, closed


def _in_transit_here(ref: str, room_id: Optional[str], *, held: Optional[bool] = None
                     ) -> Optional[Dict[str, Any]]:
    """The in-transit mark of `ref` (for `room_id`, or for any room), or None.
    The store is asked first: bytes that are here are not on their way."""
    from . import asset_homes
    try:
        if held is None:
            held = ASSET_STORE.head(ref) is not None
        if held:
            return None
        marks = asset_homes.ASSET_HOMES.away(ref)
    except Exception:  # noqa: BLE001 — a record that will not read: not in transit
        return None
    if room_id is not None:
        return marks.get(room_id)
    return next(iter(marks.values()), None) if marks else None


def _arrived(ref: str) -> None:
    from . import asset_homes
    try:
        asset_homes.ASSET_HOMES.arrived(ref)
    except Exception as exc:  # noqa: BLE001
        _sync_log.warning("%s arrived, and its in-transit mark did not clear: %s", ref, exc)


# ── the sending side ─────────────────────────────────────────────────────────

class _LocalSource:
    """The driver's source on THIS node: the stores the room lives in."""

    def __init__(self, room_id: str, document: Dict[str, Any]):
        self.room_id = room_id
        self.document = document

    def inventory(self) -> List[Dict[str, Any]]:
        return reconcile_module.inventory(_digests_in(self.document), ASSET_STORE.head)

    def read(self, ref: str) -> Optional[bytes]:
        return ASSET_STORE.get(ref)

    def read_range(self, ref: str, start: int, length: int) -> Optional[bytes]:
        """A slice of the bytes, for the delivery in pieces (28 Dec 2026): the
        whole file never enters this process, whatever its size."""
        reader = getattr(ASSET_STORE, "read_range", None)
        if reader is None:
            data = ASSET_STORE.get(ref)
            return None if data is None else data[start:start + length]
        return reader(ref, start, length)

    def corpus_slice(self, refs: List[str]) -> Dict[str, Any]:
        from .corpus import slice_for
        return slice_for(RESIDENT.read(), refs)

    def stamps_for(self, refs: List[str]) -> List[Dict[str, Any]]:
        from . import stamp_index
        return stamp_index.speaking_of(refs)

    def words_for(self, refs: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        from . import stamp_index
        out = {}
        for ref in refs:
            h = stamp_index.hex_of(ref)
            entries = stamp_index.index().descriptions(h) if h else []
            if entries:
                out[h] = entries
        return out

    def home_of(self, ref: str) -> Optional[str]:
        """The room these bytes live in on THIS node (`asset_homes`): what a
        reference in transit names, so that whoever looks knows where they are."""
        try:
            return _home_of(ref)
        except Exception:  # noqa: BLE001
            return None

    def room_record(self) -> Dict[str, Any]:
        descriptor = rooms().descriptor(self.room_id)
        return {"room": self.room_id, "title": descriptor.title,
                "container_refs": list(descriptor.container_refs),
                "created_by": descriptor.created_by,
                "acl": _acl_record(self.room_id),
                "document": self.document}

    def access_record(self) -> Dict[str, Any]:
        """The people of the room, alone: what the access lane carries (1 Jan
        2027) — the same list the room's envelope carries, from one function."""
        return _acl_record(self.room_id)


def _acl_record(room_id: str) -> Dict[str, Any]:
    """The people of a room as they travel: owner, members with their role, and
    the absences — who was taken out here, so that the receiver takes them out
    there too (1 Jan 2027); never somebody who is in."""
    acl = load_acl(room_id)
    return {"owner": acl.owner,
            "members": {k: v.value for k, v in acl.members.items()},
            "removed": {k: {f: v.get(f) for f in ("at", "by") if v.get(f)}
                        for k, v in acl.removed.items()
                        if k not in acl.members and k != acl.owner}}


def _take_access(room_id: str, told: Any, *, sender: str) -> Dict[str, Any]:
    """An access list that came in, merged into this node's — the work of the
    access lane (`POST /v1/sync/access`, and the pull's step `access`).

    The same `_merge_people` as the room's door: one rule, one answer. What is
    different is what is NOT here: no bytes checked, no graph, **no refusal
    when somebody is in the room** (a role taken away must count above all
    while the person is working: every write re-reads the role, and the session
    of «Open with EMStudio» renews only with one) and **no room created**: a
    list of people without its room is a name, not an access — the room and its
    people arrive with the room's delivery."""
    registry = rooms()
    if not registry.exists(room_id):
        descriptor = registry.descriptor(room_id)
        return {"room": room_id, "taken": False, "missing": True, "why": (
            "in this node's trash: restore it here first, and its people follow"
            if descriptor.trashed_at else
            "not on this node: the access lane does not create rooms — the room, and its "
            "people with it, arrive with the delivery of the room")}
    acl = load_acl(room_id)
    changed, report = _merge_people(acl, told if isinstance(told, dict) else {}, sender=sender)
    if changed:
        save_acl(room_id, acl)
    _log_people(room_id, sender, report)
    return {"room": room_id, "taken": True, "changed": changed, "people": report}


class _LocalSink:
    """The pull's sink on THIS node (27 Dec 2026): the same stores and the same
    door code a delivery that came in would use — a room taken from the peer is
    written exactly as a room the peer sent."""

    def __init__(self, peer: str, room_id: str):
        self.peer = peer
        self.room_id = room_id

    def has(self, ref: str) -> bool:
        return ASSET_STORE.head(ref) is not None

    def put(self, ref: str, data: bytes, media_type: str) -> None:
        got = ASSET_STORE.put(data, media_type or "application/octet-stream")
        if str((got or {}).get("ref") or ref) != ref:
            raise ValueError(f"the store filed the bytes as {got.get('ref')}, not {ref}")
        # their home here is the room they came for, as for a delivery
        _record_home(ref, self.room_id, None)
        _arrived(ref)

    def keeper(self, ref: str, size: int, media_type: str):
        """The half file of a file taken in pieces (28 Dec 2026): the same
        `sync-<hex>.part` a delivery that comes in writes, so it survives a
        restart and the same round cleans it."""
        from . import uploads
        return uploads.PartialKeeper(uploads.SYNC_PARTIALS, ref, size, media_type,
                                     room_id=self.room_id, sender=self.peer,
                                     store=self._store_path)

    def _store_path(self, path: pathlib.Path, digest: str, size: int, media_type: str) -> None:
        """A finished half file into the store — a rename on a directory store,
        never a read into memory — and its home here, as `put` does."""
        put_file = getattr(ASSET_STORE, "put_file", None)
        if put_file is not None:
            put_file(path, digest, size, media_type or "application/octet-stream")
        else:
            ASSET_STORE.put(path.read_bytes(), media_type or "application/octet-stream")
        ref = f"sha256:{digest}"
        _record_home(ref, self.room_id, None)
        _arrived(ref)
        _sync_log.info("pull from %s: %s (%d) for %s, to this disk", self.peer, ref, size,
                       self.room_id)

    def stamps_held(self, refs: List[str]) -> Tuple[List[Dict[str, Any]], Dict[str, List[str]]]:
        from . import stamp_index
        mine = stamp_index.speaking_of(refs)
        pairs = [[e["digest"], e["stamp_sha256"]] for e in mine]
        return stamp_index.held(pairs), stamp_index.word_keys(refs)

    def take_stamps(self, records: List[Dict[str, Any]], words: Dict[str, Any]) -> Dict[str, Any]:
        return delivery_module.receive_stamps(records, words, sender=self.peer,
                                              room=self.room_id)

    def take_corpus(self, section: Dict[str, Any]) -> Dict[str, Any]:
        from . import asset_homes, stamp_index
        report, version = RESIDENT.merge(section, author=None)
        links = stamp_index.dissolve_links(section, ASSET_STORE, asset_homes.ASSET_HOMES,
                                           via=f"sync:{self.peer}")
        return {"report": report, "version": version, "links": links}

    def take_access(self, told: Dict[str, Any]) -> Dict[str, Any]:
        """The access lane of the pull (1 Jan 2027): the people of the room as
        the peer keeps them, merged here before any byte is taken."""
        return _take_access(self.room_id, told, sender=self.peer)

    def take_room(self, record: Dict[str, Any], excused: List[str],
                  travelling: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], str]:
        import functools
        from anyio import from_thread
        payload = {**record, "in_transit": travelling}
        try:
            out = from_thread.run(functools.partial(_receive_room, payload, sender=self.peer,
                                                    excused=excused))
        except HTTPException as exc:
            return {}, str(exc.detail)
        return out, ""


def _pulls_from(peer: str, room_id: str) -> bool:
    """Whether this node takes `room_id` from `peer`: it accepted a ticket from
    that peer, and the ticket names the room. The peer decides what it gives;
    this only spares a call that would be refused."""
    got = twinning_module.accepted().get(peer)
    return bool(got) and room_id in (got.get("rooms") or [])


async def _drive_room(room_id: str, peer: str, mode: str = "all") -> Dict[str, Any]:
    import copy as _copy
    from starlette.concurrency import run_in_threadpool
    room = await rooms().find(room_id)
    pulling = _pulls_from(peer, room_id)
    if room is None and not pulling:
        raise HTTPException(status_code=404, detail=f"no room {room_id!r} on this node")
    source = None
    if room is not None:
        async with room.lock:
            document = _copy.deepcopy(room.document)
        source = _LocalSource(room_id, document)
    transport = peers_module.Transport(peer, sender=node_name())
    sink = _LocalSink(peer, room_id) if pulling else None
    report = await run_in_threadpool(
        lambda: delivery_module.drive(source, transport, room_id=room_id, mode=mode, sink=sink))
    # the clock of the field (28 Dec 2026): the first question of the round
    # measured it; the report carries the frame it was made in, and the first
    # round in which the peer answered is written once (the field's page offers
    # the window only after it)
    if report.get("peer_reached") or (report.get("pull") or {}).get("reached"):
        try:
            clock_module.round_seen(peer)
        except Exception:  # noqa: BLE001 — a note that will not write does not stop a round
            pass
    report["clock"] = _clock_frame()
    return report


def _clock_frame() -> Dict[str, Any]:
    """This node's frame of time, declared (`clock.declare`): its name, the zone
    it declares (the window's, which is the field's; none when no window says
    it — the node keeps UTC and does not guess), and its clock against the last
    peer it could measure."""
    window = delivery_module.auto_policy().get("window") or {}
    return clock_module.declare(node=node_name() or "",
                                tz=str(window.get("tz") or "") if window.get("on") else "")


# ── the pull door: the field calls, and takes what waits for it (27 Dec 2026) ─

def _assigned(sender: str) -> Tuple[str, Dict[str, Any]]:
    """The field that signs as `sender`, and its ticket — or 403 with why."""
    got = twinning_module.field_of_sender(sender)
    if got is None:
        raise HTTPException(status_code=403, detail=(
            f"«{sender}» holds no twinning ticket from this node: a node takes only the rooms "
            "its ticket assigns (POST /v1/admin/twinning/ticket, then its receipt)"))
    return got


async def _pull_verdict(room_id: str, ref: str, assigned: Iterable[str]) -> Tuple[str, str]:
    """Whether a file of an assigned room goes to the field: `(state, why)`.

    The same questions the gate of `GET …/asset/{ref}` asks, answered for a
    NODE and not for a person. A node is nobody: what lets it have a file is
    the ticket, which names the rooms whose people work in the field. So:

    * a file a repair keeps closed, or in the trash: not given;
    * an embargo stated by a room that is NOT on the ticket: not given (the
      embargo is granted by the room that states it, and that room did not send
      its people to the field);
    * a licence said anywhere publishes it: given;
    * otherwise its ONE home (F1) decides: a home on the ticket, or no home
      known (the room cites it, and is its only home) — given; a home in a room
      not on the ticket — not given: the citing room holds a reference, not a key.

    An embargo stated by an assigned room does NOT keep the file here: the room
    travels with its people (`acl`) and the field's own gate applies that
    embargo there, to persons, as this node's does."""
    from . import asset_homes
    rooms_ok = set(assigned)
    digest = _digest_of(ref)
    if _repair_book().is_held(digest):
        return "withheld", "kept closed by a repair here, until a person decides"
    try:
        if asset_homes.ASSET_HOMES.in_trash(digest):
            return "withheld", "in this node's trash"
    except Exception:  # noqa: BLE001 — a record that will not read: no trash known
        pass
    published = False
    for candidate in [room_id] + [r for r in await _rooms_holding(digest) if r != room_id]:
        try:
            rights = await _asset_rights(candidate, ref)
        except Exception:  # noqa: BLE001 — fail-closed, as the gate
            return "unread", f"what room {candidate!r} says about it will not read right now"
        if not rights:
            continue
        if rights.get("embargo_active") and candidate not in rooms_ok:
            return "withheld", (f"under embargo until {rights.get('embargo')} by a room that "
                                "is not on this field's ticket")
        if rights.get("license") and not rights.get("license_is_default"):
            published = True
    if published:
        return "open", ""
    home = _home_of(ref)
    if home and home not in rooms_ok:
        return "withheld", (f"its home is another room, not on this field's ticket: "
                            "the room cites it, and does not give it")
    return "open", ""


#: The pull in pieces (28 Dec 2026, MICRO «il ritiro dei file grandi»): the
#: largest piece one call gives. [scelta] Four of the sender's pieces (the field
#: asks for one, 64 MiB): room for a field that asks bigger ones on a good line,
#: and a ceiling, because a piece is one response that holds the door's verdict
#: for its whole length.
_PULL_PIECE_MAX = 4 * 64 * 1024 * 1024


def _ranged_bytes(ref: str, start: int, length: int, slice_size: int = 4 * 1024 * 1024):
    """The bytes `[start, start+length)` of a stored file, a slice at a time
    (`read_range`), for a response that never holds the file: the institutional
    node gives a 6.58 GB file to a field without taking 6.58 GB of memory.
    A store that stops giving bytes ends the body short — the field counts
    what came and says so. A plain generator: Starlette runs it in a thread."""
    reader = getattr(ASSET_STORE, "read_range", None)
    whole: Optional[bytes] = None
    at, stop = start, start + length
    while at < stop:
        want = min(slice_size, stop - at)
        if reader is not None:
            data = reader(ref, at, want)
        else:
            if whole is None:
                whole = ASSET_STORE.get(ref) or b""
            data = whole[at:at + want]
        if not data:
            _sync_log.warning("pull: %s stopped being readable at byte %d", ref, at)
            return
        at += len(data)
        yield data


@v1_public.post("/sync/pull", summary="A twinned field node takes what this node keeps for it",
                tags=["node"],
                responses={403: {"description": "not signed by a twinned node, the room is not "
                                                "on its ticket, or the campaign ended"}})
async def sync_pull(body: Dict[str, Any]):
    """The fifth door, the only one where the CALLER takes (27 Dec 2026).

    A field node has no address and no resolvable name: the institutional node
    cannot call it. So the field calls, pushes what it has through the four
    doors beside this one, and then takes here, in the same order — `plan`,
    `stamps`, `bytes` (one file per call, the raw bytes), `corpus`, `room`.

    **`piece`** (28 Dec 2026): the bytes `[offset, offset+length)` of one file,
    at most `_PULL_PIECE_MAX` — what a field asks for a big file, resuming from
    its own half file. `bytes` and `piece` are both STREAMED from the store a
    slice at a time (`read_range`): this node never holds the file. A node older
    than this answers 400 to `piece` («a pull step is one of…»), and the field
    takes the file whole through `bytes`, saying so.

    **What may be taken is decided here**: only the rooms of the field's ticket,
    and in them each file as `_pull_verdict` says. Every answer but the bytes is
    a signed envelope (`stratigraph-sync-pulled`) addressed to the caller; the
    bytes verify themselves by their digest. No register: the plan is computed
    at each call, and the field takes the difference."""
    good, why, payload = transfer_module.opened(body, delivery_module.PULL)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    sender = str(payload.get("from") or "")
    field, ticket = _assigned(sender)
    room_id = _one_segment(payload.get("room"))
    assigned = list(ticket.get("rooms") or [])
    if room_id not in assigned:
        raise HTTPException(status_code=403, detail=(
            f"the room {room_id!r} is not on the ticket of «{field}»: a field sees only the "
            "rooms of its ticket"))
    step = str(payload.get("step") or "")
    me = node_name() or "this-node"

    def answer(**fields: Any) -> Dict[str, Any]:
        return transfer_module.sealed(delivery_module.PULLED, me, to=sender, step=step,
                                      room=room_id, **fields)

    if step == "access":
        # THE ACCESS LANE of the pull (1 Jan 2027): the people alone, first,
        # and without opening the room — a room that is not here is said, not 404
        if not rooms().exists(room_id):
            return answer(missing=True, why=f"no room {room_id!r} on this node")
        _sync_log.info("pull by %s: the people of %s", field, room_id)
        return answer(acl=_acl_record(room_id))
    room = await rooms().find(room_id)
    if room is None:
        raise HTTPException(status_code=404, detail=f"no room {room_id!r} on this node")

    async def verdicts(refs: Iterable[str]) -> Dict[str, Tuple[str, str]]:
        cited = set(_digests_in(room.document))
        out: Dict[str, Tuple[str, str]] = {}
        for ref in refs:
            if ref not in cited:
                out[ref] = ("withheld", "not cited by this room")
            elif ASSET_STORE.head(ref) is None:
                out[ref] = ("missing", "not on this node either")
            else:
                out[ref] = await _pull_verdict(room_id, ref, assigned)
        return out

    def asked() -> List[str]:
        refs = [str(r) for r in payload.get("refs") or [] if asset_ref_valid(str(r))]
        if len(refs) > reconcile_module.MAX_REFS:
            raise HTTPException(status_code=413, detail=(
                f"at most {reconcile_module.MAX_REFS} digests in one question: ask in pages"))
        return refs

    if step == "plan":
        rows = reconcile_module.inventory(_digests_in(room.document), ASSET_STORE.head)
        told = await verdicts([r["ref"] for r in rows])
        files = []
        for r in rows:
            state, why_not = told[r["ref"]]
            entry = {"ref": r["ref"], "size": int(r.get("size") or 0),
                     "media_type": str(r.get("media_type") or ""), "state": state,
                     "home": _home_of(r["ref"]) or room_id}
            if why_not:
                entry["why"] = why_not
            files.append(entry)
        return answer(files=files)
    if step in ("bytes", "piece"):
        ref = str(payload.get("ref") or "")
        if not asset_ref_valid(ref):
            raise HTTPException(status_code=400, detail=f"not an asset reference: {ref!r}")
        state, why_not = (await verdicts([ref]))[ref]
        if state != "open":
            raise HTTPException(status_code=403 if state == "withheld" else 404,
                                detail=f"{ref} is not given to «{field}»: {why_not}")
        head = ASSET_STORE.head(ref)
        if head is None:
            raise HTTPException(status_code=404, detail=f"{ref} is not on this node")
        total = int(head.get("size") or 0)
        start, length = 0, total
        if step == "piece":
            try:
                start, length = int(payload.get("offset")), int(payload.get("length"))
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=(
                    "a piece names its `offset` and `length` in bytes")) from None
            if start < 0 or length <= 0 or start + length > total:
                raise HTTPException(status_code=416, detail=(
                    f"{ref} is {total} bytes here: there is no piece of {length} bytes from "
                    f"byte {start}"))
            if length > _PULL_PIECE_MAX:
                raise HTTPException(status_code=413, detail=(
                    f"at most {_PULL_PIECE_MAX} bytes in one piece, not {length}"))
        if step == "bytes" or start == 0:
            _sync_log.info("pull by %s: %s (%d) of %s%s", field, ref, total, room_id,
                           "" if step == "bytes" else ", in pieces")
        from fastapi.responses import StreamingResponse
        return StreamingResponse(
            _ranged_bytes(ref, start, length), media_type=str(
                head.get("media_type") or "application/octet-stream"),
            headers={"Content-Length": str(length), "X-EM-Size": str(total),
                     "X-EM-Offset": str(start)})
    if step == "stamps":
        from . import stamp_index
        told = await verdicts(asked())
        refs = [r for r, (st, _w) in told.items() if st == "open"]
        offered = stamp_index.speaking_of(refs)
        todo = delivery_module.stamps_to_send(offered, list(payload.get("held") or []))
        page = todo[:delivery_module.STAMPS_PER_ENVELOPE]
        have = payload.get("words") or {}
        words: Dict[str, List[Dict[str, Any]]] = {}
        for ref in refs:
            h = stamp_index.hex_of(ref)
            entries = stamp_index.index().descriptions(h) if h else []
            known = set((have or {}).get(h) or [])
            fresh = [e for e in entries if stamp_index.word_key(e) not in known]
            if fresh:
                words[h] = fresh
        return answer(stamps=[delivery_module.stamp_record(e) for e in page], words=words,
                      more=len(todo) > len(page))
    if step == "corpus":
        from .corpus import slice_for
        told = await verdicts(asked())
        refs = [r for r, (st, _w) in told.items() if st == "open"]
        section = slice_for(RESIDENT.read(), refs) if refs else {"nodes": []}
        return answer(section=section)
    if step == "room":
        import copy as _copy
        async with room.lock:
            document = _copy.deepcopy(room.document)
        record = _LocalSource(room_id, document).room_record()
        refs = reconcile_module.inventory(_digests_in(document), ASSET_STORE.head)
        record["absent"] = [r["ref"] for r in refs if not r.get("here")]
        _sync_log.info("pull by %s: room %s", field, room_id)
        return answer(record=record)
    raise HTTPException(status_code=400, detail=(
        f"a pull step is one of access, plan, stamps, bytes, piece, corpus, room — "
        f"not {step!r}"))


class SyncRunOut(BaseModel):
    room_id: str
    peer: str
    #: `all` (bytes, corpus, room) or `graph` (policy 4: no bytes)
    mode: str = "all"
    peer_reached: bool = False
    done: bool = False
    why: str = ""
    plan_before: Dict[str, Any] = Field(default_factory=dict)
    sent: List[str] = Field(default_factory=list)
    already_there: List[str] = Field(default_factory=list)
    failed: List[Dict[str, Any]] = Field(default_factory=list)
    bytes_sent: int = 0
    stamps: Dict[str, Any] = Field(default_factory=dict)
    corpus: Dict[str, Any] = Field(default_factory=dict)
    room: Dict[str, Any] = Field(default_factory=dict)
    plan_after: Dict[str, Any] = Field(default_factory=dict)
    nowhere: List[str] = Field(default_factory=list)
    #: the files that went as references in transit (`mode=graph`)
    in_transit: List[str] = Field(default_factory=list)
    seconds: Dict[str, float] = Field(default_factory=dict)
    #: set when the room is not on this node yet and there was nothing to send
    push_skipped: str = ""
    #: the big files of the push (28 Dec 2026): one line each from 64 MiB up —
    #: `{ref, size, arrived, resumed_from, done, resumable, seconds, why?, note?}`.
    #: Written by `delivery.py` since that day and, until this field existed,
    #: dropped in silence by this model (measured on the Pi on 28 Dec 2026)
    large: List[Dict[str, Any]] = Field(default_factory=list)
    #: the sentence about a peer older than the delivery in pieces, when one was met
    old_peer: str = ""
    #: the second half (27 Dec 2026): what this node TOOK from the peer, with its
    #: own outcome — `{reached, done, why, plan, taken, bytes_taken, failed,
    #: withheld, stamps, corpus, room, seconds}`, and since 28 Dec 2026 `large`
    #: and `old_peer` with the words of the push. Absent when this node takes
    #: nothing from that peer (no ticket from it naming the room). A pull that
    #: failed does not change `done`, which is the push's
    pull: Optional[Dict[str, Any]] = None
    #: the clock of the field (28 Dec 2026): the frame of time the round was
    #: made in — whose clock, which zone, how far off it was at the last
    #: measurement and when, or that it is not known (`clock.declare`)
    clock: Optional[Dict[str, Any]] = None
    #: set by the automatic round when the window was set aside because the
    #: clock is not known or too far off: `{set_aside: true, why}` — the round
    #: sent everything, and says so
    window: Optional[Dict[str, Any]] = None
    #: THE ACCESS LANE (1 Jan 2027): the people of the room, sent before the
    #: bytes through `POST /v1/sync/access` — `{sent, done, why, room: {taken,
    #: changed, people | missing, why}, seconds, old_peer?}`. Absent when the
    #: source does not give an access list. The pull's own is `pull.access`
    access: Optional[Dict[str, Any]] = None


@v1.post("/rooms/{room_id}/sync", summary="Deliver this room to a peer now: bytes, corpus, graph",
         response_model=SyncRunOut, tags=["assets"],
         responses={403: {"description": "neither a manager of this room nor an operator"},
                    404: {"description": "no such room"}})
async def room_sync_now(room_id: str, request: Request,
                        peer: str = Query(description="the name of a trusted node with an address"),
                        mode: Literal["all", "graph"] = Query(
                            "all", description="`graph`: corpus and room without the bytes, "
                                               "the missing files announced in transit")
                        ) -> SyncRunOut:
    """La politica 2: **a mano**, una stanza alla volta.

    Bussa, manda la differenza nell'ordine byte → corpus → grafo, e bussa di
    nuovo: `plan_after.to_send` dice che cosa è rimasto, chiesto al pari e non
    dedotto da quello che si è mandato. Rilanciato dopo un guasto riparte dalla
    differenza, perché non c'è nessun registro che se la ricordi.

    **Porta: chi gestisce la stanza, o un operatore del nodo.** Mandare una
    stanza a un altro nodo è decidere dove vivono i suoi dati, che è più che
    leggerla; e il pari si sceglie fra quelli scritti dall'operatore, mai per
    indirizzo.

    **`mode=graph`** (politica 4): corpus e stanza senza i byte. I file che il
    pari non ha partono come riferimenti **in viaggio**, con la loro casa di
    qui; di là la stanza si vede subito, e il giro pieno successivo li chiude.
    """
    _acl, _room, role, _who = await _acting_role(room_id, request)
    if not (role is not None and role.can_manage):
        try:
            _require_operator(request)
        except HTTPException:
            raise HTTPException(status_code=403, detail=(
                "sending a room to another node is for whoever manages the room, or an "
                "operator of this node")) from None
    report = await _drive_room(room_id, peer, mode)
    _sync_failed(report, peer, how="by hand")
    return SyncRunOut(peer=peer, **report)


#: THE LAST OUTCOME of each room towards each peer, IN THIS PROCESS'S MEMORY
#: (the panel «Sincronizzazione», 28 Dec 2026): when it last went through and
#: why it last did not. Not a register of transfers, and nothing reads it to
#: decide anything — what is where is asked to the peer every time (the plan);
#: this is only what the last attempts SAID, gone at a restart, and the panel
#: says since when. The failures also stay in the register of problems.
_SYNC_LAST: Dict[str, Dict[str, Any]] = {}
import datetime as _sync_dt  # noqa: E402 — only for the line below
_SYNC_SINCE: str = _sync_dt.datetime.now(_sync_dt.timezone.utc).replace(microsecond=0).isoformat()


def _sync_remember(report: Dict[str, Any], peer: str, how: str) -> None:
    from .rooms import now_iso
    room_id = str(report.get("room_id") or "")
    if not room_id:
        return
    at = now_iso()
    entry = _SYNC_LAST.setdefault(f"{room_id}|{peer}", {"room": room_id, "peer": peer})
    failed = report.get("failed") or []
    if report.get("done") and not failed:
        entry["ok"] = {"at": at, "how": how, "mode": report.get("mode", "all"),
                       "sent": len(report.get("sent") or []),
                       "bytes_sent": int(report.get("bytes_sent") or 0),
                       "in_transit": len(report.get("in_transit") or [])}
        entry["ok"].update(_speed_of(entry["ok"]["bytes_sent"], report.get("seconds")))
    elif not report.get("push_skipped"):
        entry["failed"] = {"at": at, "how": how,
                           "why": str(report.get("why") or (f"{len(failed)} item(s) failed"
                                                            if failed else "not done")),
                           "failed": len(failed),
                           "peer_reached": bool(report.get("peer_reached"))}
    took = report.get("pull")
    if took:
        entry["pull"] = {"at": at, "how": how, "done": bool(took.get("done")),
                         "taken": len(took.get("taken") or []),
                         "bytes_taken": int(took.get("bytes_taken") or 0),
                         "why": str(took.get("why") or "")}
        entry["pull"].update(_speed_of(entry["pull"]["bytes_taken"], took.get("seconds")))


#: below this, the time a transfer took is the time of its handshakes and not
#: of the line: a speed «measured» on a few kilobytes would promise minutes for
#: gigabytes that take hours
_SPEED_MIN_BYTES = 1024 * 1024


def _speed_of(moved: int, seconds: Any) -> Dict[str, Any]:
    """`{bytes_per_second, seconds_bytes}` from a report's byte phase, or
    nothing when it is too small to say anything about the line."""
    took = float((seconds or {}).get("bytes") or 0) if isinstance(seconds, dict) else 0.0
    if moved < _SPEED_MIN_BYTES or took <= 0:
        return {}
    return {"bytes_per_second": int(moved / took), "seconds_bytes": round(took, 3)}


def _sync_speed(peer: str) -> Optional[Dict[str, Any]]:
    """The most recent speed measured with this peer, either way, since this
    process started (from the last outcomes: memory, not a register). None
    when nothing of at least a megabyte has moved yet."""
    best: Optional[Dict[str, Any]] = None
    for entry in _SYNC_LAST.values():
        if entry.get("peer") != peer:
            continue
        for key, direction, size in (("ok", "sent", "bytes_sent"), ("pull", "taken", "bytes_taken")):
            e = entry.get(key) or {}
            if e.get("bytes_per_second") and (best is None or str(e.get("at")) > best["at"]):
                best = {"bytes_per_second": int(e["bytes_per_second"]), "bytes": int(e.get(size) or 0),
                        "seconds": e.get("seconds_bytes"), "at": str(e.get("at") or ""),
                        "room": entry.get("room"), "direction": direction}
    return best


class SyncLastOut(BaseModel):
    #: since when this process remembers (its start)
    since: str = ""
    kept: str = "memory"
    rooms: List[Dict[str, Any]] = Field(default_factory=list)
    note: str = ""


@v1.get("/admin/sync/last", summary="The last delivery that went through, and why the last one did not, per room (operators)",
        response_model=SyncLastOut, tags=["node"])
def sync_last(request: Request) -> SyncLastOut:
    """Per stanza e per pari: l'ultima consegna riuscita (`ok`), l'ultima non
    riuscita col suo perché (`failed`), l'ultimo ritiro (`pull`). **Da quando
    il processo è acceso, in memoria**: non è un registro e non decide niente —
    che cosa sta dove lo dice il piano, chiesto al pari al momento."""
    _require_operator(request)
    return SyncLastOut(since=_SYNC_SINCE, rooms=[dict(v) for _k, v in sorted(_SYNC_LAST.items())],
                       note=("what the last attempts said since this node started; what is "
                             "where is the plan, asked now. Failures also stay in Problems."))


def _sync_failed(report: Dict[str, Any], peer: str, *, how: str) -> None:
    """MICRO-DTC8 · a synchronisation that did not complete is a line in the
    log and an entry in the register: one per room, peer and reason."""
    _sync_remember(report, peer, how)
    failed = report.get("failed") or []
    took = report.get("pull")
    if took and not took.get("done"):
        why_pull = str(took.get("why") or "not done")
        _sync_log.warning(
            "pull of %r from %s (%s) did not complete: %s", report.get("room_id"), peer, how,
            why_pull, extra={"problem_kind": "sync",
                             "problem_key": f"pull|{report.get('room_id')}|{peer}|"
                                            f"{problems_module.shape(problems_module.scrub(why_pull))}",
                             "problem_detail": {"room": report.get("room_id"), "peer": peer,
                                                "failed": len(took.get("failed") or []),
                                                "peer_reached": took.get("reached")}})
    if report.get("done") and not failed:
        return
    why = str(report.get("why") or (f"{len(failed)} item(s) failed" if failed else "not done"))
    _sync_log.warning(
        "sync of %r to %s (%s) did not complete: %s", report.get("room_id"), peer, how,
        why, extra={"problem_kind": "sync",
                    "problem_key": f"{report.get('room_id')}|{peer}|"
                                   f"{problems_module.shape(problems_module.scrub(why))}",
                    "problem_detail": {"room": report.get("room_id"), "peer": peer,
                                       "failed": len(failed),
                                       "peer_reached": report.get("peer_reached")}})


class AutoSyncIn(BaseModel):
    enabled: bool
    #: omitted: the ones already written stay. Switching off is `{"enabled":
    #: false}` and nothing else, and switching on again finds the same rooms
    peer: Optional[str] = None
    rooms: Optional[List[str]] = None
    every: Optional[int] = None
    #: policy 3: `{"from": "22:00", "to": "06:00", "tz": "Europe/Rome",
    #: "outside": "nothing"|"graph"}` — the FIELD's hours. Omitted: the one
    #: written stays; `{}` or null: no window
    window: Optional[Dict[str, Any]] = None


class AutoWindowOut(BaseModel):
    from_: str = Field("", alias="from")
    to: str = ""
    tz: str = ""
    outside: str = "nothing"
    #: whether the window is in force. A window is written only with a time
    #: zone this node knows (27 Dec 2026); False with `why` is a window written
    #: before that rule, by hand, or by a ticket whose zone this node lacks —
    #: then every round sends everything until it is said again
    on: bool = False
    why: str = ""

    model_config = {"populate_by_name": True}


class AutoRoundOut(BaseModel):
    #: UTC, and the same instant at the field's hour when the window says it
    at: str
    at_field: str = ""
    #: `all`, `graph` or `nothing`
    does: str = ""
    #: why the window is set aside for this round (the clock is not known, or
    #: too far off: `delivery.window_yields`), or "" when it holds
    window_set_aside: str = ""


class AutoNextInWindowOut(BaseModel):
    at: str
    at_field: str = ""


class AutoSyncOut(BaseModel):
    enabled: bool = False
    peer: str = ""
    rooms: List[str] = Field(default_factory=list)
    every: int = delivery_module.AUTO_EVERY
    window: Optional[AutoWindowOut] = None
    #: when the next round falls and what it will do — so an operator sees what
    #: will happen without waiting for it
    next_round: Optional[AutoRoundOut] = None
    #: the first round inside the window (None without a window in force)
    next_in_window: Optional[AutoNextInWindowOut] = None
    #: whether this process runs the round at all (`EM_SYNC_AUTO_LOOP=0`: no)
    loop_running: bool = False
    set_by: Optional[str] = None
    set_at: str = ""
    #: the clock of the field (28 Dec 2026): this node's frame of time
    #: (`clock.declare`) — what the window's hours are read against
    clock: Optional[Dict[str, Any]] = None
    #: the first round in which each peer answered, `{peer: at}`: the field's
    #: page offers the window only once there has been one with its peer
    first_rounds: Dict[str, str] = Field(default_factory=dict)


#: The next round the loop has scheduled (UTC), in this process's memory: what
#: the loop is about to do, not a record of what it did.
_AUTO_NEXT: Dict[str, Any] = {}


def _auto_out(policy: Dict[str, Any]) -> AutoSyncOut:
    first = _AUTO_NEXT.get("at")
    frame = _clock_frame()
    told = delivery_module.next_rounds(policy, first=first, clock=frame)
    return AutoSyncOut(**{k: v for k, v in policy.items() if k != "window"},
                       clock=frame, first_rounds=clock_module.rounds(),
                       window=AutoWindowOut(**policy["window"]) if policy.get("window") else None,
                       next_round=AutoRoundOut(**told["next_round"]),
                       next_in_window=(AutoNextInWindowOut(**told["next_in_window"])
                                       if told["next_in_window"] else None),
                       loop_running=bool(_AUTO_NEXT.get("running")))


@v1.get("/admin/sync/auto", summary="The automatic delivery: on or off, to whom, which rooms (operators)",
        response_model=AutoSyncOut, tags=["node"])
def get_auto_sync(request: Request) -> AutoSyncOut:
    _require_operator(request)
    return _auto_out(delivery_module.auto_policy())


@v1.put("/admin/sync/auto", summary="Switch the automatic delivery on or off (operators)",
        response_model=AutoSyncOut, tags=["node"])
def put_auto_sync(body: AutoSyncIn, request: Request) -> AutoSyncOut:
    """La politica 1: **automatico quando il pari risponde, e spegnibile.**

    Acceso, il nodo bussa al pari ogni `every` secondi e, se risponde,
    consegna le stanze nominate. Un pari muto costa un tentativo per giro e
    nient'altro. Spegnerlo è `enabled: false` — una riga, nessuna
    disinstallazione, valida dal giro successivo — perché chi scava con poca
    connessione deve poterlo fermare senza chiedere a nessuno.

    **La finestra** (politica 3): `window: {"from": "22:00", "to": "06:00",
    "tz": "Europe/Rome", "outside": "graph"}` — le ore del CAMPO. Fuori
    finestra il giro non fa niente (`outside: "nothing"`, il difetto) o manda
    solo il grafo (`"graph"`). Senza `tz`, o con un fuso che il nodo non
    conosce, la finestra si rifiuta con 422 e non si scrive niente (E.D., 27
    dic): il nodo non indovina l'ora del server, e una finestra spenta
    lascerebbe il giro mandare tutto. Ore scritte male: 422, niente scritto.
    Una finestra scritta prima di questa regola si legge spenta con la sua
    frase in `window.why`, e non impedisce di spegnere il giro. La risposta
    porta `next_round` (quando e che cosa) e `next_in_window`.
    """
    from .rooms import now_iso
    caller = _require_operator(request)
    before = delivery_module.auto_policy()
    peer = before["peer"] if body.peer is None else body.peer
    if body.enabled and not peers_module.address_of(peer):
        raise HTTPException(status_code=409, detail=(
            f"«{peer}» is not a trusted node with an address on this node: "
            "trust its key, write its address, then switch this on"))
    # la finestra DETTA adesso si rifiuta senza un fuso che il nodo conosce
    # (E.D., 27 dic, domanda 1); quella già scritta e riportata no, così una
    # finestra di prima non impedisce di spegnere il giro
    told_now = "window" in body.model_fields_set
    if told_now:
        window = body.window or None
    else:
        window = before.get("window")
    try:
        policy = delivery_module.set_auto_policy(
            enabled=body.enabled, peer=peer,
            rooms=before["rooms"] if body.rooms is None else body.rooms,
            every=before["every"] if body.every is None else body.every,
            by=caller, at=now_iso(), window=window, strict=told_now)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"the window: {exc}") from None
    return _auto_out(policy)


async def _auto_sync_round(now: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Un giro dell'automatismo. Niente da ricordare fra un giro e l'altro.

    La finestra (politica 3) decide che cosa fa: dentro tutto, fuori niente o
    solo il grafo, con l'ora del campo."""
    policy = delivery_module.auto_policy()
    if not policy["enabled"] or not policy["peer"]:
        return []
    # l'orologio del campo (28 dic 2026): la finestra vale solo davanti a un
    # orologio confrontato e non troppo fuori; altrimenti cede, e il giro lo dice
    frame = _clock_frame()
    mode = delivery_module.mode_at(policy, now, frame)
    window = policy.get("window") or {}
    aside = delivery_module.window_yields(frame) if window.get("on") else ""
    if mode == "nothing":
        # outside the window nothing heavy leaves — but the access lane does
        # (1 Jan 2027): a role taken away is tiny and is about safety; and so
        # do the short lines of the travelling person, without the pictures
        done = await _access_round(policy["rooms"], policy["peer"])
        if not any("did not answer" in str(r.get("why") or "") for r in done):
            await _travel_in_round(policy["peer"], pictures=False)
        return done
    out = []
    for room_id in policy["rooms"]:
        try:
            report = await _drive_room(room_id, policy["peer"], mode)
        except HTTPException as exc:
            report = {"room_id": room_id, "why": str(exc.detail)}
        except Exception as exc:          # noqa: BLE001 — un giro non abbatte il nodo
            report = {"room_id": room_id, "why": f"{type(exc).__name__}: {exc}"}
        if aside:
            report["window"] = {"set_aside": True, "why": aside}
        out.append(report)
        _sync_failed(report, policy["peer"], how="automatic")
        if not report.get("peer_reached", True) and report.get("why"):
            return out                    # il pari non risponde: il resto aspetta il giro dopo
    await _travel_in_round(policy["peer"], pictures=(mode == "all"))
    return out


async def _travel_in_round(peer: str, *, pictures: bool) -> None:
    """La persona che viaggia (1 gen 2027) in coda al giro: le righe corte, poi
    le immagini se il giro è pieno. Un giro non cade per questo: il resoconto
    resta in `_TRAVEL_LAST` e nel registro del processo."""
    from starlette.concurrency import run_in_threadpool
    try:
        report = await run_in_threadpool(lambda: _travel_round(peer, pictures=pictures))
    except Exception as exc:              # noqa: BLE001 — un giro non abbatte il nodo
        report = {"peer": peer, "reached": False, "why": f"{type(exc).__name__}: {exc}"}
        _TRAVEL_LAST[peer] = report
    logging.getLogger("stratigraph.sync").info(
        "people travel %s: reached=%s arrived=%s pictures=%s why=%s", peer,
        report.get("reached"), report.get("arrived"), report.get("pictures"),
        report.get("why", ""))


async def _access_round(room_ids: List[str], peer: str) -> List[Dict[str, Any]]:
    """The access lane alone, for every room of the round (1 Jan 2027): what
    the automatic round does when the window says nothing leaves. Pushes the
    people of the rooms this node has, and takes the people of the rooms it
    takes from that peer. → one report per room, `{room_id, mode: "access",
    access, pull?}`."""
    from starlette.concurrency import run_in_threadpool
    transport = peers_module.Transport(peer, sender=node_name())
    out: List[Dict[str, Any]] = []
    for room_id in room_ids:
        report: Dict[str, Any] = {"room_id": room_id, "mode": "access", "done": False}
        try:
            source = _LocalSource(room_id, {}) if rooms().exists(room_id) else None
            if source is not None:
                report["access"] = await run_in_threadpool(
                    lambda: delivery_module.send_access(source, transport, room_id=room_id))
            if _pulls_from(peer, room_id):
                sink = _LocalSink(peer, room_id)
                report["pull"] = {"access": await run_in_threadpool(
                    lambda: delivery_module.take_access(sink, transport, room_id=room_id))}
        except Exception as exc:          # noqa: BLE001 — un giro non abbatte il nodo
            report["why"] = f"{type(exc).__name__}: {exc}"
        lanes = [report.get("access")] + [(report.get("pull") or {}).get("access")]
        lanes = [x for x in lanes if x]
        if not lanes and not report.get("why"):
            continue                      # niente di qui e niente da prendere: nessuna riga
        report["done"] = bool(lanes) and all(x.get("done") for x in lanes)
        if lanes and not report.get("why"):
            report["why"] = "; ".join(x["why"] for x in lanes if x.get("why"))
        out.append(report)
        if any("did not answer" in str(x.get("why") or "") for x in lanes):
            break                         # il pari non risponde: il resto al giro dopo
    return out


async def _auto_sync_loop() -> None:
    import datetime as _dt
    log = logging.getLogger("stratigraph.sync")
    _AUTO_NEXT["running"] = True
    while True:
        every = delivery_module.auto_policy()["every"]
        _AUTO_NEXT["at"] = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=every)
        await asyncio.sleep(every)
        try:
            for r in await _auto_sync_round():
                log.info("auto-sync %s: mode=%s done=%s sent=%s in_transit=%s why=%s%s",
                         r.get("room_id"), r.get("mode", "all"), r.get("done"),
                         len(r.get("sent") or []), len(r.get("in_transit") or []),
                         r.get("why", ""),
                         f" window={(r.get('window') or {}).get('why')}" if r.get("window") else "")
        except Exception as exc:          # noqa: BLE001
            log.warning("auto-sync round failed: %s", exc,
                        extra={"problem_kind": "sync"})


# ══════════════════════════════════════════════════════════════════════════════
# PEOPLE BETWEEN NODES — field ↔ central (E.D., 30 October 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# The rules are in `app/transfer.py`: passwords never travel, packages are
# signed and accepted only from nodes on the trust list, profiles travel as
# proposals, and only the people of the chosen rooms (plus whoever is named).

class NodeKeyOut(BaseModel):
    node: str
    public_key: str
    fingerprint: str


class TrustIn(BaseModel):
    public_key: str


class ExportIn(BaseModel):
    rooms: List[str] = Field(default_factory=list)
    people: List[str] = Field(default_factory=list)


class TransferPersonView(BaseModel):
    orcid: str
    name: str = ""
    proposed: str = "user"
    #: this node's profile for them today, or None when they are new here
    current: Optional[str] = None
    verified: bool = False
    test: bool = False
    groups: List[str] = Field(default_factory=list)
    #: why this iD cannot come in here, when it cannot (a test iD where test people are off…)
    refused: Optional[str] = None
    #: il nome di questa persona QUI, quando il nodo la conosce già (1 gen 2027):
    #: se è diverso da `name` e il pacchetto porta il nome di ORCID, l'import lo
    #: lascia accanto come proposta, e il nome in uso non cambia
    name_here: Optional[str] = None


class PreviewOut(BaseModel):
    trusted: bool
    why: str = ""
    sender: str = ""
    fingerprint: str = ""
    made_at: Optional[str] = None
    made_by: Optional[str] = None
    rooms: List[str] = Field(default_factory=list)
    people: List[TransferPersonView] = Field(default_factory=list)
    groups: List[Dict[str, Any]] = Field(default_factory=list)


class ImportIn(BaseModel):
    package: Dict[str, Any]
    #: iDs whose PROPOSED profile is accepted; everybody else keeps theirs
    #: (a new person arrives as a user)
    accept_profiles: List[str] = Field(default_factory=list)
    #: iDs to bring in; absent = everybody in the package
    include: Optional[List[str]] = None


class ImportOut(BaseModel):
    added: List[str] = Field(default_factory=list)
    updated: List[str] = Field(default_factory=list)
    profiles_applied: List[str] = Field(default_factory=list)
    to_verify: List[str] = Field(default_factory=list)
    groups_created: List[str] = Field(default_factory=list)
    groups_already_here: List[str] = Field(default_factory=list)
    #: la persona che viaggia (1 gen 2027): quante lingue e immagini sono
    #: arrivate col pacchetto, quante immagini tolte, quante aspettano i byte
    #: (`waiting`), quante date avevano un orologio non noto (`unknown_clock`)
    travel: Dict[str, int] = Field(default_factory=dict)
    notes: List[str] = Field(default_factory=list)


@v1.get("/admin/node-key", summary="This node's public key, for another node's trust list (operators)",
        response_model=NodeKeyOut, tags=["node"])
def node_public_key(request: Request) -> NodeKeyOut:
    _require_operator(request)
    key = transfer_module.public_b64()
    return NodeKeyOut(node=node_name() or "this-node", public_key=key,
                      fingerprint=transfer_module.fingerprint(key))


@v1.get("/admin/node-class", summary="This machine, its class, and the voice test (operators)",
        tags=["node"])
def node_class_report(request: Request) -> Dict[str, Any]:
    """La macchina come il nodo la legge (processore, memoria della macchina e
    del container, GPU, disco, WSL, i modelli del diario) e quello che non sa,
    il verdetto con ogni requisito, il collaudo con la data e la macchina su cui
    è stato preso, le note in italiano e inglese. `card` è la forma pubblica."""
    _require_operator(request)
    from . import node_class
    return node_class.report(force=True)


@v1.post("/admin/node-class/probe", summary="Run the voice test of this machine again (operators)",
         status_code=202, tags=["node"])
def node_class_probe(request: Request) -> Dict[str, Any]:
    """Rifà il collaudo breve, in sottofondo: tre o quattro file vocali al
    motore di ARC in `rec`, cronometrati dallo Stop. Risponde subito; il
    risultato si legge su `GET /v1/admin/node-class` (`running` finché gira).
    `started: false` quando ne gira già uno."""
    _require_operator(request)
    from . import node_class
    started = node_class.start_probe()
    return {"started": started, "running": dict(node_class.RUNNING) or None}


class NodeCardIn(BaseModel):
    #: una persona o un ufficio, una riga; vuota la toglie dalla carta
    managed_by: str = ""


def _node_card_admin() -> Dict[str, Any]:
    return {"managed_by": node_card_module.managed_by_entry(),
            "managed_by_max": node_card_module.MANAGED_BY_MAX,
            "parent": node_card_module.parent(), "parents": node_card_module.parents(),
            "public": True}


@v1.get("/admin/node-card", summary="Who manages this node and whose child it is, as the public card says it (operators)",
        tags=["node"])
def node_card_admin(request: Request) -> Dict[str, Any]:
    """`managed_by` (`text`, `set_by`, `set_at`), `parent` and `parents` (from
    the accepted twinnings whose campaign has not ended). `public: true`: both
    go on `GET /v1/node`, which anybody reads."""
    _require_operator(request)
    return _node_card_admin()


@v1.put("/admin/node-card", summary="Write who manages this node, on the public card (operators)",
        tags=["node"])
def put_node_card_admin(request: Request, body: NodeCardIn = Body(...)) -> Dict[str, Any]:
    """One free line, written by the manager: a person or an office. Empty
    removes it. Never filled from the operators of the register. Recorded in
    the node's event log (`node.managed_by_set`)."""
    caller = _require_operator(request)
    try:
        done = node_card_module.set_managed_by(body.managed_by, by=caller)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    people_module.log_event("node.managed_by_set", by=caller, before=done["before"],
                            after=done["text"])
    return _node_card_admin()


# ── le richieste d'accesso, per chi gestisce il nodo (1 gen 2027, MICRO-angolo-3) ──

#: i no delle richieste d'accesso, tutti con `reason`, `it`, `en` e `detail`
_ACCESS_REFUSALS: Dict[Union[int, str], Dict[str, Any]] = {
    403: {"description": "`not_orcid` (the sign-in did not go through ORCID) · `no_orcid`"},
    404: {"description": "`no_request`"},
    409: {"description": "`enrolled` · `off` · `already_waiting` · `closed_recently` · "
                         "`nothing_waiting` · `not_waiting` · `no_identity` (dev mode)"},
    422: {"description": "`text`: empty, or more than 500 characters"},
    429: {"description": "`full`: the node has 50 requests waiting"},
}


class AccessSwitchIn(BaseModel):
    on: bool


class AccessAcceptIn(BaseModel):
    #: il profilo con cui la persona entra nel registro: una scelta esplicita
    profile: str


class AccessCloseIn(BaseModel):
    #: una riga facoltativa, che la persona legge (200 caratteri)
    note: str = ""


def _access_admin() -> Dict[str, Any]:
    requests = access_requests_module.listing()
    return {"on": access_requests_module.settings()["on"],
            "set_by": access_requests_module.settings()["set_by"],
            "set_at": access_requests_module.settings()["set_at"],
            "institutional": access_requests_module.institutional(),
            "receives": access_requests_module.receives(),
            "waiting": sum(1 for r in requests if r.get("state") == "pending"),
            "open_max": access_requests_module.OPEN_MAX,
            "keep_days": {"pending": access_requests_module.KEEP_PENDING_DAYS,
                          "done": access_requests_module.KEEP_DONE_DAYS},
            "privacy": access_requests_module.privacy(),
            "requests": requests}


@v1.get("/admin/access-requests", summary="The requests for access to this node (operators)",
        tags=["node"], responses=_ACCESS_REFUSALS)
def admin_access_requests(request: Request) -> Dict[str, Any]:
    """Waiting first (oldest first), then the others (latest first). `on` is
    the manager's switch, `receives` is what the card says (an institutional
    node with the switch on). Each request carries `delete_after`."""
    _require_operator(request)
    return _access_admin()


@v1.put("/admin/access-requests", summary="Receive access requests, or stop (operators)",
        tags=["node"], responses=_ACCESS_REFUSALS)
def admin_access_switch(request: Request, body: AccessSwitchIn = Body(...)) -> Dict[str, Any]:
    """Off by default. Only an institutional node receives them: elsewhere the
    switch is kept and the card stays off. Recorded in the node's event log
    (`access_requests.switched`)."""
    caller = _require_operator(request)
    access_requests_module.set_on(body.on, by=caller)
    return _access_admin()


@v1.post("/admin/access-requests/{orcid}/accept", summary="Accept a request: the person joins the register with the profile chosen (operators)",
         tags=["node"], responses=_ACCESS_REFUSALS)
def admin_access_accept(orcid: str, request: Request, body: AccessAcceptIn = Body(...)):
    """The same act as adding the person in People (`PUT /v1/admin/people/{orcid}`,
    with its checks and its Keycloak account), with the profile chosen here
    and the name ORCID gave. No room: rooms stay a separate decision."""
    caller = _require_operator(request)
    key = people_module.valid_orcid(orcid)
    if not key:
        raise HTTPException(status_code=400, detail=f"{orcid!r} is not an ORCID iD")
    if body.profile not in people_module.PROFILES:
        raise HTTPException(status_code=400, detail="profile is one of: super, creator, user")
    try:
        asked = access_requests_module.peek_pending(key)
    except access_requests_module.RequestRefused as exc:
        return _refused(exc)
    view = node_put_person(key, PersonIn(profile=body.profile), request)
    reg = people_module.registry()
    person = reg.get(key)
    if person is not None and not person.name and asked.get("name"):
        person.name, person.name_from = asked["name"], "orcid"
        reg.put(person)
        view.name, view.name_from = person.name, person.name_from
    try:
        access_requests_module.accept(key, by=caller, profile=body.profile)
    except access_requests_module.RequestRefused as exc:
        return _refused(exc)
    return {"person": view.model_dump(), **_access_admin()}


@v1.post("/admin/access-requests/{orcid}/close", summary="Close a request, with an optional line the person reads (operators)",
         tags=["node"], responses=_ACCESS_REFUSALS)
def admin_access_close(orcid: str, request: Request, body: AccessCloseIn = Body(...)):
    """The line is read by the person and deleted with the request; the log
    keeps only the outcome."""
    caller = _require_operator(request)
    key = people_module.normalize(orcid) or orcid
    try:
        access_requests_module.close(key, by=caller, note=body.note)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except access_requests_module.RequestRefused as exc:
        return _refused(exc)
    return _access_admin()


@v1.get("/admin/node-kind", summary="What kind of node this is, and what it lacks for that kind (operators)",
        tags=["node"])
def node_kind_report(request: Request) -> Dict[str, Any]:
    """The declared kind (`EM_NODE_KIND`) and the checks that fit it: sentences
    in Italian and English, levels bad / warn / info. Advice, except one rule:
    an institutional node refuses test people (`app/node_kind.py`)."""
    _require_operator(request)
    from . import handoff as ho
    # Measured, not assumed: the console is where an operator looks when
    # nothing works, and «configured» there used to mean «the settings exist».
    admin = keycloak_admin.admin()
    kc_configured = admin.configured()
    kc_alive, kc_why = admin.alive() if kc_configured else (None, "")
    return node_kind_module.describe(
        public_base=ho.public_base(), kc_configured=kc_configured,
        kc_alive=kc_alive, kc_why=kc_why,
        trusted_nodes=len(transfer_module.trusted()),
        test_people_on=people_module.test_people_switch(), node_name=node_name(),
        trial_users=_trial_count(), managed_by=_card_managed_by())


def _trial_count() -> int:
    """Quanti utenti di collaudo ha il registro; 0 se non si legge (la carta lo
    dice per conto suo, `trial.card`)."""
    try:
        return trial_module.count()
    except (OSError, ValueError):
        return 0


class ModelOut(BaseModel):
    """One model this node offers."""

    id: str
    #: what it may be asked for: the closed list of `app/models_catalog.py`
    roles: List[str] = Field(default_factory=list)
    #: local · node · partner · external — where the weights actually run
    runs_at: str = ""
    #: DERIVED, never written by hand: not external, and validated with the
    #: runtime it was measured with (E.D., 30 Nov 2026). A false here does not
    #: mean refused: it means the call is signalled, written into the DTC of
    #: whatever it produces, and counted.
    sovereign: bool = False
    provider: str = ""
    licence: str = ""
    size_class: str = ""
    validated_by: str = ""
    validated_on: str = ""
    runtime: str = ""
    note: str = ""
    #: why this id can never be sovereign, when a decision excluded its family
    denied: str = ""
    #: WHERE IT ANSWERS — operators only, and empty for everybody else: on a
    #: field node this is an address inside somebody's excavation network.
    endpoint: str = ""


class ModelsOut(BaseModel):
    """The models of this node, and what is worth saying about the list."""

    offered: bool = False
    #: the roles covered, in the order the roles are declared
    roles: List[str] = Field(default_factory=list)
    models: List[ModelOut] = Field(default_factory=list)
    #: the file the list was read from — operators only
    file: str = ""
    #: sentences in Italian and English, levels bad / warn / info, the shape
    #: `/v1/admin/node-kind` uses
    problems: List[Dict[str, str]] = Field(default_factory=list)


@v1.get("/models", summary="Which models this node offers, and which of them are sovereign",
        response_model=ModelsOut, tags=["node"])
def node_models(request: Request) -> ModelsOut:
    """The node's list of models, with the standing of each one.

    **Sovereign** (E.D., 30 November 2026) means two things together: the
    weights run on infrastructure the ecosystem governs — the person's own
    computer, the field node, this node, a partner's platform — **and** the
    entry is validated, with the runtime it was validated with. Running
    locally is not enough.

    A model that is not sovereign is **offered just the same and signalled**:
    whoever asks is told before the call, the product carries the model in its
    DTC, and the call is counted. Nothing here is a refusal.

    With a token, because the configuration of a node's models is the business
    of the people working on that node; the public `GET /v1/node` carries the
    roles alone. The address a model answers at, and the file the list was read
    from, are for operators: the keys of external services are in the node's
    secrets and are never in this answer, in em.json, or in the logs.
    """
    principal = authenticator.require_token(request)
    is_op = ops.is_operator(principal)
    told = models_module.describe()
    try:
        entries = models_module.models() or []
    except (OSError, models_module.ModelsListError):
        entries = []            # `told["problems"]` already carries the why
    return ModelsOut(
        offered=bool(told["offered"]),
        roles=list(told["roles"]),
        models=[ModelOut(**{key: entry.get(key, "") for key in
                            ("id", "runs_at", "provider", "licence", "size_class",
                             "validated_by", "validated_on", "runtime", "note",
                             "denied")},
                         roles=list(entry["roles"]),
                         sovereign=bool(entry["sovereign"]),
                         endpoint=(entry.get("endpoint", "") if is_op else ""))
                for entry in entries],
        file=(told["file"] if is_op else ""),
        problems=list(told["problems"]),
    )


class AskIn(BaseModel):
    """What a client asks of a model: a ROLE, and what to say."""

    #: one of `app/models_catalog.py`'s roles — never a model name
    role: str
    #: the short way: one question
    text: str = ""
    #: …or the long way, a conversation in the OpenAI shape
    messages: List[Dict[str, str]] = Field(default_factory=list)
    #: the room this is asked for, so the count can be read per excavation.
    #: Asking in a room's name takes a role in that room.
    room: str = ""
    #: a model from this node's list, when the caller has a reason to pick
    model: str = ""
    temperature: Optional[float] = None
    #: the declared job this call belongs to, when there is one: the node
    #: counts it down and refuses when the round has spent what it had
    #: (E.D., 30 Nov 2026 — «the ceiling is per job»).
    job: str = ""
    #: the person has seen the warning and says go on. Needed only when the
    #: model that covers the role is a third party's service: without it the
    #: node answers 409 with what must be shown. Not a permission — a receipt
    #: that somebody was told (E.D., 30 Nov 2026).
    accept_external: bool = False


class AnsweredBy(BaseModel):
    """Who answered — never guessed by the client."""

    id: str
    runs_at: str = ""
    sovereign: bool = False
    provider: str = ""


class AskOut(BaseModel):
    answer: str
    answered_by: AnsweredBy
    #: WHEN THE MODEL IS NOT SOVEREIGN AND NOTHING LEFT: a sentence to show,
    #: not a gate to pass. An unvalidated model on this side is not a leak, it
    #: is a model nobody has checked — said here, and written into the DTC of
    #: whatever it produced. Null when the model is sovereign.
    caveat: Optional[Dict[str, Any]] = None
    role: str = ""
    #: THE RECEIPT of this call, kept by the node. A file made from this
    #: answer is deposited with it (`transformation.model_call`), and the
    #: deposit door writes the provenance from the node's own record.
    call_ref: str = ""
    seconds: float = 0.0
    tokens: Dict[str, int] = Field(default_factory=dict)


class UsageRow(BaseModel):
    person: str = ""
    room: str = ""
    model: str = ""
    role: str = ""
    sovereign: bool = False
    calls: int = 0
    failed: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0


class UsageOut(BaseModel):
    day: str
    #: true when the caller is seeing the whole node rather than their own
    everybody: bool = False
    rows: List[UsageRow] = Field(default_factory=list)
    store: str = ""


@v1.post("/ask", summary="Ask the model that covers a role, and count the call",
         response_model=AskOut, tags=["node"])
async def ask_a_model(request: Request, body: AskIn = Body(...)) -> AskOut:
    """Ask for a **role**, not for a model: translation, sheet and commands,
    long reasoning, transcription, image reading. The node picks what covers
    that role here and now, **sovereign first**, and the answer says who
    answered — so a sentence can be cited, and a person knows whether anything
    left the ecosystem.

    Every call is counted (`GET /v1/ask/usage`), including the ones that fail:
    counted always, limited rarely. A role covered only by a third party's
    service is refused for now with the reason, because the warning before the
    call and the provenance in the DTC are built together with it.

    The keys are the node's and stay in the node's secrets.
    """
    principal = authenticator.require_token(request)
    who = _ws._identity(principal) or ""
    room_id = (body.room or "").strip()
    holders: List[str] = []
    if room_id:
        # A QUESTION DOES NOT OPEN A ROOM: read it the way the reads do.
        room = await _room_to_read(room_id)
        role_here = authorize(room, who, dev_mode=bool(principal.get("em_dev_mode")))
        if role_here is None:
            raise HTTPException(
                status_code=403,
                detail=f"asking in the name of {room_id} takes a role in that room")
        # …and the warning is stronger when the room holds material that is
        # not public yet: the person deserves the name of whoever deposited it.
        holders = switchboard_module.embargoed_by(getattr(room, "document", None))
    try:
        told = switchboard_module.SWITCHBOARD.ask(
            (body.role or "").strip(), person=who, text=body.text,
            messages=body.messages, room=room_id, wanted=(body.model or "").strip(),
            temperature=body.temperature,
            accept_external=bool(body.accept_external),
            job=(body.job or "").strip(),
            embargo_holders=holders)
    except switchboard_module.SwitchboardError as exc:
        # The warning travels in pieces too, for a client that builds its own
        # dialog: a thing a person must act on should not need parsing.
        detail: Any = exc.message
        if exc.warning:
            detail = {"message": exc.message, "warning": exc.warning}
        raise HTTPException(status_code=exc.status, detail=detail) from None
    return AskOut(answer=told["answer"], caveat=told.get("caveat"),
                  answered_by=AnsweredBy(**told["answered_by"]),
                  role=told["role"], call_ref=told["call_ref"],
                  seconds=told["seconds"],
                  tokens={"in": told["tokens"]["in"], "out": told["tokens"]["out"]})


class JobIn(BaseModel):
    """A declared round of work, with the fence it cannot pass."""

    name: str = Field(description="what to call this round, for a person")
    what: str = Field(default="", description="what it is doing")
    max_calls: int = Field(default=0, description="how many calls at most")
    max_tokens: int = Field(default=0, description="how many tokens at most")


class JobOut(BaseModel):
    id: str
    name: str = ""
    what: str = ""
    person: str = ""
    max_calls: int = 0
    max_tokens: int = 0
    calls: int = 0
    tokens: int = 0
    since: float = 0.0
    expires: float = 0.0
    closed: bool = False


class JobsOut(BaseModel):
    jobs: List[JobOut] = Field(default_factory=list)
    everybody: bool = False


@v1.post("/ask/jobs", summary="Declare a round of work, with the ceiling it cannot pass",
         response_model=JobOut, tags=["node"])
def open_job(request: Request, body: JobIn = Body(...)) -> JobOut:
    """Open a job: a round of work with a ceiling in calls, in tokens, or both.

    **The ceiling is per job, never per month** (E.D., 30 November 2026): a
    monthly budget is a surprise that arrives on the wrong day. The estimate
    and the «shall I go on?» belong to whoever knows the round and has the
    person in front of them — StratiMiner does both. What the node owes is the
    fence, so a round that goes wrong stops itself instead of being discovered
    at the end of the month.

    A job is spent by the person who declared it, and one nobody closes
    expires by itself.
    """
    principal = authenticator.require_token(request)
    who = _ws._identity(principal) or ""
    try:
        made = switchboard_module.SWITCHBOARD.jobs.open(
            name=body.name, person=who, what=body.what,
            max_calls=int(body.max_calls or 0),
            max_tokens=int(body.max_tokens or 0))
    except switchboard_module.SwitchboardError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from None
    return JobOut(**made)


@v1.get("/ask/jobs", summary="The rounds of work you have open", response_model=JobsOut,
        tags=["node"])
def list_jobs(request: Request,
              everybody: bool = Query(default=False, description="the whole node (operators)")) -> JobsOut:
    """Your open jobs and what is left of them. An operator may ask for the
    node's, which is the question «what is running here right now»."""
    principal = authenticator.require_token(request)
    who = _ws._identity(principal) or ""
    is_op = ops.is_operator(principal)
    if everybody and not is_op:
        raise HTTPException(status_code=403,
                            detail="the node's jobs are for operators; yours are here without `everybody`")
    return JobsOut(everybody=bool(everybody),
                   jobs=[JobOut(**j) for j in
                         switchboard_module.SWITCHBOARD.jobs.mine(
                             who, everybody=bool(everybody))])


@v1.get("/ask/jobs/{job_id}", summary="One round of work: what it has spent and what is left",
        response_model=JobOut, tags=["node"])
def one_job(job_id: str, request: Request) -> JobOut:
    """What this job has spent and what is left. Yours, or any if you look
    after the node."""
    principal = authenticator.require_token(request)
    who = _ws._identity(principal) or ""
    job = switchboard_module.SWITCHBOARD.jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404,
                            detail=f"{job_id!r} is not an open job of this node")
    if job["person"] != who and not ops.is_operator(principal):
        raise HTTPException(status_code=403,
                            detail="that job belongs to somebody else")
    return JobOut(**job)


@v1.delete("/ask/jobs/{job_id}", summary="Close a round of work", response_model=JobOut,
           tags=["node"])
def close_job(job_id: str, request: Request) -> JobOut:
    """Close a job. What it spent stays in the count; it just takes no more."""
    principal = authenticator.require_token(request)
    who = _ws._identity(principal) or ""
    job = switchboard_module.SWITCHBOARD.jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404,
                            detail=f"{job_id!r} is not an open job of this node")
    if job["person"] != who and not ops.is_operator(principal):
        raise HTTPException(status_code=403,
                            detail="that job belongs to somebody else")
    switchboard_module.SWITCHBOARD.jobs.close(job_id)
    return JobOut(**{**job, "closed": True})


class DirectUseIn(BaseModel):
    """A use of a model made DIRECTLY by a client, not through `/v1/ask`."""

    model: str = Field(description="an id of this node's list of models")
    role: str = Field(description="the role the model was used for (transcription…)")
    seconds: float = Field(description="how long it ran, in seconds (audio seconds "
                                       "for a transcription)")
    room: str = Field(default="", description="the room it was for, if any")


class DirectUseOut(BaseModel):
    counted: Dict[str, Any] = Field(default_factory=dict)
    model: str
    role: str
    sovereign: bool = False
    room: str = ""


@v1.post("/ask/usage", summary="Count a use of a model made directly, not through the node",
         response_model=DirectUseOut, tags=["node"])
async def ask_usage_direct(request: Request, body: DirectUseIn = Body(...)) -> DirectUseOut:
    """Put in the count a use a client made DIRECTLY — a stream of speech sent
    to a transcription engine, which does not pass through `/v1/ask` because
    `/v1/ask` is question and answer (E.D., 13 December 2026).

    Counted in the same ledger as every call, by ORCID (from the token, never
    the body), room, model, role and standing. The model must be **on this
    node's list**, and its standing (sovereign or signalled) is the node's,
    read from the list — never the client's word. A room takes a role in it.
    """
    principal = authenticator.require_token(request)
    who = _ws._identity(principal) or ""
    entries = models_module.models() or []
    entry = next((e for e in entries if e.get("id") == (body.model or "").strip()), None)
    if entry is None:
        raise HTTPException(
            status_code=400,
            detail=f"{body.model!r} is not on this node's list of models: a use is "
                   f"counted for a model the node knows, so that its standing is "
                   f"the node's and not the client's word")
    role = (body.role or "").strip()
    if role not in entry["roles"]:
        raise HTTPException(
            status_code=400,
            detail=f"{entry['id']} is listed for {', '.join(entry['roles'])}, not {role!r}")
    seconds = float(body.seconds or 0)
    if seconds <= 0 or seconds > 24 * 3600:
        raise HTTPException(status_code=400,
                            detail="`seconds` is more than 0 and at most a day")
    room_id = (body.room or "").strip()
    if room_id:
        room = await _room_to_read(room_id)
        if authorize(room, who, dev_mode=bool(principal.get("em_dev_mode"))) is None:
            raise HTTPException(
                status_code=403,
                detail=f"counting a use in the name of {room_id} takes a role in that room")
    counted = switchboard_module.LEDGER.note(
        person=who, room=room_id, model=entry["id"], role=role,
        sovereign=bool(entry["sovereign"]), seconds=seconds)
    return DirectUseOut(counted=counted, model=entry["id"], role=role,
                        sovereign=bool(entry["sovereign"]), room=room_id)


@v1.get("/ask/usage", summary="How much was asked of the models, and of which ones",
        response_model=UsageOut, tags=["node"])
def ask_usage(request: Request, day: str = Query(default="", description="a day, 2026-11-30; today when empty"),
              everybody: bool = Query(default=False, description="the whole node (operators)")) -> UsageOut:
    """The count of one day, by person, room, model, role and standing.

    Everybody reads **their own**; an operator may read the node's, which is
    the question «how much is this node asking, and how much of it leaves».
    Counted even when every model is local, because that is how a person knows
    how much they ask.
    """
    principal = authenticator.require_token(request)
    who = _ws._identity(principal) or ""
    is_op = ops.is_operator(principal)
    if everybody and not is_op:
        raise HTTPException(
            status_code=403,
            detail="the whole node's count is for operators; yours is here without `everybody`")
    when = (day or "").strip() or switchboard_module._today()
    rows = switchboard_module.LEDGER.rows(day=when, person="" if everybody else who)
    return UsageOut(day=when, everybody=bool(everybody),
                    rows=[UsageRow(**row) for row in rows],
                    store=switchboard_module.describe(switchboard_module.USAGE_STORE))


class ProposalOut(BaseModel):
    """One thing an assistant would write, waiting for a person."""

    id: str
    room: str = ""
    #: the operations as they would be applied, `via: mcp` and the model
    #: already on them
    ops: List[Dict[str, Any]] = Field(default_factory=list)
    #: whose token proposed it — an assistant acts in somebody's name
    person: str = ""
    model: str = ""
    note: str = ""
    since: float = 0.0
    expires: float = 0.0
    #: normal | delicate — a delicate one is confirmed with an explicit gesture
    risk: str = "normal"
    #: the family tool that made it, empty for generic operations
    tool: str = ""
    #: the sentence to read back to the person before they say yes, by language
    readback: Dict[str, str] = Field(default_factory=dict)
    #: where it came from: recording, seconds, transcript, engine, path, phrase
    source: Dict[str, Any] = Field(default_factory=dict)
    #: why it is delicate, when it is
    why: List[str] = Field(default_factory=list)


class ProposalsOut(BaseModel):
    room: str
    #: whether this room lets an assistant write without a confirmation
    direct: bool = False
    proposals: List[ProposalOut] = Field(default_factory=list)
    ttl_seconds: int = proposals_module.TTL_SECONDS


class ProposalIn(BaseModel):
    action: str = Field(description="confirm | discard")
    gesture: str = Field(default="", description=(
        "touch | click | keyboard | voice — the gesture that confirms. A DELICATE "
        "proposal is confirmed only with touch, click or keyboard"))


class McpSettingIn(BaseModel):
    direct: bool = Field(
        description="true lets an assistant write in this room without a "
                    "confirmation")


@v1.get("/rooms/{room_id}/proposals", summary="What an assistant would write in this room, waiting for a person",
        response_model=ProposalsOut, tags=["rooms"])
async def room_proposals(room_id: str, request: Request) -> ProposalsOut:
    """The proposals waiting in a room, for whoever works in it.

    A write that arrives through the node's MCP surface is born as a proposal
    (E.D., 30 November 2026): an intelligence that writes into the graph of a
    live excavation is useful and dangerous at once, so the machine says it
    and whoever is digging confirms it — the same principle as the number the
    node keeps aside.

    **A proposal is not a write**: it waits beside the room, never in the
    graph, and one nobody confirms expires by itself.
    """
    _acl, _room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(
            status_code=403,
            detail=f"the proposals of {room_id} are shown to the people of that room")
    return ProposalsOut(
        room=room_id,
        direct=proposals_module.PROPOSALS.writes_directly(room_id),
        proposals=[ProposalOut(**p)
                   for p in proposals_module.PROPOSALS.waiting(room_id)])


@v1.post("/rooms/{room_id}/proposals/{proposal_id}", summary="Confirm a proposal, or throw it away",
         response_model=OpsOut, tags=["rooms"])
async def room_proposal_act(room_id: str, proposal_id: str, request: Request,
                            body: ProposalIn = Body(...)) -> OpsOut:
    """`confirm` writes the proposal into the room; `discard` throws it away.

    Editor or above, like any write — and the author of what lands is **the
    person who confirms**, taken from the token: a confirmation is a signature,
    not a rubber stamp. The operations go the way every other write goes.
    """
    _acl, room, role, who = await _acting_role(room_id, request)
    if role is None or not role.can_write:
        raise HTTPException(
            status_code=403,
            detail=f"confirming a proposal in {room_id} takes editor or above")
    action = (body.action or "").strip().lower()
    if action not in ("confirm", "discard"):
        raise HTTPException(status_code=400,
                            detail="`action` is confirm or discard")
    gesture = (body.gesture or "").strip().lower()
    if action == "confirm":
        # IL GESTO PRIMA DI PRENDERLA (13 dic 2026): una conferma rifiutata
        # lascia la proposta dov'era, confermabile col gesto giusto.
        try:
            seen = proposals_module.PROPOSALS.peek(room_id, proposal_id)
        except proposals_module.ProposalError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        refused = proposals_module.confirmation_refused(seen, gesture)
        if refused:
            raise HTTPException(status_code=409, detail=refused)
    try:
        item = proposals_module.PROPOSALS.take(room_id, proposal_id)
    except proposals_module.ProposalError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if action == "discard":
        return OpsOut(applied=0, refused=[], kept=None)
    outcome = await mcp_module.apply_now(room, mcp_module.confirmed_ops(item, gesture),
                                         request=request,
                                         who=who,
                                         graph_id=item.get("graph_id") or "")
    return OpsOut(**outcome)


@v1.put("/rooms/{room_id}/mcp", summary="Let an assistant write in this room without a confirmation",
        response_model=ProposalsOut, tags=["rooms"])
async def room_mcp_setting(room_id: str, request: Request,
                           body: McpSettingIn = Body(...)) -> ProposalsOut:
    """Turn direct writing on or off **for this room**. Admin or owner.

    Off is the default and the safe one. On is for a room whose people have
    decided together that an assistant may write straight into their study —
    a decision about one excavation, taken by the people of that excavation,
    which is why it is not a setting of the node.
    """
    _acl, _room, role, _who = await _acting_role(room_id, request)
    if role is None or not role.can_manage:
        raise HTTPException(
            status_code=403,
            detail="letting an assistant write without a confirmation is the "
                   "room's own decision: admin or owner")
    proposals_module.PROPOSALS.set_direct(room_id, bool(body.direct))
    return await room_proposals(room_id, request)


@v1.get("/admin/trusted-nodes", summary="The nodes whose people packages this node accepts (operators)",
        tags=["node"])
def node_trusted(request: Request) -> Dict[str, Any]:
    _require_operator(request)
    return transfer_module.trusted()


@v1.put("/admin/trusted-nodes/{name}", summary="Trust another node's packages (operators)", tags=["node"])
def node_trust(name: str, body: TrustIn, request: Request) -> Dict[str, Any]:
    caller = _require_operator(request)
    try:
        entry = transfer_module.trust(name, body.public_key, caller)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    people_module.log_event("node.trust", by=caller, node=name, fingerprint=entry["fingerprint"])
    return entry


@v1.delete("/admin/trusted-nodes/{name}", summary="Stop trusting another node (operators)", tags=["node"])
def node_distrust(name: str, request: Request) -> Dict[str, Any]:
    caller = _require_operator(request)
    removed = transfer_module.distrust(name)
    if removed:
        people_module.log_event("node.distrust", by=caller, node=name)
    return {"node": name, "removed": removed}


@v1.post("/admin/people-transfer/export", summary="A signed package of people for another node (operators)",
         tags=["node"])
def node_export_people(body: ExportIn, request: Request) -> Dict[str, Any]:
    """The people of the chosen rooms — owners, members, members of the teams
    with a role there — plus whoever is named. Per person: iD, name, the
    PROPOSED profile, whether this node attests ORCID verified the iD, groups.
    No password, no token. Signed with this node's key."""
    caller = _require_operator(request)
    return _people_package(list(body.rooms), list(body.people), caller)


def _people_package(room_ids: List[str], named: List[str], caller: Optional[str], *,
                    field_profiles: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """The signed people package of these rooms (plus whoever is named) — the
    export's work, also what a twinning ticket carries (27 Dec 2026).

    `field_profiles` (a ticket, E.D. 27 Dec 2026, question 8): the profile each
    person is PROPOSED for on the field — `super` for the ones the ticket
    appoints, `user` for everybody else — instead of the profile they have
    here: being an operator of the centre says nothing about the field."""
    acls = _all_acls()
    group_map = groups().all()
    wanted: set = set()
    team_ids: set = set()
    for room_id in room_ids:
        acl = acls.get(room_id) or load_acl(room_id)
        if acl.owner:
            wanted.add(acl.owner)
        wanted |= set(acl.members)
        for gid in acl.groups:
            team_ids.add(gid)
            if gid in group_map:
                wanted |= set(group_map[gid].members)
    for orcid in named:
        key = accredited_module.normalize(orcid)
        if key:
            wanted.add(key)
    register = people_module.registry().all()
    kc = keycloak_admin.admin()
    from . import travelling as travelling_module
    rows = []
    for orcid in sorted(wanted):
        person = register.get(orcid)
        verified = bool(person and (person.verified_by or person.orcid_verified_at)
                        and not person.corrected_to)
        if not verified and kc.configured():
            verified = bool(kc.facts(orcid).get("orcid_linked"))
        rows.append({"orcid": orcid, "name": person.name if person else "",
                     "profile": (field_profiles.get(orcid, "user") if field_profiles is not None
                                 else _deployment_profile(orcid)
                                 or (person.profile if person else "user")),
                     "verified": verified, "test": people_module.is_test_orcid(orcid),
                     "groups": sorted(g.id for g in group_map.values() if g.has(orcid))})
        # la persona che viaggia (1 gen 2027): la lingua e l'immagine che ha
        # scelto, con data e nodo d'origine (`app/travelling.py`)
        chosen = (travelling_module.row_of(person, node_name() or None)
                  if person and not person.corrected_to else None)
        if chosen:
            rows[-1].update({k: v for k, v in chosen.items() if k != "orcid"})
    teams = [group_map[g].as_dict() for g in sorted(team_ids) if g in group_map]
    package = transfer_module.build(sender=node_name() or "this-node", by=caller,
                                    rooms=list(room_ids), people=rows, groups=teams,
                                    pictures=travelling_module.pictures_for(rows))
    people_module.log_event("transfer.export", by=caller, rooms=list(room_ids), people=len(rows))
    return package


def _transfer_view(package: Dict[str, Any], *, trusted_as: Optional[str] = None) -> PreviewOut:
    """`trusted_as`: the package came inside a twinning ticket, and is checked
    against the key this node now trusts under THAT name (the name its manager
    keeps the institutional node by), not under the name the package says."""
    if trusted_as:
        ok, why, payload = transfer_module.opened_from(package, transfer_module.FORMAT, trusted_as)
    else:
        ok, why, payload = transfer_module.check(package)
    register = people_module.registry().all()
    rows = []
    for p in payload.get("people") or []:
        orcid = accredited_module.normalize(p.get("orcid")) or ""
        here = register.get(orcid)
        refused = None
        if not people_module.valid_orcid(orcid):
            refused = ("a test iD, and test people are off on this node"
                       if people_module.is_test_orcid(orcid) else "not an ORCID iD")
        rows.append(TransferPersonView(
            orcid=orcid, name=str(p.get("name") or ""), proposed=str(p.get("profile") or "user"),
            current=(_deployment_profile(orcid) or (here.profile if here else None)),
            verified=bool(p.get("verified")), test=bool(p.get("test")),
            groups=list(p.get("groups") or []), refused=refused,
            name_here=(here.name if here else None)))
    here_groups = groups().all()
    teams = [{"id": g.get("id"), "name": g.get("name"), "members": len(g.get("members") or []),
              "here": g.get("id") in here_groups} for g in payload.get("groups") or []]
    raw_key = str(package.get("public_key") or "")
    return PreviewOut(trusted=ok, why=why, sender=(trusted_as or str(payload.get("from") or "")),
                      fingerprint=transfer_module.fingerprint(raw_key) if transfer_module.valid_public_key(raw_key) else "",
                      made_at=payload.get("made_at"), made_by=payload.get("made_by"),
                      rooms=list(payload.get("rooms") or []), people=rows, groups=teams)


@v1.post("/admin/people-transfer/preview", summary="What a people package would do here — nothing changes (operators)",
         response_model=PreviewOut, tags=["node"])
def node_preview_people(package: Dict[str, Any], request: Request) -> PreviewOut:
    _require_operator(request)
    return _transfer_view(package)


@v1.post("/admin/people-transfer/import", summary="Bring a signed package of people in (operators)",
         response_model=ImportOut, tags=["node"])
def node_import_people(body: ImportIn, request: Request) -> ImportOut:
    """Only from a node on the trust list. New people arrive as users unless
    their proposed profile is accepted here; a known person keeps their profile
    unless it is. A person the sender attests ORCID verified can receive a field
    password here without signing in with ORCID first. Passwords never travel:
    each person gets a new temporary one on this node."""
    caller = _require_operator(request)
    return _import_people(body, caller)


def _import_people(body: ImportIn, caller: Optional[str], *,
                   trusted_as: Optional[str] = None) -> ImportOut:
    """The import's work, also what accepting a twinning ticket does."""
    view = _transfer_view(body.package, trusted_as=trusted_as)
    if not view.trusted:
        raise HTTPException(status_code=409, detail=view.why)
    include = set(accredited_module.normalize(o) for o in body.include) if body.include is not None else None
    accept = set(accredited_module.normalize(o) for o in body.accept_profiles)
    reg = people_module.registry()
    register = reg.all()
    out = ImportOut()
    kc = keycloak_admin.admin()
    for row in view.people:
        if row.refused or (include is not None and row.orcid not in include):
            if row.refused:
                out.notes.append(f"{row.orcid}: {row.refused}")
            continue
        existing = register.get(row.orcid)
        person = existing or people_module.Person(row.orcid, row.name, "user", added_by=caller)
        if not person.name and row.name:
            person.name = row.name
        person.added_at_sign_in = None
        person.test = people_module.is_test_orcid(row.orcid)
        if row.orcid in accept and row.proposed in people_module.PROFILES:
            if caller and row.orcid == caller:
                out.notes.append(f"{row.orcid}: your own profile is not changed by a package")
            elif _deployment_profile(row.orcid):
                out.notes.append(f"{row.orcid}: profile set by the deployment, left as it is")
            elif person.profile == "super" and row.proposed != "super" and _super_count(register) <= 1:
                out.notes.append(f"{row.orcid}: the last super-administrator here, left as it is")
            elif person.profile != row.proposed:
                person.profile = row.proposed
                out.profiles_applied.append(row.orcid)
        if row.verified and not person.verified_by:
            person.verified_by = view.sender
        if not row.verified and not (existing and existing.verified_by):
            out.to_verify.append(row.orcid)
        reg.put(person)
        register[row.orcid] = person
        (out.updated if existing else out.added).append(row.orcid)
        if kc.configured():
            try:
                kc.ensure_user(row.orcid, person.name, test=person.test)
            except keycloak_admin.KeycloakError as exc:
                out.notes.append(f"{row.orcid}: Keycloak: {exc}")
    here_groups = groups().all()
    registry_g = groups()
    payload_groups = {g.get("id"): g for g in (body.package.get("groups") or [])}
    for gid, g in payload_groups.items():
        if not gid:
            continue
        if gid in here_groups:
            out.groups_already_here.append(gid)
            continue
        registry_g.put(Group(gid, g.get("name") or gid, g.get("members") or [], owner=g.get("owner")))
        out.groups_created.append(gid)
    # la persona che viaggia (1 gen 2027): lingua e immagine, dopo le persone e
    # i gruppi; le immagini per ultime. Solo per chi è entrato adesso
    from . import travelling as travelling_module
    taken = set(out.added) | set(out.updated)
    travel = travelling_module.take_rows(
        [p for p in (body.package.get("people") or []) if isinstance(p, dict)],
        sender=view.sender, pictures=body.package.get("pictures") or {}, only=taken,
        by=caller, names=True)
    out.travel = travelling_module.summary(travel)
    out.notes.extend(travel["notes"])
    if travel["names"]:
        out.notes.append(f"{len(travel['names'])} names from ORCID arrived as proposals: the "
                         "names in use do not change until you accept them in People")
    if travel["waiting"]:
        out.notes.append(f"{len(travel['waiting'])} pictures announced and not in the package: "
                         "they arrive at the first synchronisation with the sending node")
    if not kc.configured():
        out.notes.append("Keycloak is not reachable from the server: accounts are created by dev-stack/accredit.sh")
    if out.to_verify:
        out.notes.append(f"{len(out.to_verify)} not verified (to_verify): "
                         + people_module.UNVERIFIED_NOTE)
    people_module.log_event("transfer.import", by=caller, sender=view.sender,
                            added=len(out.added), updated=len(out.updated),
                            profiles=len(out.profiles_applied))
    return out


# ══════════════════════════════════════════════════════════════════════════════
# THE TWINNING TICKET — two nodes become a pair in one round (E.D., 27 Dec 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# The reasons are in `app/twinning.py`. The institutional node issues a signed
# ticket for ONE field (trust, address, rooms, people, policies, a nonce, seven
# days, the end of the campaign); the field accepts it in one gesture and gives
# back a signed receipt; the institutional node takes the receipt, and from
# then on the field is «seen». The field always calls (§4 C of the design): it
# pushes through the four doors and takes through `POST /v1/sync/pull`.


class TwinTicketIn(BaseModel):
    #: the name this node gives the field (the ticket is for it alone)
    field: str
    #: the rooms assigned to the field: it sees these and no others
    rooms: List[str]
    #: the end of the campaign, YYYY-MM-DD: after it the twinning stops, and says so
    campaign_ends: str
    #: where the field answers — this node's address as the field reaches it.
    #: Empty: `EM_TWINNING_URL`
    url: str = ""
    #: this node's root certificate in PEM, when it signs with its own
    #: authority. Empty: the file named by `EM_TWINNING_CA_FILE`, or none
    ca: str = ""
    #: whoever else travels with the people of the rooms
    people: List[str] = Field(default_factory=list)
    #: who will MANAGE the field (E.D., 27 Dec 2026): these iDs arrive there as
    #: operators (`super`), and travel even if no room names them. Everybody
    #: else arrives as a user, as before. The answer repeats them by name, so
    #: whoever issues sees whom they are appointing before handing it over
    operators: List[str] = Field(default_factory=list)
    #: the field's first policies — `{"enabled", "every", "window"}`, the same
    #: words as `PUT /v1/admin/sync/auto` (policies 1, 3 and 4; the room rides
    #: by hand is policy 2, always there). Absent: written switched off
    policies: Optional[Dict[str, Any]] = None


class TwinTicketOut(BaseModel):
    field: str
    #: the ticket itself: hand it over as a file (`.emtwin`), it carries no secret
    ticket: Dict[str, Any]
    #: THIS node's key fingerprint, in pairs: read it aloud to the field's
    #: operator, who types what they heard when importing
    fingerprint: str
    fingerprint_spoken: str
    expires_at: str
    campaign_ends: str
    rooms: List[str]
    people: int = 0
    #: whom this ticket appoints as the field's operators — `{orcid, name}` —
    #: said in clear before the ticket leaves
    operators: List[Dict[str, str]] = Field(default_factory=list)
    state: str = "expected"
    #: I CODICI D'ISCRIZIONE (29 dic 2026, `app/enrolment.py`): uno per persona
    #: verificata, `{orcid, name, code}`. Mostrati QUI una volta, per chi li
    #: consegna su carta; ogni persona li rilegge da sé entrando con ORCID
    #: (`GET /v1/me/enrolment-codes`). Il biglietto porta solo la loro verifica
    enrolment_codes: List[Dict[str, str]] = Field(default_factory=list)
    #: per quante ore dall'accettazione sul campo vale ciascun codice
    enrolment_valid_hours: int = 0
    #: chi viaggia senza codice, e perché: `{orcid, name, why}`
    without_enrolment_code: List[Dict[str, str]] = Field(default_factory=list)


def _clean_name(name: str, what: str) -> str:
    name = str(name or "").strip()
    if not name or any(c in name for c in "/\\ ") or len(name) > 120:
        raise HTTPException(status_code=400, detail=f"{what} is one word (no spaces, no slash)")
    return name


def _policies(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    raw = dict(raw or {})
    unknown = sorted(set(raw) - {"enabled", "every", "window"})
    if unknown:
        raise HTTPException(status_code=422, detail=(
            f"the policies are enabled, every and window: not {', '.join(unknown)}"))
    out: Dict[str, Any] = {"enabled": bool(raw.get("enabled")),
                           "every": max(30, int(raw.get("every") or delivery_module.AUTO_EVERY))}
    if raw.get("window"):
        try:
            w = delivery_module.read_window(raw["window"], strict=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"the window: {exc}") from None
        out["window"] = {k: w[k] for k in ("from", "to", "tz", "outside")}
    return out


@v1.post("/admin/twinning/ticket", summary="Issue a twinning ticket for one field node (operators)",
         response_model=TwinTicketOut, tags=["node"])
async def twinning_ticket(body: TwinTicketIn, request: Request) -> TwinTicketOut:
    """A signed ticket for ONE field node, valid seven days and used once: this
    node's key and its fingerprint, the root certificate and the address the
    field answers at, the rooms assigned, the people of those rooms (the same
    signed package as `people-transfer/export`), the first policies, a nonce,
    the expiry and the end of the campaign. **No password, ever**: each person
    chooses theirs at the first sign-in in the field.

    The answer carries the fingerprint in pairs: it is what is read aloud to the
    other side, the moment trust passes between two people. Issuing again for
    the same field replaces the ticket not yet used."""
    caller = _require_operator(request)
    field = _clean_name(body.field, "the field's name")
    for room_id in body.rooms:
        if await rooms().find(_one_segment(room_id)) is None:
            raise HTTPException(status_code=404, detail=f"no room {room_id!r} on this node")
    url = body.url or os.environ.get("EM_TWINNING_URL", "")
    address = peers_module.valid_address(url)
    if not address:
        raise HTTPException(status_code=422, detail=(
            "say where the field answers (`url`, or EM_TWINNING_URL): this node's address as "
            "the field reaches it, an http(s) base with no query, e.g. https://em.example.org/em"))
    ca = body.ca
    if not ca.strip() and os.environ.get("EM_TWINNING_CA_FILE"):
        try:
            ca = pathlib.Path(os.environ["EM_TWINNING_CA_FILE"]).read_text(encoding="utf-8")
        except OSError as exc:
            raise HTTPException(status_code=422, detail=(
                f"EM_TWINNING_CA_FILE will not read: {exc}")) from None
    if ca.strip() and not peers_module.valid_ca(ca):
        raise HTTPException(status_code=422, detail=(
            "the root certificate does not look like a PEM certificate, or ssl refuses it"))
    policies = _policies(body.policies)
    appointed: List[str] = []
    for raw in body.operators:
        key = accredited_module.normalize(raw)
        if not key or not people_module.valid_orcid(key):
            raise HTTPException(status_code=422, detail=(
                f"`operators` are ORCID iDs of the people who will manage the field: not {raw!r}"))
        if key not in appointed:
            appointed.append(key)
    package = _people_package(list(body.rooms), list(body.people) + appointed, caller,
                              field_profiles={o: "super" for o in appointed})
    # il codice d'iscrizione (29 dic 2026): a chi il centro attesta verificato
    # (o a una persona di prova, dove le persone di prova ci sono), perché il
    # campo dà la password solo a chi è attestato — un codice per chi non lo
    # è sarebbe un codice che il campo rifiuta
    with_code: List[str] = []
    without_code: List[Dict[str, str]] = []
    for row in package.get("people") or []:
        orcid = str(row.get("orcid") or "")
        if row.get("verified") or (row.get("test") and people_module.test_people_allowed()):
            with_code.append(orcid)
        else:
            without_code.append({"orcid": orcid, "name": str(row.get("name") or ""),
                                 "why": ("not verified by ORCID on this node: the field cannot "
                                         "attest them, so no enrolment code. They log in with "
                                         "ORCID here once, and the next ticket brings one")})
    codes = enrolment_module.make(with_code) if with_code else None
    try:
        ticket = twinning_module.issue(
            sender=node_name() or "this-node", field=field, url=address, ca=ca.strip(),
            rooms=list(body.rooms), people=package, policies=policies,
            campaign_ends=body.campaign_ends, by=caller, operators=appointed,
            enrolment_codes=codes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    fp = transfer_module.fingerprint(transfer_module.public_b64())
    people_module.log_event("twinning.ticket", by=caller, field=field, rooms=sorted(body.rooms),
                            people=len(package.get("people") or []),
                            operators=list(ticket.get("operators") or []),
                            campaign_ends=ticket["campaign_ends"],
                            enrolment_codes=len(with_code))
    names = {p.get("orcid"): str(p.get("name") or "") for p in package.get("people") or []}
    return TwinTicketOut(field=field, ticket=ticket, fingerprint=fp,
                     fingerprint_spoken=twinning_module.spoken(fp),
                     expires_at=ticket["expires_at"], campaign_ends=ticket["campaign_ends"],
                     rooms=list(ticket["rooms"]), people=len(package.get("people") or []),
                     operators=[{"orcid": o, "name": names.get(o, "")}
                                for o in ticket.get("operators") or []],
                     enrolment_codes=[{"orcid": o, "name": names.get(o, ""), "code": c}
                                      for o, c in sorted((codes[0] if codes else {}).items())],
                     enrolment_valid_hours=enrolment_module.VALID_HOURS if codes else 0,
                     without_enrolment_code=without_code)


class TwinAcceptIn(BaseModel):
    ticket: Dict[str, Any]
    #: the fingerprint the institutional operator READ to you: the ticket enters
    #: only if it is the ticket's — the explicit confirmation of the comparison
    fingerprint: str = ""
    #: the name this node will keep the institutional node by. Empty: the name
    #: the ticket says it comes from
    name: str = ""


class TwinAcceptOut(BaseModel):
    peer: str
    #: the institutional node's fingerprint, as compared
    fingerprint: str
    rooms: List[str]
    campaign_ends: str
    people: ImportOut
    policy: Dict[str, Any] = Field(default_factory=dict)
    #: the signed receipt: carry it back to the institutional node
    #: (`POST /v1/admin/twinning/receipt` there)
    receipt: Dict[str, Any]
    #: THIS node's fingerprint, for the other side to compare in its turn
    receipt_fingerprint: str
    #: quante persone possono scegliersi la password qui col codice d'iscrizione
    enrolment_codes: int = 0
    #: fin quando (72 ore da adesso, mai oltre la fine della campagna)
    enrolment_valid_until: Optional[str] = None
    notes: List[str] = Field(default_factory=list)


@v1.post("/admin/twinning/accept", summary="Accept a twinning ticket: trust, address, people, policies (operators)",
         response_model=TwinAcceptOut, tags=["node"],
         responses={409: {"description": "the fingerprint is not the ticket's, the ticket was "
                                         "already used, it expired, or the campaign ended"}})
def twinning_accept(body: TwinAcceptIn, request: Request) -> TwinAcceptOut:
    """The field's one gesture: everything is checked first — the signature,
    the fingerprint you compared, that the ticket was never used here, the
    expiry, the end of the campaign — and only then written, together: the
    trust, the address, the people, the policies. The ticket is consumed (a
    second import answers 409 with when it was used), and the answer carries
    the signed receipt to take back to the institutional node."""
    caller = _require_operator(request)
    raw_from = str((body.ticket or {}).get("from") or "")
    name = _clean_name(body.name or raw_from, "the institutional node's name")
    try:
        payload, key = twinning_module.check_ticket(body.ticket, fingerprint=body.fingerprint,
                                                    name=name)
    except twinning_module.Refused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    known = transfer_module.trusted().get(name)
    if known and known.get("public_key") != key:
        raise HTTPException(status_code=409, detail=(
            f"this node already trusts «{name}» with another key "
            f"({twinning_module.spoken(known.get('fingerprint') or '')}): nothing was written. "
            "Give the institutional node another name here (`name`), or take the old trust "
            "away first (DELETE /v1/admin/trusted-nodes/{name})"))
    address = peers_module.valid_address(str(payload.get("url") or ""))
    ca = str(payload.get("ca") or "")
    if not address or (ca.strip() and not peers_module.valid_ca(ca)):
        raise HTTPException(status_code=400, detail=(
            "the ticket's address or root certificate does not read: nothing was written"))
    # ── everything checked: the writes, together ──
    transfer_module.trust(name, key, caller)
    peers_module.remember(name, address, caller, ca=ca)
    notes: List[str] = []
    package = payload.get("people")
    if isinstance(package, dict) and package.get("people") is not None:
        # chi gestirà il campo (E.D., 27 dic, domanda 8): il profilo proposto dal
        # biglietto si applica alle persone che il biglietto porta e che questo
        # nodo non ha ancora; chi c'è già resta com'è, e lo si dice
        register = people_module.registry().all()
        appoint = []
        for orcid in payload.get("operators") or []:
            key = accredited_module.normalize(orcid) or ""
            if key in register:
                notes.append(f"{key}: the ticket names them an operator of this field, and this "
                             f"node already has them as «{register[key].profile}»: left as it is "
                             "(PUT /v1/admin/people/{orcid} to change it)")
            elif key:
                appoint.append(key)
        people_out = _import_people(ImportIn(package=package, accept_profiles=appoint),
                                    caller, trusted_as=name)
    else:
        people_out = ImportOut(notes=["the ticket carried no people"])
    told = payload.get("policies") or {}
    before = delivery_module.auto_policy()
    from .rooms import now_iso
    if before.get("enabled") and before.get("peer") and before["peer"] != name:
        notes.append(f"the automatic delivery already goes to «{before['peer']}»: left as it is. "
                     f"The ticket's policies were not applied (PUT /v1/admin/sync/auto)")
        policy = before
    else:
        try:
            policy = delivery_module.set_auto_policy(
                enabled=bool(told.get("enabled")), peer=name, rooms=list(payload.get("rooms") or []),
                every=int(told.get("every") or delivery_module.AUTO_EVERY), by=caller,
                at=now_iso(), window=told.get("window") or None)
        except ValueError as exc:
            notes.append(f"the ticket's window does not read here ({exc}): written without it")
            policy = delivery_module.set_auto_policy(
                enabled=bool(told.get("enabled")), peer=name,
                rooms=list(payload.get("rooms") or []),
                every=int(told.get("every") or delivery_module.AUTO_EVERY), by=caller,
                at=now_iso(), window=None)
        # il biglietto è stato emesso con un fuso che il centro conosce; se
        # questo nodo non lo conosce la finestra resta scritta, spenta, e lo si
        # dice: un'accettazione non si rifiuta per la finestra (27 dic)
        w = policy.get("window")
        if w and not w.get("on") and w.get("why"):
            notes.append(f"the ticket's window is written but off here: {w['why']}. "
                         "Say it again with PUT /v1/admin/sync/auto")
    enrolled = {"people": 0, "valid_until": None}
    try:
        enrolled = enrolment_module.take(payload.get(enrolment_module.BLOCK), issuer=name,
                                         nonce=str(payload.get("nonce") or ""),
                                         campaign_ends=payload.get("campaign_ends"))
    except ValueError as exc:      # già controllato da check_ticket: non dovrebbe
        notes.append(f"the enrolment codes were not taken: {exc}")
    twinning_module.record_accepted(name, payload, key, by=caller)
    me = node_name() or "this-node"
    receipt = twinning_module.receipt(sender=me, payload=payload,
                                      enrolment_valid_until=enrolled["valid_until"],
                                      sign_in=field_entry_module.declaration())
    people_module.log_event("twinning.accept", by=caller, peer=name,
                            fingerprint=transfer_module.fingerprint(key),
                            rooms=list(payload.get("rooms") or []),
                            campaign_ends=payload.get("campaign_ends"))
    notes.append("carry the receipt back to the institutional node "
                 "(POST /v1/admin/twinning/receipt there): until then it knows this node as "
                 "expected, not seen, and refuses what it sends")
    if enrolled["people"]:
        notes.append(f"{enrolled['people']} person(s) can choose their own password here with "
                     f"their one-time enrolment code (POST /v1/enrol), until "
                     f"{enrolled['valid_until']}: they read the code at the institutional node, "
                     "logged in with ORCID")
    if people_out.added or people_out.updated:
        notes.append("passwords never travel: each person chooses theirs here — with the "
                     "enrolment code, or given by hand (POST /v1/admin/people/{orcid}/password, "
                     "for whoever the institutional node attests)")
    return TwinAcceptOut(peer=name, fingerprint=transfer_module.fingerprint(key),
                     rooms=list(payload.get("rooms") or []),
                     campaign_ends=str(payload.get("campaign_ends") or ""),
                     people=people_out,
                     policy={k: v for k, v in policy.items() if k in ("enabled", "peer", "rooms",
                                                                      "every", "window")},
                     receipt=receipt,
                     receipt_fingerprint=twinning_module.spoken(
                         transfer_module.fingerprint(transfer_module.public_b64())),
                     enrolment_codes=int(enrolled["people"] or 0),
                     enrolment_valid_until=enrolled["valid_until"],
                     notes=notes)


# ══════════════════════════════════════════════════════════════════════════════
# THE ENROLMENT CODE — how one gets into a field node (E.D., 29 Dec 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# The reasons are in `app/enrolment.py`. The institutional node makes a
# one-time code per attested person when it issues a ticket; the person reads
# it there, signed in with ORCID; the ticket carries only its salted scrypt;
# on the field the person spends it once to choose their own password.


class EnrolIn(BaseModel):
    orcid: str
    #: the one-time enrolment code read at the institutional node (`K7Q4M-2XWPN`;
    #: case, spaces and dashes do not matter)
    code: str
    #: the password the person chooses for THIS node. Never logged, never returned
    password: str


def _card_sign_in() -> Dict[str, Any]:
    """The `sign_in` block of the card. `choose_password_url` (E.D., 1 Jan 2027):
    where a person on their first time chooses the password — the card page with
    the QR, relative to the node root. Absent when the node gives no passwords
    (`orcid` regime) or does not serve that page."""
    out = {**field_entry_module.declaration(), **stay_module.card()}
    if out.get("regime") != "orcid" and (_CONSOLE / "enrol.html").is_file() \
            and _CONSOLE.is_dir():
        out["choose_password_url"] = "/home/enrol.html"
    return out


@v1_public.post("/enrol", summary="Choose your password on a field node with your one-time enrolment code",
                tags=["node"],
                responses={403: {"description": "the code is not right"},
                           404: {"description": "no code for this iD on this node"},
                           409: {"description": "the code was used, or it expired"},
                           423: {"description": "the code is closed after too many wrong attempts"}})
def enrol(body: EnrolIn) -> Dict[str, Any]:
    """No token, on purpose: this is the door for whoever cannot have one yet.

    The code comes with the twinning ticket (its salted scrypt; the code itself
    the person reads at the institutional node, signed in with ORCID). It works
    ONCE, on this node, for 72 hours from the ticket's import and never past
    the end of the campaign; five wrong codes close it. The password is set as
    chosen, not temporary: the person just chose it. A refusal leaves the code
    as it was — only a password actually set spends it."""
    if not node_kind_module.gives_field_passwords():
        raise HTTPException(status_code=409, detail=(
            "this node declares itself institutional: people log in with ORCID here, and the "
            "enrolment code belongs to the field node"))
    key = accredited_module.normalize(body.orcid) or ""
    if not people_module.valid_orcid(key):
        raise HTTPException(status_code=400, detail=f"{body.orcid!r} is not an ORCID iD")
    problem = keycloak_admin.password_problem(body.password, orcid=key)
    if problem:
        raise HTTPException(status_code=400, detail=f"choose {problem}")
    kc = keycloak_admin.admin()
    if not kc.configured():
        raise HTTPException(status_code=503, detail=(
            "this node cannot set passwords right now (Keycloak is not reachable from the "
            "server): your code is not spent. Tell the manager of this node"))

    def _set() -> str:
        way, why = people_module.password_way(key)
        if way is None:
            raise HTTPException(status_code=409, detail=f"your code is not spent: {why}")
        person = people_module.registry().get(key)
        user = kc.user(key)
        if user is None:
            kc.ensure_user(key, person.name if person else "",
                           test=people_module.is_test_orcid(key))
            user = kc.user(key)
        if user is None:
            raise keycloak_admin.KeycloakError(f"no account for {key} could be made here", 502)
        kc.set_password(user["id"], body.password, temporary=False)
        return way

    try:
        done = enrolment_module.spend(key, body.code, _set)
    except enrolment_module.Refused as exc:
        people_module.log_event("person.enrol_refused", by=key, orcid=key, status=exc.status)
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    except keycloak_admin.KeycloakError as exc:
        raise HTTPException(status_code=502, detail=(
            f"your code is not spent: {exc}")) from None
    people_module.log_event("person.enrolled", by=key, orcid=key, way=done["result"],
                            issuer=done["from"])
    out: Dict[str, Any] = {"orcid": key, "enrolled": True, "used_at": done["used_at"],
                           "way": done["result"],
                           "next": ("log in on this node with your iD and the password you just "
                                    "chose. The code is spent: it works nowhere else")}
    told = trial_module.card()
    if told["on"]:
        out["trial"] = told
    return out


@v1.get("/me/enrolment-codes", summary="Your one-time enrolment codes for the field nodes this node twinned",
        tags=["node"])
def my_enrolment_codes(request: Request) -> Dict[str, Any]:
    """On the institutional node, signed in with ORCID: the code for each field
    node whose ticket carries you, while it can still be used. This node does
    not know whether the field already spent it — the field says so when you
    try."""
    who = _caller(request)
    if not who:
        return {"orcid": None, "codes": [],
                "note": "dev mode has no identities: there is nobody to show codes to"}
    return {"orcid": who, "codes": twinning_module.my_codes(who),
            "note": ("each code works once, on that field node, for "
                     f"{enrolment_module.VALID_HOURS} hours from its ticket's import there: with "
                     "it you choose your password on the field. Keep it to yourself")}


# ══════════════════════════════════════════════════════════════════════════════
# ENTERING A FIELD NODE WITH A PHONE (E.D., 29 Dec 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# The reasons are in `app/field_entry.py`: the card with the QR (printed at the
# institutional node), the sign-in with a name instead of the iD, the shorter
# password a field node declares, the code its manager issues for one person.


class FieldSignInIn(BaseModel):
    #: your surname, or your name, or both — or your iD, as before
    who: str
    #: the password of THIS node. Never logged, never returned
    password: str
    #: only when the node answered `must_choose`: the password given by the
    #: manager is temporary, and this is the one you choose instead
    new_password: str = ""


def _field_answer(status: int, reason: str, who: str = "", *, headers=None,
                  **extra: Any) -> JSONResponse:
    """One outcome of the sign-in by name (E.D., 1 Jan 2027): the reason for
    machines, the sentence in Italian and English, `detail` where the clients
    of before read it (`app/field_entry.py`, point 2)."""
    words = {k: extra.pop(k) for k in ("managed_by", "card_code", "seconds", "tries_left",
                                        "common") if k in extra}
    body = field_entry_module.phrase(reason, who, **words)
    if "card_code" in words:
        body["card_code"] = bool(words["card_code"])
    body.update(extra)
    return JSONResponse(status_code=status, content=body, headers=headers)


def _has_password_here(orcid: str) -> Optional[bool]:
    """Does this person already hold a password on this node? None when
    Keycloak cannot say (then the node answers `wrong_password`, as if yes)."""
    kc = keycloak_admin.admin()
    if not kc.configured():
        return None
    facts = kc.facts(orcid)
    if facts.get("exists") is False:
        return False
    return facts.get("password")


@v1_public.post("/field-sign-in", summary="Sign in to a field node with your name (or iD) and password",
                tags=["node"],
                responses={401: {"description": "`reason`: not_listed (nobody of that name "
                                                "here), wrong_password (on the list, another "
                                                "password) or first_time (on the list, no "
                                                "password here yet; `card_code`)"},
                           409: {"description": "not a field node; the password is temporary "
                                                "(must_choose); or the name is shared "
                                                "(same_name)"},
                           429: {"description": "too_many: five wrong passwords for this "
                                                "person; `retry_after` seconds"}})
def field_sign_in(body: FieldSignInIn):
    """No token, on purpose: this is how one gets one on a field node.

    The node looks in its register for the people whose name holds every word
    written (no case, no accents), and tries the password on each in
    Keycloak. Two people with the same surname are told apart BY THEIR
    PASSWORD: the one it is right for gets in, and no list of namesakes or iD
    is ever shown. Only a declared field node (`EM_NODE_KIND=field`): an
    institutional node stays ORCID alone.

    Four outcomes since 1 Jan 2027 (E.D.; before, one sentence for all):
    every answer carries `reason` (not_listed · wrong_password · first_time ·
    must_choose · too_many · same_name) and the sentence in `it` and `en`.
    From the fifth wrong password a person waits 30 s, then 1, 2, 5 minutes;
    a right password or the manager (`DELETE /v1/admin/field/waits/{orcid}`)
    lift the wait. Reasons in `app/field_entry.py`."""
    if not field_entry_module.is_field():
        raise HTTPException(status_code=409, detail=(
            "only a field node lets people in by name: here log in with ORCID, or with your iD "
            "and password at the realm's page"))
    si = field_entry_module.signin()
    if not si.configured():
        raise HTTPException(status_code=503, detail=si.why_not())
    who = (body.who or "").strip()
    waits = field_entry_module.WAITS
    register = people_module.registry().all()
    found = field_entry_module.candidates(who, register) if len(who) >= 2 else []
    if len(found) > field_entry_module.MAX_CANDIDATES:
        return _field_answer(409, "same_name", who, common=True)
    if not found:
        return _field_answer(401, "not_listed", who, managed_by=_card_managed_by())
    waiting = {orcid: waits.left(orcid) for orcid in found}
    waiting = {orcid: left for orcid, left in waiting.items() if left}
    hits: List[Tuple[str, Dict[str, Any]]] = []
    temporary: List[str] = []

    def _try(username: str, password: Optional[str] = None) -> Tuple[int, Dict[str, Any]]:
        try:
            status, payload = si.grant(username, body.password if password is None else password)
        except keycloak_admin.KeycloakError as exc:
            raise HTTPException(status_code=503, detail=(
                f"this node cannot check passwords right now: {exc}")) from None
        if payload.get("error") in ("unauthorized_client", "invalid_client"):
            raise HTTPException(status_code=503, detail=(
                "the realm refuses this node's login client "
                f"({payload.get('error_description') or payload.get('error')}): the manager "
                "checks EM_FIELD_SIGNIN_CLIENT_ID and its secret, and that the client allows "
                "direct access grants"))
        return status, payload

    for orcid in found:
        if orcid in waiting:
            continue  # during the wait this person's password is not tried
        status, payload = _try(orcid)
        if status == 200 and payload.get("access_token"):
            hits.append((orcid, payload))
        elif field_entry_module.must_choose(payload):
            temporary.append(orcid)
    if len(hits) + len(temporary) > 1:
        return _field_answer(409, "same_name", who)
    if not hits and not temporary:
        if waiting:
            left = min(waiting.values())
            return _field_answer(429, "too_many", who, seconds=left, retry_after=left,
                                 headers={"Retry-After": str(left)})
        listed = [orcid for orcid in found if orcid in register]
        holds = {orcid: _has_password_here(orcid) for orcid in listed}
        if listed and all(has is False for has in holds.values()):
            # first time here: no password to guess, so it does not count
            return _field_answer(401, "first_time", who,
                                 card_code=any(enrolment_module.holds_open(o) for o in listed))
        started, free, now_waiting = 0, field_entry_module._Waits.FREE, []
        for orcid in found:
            if holds.get(orcid) is False:
                continue
            wait, left_free = waits.fail(orcid)
            started, free = max(started, wait), min(free, left_free)
            if wait:
                now_waiting.append(orcid)
        for orcid in now_waiting:
            people_module.log_event("person.field_wait", by=None, orcid=orcid,
                                    seconds=waits.left(orcid))
        if not listed:
            return _field_answer(401, "not_listed", who, managed_by=_card_managed_by())
        extra: Dict[str, Any] = {"seconds": started, "tries_left": free}
        if started:
            extra["retry_after"] = started
        return _field_answer(401, "wrong_password", who, **extra)
    for orcid, _payload in hits:
        waits.clear(orcid)
    for orcid in temporary:
        waits.clear(orcid)
    if temporary:
        orcid = temporary[0]
        if not body.new_password:
            return _field_answer(409, "must_choose", who, must_choose=True,
                                 min_length=field_entry_module.min_length_for(orcid))
        problem = keycloak_admin.password_problem(body.new_password, orcid=orcid)
        if problem:
            raise HTTPException(status_code=400, detail=f"choose {problem}")
        if body.new_password == body.password:
            raise HTTPException(status_code=400, detail=(
                "choose a password different from the temporary one"))
        kc = keycloak_admin.admin()
        if not kc.configured():
            raise HTTPException(status_code=503, detail=(
                "this node cannot set passwords right now (Keycloak is not reachable from the "
                "server): tell the manager of this node"))
        try:
            user = kc.user(orcid)
            if user is None:
                return _field_answer(401, "first_time", who,
                                     card_code=bool(enrolment_module.holds_open(orcid)))
            kc.set_password(user["id"], body.new_password, temporary=False)
            kc.clear_update_password(user["id"])
        except keycloak_admin.KeycloakError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from None
        people_module.log_event("person.password_chosen", by=orcid, orcid=orcid,
                                via="field-sign-in")
        status, payload = _try(orcid, body.new_password)
        if status != 200 or not payload.get("access_token"):
            raise HTTPException(status_code=502, detail=(
                "your password is set, and the realm did not let you in with it yet: log in "
                "again"))
        hits = [(orcid, payload)]
    orcid, payload = hits[0]
    person = register.get(orcid)
    people_module.log_event("person.field_sign_in", by=orcid, orcid=orcid,
                            by_name=bool(field_entry_module._fold(who))
                            and not people_module.valid_orcid(who))
    out: Dict[str, Any] = {"orcid": orcid, "name": person.name if person else "",
                           **field_entry_module.tokens_out(payload),
                           "refresh_at": "POST /v1/field-sign-in/refresh"}
    told = trial_module.card()
    if told["on"]:
        out["trial"] = told
    return out


class FieldRefreshIn(BaseModel):
    refresh_token: str


_NO_RENEWAL_HERE = ("this node gives no passwords of its own: people log in with ORCID here, "
                    "and the node opens no sessions to renew")


@v1_public.post("/field-sign-in/refresh",
                summary="Renew a session the node opened (sign-in by name, or a changed password)",
                tags=["node"],
                responses={401: {"description": "the session ended: log in again"},
                           409: {"description": "this node gives no passwords of its own "
                                                "(an institutional node, for everybody but its "
                                                "trial users)"}})
def field_sign_in_refresh(body: FieldRefreshIn) -> Dict[str, Any]:
    """The client the node signs in with is its own (confidential), so the
    renewal passes through the node too. Same answer as the sign-in.

    **On every node that gives passwords of its own** (E.D., 1 Jan 2027,
    18:11): the node opens a session with its client at the sign-in by name
    (field node) AND after `POST /v1/me/password` (field, personal, and a trial
    user on an institutional node); until then only a declared field node
    renewed it, and elsewhere the page stayed in only until the token expired.
    The rule is the one that already decides who gets a password here
    (`node_kind.gives_field_passwords`, plus the trial users): on an
    institutional node the renewal is for a trial user only — read from the
    token Keycloak just gave back to the node, never from what the caller
    sends — and with no trial user at all the node refuses without asking
    Keycloak anything."""
    gives = node_kind_module.gives_field_passwords()
    if not gives:
        try:
            testers = trial_module.count()
        except (OSError, ValueError):
            testers = 0
        if not testers:
            raise HTTPException(status_code=409, detail=_NO_RENEWAL_HERE)
    si = field_entry_module.signin()
    if not si.configured():
        raise HTTPException(status_code=503, detail=si.why_not())
    try:
        status, payload = si.refresh(body.refresh_token or "")
    except keycloak_admin.KeycloakError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if status != 200 or not payload.get("access_token"):
        raise HTTPException(status_code=401, detail="the session ended: log in again")
    if not gives:
        orcid = accredited_module.normalize(
            identity_of(field_entry_module.token_claims(payload)) or "") or ""
        try:
            person = people_module.registry().get(orcid) if orcid else None
        except (OSError, ValueError):
            person = None
        if not people_module.is_trial_user(person):
            raise HTTPException(status_code=409, detail=_NO_RENEWAL_HERE)
    return field_entry_module.tokens_out(payload)


class FieldCodeIn(BaseModel):
    #: the person's ORCID iD, DECLARED by whoever issues: checked for its
    #: check digit, never corrected
    orcid: str
    #: the person's name, as this node will know them (and as they will type it
    #: to sign in)
    name: str = ""
    #: «I declare this iD, and I answer for it» (E.D., 29 Dec 2026): without it
    #: nothing is issued
    i_answer_for_this_id: bool = False


@v1.post("/admin/field/enrolment-code", summary="Issue a one-time enrolment code for one person, declaring their iD (field operators)",
         tags=["node"],
         responses={400: {"description": "not an iD (shape or check digit), no name, or the iD "
                                         "not declared"},
                    409: {"description": "not a field node, or a usable code already exists"}})
def field_enrolment_code(body: FieldCodeIn, request: Request) -> Dict[str, Any]:
    """Somebody arrived on the site who is not in the ticket. The manager of
    the field node issues them a code, to be told aloud, and DECLARES their iD
    now: the reconciliation starts from here, and whoever issues answers for
    that iD. An iD whose check digit does not hold is refused at once — never
    corrected. The person is marked «not verified», like somebody added by hand
    without a network; the node records who issued, for whom, with which iD,
    and when. Same shape and life as the institutional node's code: once, 72
    hours, never past the end of the campaign.

    What the reconciliation does NOT give: the person will have access to the
    field nodes and to the rooms they were added to, and to nothing else."""
    caller = _require_operator(request)
    if not field_entry_module.is_field():
        raise HTTPException(status_code=409, detail=(
            "only a field node issues enrolment codes by hand: on an institutional node people "
            "log in with ORCID, and the codes come with the twinning ticket"))
    why = field_entry_module.orcid_problem(body.orcid)
    if why:
        raise HTTPException(status_code=400, detail=f"{why}. {field_entry_module.RISK_EN}")
    key = people_module.valid_orcid(body.orcid)
    if not key:
        raise HTTPException(status_code=400, detail=(
            "test iDs (0000-0000-…) are accepted only on a node with test people "
            "(EM_ALLOW_TEST_PEOPLE)"))
    if not body.i_answer_for_this_id:
        raise HTTPException(status_code=400, detail=(
            f"{field_entry_module.RISK_EN} Say that you declare this iD and answer for it "
            "(`i_answer_for_this_id`: true): nothing was issued"))
    reg = people_module.registry()
    person = reg.get(key)
    if person is not None and person.corrected_to:
        raise HTTPException(status_code=409, detail=(
            f"{key} was corrected to {person.corrected_to} on this node: issue the code for the "
            "right iD"))
    name = (body.name or "").strip() or (person.name if person else "")
    if not name:
        raise HTTPException(status_code=400, detail=(
            "write the person's name: it is how this node will know them, and how they will "
            "log in with their phone"))
    running = [str(e.get("campaign_ends")) for e in twinning_module.accepted().values()
               if e.get("campaign_ends") and not twinning_module.ended(e.get("campaign_ends"))]
    try:
        code, row = enrolment_module.issue_here(key, by=caller,
                                                campaign_ends=max(running) if running else None)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    trusted = people_module.trusted_node_names()
    if person is None:
        person = people_module.Person(key, name, "user", added_by=caller, name_from="hand")
    elif body.name.strip() and person.name != body.name.strip():
        person.name, person.name_from = body.name.strip(), "hand"
    person.test = people_module.is_test_orcid(key)
    if (people_module.verification(person, trusted=trusted) in ("unverified", "unknown")
            and not person.unverified_at):
        person.unverified_at = people_module._now()
        person.unverified_by = caller
    reg.put(person)
    notes: List[str] = []
    kc = keycloak_admin.admin()
    if kc.configured():
        try:
            kc.ensure_user(key, person.name, test=person.test)
        except keycloak_admin.KeycloakError as exc:
            notes.append(f"Keycloak: {exc} — the code works once the account exists")
    people_module.log_event("person.field_code", by=caller, orcid=key,
                            valid_until=row.get("valid_until"))
    state = people_module.verification(person, trusted=trusted)
    return {"orcid": key, "name": person.name, "code": code,
            "valid_until": row.get("valid_until"), "valid_hours": enrolment_module.VALID_HOURS,
            "issued_by": caller, "issued_at": row.get("taken_at"), "verification": state,
            "risk": {"it": field_entry_module.RISK_IT, "en": field_entry_module.RISK_EN},
            "access": {"it": field_entry_module.ACCESS_IT, "en": field_entry_module.ACCESS_EN},
            "next": ("tell the person the code aloud, or let them scan the QR on your screen: on "
                     "this node, once, they choose their own password with it (POST /v1/enrol). "
                     "The code is shown here once and never again"),
            "notes": notes}


@v1.get("/admin/field/waits", summary="Who waits after five wrong passwords on this field node (operators)",
        tags=["node"])
def field_waits(request: Request) -> Dict[str, Any]:
    """The people who reached the wait that grows (E.D., 1 Jan 2027): from the
    fifth wrong password 30 s, then 1, 2, 5 minutes. Name, iD, wrong
    passwords, seconds left (0: the wait is over, and the next wrong one starts
    a longer one). In memory: a node that restarts starts from nobody."""
    _require_operator(request)
    if not field_entry_module.is_field():
        return {"waits": [], "field": False}
    reg = people_module.registry()
    rows = []
    for row in field_entry_module.WAITS.waiting():
        person = reg.get(row["orcid"])
        rows.append({**row, "name": person.name if person else ""})
    return {"waits": rows, "field": True, "steps": list(field_entry_module._Waits.STEPS),
            "free": field_entry_module._Waits.FREE}


@v1.delete("/admin/field/waits/{orcid}", summary="Lift one person's wait on this field node (operators)",
           tags=["node"], responses={404: {"description": "this person is not waiting"}})
def field_wait_lift(orcid: str, request: Request) -> Dict[str, Any]:
    """The manager's gesture: the wait and the count of wrong passwords go
    back to zero for this person. Written to the node's log
    (`person.field_wait_lifted`)."""
    caller = _require_operator(request)
    key = people_module.normalize(orcid) or orcid
    if not field_entry_module.WAITS.clear(key):
        raise HTTPException(status_code=404, detail=f"{key} is not waiting on this node")
    people_module.log_event("person.field_wait_lifted", by=caller, orcid=key)
    return {"orcid": key, "lifted": True}


@v1.get("/admin/twinning/fields/{field}/cards", summary="The enrolment codes of a field's ticket, for printing the cards (operators)",
        tags=["node"])
def twinning_cards(field: str, request: Request,
                   field_url: str = Query(default="", description=(
                       "the field node's address on the site's network, as a phone there "
                       "reaches it: the QR opens its enrolment page"))) -> Dict[str, Any]:
    """One card per person of the ticket who has a code: name, iD, the code,
    the QR (an address of the FIELD node with the data after `#`, which never
    leaves the phone), and when it expires. The exact date once the field's
    receipt brought it; before, the latest possible. Who printed, and when, is
    written to the node's log; the codes never are."""
    caller = _require_operator(request)
    address = peers_module.valid_address(field_url)
    if not address:
        raise HTTPException(status_code=422, detail=(
            "say where the field node answers on the site's network (`field_url`), as a phone "
            "there reaches it, e.g. https://192.168.8.10:8443/em: the QR opens that address"))
    try:
        got = twinning_module.cards(field)
    except twinning_module.Refused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    register = people_module.registry().all()
    out = []
    for orcid, code in sorted(got.pop("codes").items(),
                              key=lambda kv: (register[kv[0]].name.lower()
                                              if kv[0] in register else kv[0])):
        name = register[orcid].name if orcid in register else ""
        out.append({"orcid": orcid, "name": name, "code": code,
                    "url": field_entry_module.card_url(address, orcid, name, code)})
    people_module.log_event("twinning.cards", by=caller, field=field, cards=len(out))
    return {**got, "field_url": address, "cards": out}


class TwinReceiptIn(BaseModel):
    receipt: Dict[str, Any]


@v1.post("/admin/twinning/receipt", summary="Take a field node's receipt: from expected to seen (operators)",
         tags=["node"])
def twinning_receipt(body: TwinReceiptIn, request: Request) -> Dict[str, Any]:
    """The receipt the field signed when it accepted the ticket. From here the
    field is «seen»: its key is on this node's trust list under the name it
    signs with, and its pushes and pulls are accepted until the end of the
    campaign. The same receipt twice: nothing doubles. A receipt for the same
    ticket signed with another key: 409 — the ticket was imported twice."""
    caller = _require_operator(request)
    try:
        got = twinning_module.take_receipt(body.receipt, me=node_name() or "this-node", by=caller)
    except twinning_module.Refused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    if not got.get("already"):
        people_module.log_event("twinning.seen", by=caller, field=got["field"],
                                signs_as=got.get("signs_as"),
                                fingerprint=got.get("field_fingerprint"))
    view = twinning_module.view_issued(got["field"], got)
    view["already"] = bool(got.get("already"))
    view["field_fingerprint_spoken"] = twinning_module.spoken(got.get("field_fingerprint") or "")
    return view


@v1.get("/admin/twinning", summary="The field nodes this node twinned, and the nodes that twinned it (operators)",
        tags=["node"])
def twinning_list(request: Request) -> Dict[str, Any]:
    """Two lists, because a node can be either side: the fields this node issued
    tickets for (expected, seen, expired, ended), and the institutional nodes
    whose ticket this node accepted (with the end of the campaign)."""
    _require_operator(request)
    return {"fields": [twinning_module.view_issued(n, e)
                       for n, e in sorted(twinning_module.issued().items())],
            "institutional": [{"peer": n, **(twinning_module.describe_peer(n) or {}),
                               "issuer": e.get("issuer"),
                               "issuer_fingerprint": e.get("issuer_fingerprint")}
                              for n, e in sorted(twinning_module.accepted().items())]}


@v1.get("/admin/twinning/fields/{field}/waiting", summary="What this node keeps for a field node (operators)",
        tags=["node"])
async def twinning_waiting_for(field: str, request: Request) -> Dict[str, Any]:
    """Per room of the field's ticket: the files the field may take, those it
    may not and why, those this node does not hold either. **Computed now, from
    the rooms — not kept**: what the field already has is known only when it
    calls (it takes the difference), because there is one place where the truth
    is written and a list of «sent» would be a second one."""
    _require_operator(request)
    entry = twinning_module.issued().get(field)
    if not entry:
        raise HTTPException(status_code=404, detail=f"this node issued no ticket for «{field}»")
    assigned = list(entry.get("rooms") or [])
    out_rooms = []
    for room_id in assigned:
        room = await rooms().find(room_id)
        if room is None:
            out_rooms.append({"room": room_id, "why": "the room is no longer on this node"})
            continue
        rows = reconcile_module.inventory(_digests_in(room.document), ASSET_STORE.head)
        counts = {"open": 0, "bytes_open": 0, "withheld": [], "missing": 0}
        for r in rows:
            if not r.get("here"):
                counts["missing"] += 1
                continue
            state, why_not = await _pull_verdict(room_id, r["ref"], assigned)
            if state == "open":
                counts["open"] += 1
                counts["bytes_open"] += int(r.get("size") or 0)
            else:
                counts["withheld"].append({"ref": r["ref"], "state": state, "why": why_not})
        out_rooms.append({"room": room_id, "cited": len(rows), **counts})
    return {**twinning_module.view_issued(field, entry), "rooms_waiting": out_rooms,
            "note": ("what the field lacks of the open files is the difference it computes "
                     "when it calls: nothing here records what was sent")}


@v1.get("/admin/twinning/peers/{peer}/waiting", summary="What the institutional node keeps for this node, asked now (operators)",
        tags=["node"])
async def twinning_waiting_here(peer: str, request: Request) -> Dict[str, Any]:
    """The field's side of the same list: for each room of the ticket, the plan
    asked to the institutional node now, and what of it is not here yet. Moves
    nothing."""
    from starlette.concurrency import run_in_threadpool
    _require_operator(request)
    entry = twinning_module.accepted().get(peer)
    if not entry:
        raise HTTPException(status_code=404, detail=f"this node accepted no ticket from «{peer}»")
    transport = peers_module.Transport(peer, sender=node_name())
    out = []
    for room_id in entry.get("rooms") or []:
        plan, why = await run_in_threadpool(transport.pull, "plan", room_id)
        if why:
            out.append({"room": room_id, "reached": False, "why": why})
            if "ended" in why or "did not answer" in why:
                break
            continue
        files = plan.get("files") or []
        todo = [f for f in files if f.get("state") == "open" and ASSET_STORE.head(f["ref"]) is None]
        out.append({"room": room_id, "reached": True, "cited": len(files),
                    "to_take": len(todo), "bytes_to_take": sum(int(f.get("size") or 0) for f in todo),
                    "withheld": [{"ref": f["ref"], "why": f.get("why") or ""}
                                 for f in files if f.get("state") == "withheld"],
                    "missing_there": sum(1 for f in files if f.get("state") == "missing"),
                    "room_here": (await rooms().find(room_id)) is not None})
    return {"peer": peer, **(twinning_module.describe_peer(peer) or {}), "rooms_waiting": out}


@v1.post("/admin/twinning/peers/{peer}/round", summary="Push and take every room of the ticket now (operators)",
         tags=["node"])
async def twinning_round(peer: str, request: Request,
                         mode: Literal["all", "graph"] = Query("all")) -> Dict[str, Any]:
    """The round the automatic delivery would make, now and by hand: for each
    room of the ticket, push what this node has, then take what the
    institutional node keeps for it. Each room's report says both halves."""
    _require_operator(request)
    entry = twinning_module.accepted().get(peer)
    if not entry:
        raise HTTPException(status_code=404, detail=f"this node accepted no ticket from «{peer}»")
    reports = []
    for room_id in entry.get("rooms") or []:
        try:
            report = await _drive_room(room_id, peer, mode)
        except HTTPException as exc:
            report = {"room_id": room_id, "why": str(exc.detail)}
        _sync_failed(report, peer, how="twinning round")
        reports.append(report)
        if not report.get("peer_reached", True) and report.get("why") and not report.get("pull"):
            return {"peer": peer, "rooms": reports}
    # la persona che viaggia (1 gen 2027): in coda al giro, le immagini per ultime
    from starlette.concurrency import run_in_threadpool
    travel = await run_in_threadpool(lambda: _travel_round(peer, pictures=(mode == "all")))
    return {"peer": peer, "rooms": reports, "people": travel}


# ══════════════════════════════════════════════════════════════════════════════
# THE PEOPLE OF THE FIELD NODE — reconciled at the first contact (E.D., 26 Dec 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# A person added in the field without a network is `unverified` (`app/people.py`).
# At the first contact with the institutional node the field PRESENTS them
# (`POST /v1/admin/people/reconcile` here, `POST /v1/sync/people` there — the
# field is the caller, the only direction that works in the field: design of
# the twinning, §4). Two outcomes, and neither loses a signature:
#
# * the person signed in with ORCID at the institutional node: the signed answer
#   attests it, `verified_by` fills in here and the mark goes away;
# * the iD was wrong and a manager corrects it (here or there): the access moves
#   to the right iD, the wrong one stays in the register as an ALIAS pointing to
#   the right one, and the node's log says who did it and when. What the wrong
#   iD signed in the documents and in the stamps is NOT rewritten — the merge
#   keeps the original attributor (measured on 24 Dec 2026), a pinned version
#   is identified by its bytes, and a silent reattribution is exactly what the
#   decision forbids. Whoever reads the signature reads `corrected_to` beside it
#   (`GET /v1/people`).

#: at most this many people in one reconciliation
MAX_RECONCILE = 1000


class CorrectIn(BaseModel):
    #: the right iD
    to: str


class CorrectOut(BaseModel):
    orcid: str
    to: str
    #: False when the same correction was already there (nothing done twice)
    changed: bool = False
    #: the rooms where a role (or the ownership) moved to the right iD
    rooms: List[str] = Field(default_factory=list)
    groups: List[str] = Field(default_factory=list)
    #: what stays as it was, said so nobody believes otherwise
    kept: str = ("what the wrong iD signed (documents, stamps, history) stays signed by it; "
                 "the register points it to the right iD (corrected_to), and GET /v1/people "
                 "says so to whoever shows the signature")


def _correct_person(wrong: str, right: str, *, by: Optional[str],
                    decided_at: Optional[str] = None) -> CorrectOut:
    """Correct an iD: the access moves, the signatures stay, the log says it.
    Raises ValueError with the sentence when it cannot."""
    if wrong == right:
        raise ValueError("the right iD is the same as the wrong one: nothing to correct")
    reg = people_module.registry()
    register = reg.all()
    old = register.get(wrong)
    if old is not None and old.corrected_to:
        if old.corrected_to == right:
            return CorrectOut(orcid=wrong, to=right, changed=False)
        raise ValueError(f"{wrong} was already corrected to {old.corrected_to} "
                         f"({old.corrected_at}, by {old.corrected_by})")
    if right in register and register[right].corrected_to:
        raise ValueError(f"{right} is itself corrected to {register[right].corrected_to}: "
                         "correct to that one")
    if _deployment_profile(wrong):
        raise ValueError(f"{wrong} is an operator named by the deployment (EM_OPERATORS): "
                         "corrected there, not here")
    new = register.get(right) or people_module.Person(
        right, old.name if old else "", (old.profile if old else "user"), added_by=by)
    if not new.name and old is not None:
        new.name = old.name
    new.test = people_module.is_test_orcid(right)
    reg.put(new)
    old = old or people_module.Person(wrong, added_by=by)
    old.corrected_to = right
    old.corrected_at = people_module._now()
    old.corrected_by = by
    reg.put(old)
    rooms_moved: List[str] = []
    for room_id, acl in _all_acls().items():
        changed = False
        if acl.owner == wrong:
            acl.owner = right
            acl.members.pop(right, None)
            changed = True
        if wrong in acl.members:
            role = acl.members.pop(wrong)
            have = acl.members.get(right)
            if acl.owner != right and (have is None or role.rank > have.rank):
                acl.members[right] = role
            changed = True
        if changed:
            save_acl(room_id, acl)
            rooms_moved.append(room_id)
    groups_moved: List[str] = []
    registry_g = groups()
    for g in registry_g.all().values():
        touched = False
        if g.has(wrong):
            g.remove(wrong)
            g.add(right)
            touched = True
        if g.owner == wrong:
            g.owner = right
            touched = True
        if touched:
            registry_g.put(g)
            groups_moved.append(g.id)
    people_module.log_event("person.corrected", by=by, orcid=wrong, to=right,
                            rooms=rooms_moved, groups=groups_moved,
                            **({"decided_at": decided_at} if decided_at else {}))
    return CorrectOut(orcid=wrong, to=right, changed=True, rooms=rooms_moved,
                      groups=groups_moved)


@v1.post("/admin/people/{orcid}/correct", summary="Correct a wrong iD: access moves, signatures stay (operators)",
         response_model=CorrectOut, tags=["node"])
def node_correct_person(orcid: str, body: CorrectIn, request: Request) -> CorrectOut:
    """The iD given for a person was wrong (typed in the field, without a network
    to check it). The roles in the rooms, the ownerships and the groups move to
    the right iD; the wrong iD stays in the register pointing to the right one;
    the node's log says who corrected what, when. Nothing the wrong iD signed is
    rewritten, and nothing is reattributed in silence.

    On the institutional node the correction is also what the next
    reconciliation from the field brings down (`POST /v1/sync/people`)."""
    caller = _require_operator(request)
    wrong = accredited_module.normalize(orcid)
    if not wrong or not accredited_module.check_digit_ok(wrong):
        raise HTTPException(status_code=400, detail=f"{orcid!r} is not an ORCID iD (check digit)")
    right = people_module.valid_orcid(body.to)
    if not right:
        raise HTTPException(status_code=400, detail=f"{body.to!r} is not an ORCID iD this node accepts")
    try:
        return _correct_person(wrong, right, by=caller)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


class ReconcileIn(BaseModel):
    #: the institutional node, as this node knows it (trust list and address)
    peer: str
    #: only these iDs; absent = every person not verified here
    people: Optional[List[str]] = None


class ReconcileOut(BaseModel):
    peer: str
    #: the institutional node answered (with a signed answer this node believes)
    reached: bool = False
    #: why not, as a sentence — nothing changed here when it is set
    why: str = ""
    #: the iDs presented
    presented: List[str] = Field(default_factory=list)
    #: attested now: `verified_by` filled in, the mark gone
    attested: List[str] = Field(default_factory=list)
    #: corrected now, from the institutional node's decision
    corrected: List[CorrectOut] = Field(default_factory=list)
    #: still not verified, each with what is awaited
    waiting: List[Dict[str, str]] = Field(default_factory=list)
    #: la persona che viaggia (1 gen 2027, `app/travelling.py`): lingue e
    #: immagini scambiate nella stessa busta, e le immagini per ultime
    travel: Dict[str, Any] = Field(default_factory=dict)
    notes: List[str] = Field(default_factory=list)


@v1.post("/admin/people/reconcile", summary="Present the people not verified here to a trusted institutional node (operators)",
         response_model=ReconcileOut, tags=["node"])
def node_reconcile_people(body: ReconcileIn, request: Request) -> ReconcileOut:
    """At the first contact with the institutional node: every person this node
    could not verify is presented there, and the signed answer says, for each,
    attested (ORCID verified them there), corrected, or still waiting.

    Run it again and nothing doubles: an attested person is no longer presented,
    a correction already applied is not applied twice, and the institutional
    node keeps one record per iD."""
    caller = _require_operator(request)
    reg = people_module.registry()
    register = reg.all()
    trusted = people_module.trusted_node_names()
    only = ({accredited_module.normalize(o) for o in body.people}
            if body.people is not None else None)
    out = ReconcileOut(peer=body.peer)
    rows: List[Dict[str, Any]] = []
    skipped_test = 0
    for orcid, person in sorted(register.items()):
        if only is not None and orcid not in only:
            continue
        if people_module.verification(person, trusted=trusted) != "unverified":
            continue
        if person.test:
            skipped_test += 1
            continue
        row = {"orcid": orcid, "name": person.name,
               "declared_at": person.unverified_at, "declared_by": person.unverified_by,
               "added_at": person.added_at, "how": "by_hand"}
        # il codice emesso dal campo (29 dic 2026): chi l'ha emesso dichiarando
        # l'iD, e quando — arriva all'istituzionale come proposta
        coded = enrolment_module.issued_here(orcid)
        if coded:
            row.update({"how": "field_code", "declared_by": coded.get("issued_by"),
                        "declared_at": coded.get("issued_at")})
        rows.append(row)
    if skipped_test:
        out.notes.append(f"{skipped_test} test people not presented: an institutional node "
                         "accepts no test iD")
    if len(rows) > MAX_RECONCILE:
        out.notes.append(f"{len(rows)} people to present: the first {MAX_RECONCILE} now, "
                         "the rest at the next run")
        rows = rows[:MAX_RECONCILE]
    out.presented = [r["orcid"] for r in rows]
    answer, why = peers_module.Transport(body.peer, sender=node_name()).reconcile_people(
        rows, **_travel_fields(register))
    received = _utc_now()
    if why:
        out.why = why
        return out
    good, why, payload = transfer_module.opened_from(answer, transfer_module.ATTEST, body.peer)
    if not good:
        out.why = f"the answer was not taken: {why}"
        return out
    me = node_name() or "this-node"
    if str(payload.get("to") or "") != me:
        out.why = (f"the answer is addressed to «{payload.get('to')}», not to this node "
                   f"(«{me}»): not taken")
        return out
    out.reached = True
    # the attestation is recorded under the name THIS node trusts the peer by
    # (which is what makes it count: `verification` reads the trust list)
    sender = body.peer
    asked = set(out.presented)
    for row in payload.get("people") or []:
        orcid = accredited_module.normalize(row.get("orcid"))
        if not orcid or orcid not in asked:
            continue            # an answer attests only who was asked about
        to = accredited_module.normalize(row.get("corrected_to"))
        if to:
            if not people_module.valid_orcid(to):
                out.notes.append(f"{orcid}: the correction to {to!r} is not an iD this node accepts")
                continue
            try:
                done = _correct_person(orcid, to, by=f"node:{sender}",
                                       decided_at=f"{sender} {row.get('corrected_at') or ''} "
                                                  f"{row.get('corrected_by') or ''}".strip())
            except ValueError as exc:
                out.notes.append(f"{orcid}: {exc}")
                continue
            out.corrected.append(done)
            if row.get("verified"):
                right = reg.get(to)
                if right is not None and people_module.verification(right, trusted=trusted) == "unverified":
                    right.verified_by, right.verified_at = sender, people_module._now()
                    reg.put(right)
                    people_module.log_event("person.attested", by=f"node:{sender}", orcid=to,
                                            via="reconcile", operator=caller)
            continue
        if row.get("verified"):
            person = reg.get(orcid)
            if person is None:
                continue
            person.verified_by = sender
            person.verified_at = people_module._now()
            reg.put(person)
            people_module.log_event("person.attested", by=f"node:{sender}", orcid=orcid,
                                    via="reconcile", operator=caller,
                                    verified_there=row.get("verified_at"))
            out.attested.append(orcid)
            continue
        out.waiting.append({"orcid": orcid, "why": str(row.get("why") or "")})
    if out.presented or out.attested or out.corrected:
        people_module.log_event("people.reconcile", by=caller, peer=body.peer,
                                presented=len(out.presented), attested=len(out.attested),
                                corrected=len(out.corrected), waiting=len(out.waiting))
    out.travel = _travel_after(payload, body.peer, received=received, pictures=True)
    return out


# ── la persona che viaggia (1 gen 2027, MICRO-angolo-5, `app/travelling.py`) ──
#
# Lingua e immagine viaggiano nella busta della riconciliazione: il campo manda
# le sue righe (`travel`) e gli iD che ha (`travel_ids`), l'istituzionale prende
# quelle che vincono e risponde con le sue per gli stessi iD, e dice quali
# immagini aspetta (`want`). Poi, per ultime, le immagini una per richiesta
# (`POST /v1/sync/people/picture`). Il campo chiama: a ogni riconciliazione, a
# ogni giro di sincronizzazione (automatico e del gemellaggio) e a mano
# (`POST /v1/admin/people/travel`).

#: l'ultimo viaggio delle persone con ciascun pari, per chi guarda
_TRAVEL_LAST: Dict[str, Dict[str, Any]] = {}

#: la frase di un pari che non conosce ancora la persona che viaggia
OLD_TRAVEL = ("«{peer}» does not carry the travelling person yet (it is older than 1 Jan 2027): "
              "languages and pictures stay where they are, the rest of the round is done")


def _utc_now():
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone.utc)


def _travel_fields(register: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from . import travelling as travelling_module
    register = register if register is not None else people_module.registry().all()
    alive = [p for _, p in sorted(register.items()) if not p.corrected_to]
    return {"travel": travelling_module.rows_of(alive, node_name() or None),
            "travel_ids": [p.orcid for p in alive][:travelling_module.MAX_ROWS]}


def _travel_after(payload: Dict[str, Any], peer: str, *, received: Any,
                  pictures: bool) -> Dict[str, Any]:
    """Le righe che il pari ha risposto, riportate all'orologio di qui, poi le
    immagini (se `pictures`). → il resoconto, anche in `_TRAVEL_LAST`."""
    from . import travelling as travelling_module
    report: Dict[str, Any] = {"peer": peer, "at": travelling_module.now()}
    if "travel" not in payload:
        report.update(reached=True, old_peer=True, why=OLD_TRAVEL.format(peer=peer))
        _TRAVEL_LAST[peer] = report
        return report
    skew = travelling_module.skew_of(payload.get("made_at"), received)
    done = travelling_module.take_rows(payload.get("travel") or [], sender=peer, skew=skew,
                                       names=True)
    report.update(reached=True, skew_seconds=skew, arrived=travelling_module.summary(done),
                  sent_there=dict(payload.get("travel_done") or {}), notes=done["notes"])
    if done["names"]:
        report["notes"].append(
            f"{len(done['names'])} names from ORCID arrived from «{peer}» as proposals: the "
            "names in use do not change until the manager accepts them in People")
    if done["unknown_clock"]:
        report["notes"].append(
            f"{len(done['unknown_clock'])} changes written before «{peer}» restarted: their hour "
            "is not known, and they are dated at their arrival here")
    if pictures:
        report["pictures"] = _pictures_lane(peer, list(payload.get("want") or []))
    else:
        report["pictures"] = {"given": [], "taken": [],
                              "why": "outside the window only the short lines travel: the "
                                     "pictures wait for the next full round"}
    _TRAVEL_LAST[peer] = report
    return report


def _pictures_lane(peer: str, want: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per ultime, una per richiesta: le immagini che il pari aspetta da qui,
    poi quelle che qui si aspettano da lui. Alla prima che non passa si ferma:
    il resto è già arrivato, e le immagini aspettano il giro dopo."""
    import base64 as _b64

    from . import my_account as my_account_module
    from . import travelling as travelling_module
    transport = peers_module.Transport(peer, sender=node_name())
    reg = people_module.registry()
    out: Dict[str, Any] = {"given": [], "taken": [], "why": ""}

    def stop(why: str) -> Dict[str, Any]:
        old = " answered 404" in why or " answered 405" in why
        out["why"] = (f"«{peer}» does not take the pictures of the travelling person yet (it is "
                      "older than 1 Jan 2027): the pictures stay where they are") if old else why
        return out

    for w in want[:travelling_module.MAX_ROWS]:
        orcid = people_module.normalize((w or {}).get("orcid"))
        sha = str((w or {}).get("sha") or "")
        person = reg.get(orcid) if orcid else None
        jpeg = my_account_module.PICTURES.get(orcid) if person else None
        if not (person and jpeg and person.picture_sha == sha
                and my_account_module.fingerprint(jpeg) == sha):
            continue
        told, why = transport.person_picture(orcid, sha, _b64.b64encode(jpeg).decode())
        if why:
            return stop(why)
        if told.get("taken"):
            out["given"].append(orcid)
    for w in travelling_module.waiting(reg.all().values()):
        told, why = transport.person_picture(w["orcid"], w["sha"])
        if why:
            return stop(why)
        person = reg.get(w["orcid"])
        jpeg = travelling_module.decode(told.get("jpeg")) if told.get("jpeg") else None
        if person is not None and jpeg is not None and travelling_module.take_bytes(
                person, w["sha"], jpeg, by=f"node:{peer}"):
            out["taken"].append(w["orcid"])
        elif person is not None and told.get("gone"):
            # il pari non ha più quell'immagine: qui resta quella di prima, e la
            # prossima riga del pari dirà che cosa vale adesso
            person.picture_wait_sha = person.picture_wait_at = person.picture_wait_from = None
            reg.put(person)
    return out


def _travel_round(peer: str, *, pictures: bool = True) -> Dict[str, Any]:
    """Il viaggio delle persone da solo: la busta della riconciliazione senza
    nessuno da presentare, con le righe della persona che viaggia."""
    answer, why = peers_module.Transport(peer, sender=node_name()).reconcile_people(
        [], **_travel_fields())
    received = _utc_now()
    if why:
        report: Dict[str, Any] = {"peer": peer, "reached": False, "why": why}
        _TRAVEL_LAST[peer] = report
        return report
    good, why, payload = transfer_module.opened_from(answer, transfer_module.ATTEST, peer)
    me = node_name() or "this-node"
    if good and str(payload.get("to") or "") != me:
        good, why = False, f"the answer is addressed to «{payload.get('to')}», not to this node"
    if not good:
        report = {"peer": peer, "reached": False, "why": f"the answer was not taken: {why}"}
        _TRAVEL_LAST[peer] = report
        return report
    return _travel_after(payload, peer, received=received, pictures=pictures)


class TravelIn(BaseModel):
    #: the institutional node, as this node knows it (trust list and address)
    peer: str


@v1.post("/admin/people/travel", summary="Exchange the travelling people's languages and pictures with a trusted node now (operators)",
         tags=["node"])
def node_people_travel(body: TravelIn, request: Request) -> Dict[str, Any]:
    """What every synchronisation round does at its end, now and by hand: this
    node's people's languages and pictures go to the peer, the peer's come
    back; whoever changed last by the person wins; pictures last, one per
    request. Nothing of a password, a token or an e-mail travels."""
    _require_operator(request)
    return _travel_round(body.peer)


@v1.get("/admin/people/travel", summary="The last exchange of the travelling people with each peer (operators)",
        tags=["node"])
def node_people_travel_last(request: Request) -> Dict[str, Any]:
    _require_operator(request)
    return {"peers": dict(_TRAVEL_LAST)}


# ── il nome che viaggia come proposta (1 gen 2027, E.D. 18:11, `app/travelling.py` §5) ──


class NameProposalIn(BaseModel):
    #: `accept` — il nome proposto diventa quello in uso · `leave` — il nome
    #: resta, e la stessa proposta non torna
    decision: str
    #: il nome proposto, come il gestore l'ha letto: deve essere quello in
    #: attesa. Obbligatorio per accettare; per lasciare, se c'è, controllato
    name: Optional[str] = None
    #: le parole nuove stanno nel nome di un'altra persona del nodo (`same_name`)
    #: e il gestore lo sa: senza, l'accettazione risponde 409 `same_name`
    same_name: bool = False


def _proposal_refused(status: int, reason: str, it: str, en: str, **extra: Any) -> JSONResponse:
    return JSONResponse(status_code=status,
                        content={"reason": reason, "it": it, "en": en, "detail": en, **extra})


@v1.post("/admin/people/{orcid}/name-proposal",
         summary="Accept or leave the name ORCID gives this person on another node (operators)",
         tags=["node"],
         responses={404: {"description": "`reason`: no_proposal"},
                    409: {"description": "`reason`: name_not_as_proposed · same_name"}})
def node_name_proposal(orcid: str, request: Request, body: NameProposalIn = Body(...)):
    """The name ORCID gives this person on another node arrives as a PROPOSAL
    (in the answer of the reconciliation and of every round, or in a package):
    the name in use does not change until this gesture. On a field node the
    name is the key of the log-in by name, so `GET /v1/admin/people` shows the
    proposal with the words that will open the door and the ones that stop
    (`name_proposal.door`), and the people of the node whose name holds the new
    words (`name_proposal.same_name`).

    `{"decision": "accept", "name": "<the proposed name, as read>"}` — the name
    sent back must be the one waiting (409 `name_not_as_proposed`); with a
    namesake, accepting needs `"same_name": true` (409 `same_name` otherwise).
    Accepted, the name is ORCID's (`name_from: orcid`): it is corrected on
    orcid.org. Open sessions stay open. `{"decision": "leave"}` — the name
    stays, and the node remembers the name left: the same proposal does not come
    back at any round, only a different name does."""
    caller = _require_operator(request)
    from . import travelling as travelling_module
    key = accredited_module.normalize(orcid) or ""
    reg = people_module.registry()
    person = reg.get(key)
    if body.decision not in ("accept", "leave"):
        raise HTTPException(status_code=422, detail="decision is accept or leave")
    if person is None or not person.name_proposal:
        return _proposal_refused(
            404, "no_proposal",
            "Per questa persona non c'è un nome proposto in attesa.",
            "There is no proposed name waiting for this person.")
    proposed = person.name_proposal
    if (body.decision == "accept" or body.name is not None) and \
            not travelling_module.same(body.name, proposed):
        return _proposal_refused(
            409, "name_not_as_proposed",
            f"Il nome proposto è «{proposed}»: rileggilo e rimandalo così com'è.",
            f"The proposed name is «{proposed}»: read it again and send it back as it is.",
            proposed=proposed)
    if body.decision == "leave":
        done = travelling_module.leave(person, by=caller)
        reg.put(person)
        return {"orcid": key, "decision": "leave", "name": person.name, "left": done["left"],
                "it": (f"Il nome resta «{person.name}». La proposta «{done['left']}» non torna, "
                       "a meno che il nome di ORCID non cambi ancora."),
                "en": (f"The name stays «{person.name}». The proposal «{done['left']}» does not "
                       "come back, unless the name from ORCID changes again.")}
    view = travelling_module.proposal_view(person)
    same_name = view.get("same_name") if view else None
    if same_name and not body.same_name:
        return _proposal_refused(409, "same_name", same_name["it"], same_name["en"],
                                 people=same_name["people"], door=view["door"])
    now_door = travelling_module.door(person.name, proposed, done=True)
    done = travelling_module.accept(person, by=caller)
    reg.put(person)
    notes: List[str] = []
    kc = keycloak_admin.admin()
    if kc.configured():
        try:
            kc.ensure_user(key, person.name, test=person.test)
        except keycloak_admin.KeycloakError as exc:
            notes.append(f"Keycloak: {exc}")
    return {"orcid": key, "decision": "accept", "name": person.name, "before": done["before"],
            "name_from": person.name_from, "door": view["door"],
            "same_name": same_name,
            "it": now_door["it"] + " Chi è già dentro resta dentro: le sessioni aperte non cambiano.",
            "en": now_door["en"] + " Whoever is already in stays in: open sessions do not change.",
            "notes": notes}


@v1_public.post("/sync/people", summary="A trusted field node presents the people it could not verify",
                tags=["node"], responses={403: {"description": "not signed by a node on the trust list"}})
def sync_people(body: Dict[str, Any]) -> Dict[str, Any]:
    """The institutional side of the reconciliation (E.D., 26 Dec 2026).

    For each iD presented: **attested** when ORCID verified it HERE (an ORCID
    sign-in this node saw, or the account linked to ORCID); **corrected** when
    a manager here corrected it; otherwise **waiting**, and the iD is kept in
    this node's register as presented by that field — one record per iD, so a
    second reconciliation adds nothing. Only this node's own ORCID verification
    is attested: an attestation is not passed on from a third node.

    The answer is a signed envelope (`em-people-attest`), addressed to the
    field that asked: an attestation is believed only from a trusted node."""
    good, why, payload = transfer_module.opened(body, transfer_module.RECONCILE)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    sender = str(payload.get("from") or "")
    rows = list(payload.get("people") or [])
    if len(rows) > MAX_RECONCILE:
        raise HTTPException(status_code=413, detail=(
            f"{len(rows)} people in one reconciliation: at most {MAX_RECONCILE}"))
    me = node_name() or "this-node"
    reg = people_module.registry()
    kc = keycloak_admin.admin()
    out: List[Dict[str, Any]] = []
    for raw in rows:
        given = str((raw or {}).get("orcid") or "")
        orcid = people_module.valid_orcid(given)
        if not orcid:
            out.append({"orcid": given, "verified": False,
                        "why": "not an ORCID iD this node accepts (check digit, or a test iD)"})
            continue
        person = reg.get(orcid)
        if person is not None and person.corrected_to:
            target = reg.get(person.corrected_to)
            out.append({"orcid": orcid, "corrected_to": person.corrected_to,
                        "corrected_at": person.corrected_at, "corrected_by": person.corrected_by,
                        "verified": people_module.verification(target) == "orcid"})
            continue
        linked = False
        if (person is None or not person.orcid_verified_at) and kc.configured():
            try:
                linked = bool(kc.facts(orcid).get("orcid_linked"))
            except keycloak_admin.KeycloakError:
                linked = False
        if person is not None and linked and not person.orcid_verified_at:
            person.orcid_verified_at = people_module._now()
            reg.put(person)
        if (person is not None and person.orcid_verified_at) or linked:
            out.append({"orcid": orcid, "verified": True,
                        "verified_at": person.orcid_verified_at if person else None})
            continue
        how = str(raw.get("how") or "")
        how = how if how in ("field_code", "by_hand") else None
        declared = {"presented_how": how,
                    "presented_declared_by": people_module.normalize(raw.get("declared_by")),
                    "presented_declared_at": str(raw.get("declared_at") or "") or None}
        if person is None:
            person = people_module.Person(orcid, str(raw.get("name") or ""), "user",
                                          presented_by=sender, presented_at=people_module._now(),
                                          **declared)
            reg.put(person)
            people_module.log_event("person.presented", by=f"node:{sender}", orcid=orcid,
                                    **({"how": how} if how else {}))
        elif not person.presented_by:
            person.presented_by, person.presented_at = sender, people_module._now()
            for k, v in declared.items():
                setattr(person, k, v)
            reg.put(person)
            people_module.log_event("person.presented", by=f"node:{sender}", orcid=orcid,
                                    **({"how": how} if how else {}))
        out.append({"orcid": orcid, "verified": False, "why": (
            f"presented at «{me}», not verified there yet: the person logs in with ORCID at "
            f"«{me}» (its manager adds them in People if they have no account), or a manager "
            "there corrects the iD; the next reconciliation brings the answer down. "
            + field_entry_module.ACCESS_EN)})
    if "travel" not in payload and "travel_ids" not in payload:
        return transfer_module.sealed(transfer_module.ATTEST, me, to=sender, people=out)
    # la persona che viaggia (1 gen 2027): le righe del campo, riportate al mio
    # orologio con la sua `made_at`; la risposta porta le mie per gli stessi iD
    from . import travelling as travelling_module
    theirs = [r for r in (payload.get("travel") or []) if isinstance(r, dict)]
    done = travelling_module.take_rows(theirs, sender=sender,
                                   skew=travelling_module.skew_of(payload.get("made_at")))
    ids = {people_module.normalize(o) for o in (payload.get("travel_ids") or [])}
    ids |= {people_module.normalize(r.get("orcid")) for r in theirs}
    here = [p for p in (reg.get(o) for o in sorted(i for i in ids if i)) if p is not None]
    offered = {people_module.normalize(r.get("orcid")): (r.get("picture") or {}).get("sha")
               for r in theirs}
    want = [{"orcid": p.orcid, "sha": p.picture_wait_sha} for p in here
            if p.picture_wait_sha and offered.get(p.orcid) == p.picture_wait_sha]
    return transfer_module.sealed(transfer_module.ATTEST, me, to=sender, people=out,
                                  travel=travelling_module.rows_of(here, me), want=want,
                                  travel_done=travelling_module.summary(done))


@v1_public.post("/sync/people/picture", summary="A trusted field node gives or takes the picture of a travelling person",
                tags=["node"], responses={403: {"description": "not signed by a node on the trust list"}})
def sync_person_picture(body: Dict[str, Any]) -> Dict[str, Any]:
    """One picture per request, after everything else (1 Jan 2027,
    `app/travelling.py`). With `jpeg` the field GIVES the bytes this node is
    waiting for (taken only if the fingerprint is the one announced and the bytes
    are a 256 px JPEG); without, it TAKES the picture this node has with that
    fingerprint — or hears `gone`. The answer is a signed envelope."""
    import base64 as _b64

    from . import my_account as my_account_module
    from . import travelling as travelling_module
    good, why, payload = transfer_module.opened(body, transfer_module.PICTURE)
    if not good:
        raise HTTPException(status_code=403, detail=why)
    _twinning_door(payload)
    sender = str(payload.get("from") or "")
    me = node_name() or "this-node"
    orcid = people_module.normalize(payload.get("orcid")) or ""
    sha = str(payload.get("sha") or "")
    reg = people_module.registry()
    person = reg.get(orcid) if orcid else None
    answer: Dict[str, Any] = {"orcid": payload.get("orcid"), "sha": payload.get("sha")}
    if person is None or person.corrected_to:
        return transfer_module.sealed(transfer_module.PICTURE_BACK, me, to=sender, gone=True,
                                      **answer)
    if "jpeg" in payload:
        jpeg = travelling_module.decode(payload.get("jpeg"))
        taken = bool(jpeg) and travelling_module.take_bytes(person, sha, jpeg,
                                                            by=f"node:{sender}")
        return transfer_module.sealed(transfer_module.PICTURE_BACK, me, to=sender,
                                      taken=taken, **answer)
    jpeg = my_account_module.PICTURES.get(orcid) if person.picture_sha == sha else None
    if jpeg is None or my_account_module.fingerprint(jpeg) != sha:
        return transfer_module.sealed(transfer_module.PICTURE_BACK, me, to=sender, gone=True,
                                      **answer)
    return transfer_module.sealed(transfer_module.PICTURE_BACK, me, to=sender,
                                  jpeg=_b64.b64encode(jpeg).decode(), **answer)


# ── the one exception: a room nobody can manage any more ─────────────────────

class OwnerIn(BaseModel):
    orcid: str


def _on_node(orcid: Optional[str], register: Dict[str, Any], listed: frozenset) -> bool:
    #: an entry an ORCID sign-in created is not «on the node»: it keeps a name,
    #: not a standing (people.known_by_a_person)
    return bool(orcid) and (people_module.known_by_a_person(register.get(orcid))
                            or orcid in listed or orcid in set(ops.operators()))


@v1.put("/admin/rooms/{room_id}/owner", summary="Give a room nobody can manage a new owner (operators)",
        response_model=Members, tags=["node"])
def node_rescue_room(room_id: str, body: OwnerIn, request: Request) -> Members:
    """Inside a room the super-administrator counts for the role they hold there
    (E.D., 30 October 2026). One exception: a room left with nobody who can
    manage it — no owner on the node any more, and no administrator who is —
    can be handed to a new owner here. The act is written to the node's log."""
    caller = _require_operator(request)
    new_owner = people_module.valid_orcid(body.orcid)
    if not new_owner:
        raise HTTPException(status_code=400, detail=f"{body.orcid!r} is not an ORCID iD")
    acl = load_acl(room_id)
    register = people_module.registry().all()
    listed = _listed_ids()
    managers = [o for o, r in acl.members.items() if r == Role.ADMIN and _on_node(o, register, listed)]
    if _on_node(acl.owner, register, listed) or managers:
        who = acl.owner if _on_node(acl.owner, register, listed) else managers[0]
        raise HTTPException(status_code=409, detail=(
            f"this room still has somebody who can manage it ({who}): they hand it over "
            "from the room. The node steps in only when nobody can."))
    previous = acl.owner
    acl.owner = new_owner
    acl.members.pop(new_owner, None)
    save_acl(room_id, acl)
    people_module.log_event("room.rescue", by=caller, room=room_id, previous=previous, owner=new_owner)
    return _members_view(room_id, acl, Role.OWNER)


@v1.get("/admin/log", summary="What the console did, and who did it (operators)", tags=["node"])
def node_log(request: Request, limit: int = 100) -> List[Dict[str, Any]]:
    """The node's log, newest last: people added, changed and taken off,
    passwords set (never the password), rooms rescued."""
    _require_operator(request)
    return people_module.read_log(max(1, min(limit, 1000)))


@v1.get("/admin/rooms", summary="Every room on this node (operators)", response_model=List[RoomOut], tags=["node"])
async def node_rooms(request: Request) -> List[RoomOut]:
    """EVERY room on this node — declared or not, empty or not, archived or not.

    The difference from `GET /v1/rooms` is only reach: an owner sees the rooms
    they have a grant in, an operator sees the node. Same shape, so a console and
    a room panel render the same object.

    **`your_role` is the operator's OWN role in each room** (1 Jan 2027), the one
    `GET /v1/rooms` would give them — or null. Until then it said `owner` for
    every room: on the Pi of the tests the console showed «your role: owner» and
    an «Add» button to an operator who was not even a member, and the button
    answered «managing members needs admin or owner». Seeing a room is the
    node's reach; working in it is the room's grant (E.D., 30 Oct 2026). In dev
    mode it is still `owner`, because there `authorize` says so too.

    Snapshot-only rooms (never declared, from before the register) are included
    with `implicit: true`: they are exactly what an operator needs to see, since
    they are the ones nobody has titled or claimed.
    """
    _require_operator(request)
    orcid, dev_mode = _caller_identity(request)
    expander = groups().expander()
    registry = rooms()
    ids = set(registry.rooms_store.ids())
    # `snapshot_store()`, never the imported name: binding it at import is the
    # footgun this module documents twice (see `rooms()` and `snapshot_store()`),
    # and I walked into it — a test that replaced the store saw an admin listing
    # that had never heard of its rooms.
    snapshots = getattr(snapshot_store(), "rooms", None)
    if callable(snapshots):
        ids |= set(snapshots())
    ids |= set(registry.rooms())          # …and whatever is live right now
    def _role_here(room_id: str) -> Optional[Role]:
        if dev_mode:
            return Role.OWNER
        return load_acl(room_id).role_for(orcid, groups_of=expander) if orcid else None

    return [_describe_room(registry.descriptor(room_id), role=_role_here(room_id),
                           with_members=True) for room_id in sorted(ids)]


@v1.get("/admin/storage", summary="What the node holds, and what does not line up (operators)", response_model=StorageOut, tags=["node"])
async def node_storage(request: Request) -> StorageOut:
    """What the node is holding, and what does not line up.

    Four questions an operator actually has, and none of them is answerable from
    inside one room:
    * which rooms exist and which of their containers are missing;
    * how many assets each room points at, and how many of those the store has;
    * which stored digests **no** room mentions — the orphans;
    * which archived room **cannot come back**, because a live room took its graph
      while it slept. That one is a refusal waiting to happen, and an operator
      should meet it here rather than in somebody else's 409.

    The object store is behind StratiGraph Server here as everywhere else: this reads the store
    through the same interface the asset route uses, and hands back numbers. No
    presigned URL, no bucket listing to a browser.
    """
    _require_operator(request)
    registry = rooms()
    ids = _room_ids()

    seen: set = set()
    out_rooms: List[StorageRoom] = []
    for room_id in sorted(ids):
        descriptor = registry.descriptor(room_id)
        document = snapshot_store().get(descriptor.primary_ref)
        digests = _digests_in(document)
        seen |= digests
        heads = {d: ASSET_STORE.head(d) for d in sorted(digests)}
        missing = [d for d, h in heads.items() if h is None]
        out_rooms.append(StorageRoom(
            room_id=room_id, assets=len(digests),
            bytes=sum(int((h or {}).get("size") or 0) for h in heads.values()),
            present=len(digests) - len(missing), missing=missing,
            declared=not descriptor.implicit,
            archived_at=descriptor.archived_at,
            missing_refs=registry.missing_refs(descriptor)))

    # ── THE KNOT AN OPERATOR SHOULD SEE BEFORE IT BITES ──────────────────────
    #
    # An archived room still naming a graph that a LIVE room has taken cannot come
    # back: `RoomRegistry.archive` refuses it with a 409. That refusal is correct
    # and it arrives at the worst possible moment — when somebody is trying to
    # start a season again. So the report says it first.
    #
    # ASKED THROUGH `room_already_on`, the same derivation that does the refusing,
    # so the report and the rule cannot disagree about what a collision is. A
    # second implementation here would be a report that is right until one of the
    # two is edited.
    blocked = []
    for room_id in sorted(ids):
        descriptor = registry.descriptor(room_id)
        if not descriptor.archived_at:
            continue
        taken = registry.room_already_on(descriptor.primary_ref,
                                         except_room=room_id)
        if taken:
            blocked.append(BlockedReturn(room_id=room_id,
                                         graph=descriptor.primary_ref,
                                         taken_by=taken))

    return StorageOut(
        asset_store=asset_describe(ASSET_STORE),
        snapshot_store=snapshot_describe(snapshot_store()),
        room_store=room_describe(registry.rooms_store),
        orphan_assets=sorted(_stored_digests() - seen),
        blocked_returns=blocked,
        rooms=out_rooms,
        bucket_privacy=getattr(ASSET_STORE, "privacy", None))


# ── THE BUCKET, FILE BY FILE (E.D., 30 October 2026) ─────────────────────────
#
# The console's «Memoria e bucket» shows the files, not only the rooms: how big,
# which rooms cite them, where they came in and by whom, and whether nobody
# cites them any more. Asked on demand, never on a page load: on S3 it is one
# bucket LISTING (sizes included, no HEAD per object), capped.

class AssetRow(BaseModel):
    ref: str
    size: Optional[int] = None
    #: rooms whose graph cites the file
    rooms: List[str] = Field(default_factory=list)
    #: the room the bytes came in through (`asset_homes`)
    home: Optional[str] = None
    uploaded_by: List[str] = Field(default_factory=list)
    #: `in_use` · `orphan` (stored, cited by no room) · `missing` (cited, not stored)
    #: · `in_transit` (cited, not stored, announced on its way by the node that
    #: holds it — policy 4) · `trash`
    state: str = "in_use"


class AssetsOut(BaseModel):
    assets: List[AssetRow] = Field(default_factory=list)
    #: how many matched before `limit`
    matched: int = 0
    bytes: int = 0
    #: the listing stopped at the cap: some stored files are not in this answer
    truncated: bool = False
    listed_from: str = ""


def _asset_sizes() -> tuple:
    """`({ref: size}, truncated, how)` for what the store holds, or `(None, False,
    why)` when it cannot enumerate."""
    cap = int(os.environ.get("EM_ASSET_LIST_CAP") or 50000)
    client = getattr(ASSET_STORE, "_client", None)
    bucket = getattr(ASSET_STORE, "bucket", None)
    if client is not None and bucket:
        from . import s3client
        out: Dict[str, int] = {}
        truncated = False
        for item in s3client.iter_objects(client, bucket):
            key = str(item.get("key") or "")
            if len(key) == 64:
                out[f"sha256:{key}"] = int(item.get("size") or 0)
            if len(out) >= cap:
                truncated = True
                break
        return out, truncated, f"bucket listing ({bucket})"
    lister = getattr(ASSET_STORE, "refs", None)
    if callable(lister):
        out = {}
        for ref in lister():
            head = ASSET_STORE.head(str(ref)) or {}
            out[str(ref)] = int(head.get("size") or 0)
        return out, False, "store listing"
    return None, False, "this store cannot list its files"


@v1.get("/admin/assets", summary="The files the node holds, one by one (operators)",
        response_model=AssetsOut, tags=["node"])
def node_assets(request: Request, state: Optional[str] = None, room: Optional[str] = None,
                by: Optional[str] = None, limit: int = 500) -> AssetsOut:
    """Every file: size, the rooms that cite it, its home and who brought it in.
    Filters: `state` (in_use · orphan · trash · missing), `room`, `by` (an uploader's iD).
    Sorted by size, largest first."""
    from . import asset_homes
    _require_operator(request)
    registry = rooms()
    cited: Dict[str, List[str]] = {}
    for room_id in sorted(_room_ids()):
        descriptor = registry.descriptor(room_id)
        for ref in _digests_in(snapshot_store().get(descriptor.primary_ref)):
            cited.setdefault(ref, []).append(room_id)
    sizes, truncated, how = _asset_sizes()
    homes_store = asset_homes.ASSET_HOMES
    try:
        recorded = {f"sha256:{d}" if ":" not in d else d for d in homes_store.digests()}
    except Exception:  # noqa: BLE001 — a record that will not read adds nothing
        recorded = set()
    every = set(cited) | set(sizes or {}) | recorded
    try:
        in_trash = {f"sha256:{k}" for k in homes_store.trashed()}
    except Exception:  # noqa: BLE001
        in_trash = set()
    rows: List[AssetRow] = []
    for ref in every:
        size = (sizes or {}).get(ref)
        if sizes is None and ref in cited:
            head = ASSET_STORE.head(ref)
            size = int(head["size"]) if head else None
        stored = (ref in sizes) if sizes is not None else (size is not None)
        if ref in cited and not stored and not truncated:
            # policy 4: announced in transit by the node that holds the bytes —
            # absent here, not missing
            row_state = "in_transit" if _in_transit_here(ref, None, held=False) else "missing"
        elif ref not in cited and ref in in_trash and stored:
            row_state = "trash"           # nel cestino: si riprende o si toglie da lì
        elif ref not in cited:
            row_state = "orphan" if stored or sizes is None else "missing"
        else:
            row_state = "in_use"
        try:
            homes = homes_store.homes(ref)
            home = homes_store.home(ref)
        except Exception:  # noqa: BLE001
            homes, home = {}, None
        uploaders = sorted({w for who in homes.values() for w in who})
        rows.append(AssetRow(ref=ref, size=size, rooms=sorted(cited.get(ref, [])),
                             home=home, uploaded_by=uploaders, state=row_state))
    if state:
        rows = [r for r in rows if r.state == state]
    if room:
        rows = [r for r in rows if room in r.rooms or r.home == room]
    if by:
        who = accredited_module.normalize(by)
        rows = [r for r in rows if who in r.uploaded_by]
    rows.sort(key=lambda r: (-(r.size or 0), r.ref))
    return AssetsOut(assets=rows[:max(1, min(limit, 5000))], matched=len(rows),
                     bytes=sum(r.size or 0 for r in rows), truncated=truncated, listed_from=how)


class AssetForgotten(BaseModel):
    """What the node did with those bytes, and what it knew when it did it."""

    ref: str
    #: True = they were there and are gone. False = there was nothing to remove,
    #: which is not an error and is a different report.
    removed: bool
    #: what the node checked before touching anything — kept in the answer so
    #: the operator's record says «nobody was using it» and not only «done»
    rooms: List[str] = Field(default_factory=list)
    corpus: bool = False
    #: True: i byte sono nel cestino, non tolti — si riprendono con
    #: `POST /v1/admin/assets/{ref}/restore` fino a `purge_after`
    in_trash: bool = False
    purge_after: Optional[str] = None


@v1.delete("/admin/assets/{ref}", summary="Put an asset in the trash — or, from the trash, remove it from the node (operators)", response_model=AssetForgotten, tags=["node"])
async def forget_asset(ref: str, request: Request,
                       for_good: bool = Query(default=False, description=(
                           "remove for good bytes already in the trash")),
                       bulk: bool = Query(default=False, description=(
                           "the explicit confirmation an operation in bulk "
                           "needs (over 5 GB in an hour)"))) -> AssetForgotten:
    """**Forget these bytes** — the fourth verb, and the only one that removes.

    ════════════════════════════════════════════════════════════════════════════
    ## THE ASYMMETRY THIS CLOSES

    Until 8 October 2026 this node could put an asset, serve it, and describe
    it. Taking one out meant going into the object store by hand, which is the one place
    where it should not be done — and the cost was not tidiness: it was having
    to tell somebody whose photograph should never have been uploaded that the
    node cannot forget.

    ## WHAT IT REFUSES, AND WHY THAT IS THE POINT

    An asset is addressed by its CONTENT: the same digest can be referenced by
    several rooms and by the resident corpus. Removing it because ONE record no
    longer wants it would take it from everybody else, silently — the worst
    thing this verb could do. So it asks `_who_mentions` first and **refuses
    with the list**, which is also the remedy: detach it there, then ask again.

    Detaching is a different act and it is not here. It is a change to a graph —
    reversible, and it does not touch the bytes — and the graph is written
    through the socket, by the people working in that room. A node that could
    reach into a room's document to make its own cleanup possible would be
    deciding for them.

    ## AND WHAT IT IS NOT

    **Not a sweep.** One digest, named by a person, one call. There is no timer
    and no automatic collection: counting orphans is the node's business,
    removing them is somebody's — the same reason `api.compact` is only ever
    asked (`gc=asked`).

    **Not a room deletion.** `POST /rooms/{id}/archive` still says «Not a
    deletion, and there is no deletion», and that stands.

    **Nothing store-specific.** It calls `AssetStore.delete`, which three
    implementations answer and a fourth will.
    """
    operator = _require_operator(request)
    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {ref!r} "
                                   f"(expected 'sha256:<hex>')")
    who = _who_mentions(ref)
    if _is_named(who):
        where = ", ".join(who["rooms"]) or "—"
        raise HTTPException(
            status_code=409,
            detail=(f"these bytes are still referenced and will not be removed. "
                    f"Rooms: {where}"
                    + (". And the resident corpus documents them"
                       if who["corpus"] else "")
                    + _protected_clause(who)
                    + ". An asset is addressed by its content, so removing it "
                      "here would take it from every record that points at it. "
                      "Detach it where it is used — that is a change to a graph, "
                      "reversible, and it does not touch the bytes — and ask "
                      "again."))
    # ── IL CESTINO (E.D., 31 ott 2026): il primo gesto mette da parte, il
    # secondo (`for_good`) toglie; il nodo vuota da sé dopo TRASH_DAYS giorni
    from . import asset_homes as _homes_module
    from .rooms import now_iso as _now_iso
    homes = _homes_module.ASSET_HOMES
    meta = ASSET_STORE.head(ref)
    size = int((meta or {}).get("size") or 0)
    who_key = operator or "dev"
    in_trash = homes.in_trash(ref)
    if not for_good:
        if in_trash:
            return AssetForgotten(ref=ref, removed=False, in_trash=True,
                                  purge_after=trash_module.purge_after(
                                      in_trash.get("trashed_at")))
        if meta is None:
            return AssetForgotten(ref=ref, removed=False)
        over = trash_module.BULK.over(who_key, size=size)
        if over and not bulk:
            raise HTTPException(status_code=409, detail=over)
        at = _now_iso()
        homes.trash(ref, {"trashed_at": at, "trashed_by": operator,
                          "media_type": str(meta.get("media_type") or ""),
                          "size": size})
        trash_module.BULK.count(who_key, size=size)
        return AssetForgotten(ref=ref, removed=False, in_trash=True,
                              purge_after=trash_module.purge_after(at))
    if in_trash is None and meta is not None:
        raise HTTPException(
            status_code=409,
            detail=("these bytes are not in the trash. Removing them for good is "
                    "the second of two gestures: put them in the trash first "
                    "(the same call without for_good)."))
    over = trash_module.BULK.over(who_key, size=size)
    if over and not bulk:
        raise HTTPException(status_code=409, detail=over)
    trash_module.BULK.count(who_key, size=size)
    done = ASSET_STORE.delete(ref)
    # …and its record goes with the bytes: the home, who uploaded it, and the
    # orphan mark — so a deleted orphan leaves `GET /v1/admin/assets/orphans`
    # (16 Oct 2026), and the same bytes uploaded again one day start afresh.
    from . import asset_homes
    try:
        asset_homes.ASSET_HOMES.forget(ref)
    except Exception:  # noqa: BLE001 — the bytes are gone; the record is a note
        pass
    return AssetForgotten(ref=ref, removed=bool(done.get("removed")),
                          rooms=[], corpus=False)


@v1.post("/admin/assets/{ref}/restore", summary="Take an asset back from the trash (operators)", response_model=AssetForgotten, tags=["node"])
async def restore_asset(ref: str, request: Request) -> AssetForgotten:
    from . import asset_homes
    _require_operator(request)
    if not asset_homes.ASSET_HOMES.untrash(ref):
        raise HTTPException(status_code=404,
                            detail=f"no asset {ref!r} in the trash here")
    return AssetForgotten(ref=ref, removed=False, in_trash=False)


class OrphanAsset(BaseModel):
    """An asset no room holds any more — kept in the store, waiting for a
    person to delete it (`DELETE /v1/admin/assets/{ref}`) or for a room to
    take it again (the same bytes uploaded: not stored twice, relinked)."""

    ref: str
    sha256: str
    media_type: str = ""
    size: int = 0
    #: when the LAST room holding it was deleted
    orphaned_at: str
    #: …and which room that was
    origin_room: str
    #: who deleted that room (None in dev mode)
    deleted_by: Optional[str] = None


@v1.get("/admin/assets/orphans", summary="Assets a room's deletion left with no room (operators)", response_model=List[OrphanAsset], tags=["node"])
async def list_orphan_assets(
        request: Request,
        kind: Optional[str] = Query(
            default=None, alias="type",
            description="media type, exact (`model/gltf-binary`) or its family "
                        "(`model`, `image`)"),
        since: Optional[str] = Query(
            default=None, description="orphaned at or after (ISO date or time)"),
        until: Optional[str] = Query(
            default=None, description="orphaned at or before (ISO date or "
                                      "time; a date includes its whole day)"),
) -> List[OrphanAsset]:
    """The assets the deletion of a room left with no room — newest first.

    Read from the orphan marks `DELETE /v1/rooms/{id}` writes, and CHECKED
    against today at every call: an asset a room's graph cites again, one
    uploaded into a room again, one the resident corpus documents, or one the
    store no longer holds is not listed. Bytes that were orphans before room
    deletion existed (stored, cited by nobody, no mark) are in
    `GET /v1/admin/storage` → `orphan_assets`, without a date or an origin."""
    from . import asset_homes

    _require_operator(request)
    marks = asset_homes.ASSET_HOMES.orphans()
    if not marks:
        return []
    cited = _cited_in_rooms()
    corpus = _corpus_digests()
    if corpus is None:
        raise HTTPException(
            status_code=503,
            detail="the resident corpus will not read, and an asset it might "
                   "document cannot be called an orphan: ask again later")
    known = rooms().containers()
    wanted = (kind or "").strip().lower().rstrip("/")
    out: List[OrphanAsset] = []
    in_trash = asset_homes.ASSET_HOMES.trashed()
    # MICRO-LF2 · a file a pinned version cites, or a revision of the last
    # 90 days, is not an orphan: it could not be deleted. Asked once.
    from . import pinned as _pinned
    asked = [f"sha256:{k}" for k in marks]
    try:
        protected = set(_pinned.pins().citing(asked))
        protected |= set(_pinned.history_citations(snapshot_store(), asked))
    except Exception:  # noqa: BLE001 — fail closed, as the corpus above
        raise HTTPException(
            status_code=503,
            detail="the pinned versions or the rooms' histories will not read, and "
                   "an asset they might protect cannot be called an orphan: ask "
                   "again later") from None
    for key, mark in marks.items():
        ref = f"sha256:{key}"
        if key in in_trash:               # nel cestino: sta nell'elenco del cestino
            continue
        if ref in cited or ref in corpus or ref in protected:
            continue
        if any(_room_is_there(r, known)
               for r in asset_homes.ASSET_HOMES.rooms_of(key)):
            continue
        meta = ASSET_STORE.head(ref)
        if meta is None:
            continue
        media = str(meta.get("media_type") or mark.get("media_type") or "")
        if wanted and not (media.lower() == wanted
                           or media.lower().startswith(wanted + "/")):
            continue
        when = str(mark.get("orphaned_at") or "")
        if since and when < since:
            continue
        if until and when[:len(until)] > until:
            continue
        out.append(OrphanAsset(
            ref=ref, sha256=key, media_type=media,
            size=int(meta.get("size") or mark.get("size") or 0),
            orphaned_at=when, origin_room=str(mark.get("origin_room") or ""),
            deleted_by=mark.get("deleted_by")))
    out.sort(key=lambda o: (o.orphaned_at, o.ref), reverse=True)
    return out


#: Extensions for the media types a room actually holds, in case the
#: interpreter's `mimetypes` table does not know them (it learned `.glb` late).
_EXTENSIONS = {"model/gltf-binary": ".glb", "model/gltf+json": ".gltf",
               "model/obj": ".obj", "model/stl": ".stl", "model/3mf": ".3mf",
               "image/jpeg": ".jpg", "image/png": ".png", "image/tiff": ".tif",
               "image/webp": ".webp", "application/json": ".json",
               "application/zip": ".zip", "application/pdf": ".pdf",
               "text/plain": ".txt", "application/octet-stream": ".bin"}

#: how much of an asset is read from the store per piece of the stream
_DOWNLOAD_PIECE = 1024 * 1024


def _download_name(ref: str, media_type: str) -> str:
    """`<hex>.<ext>` — or the name the asset's record carries, when it has one
    (`filename` in the orphan mark or the entry). Nothing writes one today: an
    upload sends bytes and a media type, and the name lives in the graph."""
    from . import asset_homes
    import mimetypes

    try:
        key = _digest_of(ref)
        mark = asset_homes.ASSET_HOMES.orphan(key) or {}
        recorded = str(mark.get("filename") or "").strip()
    except Exception:  # noqa: BLE001 — a record that will not read: no name
        recorded = ""
    safe = "".join(c for c in recorded if c not in '"\\/\r\n')
    if safe:
        return safe
    base = media_type.split(";", 1)[0].strip().lower()
    ext = _EXTENSIONS.get(base) or mimetypes.guess_extension(base) or ".bin"
    return f"{ref.split(':', 1)[1]}{ext}"


# GET and HEAD registered apart, each with its own operationId: one
# `api_route` for both gave FastAPI one id for two operations (it warned
# «Duplicate Operation ID», 18 Nov 2026), and a generated client trips on it.
@v1.api_route("/admin/assets/{ref}", summary="Download any asset, through no room (operators)", methods=["GET"], operation_id="download_asset_v1_admin_assets__ref__get", tags=["node"],
              responses={400: {"description": "not an asset reference"},
                         403: {"description": "not an operator"},
                         404: {"description": "the store does not hold it"}})
@v1.api_route("/admin/assets/{ref}", summary="Download any asset, through no room (operators)", methods=["HEAD"], operation_id="download_asset_v1_admin_assets__ref__head", tags=["node"],
              responses={400: {"description": "not an asset reference"},
                         403: {"description": "not an operator"},
                         404: {"description": "the store does not hold it"}})
async def download_asset(ref: str, request: Request) -> Response:
    """**Download** an asset as the node's operator — an orphan above all,
    which has no room left that could serve it (16 Oct 2026, «Scarica» in
    EMStudio's orphan list).

    Through no room: no room is read, opened or created, and no graph gate
    runs — the operator capability is the gate, as for the rest of
    `/v1/admin/assets`. Streamed from the store in pieces (`read_range`
    where the store can seek), with `Content-Type` the stored media type,
    `Content-Length`, `ETag` the reference and `Content-Disposition:
    attachment`. HEAD answers the same headers with no body."""
    from fastapi.responses import StreamingResponse

    _require_operator(request)
    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {ref!r} "
                                   f"(expected 'sha256:<hex>')")
    meta = ASSET_STORE.head(ref)
    if meta is None:
        raise HTTPException(status_code=404, detail=f"no asset {ref} in the store")
    media_type = str(meta.get("media_type") or "") or "application/octet-stream"
    size = int(meta.get("size") or 0)
    headers = {"ETag": f'"{ref}"', "Content-Length": str(size),
               "Content-Disposition":
                   f'attachment; filename="{_download_name(ref, media_type)}"',
               "Cache-Control": "no-store"}
    if request.method == "HEAD":
        return Response(content=b"", media_type=media_type, headers=headers)

    reader = getattr(ASSET_STORE, "read_range", None)

    def pieces():
        if reader is None:                  # a store that cannot seek
            data = ASSET_STORE.get(ref)
            if data:
                yield data
            return
        offset = 0
        while offset < size:
            part = reader(ref, offset, min(_DOWNLOAD_PIECE, size - offset))
            if not part:
                return
            offset += len(part)
            yield part

    return StreamingResponse(pieces(), media_type=media_type, headers=headers)


def _room_ids() -> set:
    """Every room this node knows about, from the three places that know.

    Extracted 2026-10-08 because a second caller arrived (`_who_mentions`), and
    two walks over «which rooms exist» would be two answers the day one of them
    forgets the snapshot store.

    `snapshot_store()`, never the imported name: binding it at import is the
    footgun this module documents twice (see `rooms()` and `snapshot_store()`),
    and I walked into it — a test that replaced the store saw an admin listing
    that had never heard of its rooms.
    """
    registry = rooms()
    ids = set(registry.rooms_store.ids())
    snapshots = getattr(snapshot_store(), "rooms", None)
    if callable(snapshots):
        ids |= set(snapshots())
    ids |= set(registry.rooms())
    return ids


def _who_mentions(ref: str, *, history: Optional[Dict[str, Any]] = None
                  ) -> Dict[str, Any]:
    """WHO still points at these bytes — every room, and the resident corpus.

    ════════════════════════════════════════════════════════════════════════════
    THE QUESTION THE WHOLE DELETION HANGS ON

    An asset is addressed by its CONTENT. The same digest can be referenced by
    several nodes, several rooms, several studies — that is the property that
    makes dedup free, and it is also the one that makes a careless deletion take
    a photograph away from everybody who was using it, in silence.

    So the operator's verb asks this first and refuses when the answer is not
    empty. Read from the documents at the moment of asking, never from an index:
    an index that has drifted would answer «nobody» about a picture three rooms
    are showing.

    **AND THE CORPUS COUNTS.** It was the hole to close: the resident DTC
    register is content-addressed and speaks about the BYTES rather than about a
    room — `_corpus_gate` already relies on that — so a digest documented there
    and cited by no room is NOT an orphan. Asking only the rooms would have made
    the refusal look complete and leave exactly one way through it.
    """
    citing = []
    for room_id in sorted(_room_ids()):
        descriptor = rooms().descriptor(room_id)
        document = snapshot_store().get(descriptor.primary_ref)
        if ref in _digests_in(document):
            citing.append(room_id)
    in_corpus = False
    try:
        in_corpus = ref in _digests_in(RESIDENT.read())
    except Exception:      # noqa: BLE001 — a corpus that will not read
        # FAIL CLOSED, like every other reader of this register: «I cannot read
        # the documentation» must not be allowed to answer «nobody is using it».
        in_corpus = True
    out = {"rooms": citing, "corpus": in_corpus}
    out.update(_who_protects(ref, history=history))
    return out


def _who_protects(ref: str, *, history: Optional[Dict[str, Any]] = None
                  ) -> Dict[str, Any]:
    """MICRO-LF2, point 2 · until 27 Dec 2026 the trash asked only the CURRENT
    revision of every room. Now also: every pinned version (always), and the
    automatic revisions written in the last `EM_REVISION_PROTECT_DAYS` days
    (90). `history` is the answer of `pinned.history_citations` when the
    caller asked once for many files (the sweep). Fail closed: a register
    that will not read protects (`pins_unread`, `history_unread`)."""
    from . import pinned
    key = str(ref).lower()
    out: Dict[str, Any] = {"pins": [], "revisions": [],
                           "pins_unread": False, "history_unread": False}
    try:
        out["pins"] = pinned.pins().citing([key]).get(key, [])
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("stratigraph.pins").warning(
            "the pinned versions do not read (%s): the file stays protected",
            type(exc).__name__)
        out["pins_unread"] = True
    try:
        found = (history if history is not None
                 else pinned.history_citations(snapshot_store(), [key]))
        out["revisions"] = list(found.get(key, []))
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("stratigraph.pins").warning(
            "the rooms' histories do not read (%s): the file stays protected",
            type(exc).__name__)
        out["history_unread"] = True
    return out


def _is_named(who: Dict[str, Any]) -> bool:
    """Whether anything still names or protects these bytes."""
    return bool(who.get("rooms") or who.get("corpus") or who.get("pins")
                or who.get("revisions") or who.get("pins_unread")
                or who.get("history_unread"))


def _protected_clause(who: Dict[str, Any]) -> str:
    from . import pinned
    said = pinned.protection_sentence(who)
    return (f". Protected by {said}" if said else "")


def _digests_in(document: Optional[Dict[str, Any]]) -> set:
    """Every asset reference a container's nodes point at."""
    found: set = set()
    if not isinstance(document, dict):
        return found
    graphs = document.get("graphs")
    sections = list(graphs.values()) if isinstance(graphs, dict) else [document]
    for section in sections:
        if not isinstance(section, dict):
            continue
        for node in section.get("nodes") or []:
            data = node.get("data") if isinstance(node, dict) else None
            ref = str((data or {}).get("checksum") or "")
            if asset_ref_valid(ref):
                found.add(ref)
    return found


def _stored_digests() -> set:
    """What the asset store holds, when it can say.

    Only the stores that can enumerate answer; the S3 client can list a bucket
    but this does not ask it to — a listing of every object on a shared bucket is
    an expensive question to answer on a page load, and an orphan report that is
    silently partial is worse than one that says so. When the store cannot
    enumerate, `orphan_assets` is empty and the console says why.

    **AND UNTIL 8 OCTOBER 2026 NOBODY ANSWERED.** Measured: none of the three
    implementations had `refs`, `digests`, `keys` or `_data`, so this returned an
    empty set on EVERY backend and `orphan_assets` had never in its life
    contained anything. The console's sentence blamed the object store, which was true and
    incomplete — it was true of the directory store on somebody's laptop too.
    The two local stores answer now (`InMemoryAssetStore.refs`,
    `DirectoryAssetStore.refs`); the S3 store still does not, on purpose.
    """
    for name in ("refs", "digests", "keys"):
        lister = getattr(ASSET_STORE, name, None)
        if callable(lister):
            try:
                return {str(r) for r in lister()}
            except Exception:      # noqa: BLE001 — a store that will not list
                return set()
    data = getattr(ASSET_STORE, "_data", None)
    if isinstance(data, dict):
        return {str(k) for k in data}
    return set()


class NodeEntrance(BaseModel):
    """One face of THIS server — a path this app really mounts."""

    path: str
    label: str
    what: str
    #: the full public address, or "" when this node has no public name. Never a
    #: guess: see `entrances`.
    url: str = ""


class NodeCheck(BaseModel):
    name: str
    #: ok · degraded · unreachable · not configured — four states, because a
    #: service nobody asked for is not a failure and a service that did not
    #: answer must never read as ok
    state: str
    target: Optional[str] = None
    latency_ms: Optional[int] = None
    detail: str = ""
    facts: Dict[str, Any] = Field(default_factory=dict)
    #: where a BROWSER goes for this face, from configuration only — empty when
    #: nobody said, because a console URL nobody configured is a button that
    #: works on one laptop
    browser: Optional[str] = None
    #: the URL the probe actually asked, so an operator can put the same question
    #: to a terminal and compare. If the two answers differ, the page is lying
    #: and that is the bug worth finding
    probe: Optional[str] = None


class NodeHealthOut(BaseModel):
    verdict: str
    #: the wall-clock bound each probe ran under, so the page can say what a
    #: `unreachable` actually means here
    deadline_s: float
    checks: List[NodeCheck] = Field(default_factory=list)
    versions: Dict[str, Any] = Field(default_factory=dict)
    #: THIS server's own faces — the doors somebody restarts from. Listed beside
    #: the `mount` calls that create them (`ENTRANCES`), and held to the app's
    #: real route table by `tests/test_node_map.py`.
    entrances: List[NodeEntrance] = Field(default_factory=list)
    #: THE ROOMS THAT DO NOT READ (MICRO-DTC6), with their names: `open` (room,
    #: title, since, failures, the error in one sentence, the last revision
    #: that reads, what to do) and `history` (the closed ones, newest first).
    #: Operator-scoped: `/v1/health` says only how many.
    room_faults: Dict[str, Any] = Field(
        default_factory=lambda: {"open": [], "history": []})
    #: THE FILES A REPAIR KEEPS CLOSED (MICRO-RIP2), with their room, why and
    #: since when — until a person decides (`POST /v1/rooms/{id}/repair/release`)
    held_files: List[Dict[str, Any]] = Field(default_factory=list)
    #: whether this node's s3Dgraphy has the repairer (`s3dgraphy.repair`)
    repair_available: bool = False


@v1.get("/admin/health", summary="The node's services, and how they are doing (operators)", response_model=NodeHealthOut, tags=["node"])
async def node_health_report(request: Request) -> NodeHealthOut:
    """Is this node well — the services around StratiGraph Server, not just StratiGraph Server.

    Operator-scoped on purpose, and it is a different question from `/v1/health`:
    that one is a public probe for an orchestrator ("is the process up, what can
    this build do"), this one names the things StratiGraph Server DEPENDS on and how much
    they are holding. The two answers belong to two audiences, and merging them
    would either leak an infrastructure map to anybody or hide it from the person
    who needs it.

    Every probe is bounded by a wall clock (`EM_HEALTH_DEADLINE`): a health page
    that can hang is worse than none, because it looks like it is about to answer.
    See `app/node_health.py` for why a socket timeout alone is not a bound.
    """
    from . import handoff as ho

    _require_operator(request)
    report = node_health(version=__version__, s3dgraphy=_s3dgraphy_version(),
                         asset_store=ASSET_STORE)
    faults = _room_faults()
    held = _repair_book().held()
    if (faults.count() or held) and report.get("verdict") == "ok":
        # a room that does not read is a node that answers, but not well — and
        # so is one keeping files closed after a repair (MICRO-RIP2)
        report["verdict"] = "degraded"
    return NodeHealthOut(
        **report,
        entrances=[NodeEntrance(**face) for face in entrances(ho.public_base())],
        room_faults={"open": faults.open_faults(), "history": faults.history()},
        held_files=held, repair_available=room_repair.repairer() is not None)


class RestoreRevisionIn(BaseModel):
    #: which revision to bring back; empty = the one the fault proposes (the
    #: newest earlier revision that reads)
    revision: Optional[int] = None
    #: the operator names the room again, as for the archive
    confirm_room_id: str = Field(default="")


class RestoreRevisionOut(BaseModel):
    room: str
    #: the revision whose bytes were written again
    restored_from: int
    #: the NEW revision they became (nothing is deleted: `documents` is append-only)
    revision: Optional[int] = None
    sha256: str = ""
    #: whether the room reads now, by the same readers the gate uses
    reads: bool = False
    #: MICRO-DTC8 · how many connections were in the room: closed out with 4409
    retired_members: int = 0


def _retire_live_copy(registry: Any, room_id: str, live: Any, *, at: str,
                      by: Optional[str], revision: Optional[int], method: str) -> int:
    """MICRO-RIP2, point 4 — and MICRO-DTC8, point 2, for the restore: a NEW
    revision was written under a working copy. The copy is RETIRED (it no
    longer saves: `Room.snapshot` refuses it), the room is forgotten, and the
    new revision is a compaction point (histories from before it are not
    replayed onto it). Called under the copy's lock. → how many people were in
    it (they are told and closed out with 4409 by `_say_retired`, after the
    lock)."""
    members = 0
    if live is not None:
        live.retired = {"at": at, "by": by, "revision": revision, "method": method}
        members = len(live.members)
        live.unsaved = 0
    _ws.KEEPER.forget(room_id)
    _ws.WATCHER.forget(room_id)
    registry.forget(room_id)
    registry.repaired_upto[room_id] = at
    from .oplog import journal_for
    journal = journal_for(registry.store, room_id)
    if journal is not None:
        try:
            journal.mark_compacted(at, at=at)
        except Exception as exc:  # noqa: BLE001 — said, the write is done
            logging.getLogger("stratigraph.rooms").warning(
                "room %r: could not mark the new revision in its log: %s", room_id, exc)
    return members


async def _say_retired(live: Any) -> None:
    if live is None:
        return
    for socket in list(live.sockets.values()):
        await _ws.say_repaired(socket, live)


@v1.post("/admin/rooms/{room_id}/restore-revision",
         summary="Bring back an earlier revision of a room that does not read (operators)",
         response_model=RestoreRevisionOut, tags=["node"],
         responses={400: {"description": "the room was not named again"},
                    404: {"description": "no such revision"},
                    409: {"description": "no history, a revision that does not read, "
                                         "or people connected"}})
async def restore_room_revision(room_id: str, body: RestoreRevisionIn,
                                request: Request) -> RestoreRevisionOut:
    """MICRO-DTC6 · when the current revision of a room does not read and an
    earlier one does, the operator brings it back **with a gesture of their
    own**: nothing here starts by itself.

    The bytes of the chosen revision are written AGAIN, as a NEW revision —
    `documents` is append-only, so the broken revision stays where it is, as
    evidence, and nothing is deleted. Only a store that keeps a history can do
    it (the Postgres `documents`); a directory of files cannot, and says so.

    The chosen revision must read by the same walk the asset gate makes.

    **With people inside** (MICRO-DTC8, point 2; E.D. 26 Dec 2026, «ok», the
    first question of RIP2): as a repair. Their working copy is RETIRED — it no
    longer saves, so no old copy writes over the restore — they hear
    `room_repaired` and are closed out with 4409, and opening the room again
    gives the restored revision; the restore is a compaction point, so their
    histories from before it are not replayed onto it. Afterwards the room is
    read again: if it reads, its fault closes.
    """
    import json
    _require_operator(request)
    if body.confirm_room_id != room_id:
        raise HTTPException(
            status_code=400,
            detail=(f"confirm the room by name: send confirm_room_id={room_id!r}. "
                    f"Bringing back an older state of somebody's study is a gesture, "
                    f"not a click."))
    registry = rooms()
    store = registry.store
    raw_at = getattr(store, "raw_at", None)
    if not callable(raw_at) or not callable(getattr(store, "revisions", None)):
        raise HTTPException(
            status_code=409,
            detail=("this node's document store keeps no history "
                    f"({snapshot_describe(store)}): there is no earlier revision to "
                    "bring back. Restore the room's document from a backup."))
    from .room_faults import last_readable_revision
    from .rooms import _gate_reads
    revision = body.revision
    if revision is None:
        revision = await asyncio.to_thread(
            last_readable_revision, store, room_id, _gate_reads)
        if revision is None:
            raise HTTPException(
                status_code=409,
                detail=f"no earlier revision of {room_id!r} reads: restore its "
                       f"document from a backup of the documents database")
    found = await asyncio.to_thread(raw_at, room_id, int(revision))
    if found is None:
        raise HTTPException(status_code=404,
                            detail=f"the room {room_id!r} has no revision {revision}")
    try:
        document = json.loads(bytes(found[0]).decode("utf-8"))
        _gate_reads(document)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=409,
            detail=f"revision {revision} of {room_id!r} does not read either "
                   f"({type(exc).__name__}): choose another") from None
    who = None
    try:
        principal = authenticator.require_token(request)
        who = None if principal.get("em_dev_mode") else identity_of(principal)
    except Exception:  # noqa: BLE001 — the operator was already checked
        who = None
    at = room_repair._now()
    live = registry.peek(room_id)
    lock = live.lock if live is not None else contextlib.nullcontext()
    async with lock:
        await asyncio.to_thread(store.put, room_id, document)
        written = await asyncio.to_thread(raw_at, room_id, None)
        retired_members = _retire_live_copy(
            registry, room_id, live, at=at, by=who,
            revision=(written[1] if written else None), method="restore")
    DIGEST_INDEX.forget(room_id)
    await _say_retired(live)
    logging.getLogger("stratigraph.rooms").warning(
        "room %r: revision %s brought back by an operator, as a new revision "
        "(%d connection(s) closed out with 4409)", room_id, revision, retired_members)
    reads = False
    try:
        room = await registry.find(room_id)
        if room is not None:
            _gate_reads(room.document)
            registry.faults.read(room_id)
            reads = True
    except Exception as exc:  # noqa: BLE001 — said, not raised: the write is done
        registry.faults.failed(room_id, exc, origin="document")
    last = await asyncio.to_thread(raw_at, room_id, None)
    return RestoreRevisionOut(room=room_id, restored_from=int(revision),
                              revision=(last[1] if last else None),
                              sha256=(last[2] if last else ""), reads=reads,
                              retired_members=retired_members)


# ══════════════════════════════════════════════════════════════════════════
# REPAIRING A ROOM (MICRO-RIP2) — the diagnosis, the preview, the gesture
# ══════════════════════════════════════════════════════════════════════════
#
# The repairer is s3Dgraphy's (`s3dgraphy.repair`, MICRO-RIP1); the node says
# where the room lives, proposes a way back and asks a person to confirm it.
# See `app/room_repair.py`. Nothing here starts by itself, and nothing is
# deleted: the repair is a NEW revision, the damaged one stays (in `documents`,
# or copied aside for a directory).

from . import room_repair

#: The node's record of repairs, and of the files they keep closed (point 5).
REPAIR_BOOK = room_repair.RepairBook.from_env()


def _repair_book() -> "room_repair.RepairBook":
    return REPAIR_BOOK


# ── MICRO-DTC8, point 1 · an embargo that does not read does not vanish ──────
#
# `rights_damage` finds, in a document that READS, the pieces that say who may
# read a file and that the gate's walk passes over. Found where the gate reads a
# room (`digest_index`) and by the start-up round. Here: the fault of DTC6, of
# origin `rights`, and the files kept closed in the book of repairs — the files
# involved, or, when they cannot be known, every file of the room (those its
# document names and those whose home is the room). A person opens them again
# (`POST …/repair/release`); the same damage met again does not close them a
# second time (its fingerprint is in the book).

from . import rights_damage


def _files_of_the_room(room_id: str, document: Any) -> set:
    files = set(rights_damage.room_digests(document))
    try:
        homes = _homes_now()
        for digest in homes.digests():
            try:
                if room_id in homes.rooms_of(digest):
                    files.add(digest)
            except Exception:  # noqa: BLE001 — one record: the others count
                continue
    except Exception as exc:  # noqa: BLE001 — the homes do not list: said
        logging.getLogger("stratigraph.rooms").warning(
            "room %r: the homes of the files do not list (%s): only the files its "
            "document names are kept closed", room_id, exc)
    return files


def _report_rights_damage(room_id: str, damage: Any, *, document: Any = None,
                          faults: Any = None) -> None:
    faults = faults if faults is not None else _room_faults()
    if damage is None:
        faults.read(room_id, origin="rights")
        return
    digests = set(damage.digests)
    if damage.whole_room:
        digests |= _files_of_the_room(room_id, document)
    findings = damage.as_dict()["findings"]
    closed = _repair_book().hold_damage(room_id, damage.fingerprint, digests,
                                        why=damage.summary(), findings=findings)
    faults.failed(room_id, rights_damage.RightsUnreadable(damage), origin="rights",
                  extra={"findings": findings[:10], "fingerprint": damage.fingerprint,
                         "whole_room": damage.whole_room,
                         "held": closed if closed is not None else 0})


rights_damage.set_reporter(_report_rights_damage)


async def _may_repair(room_id: str, request: Request) -> Tuple[Optional[str], str]:
    """Who may diagnose and repair this room: the node's operator, or whoever
    MANAGES it (admin, owner). Read from the grants, never from the document —
    which is the thing that may not read. → (who, as)."""
    principal = authenticator.require_token(request)
    who = None if principal.get("em_dev_mode") else identity_of(principal)
    if ops.is_operator(principal):
        return who, "operator"
    acl = load_acl(room_id)
    role = acl.role_for(who, groups_of=groups().expander()) if who else None
    if role is not None and role.can_manage:
        return who, role.value
    raise HTTPException(status_code=403, detail=(
        "diagnosing and repairing a room is for the node's operator and for "
        "whoever manages the room (its admins, its owner)"))


def _repair_module_or_501():
    if room_repair.repairer() is None:
        raise HTTPException(status_code=501, detail=room_repair.unavailable_sentence())


def _room_to_repair(room_id: str):
    registry = rooms()
    descriptor = registry.descriptor(room_id)
    if descriptor.trashed_at:
        raise HTTPException(status_code=410, detail=(
            f"the room {room_id!r} is in this node's trash: restore it first"))
    if descriptor.implicit and registry.peek(room_id) is None:
        try:
            there = registry.has_container(room_id)
        except Exception:  # noqa: BLE001 — a store that does not answer at all
            there = True
        if not there:
            raise HTTPException(status_code=404, detail=f"no room {room_id!r} here")
    return registry


async def _examine(room_id: str, *, method: Optional[str] = None,
                   choices: Optional[Dict[str, str]] = None,
                   at: Optional[str] = None) -> Dict[str, Any]:
    registry = _room_to_repair(room_id)
    try:
        report = await asyncio.to_thread(room_repair.examine, registry, room_id,
                                         method=method, choices=choices, at=at)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    book = _repair_book()
    report["held"] = book.held(room_id)
    report["repairs"] = book.repairs(room_id)[:10]
    return report


class RepairPreviewIn(BaseModel):
    #: `live`, `replay` or `repair`; empty = the one the node recommends
    method: Optional[str] = None
    #: the repairer's choices, by fault key or code (`s3dgraphy.repair`)
    choices: Dict[str, str] = Field(default_factory=dict)


class RepairApplyIn(RepairPreviewIn):
    #: the person names the room again — a gesture, not a click
    confirm_room_id: str = ""
    #: the basis the preview was made on (`basis` of the preview, as it came)
    basis: Dict[str, Any] = Field(default_factory=dict)
    #: the digest of the proposal the person saw (`proposal.sha256`)
    sha256: str = ""


class RepairReleaseIn(BaseModel):
    confirm_room_id: str = ""
    #: the files to open again; empty = every file this room's repairs hold
    digests: Optional[List[str]] = None
    #: why — kept in the book with who and when
    note: str = ""


_REPAIR_RESPONSES = {
    403: {"description": "neither the node's operator nor a manager of the room"},
    404: {"description": "no such room"},
    501: {"description": "this node's s3Dgraphy has no repairer yet"},
}


@v1.get("/rooms/{room_id}/repair",
        summary="Diagnose a room: its faults, the revisions that read, what a repair would save and lose",
        tags=["rooms"], responses=_REPAIR_RESPONSES)
async def diagnose_room(room_id: str, request: Request,
                        method: Optional[str] = None) -> Dict[str, Any]:
    """MICRO-RIP2 · point 1. For the node's operator and for whoever manages the
    room. WRITES NOTHING.

    The answer: the current document (revision, digest, whether the gate reads
    it), the repairer's findings (`s3dgraphy.repair.diagnose`), the open fault
    of the room if any, the earlier revisions and whether each reads, the
    working copy in memory, the three ways back (`live`, `replay`, `repair`) each
    with what it would save (`saved`: nodes and edges per graph), what it would
    lose (`lost`, `remnants`), the files it would keep closed (`held`) or why it
    is not available (`why_not`), the recommended one, the `proposal` (the
    recommended or the asked `method`) and the `basis` a confirmation must
    carry. Also the files this room's past repairs keep closed and its last
    repairs."""
    await _may_repair(room_id, request)
    _repair_module_or_501()
    return room_repair.public(await _examine(room_id, method=method))


@v1.post("/rooms/{room_id}/repair/preview",
         summary="Preview a repair of a room with a method and choices (writes nothing)",
         tags=["rooms"], responses=_REPAIR_RESPONSES)
async def preview_room_repair(room_id: str, body: RepairPreviewIn,
                              request: Request) -> Dict[str, Any]:
    """MICRO-RIP2 · point 2, the preview: the same answer as the diagnosis, for
    the method and the repairer's choices asked. Nothing is written."""
    await _may_repair(room_id, request)
    _repair_module_or_501()
    return room_repair.public(await _examine(room_id, method=body.method,
                                             choices=body.choices))


@v1.post("/rooms/{room_id}/repair/apply",
         summary="Apply a previewed repair: a new revision, confirmed by a person",
         tags=["rooms"],
         responses={**_REPAIR_RESPONSES,
                    400: {"description": "the room was not named again"},
                    409: {"description": "the room changed since the preview, or "
                                         "the proposal is not available"}})
async def apply_room_repair(room_id: str, body: RepairApplyIn,
                            request: Request) -> Dict[str, Any]:
    """MICRO-RIP2 · points 2, 4, 5. A person confirms what they previewed.

    * The confirmation carries the preview's `basis` and the proposal's
      `sha256`: if the room changed meanwhile (another revision, an operation
      in the working copy, somebody who opened it) or the proposal is not the
      one that was seen, it is REFUSED (409) — preview again.
    * The repaired document is written as a NEW revision; the damaged one stays
      (in `documents`; for a directory, copied aside first, `damaged`).
    * The working copy in memory is RETIRED: it no longer saves, and the people
      in the room are told (`room_repaired`) and closed out (4409) — opening the
      room again gives the repaired document, and their histories from before
      the repair are not replayed onto it (the repair is a compaction point).
    * Files whose rights the repair lost stay CLOSED until a person decides
      (`held`, `POST …/repair/release`).
    * Who, when, what: in the node's book of repairs (`GET /v1/admin/repairs`).
    """
    who, as_ = await _may_repair(room_id, request)
    _repair_module_or_501()
    if body.confirm_room_id != room_id:
        raise HTTPException(status_code=400, detail=(
            f"confirm the room by name: send confirm_room_id={room_id!r}. "
            f"Replacing the document of somebody's study is a gesture, not a click."))
    if not body.basis or not body.sha256:
        raise HTTPException(status_code=400, detail=(
            "a repair is confirmed against its preview: send the preview's "
            "`basis` and the proposal's `sha256`"))
    registry = _room_to_repair(room_id)
    live = registry.peek(room_id)
    lock = live.lock if live is not None else contextlib.nullcontext()
    async with lock:
        report = await _examine(room_id, method=body.method, choices=body.choices,
                                at=str(body.basis.get("at") or "") or None)
        if not room_repair.same_basis(report["basis"], body.basis):
            raise HTTPException(status_code=409, detail=(
                "the room changed since the preview (another revision, an "
                "operation in the working copy, or somebody opened it): preview "
                "again and confirm what you see then"))
        proposal = report.get("proposal") or {}
        if not proposal.get("available"):
            raise HTTPException(status_code=409, detail=(
                f"the method {proposal.get('method') or body.method!r} is not "
                f"available: {proposal.get('why_not') or 'nothing to propose'}"))
        if proposal.get("sha256") != body.sha256:
            raise HTTPException(status_code=409, detail=(
                "the proposal is no longer the one previewed: preview again"))
        document = proposal["_document"]
        store = registry.store
        ref = report["container"]
        at = report["basis"]["at"]
        blob, _rev, _sha = await asyncio.to_thread(room_repair.current_bytes, store, ref)
        damaged_copy = await asyncio.to_thread(room_repair.keep_damaged, store, ref,
                                               blob, at)
        await asyncio.to_thread(store.put, ref, document)
        last = None
        raw_at = getattr(store, "raw_at", None)
        if callable(raw_at):
            last = await asyncio.to_thread(raw_at, ref, None)
        revision = last[1] if last else None
        written_sha = last[2] if last else room_repair.sha256(
            room_repair.serialise(document))
        # ── the room alive (point 4): the old copy no longer saves ───────────
        retired_members = _retire_live_copy(registry, room_id, live, at=at, by=who,
                                            revision=revision,
                                            method=proposal["method"])
    DIGEST_INDEX.forget(room_id)
    # the people in the old copy are told, and closed out
    await _say_retired(live)
    # the room reads again?
    reads = False
    try:
        room = await registry.find(room_id)
        if room is not None:
            from .rooms import _gate_reads
            _gate_reads(room.document)
            registry.faults.read(room_id)
            reads = True
    except Exception as exc:  # noqa: BLE001 — said, not raised: the write is done
        registry.faults.failed(room_id, exc, origin="document")
    entry = {
        "id": uuid.uuid4().hex[:12], "room": room_id, "at": at,
        "by": who, "as": as_, "method": proposal["method"],
        "from": {"revision": report["current"]["revision"],
                 "sha256": report["current"]["sha256"]},
        "to": {"revision": revision, "sha256": written_sha},
        "reference_revision": report.get("reference_revision"),
        "damaged_copy": damaged_copy,
        "actions": proposal.get("actions") or [],
        "lost": proposal.get("lost") or [],
        "remnants": len(proposal.get("remnants") or []),
        "notes": proposal.get("notes") or [],
        "held": [h["digest"] for h in proposal.get("held") or []],
        "retired_members": retired_members,
        "reads": reads,
    }
    _repair_book().record(entry, proposal.get("held") or [])
    logging.getLogger("stratigraph.rooms").warning(
        "room %r repaired by %s (%s), method %s: revision %s → %s, %d lost, "
        "%d file(s) kept closed", room_id, who or "dev", as_, proposal["method"],
        report["current"]["revision"], revision, len(entry["lost"]),
        len(entry["held"]))
    return {**entry, "held": proposal.get("held") or []}


@v1.post("/rooms/{room_id}/repair/release",
         summary="Open again files a repair kept closed (a person decides)",
         tags=["rooms"],
         responses={403: _REPAIR_RESPONSES[403],
                    400: {"description": "the room was not named again"}})
async def release_held_files(room_id: str, body: RepairReleaseIn,
                             request: Request) -> Dict[str, Any]:
    """MICRO-RIP2 · point 5. The files a repair kept closed open again when a
    person decides — the operator or a manager of the room, naming the room
    again. Who, when and why stay in the book."""
    who, as_ = await _may_repair(room_id, request)
    if body.confirm_room_id != room_id:
        raise HTTPException(status_code=400, detail=(
            f"confirm the room by name: send confirm_room_id={room_id!r}"))
    released = _repair_book().release(room_id, body.digests, by=who, note=body.note)
    logging.getLogger("stratigraph.rooms").warning(
        "room %r: %d file(s) kept closed by a repair opened again by %s (%s)",
        room_id, len(released), who or "dev", as_)
    return {"room": room_id, "released": released,
            "still_held": [h["digest"] for h in _repair_book().held(room_id)]}


@v1.get("/admin/repairs", summary="The repairs of this node's rooms, and the files they keep closed (operators)",
        tags=["node"])
async def node_repairs(request: Request) -> Dict[str, Any]:
    """MICRO-RIP2 · point 5: the operator sees every file a repair keeps
    closed, every repair (who, when, which method, from which revision to
    which, what was lost) and every decision to open files again."""
    _require_operator(request)
    book = _repair_book()
    return {"available": room_repair.repairer() is not None,
            "unavailable": ("" if room_repair.repairer() is not None
                            else room_repair.unavailable_sentence()),
            "book": book.describe(), "held": book.held(),
            "repairs": book.repairs(), "releases": book.releases()}


def _s3dgraphy_version() -> Optional[str]:
    try:
        import s3dgraphy
        return getattr(s3dgraphy, "__version__", None)
    except Exception:                              # noqa: BLE001
        return None


# ══════════════════════════════════════════════════════════════════════════
# THE REGISTER OF PROBLEMS (MICRO-DTC8, point 4) — read, resolve, export
# ══════════════════════════════════════════════════════════════════════════
#
# `app/problems.py` keeps them; these are the operator's questions. One entry
# per problem, however many times it happened; «resolved» is a person's word,
# and a resolved problem that comes back opens again by itself.

class ProblemStatusIn(BaseModel):
    #: why — kept on the entry with who and when (scrubbed like every text)
    note: str = ""


def _problems_filters(status: str, kind: str, level: str, route: str, q: str,
                      since: str, origin: str = "") -> Dict[str, Any]:
    if origin not in ("", "node", "tools"):
        raise HTTPException(status_code=400, detail="origin: node or tools")
    if status not in ("open", "resolved", "all"):
        raise HTTPException(status_code=400, detail="status: open, resolved or all")
    if kind and kind not in problems_module.KINDS:
        raise HTTPException(status_code=400, detail=(
            f"kind: one of {', '.join(problems_module.KINDS)}"))
    return {"status": status, "kind": kind, "level": level, "route": route, "q": q,
            "since": since, "origin": origin}


@v1.get("/admin/problems", summary="The node's register of problems, grouped (operators)",
        tags=["node"])
async def node_problems(request: Request,
                        status: str = Query("open", description="open, resolved or all"),
                        kind: str = Query("", description="http, log, room_fault, sync, lifecycle, client"),
                        level: str = Query("", description="INFO, WARNING, ERROR"),
                        route: str = Query("", description="a part of the route"),
                        q: str = Query("", description="words in the message, case or logger"),
                        since: str = Query("", description="last seen at or after (ISO)"),
                        origin: str = Query("", description="node (the node's own) or tools (what the tools sent, MICRO-DTC9)"),
                        limit: int = Query(200, ge=1, le=5000),
                        trace: bool = Query(False, description="include the traces")
                        ) -> Dict[str, Any]:
    """MICRO-DTC8 · every problem this node met, ONE entry each: case number,
    kind, level, first and last time, how many times, node version, route,
    message, and (with `trace=true`, or on `GET …/problems/{case}`) the trace.
    Texts are scrubbed: no tokens, passwords, bodies of requests or contents of
    documents; people only as internal ids, which expire. `register` says where
    it is kept, how long, and whether it failed to write."""
    _require_operator(request)
    filters = _problems_filters(status, kind, level, route, q, since, origin)
    entries = await asyncio.to_thread(problems_module.REGISTER.list, limit=limit,
                                      **filters)
    if not trace:
        entries = [{k: v for k, v in e.items() if k != "trace"} for e in entries]
    return {"register": problems_module.REGISTER.state(), "filters": filters,
            "count": len(entries), "problems": entries}


@v1.get("/admin/problems/export", summary="The register of problems in one file (operators)",
        tags=["node"], responses={200: {
            "description": "one file: Markdown (default) or JSON",
            "content": {"text/markdown": {}, "application/json": {}}}})
async def node_problems_export(request: Request,
                               format: str = Query("md", description="md or json"),
                               status: str = Query("all"), kind: str = Query(""),
                               level: str = Query(""), route: str = Query(""),
                               q: str = Query(""), since: str = Query(""),
                               origin: str = Query("")) -> Response:
    """MICRO-DTC8 · the register in ONE file, readable by a person and by an
    assistant: Markdown (a heading per problem, its facts, its trace in a code
    block) or JSON. The same filters as the list; by default every entry."""
    _require_operator(request)
    filters = _problems_filters(status, kind, level, route, q, since, origin)
    entries = await asyncio.to_thread(problems_module.REGISTER.list, limit=5000,
                                      **filters)
    import json
    from datetime import datetime, timezone
    state = problems_module.REGISTER.state()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if format == "json":
        body = json.dumps({"node": node_name(), "version": __version__,
                           "exported": stamp, "register": state, "filters": filters,
                           "problems": entries}, ensure_ascii=False, indent=1)
        return Response(body, media_type="application/json", headers={
            "Content-Disposition": f'attachment; filename="problems-{stamp}.json"'})
    if format != "md":
        raise HTTPException(status_code=400, detail="format: md or json")
    body = problems_module.export_markdown(entries, node=node_name(), version=__version__,
                                           state=state, filters=filters)
    return Response(body, media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="problems-{stamp}.md"'})


@v1.get("/admin/problems/{case}", summary="One problem, with its trace (operators)",
        tags=["node"])
async def node_problem(case: str, request: Request) -> Dict[str, Any]:
    _require_operator(request)
    found = await asyncio.to_thread(problems_module.REGISTER.get, case)
    if found is None:
        raise HTTPException(status_code=404, detail=f"no problem {case!r} in the register")
    return found


async def _problem_status(case: str, status: str, request: Request,
                          body: ProblemStatusIn) -> Dict[str, Any]:
    who = _require_operator(request)
    found = await asyncio.to_thread(problems_module.REGISTER.set_status, case, status,
                                    by=who, note=body.note)
    if found is None:
        raise HTTPException(status_code=404, detail=f"no problem {case!r} in the register")
    return found


@v1.post("/admin/problems/{case}/resolve", summary="Mark a problem resolved (operators)",
         tags=["node"])
async def node_problem_resolve(case: str, request: Request,
                               body: ProblemStatusIn = Body(default_factory=ProblemStatusIn)
                               ) -> Dict[str, Any]:
    """A person's word: this problem is resolved. If it happens again it opens
    again by itself (`reopened` counts how many times)."""
    return await _problem_status(case, "resolved", request, body)


@v1.post("/admin/problems/{case}/reopen", summary="Open a resolved problem again (operators)",
         tags=["node"])
async def node_problem_reopen(case: str, request: Request,
                              body: ProblemStatusIn = Body(default_factory=ProblemStatusIn)
                              ) -> Dict[str, Any]:
    return await _problem_status(case, "open", request, body)


# ── the tools' errors, with consent (MICRO-DTC9) ─────────────────────────────
#
# E.D., 26 Dec 2026, 8:41: «Concordo su tutto» — EMStudio's errors reach this
# register only when the person said yes (PT127, point 6). The node does not
# take the tool's word for anything: it asks for a signed-in person, a consent
# with its date, keeps only a closed list of fields, cleans them again, and
# lets the person take everything back.

#: what a report may carry — everything else in the body is dropped unread
TOOL_REPORT_FIELDS = ("error", "trace", "version", "system", "gesture", "tool")
#: and how long each may be once cleaned
_TOOL_FIELD_MAX = {"error": problems_module.MESSAGE_MAX, "trace": problems_module.TRACE_MAX,
                   "version": 80, "system": 120, "gesture": 120, "tool": 80}


def _tool_reports_max_bytes() -> int:
    return problems_module._int_env(problems_module.ENV_CLIENT_BYTES, 64 * 1024)


def _tool_reports_open() -> bool:
    """The route receives when the register is on, the tools' reports are not
    switched off, and the node can tell WHO sends — a node without sign-in
    (dev-no-auth) cannot let anybody take their reports back, so it takes none."""
    return (problems_module.enabled() and problems_module.clients_enabled()
            and bool(getattr(authenticator.settings, "enforcing", False)))


def _tool_errors_said() -> Dict[str, Any]:
    """`/v1/health`'s line on the tools' errors: what EMStudio reads before it
    asks the question (PT127, point 6). Public, so no names and no counts."""
    receives = _tool_reports_open()
    limits = problems_module.ClientLimiter.limits()
    return {"receives": receives,
            "keep_days": problems_module.client_keep_days(),
            "report": "/v1/problems/report",
            "withdraw": "/v1/problems/consent",
            "fields": list(TOOL_REPORT_FIELDS),
            "consent": "required",
            "max_bytes": _tool_reports_max_bytes(),
            "per_person": limits["per_person"],
            "per_node": limits["per_node"],
            "window_seconds": limits["window_seconds"],
            "why_not": ("" if receives else
                        "switched off" if not (problems_module.enabled()
                                               and problems_module.clients_enabled())
                        else "this node has no login: it could not give anybody "
                             "their reports back")}


def _signed_in_person(request: Request) -> str:
    principal = authenticator.require_token(request)
    who = None if principal.get("em_dev_mode") else identity_of(principal)
    if not who:
        raise HTTPException(status_code=401, detail=(
            "a logged-in person is needed: a report is kept under its sender, "
            "so that they can take it back"), headers={"WWW-Authenticate": "Bearer"})
    return who


def _consent_at(said: Any) -> Optional[str]:
    """The date of the consent, when the body declares one — `{"given": true,
    "at": "<ISO 8601>"}` — else None. A date in the future (beyond five minutes
    of clocks that disagree) is no consent."""
    from datetime import datetime, timedelta, timezone
    if not isinstance(said, dict) or said.get("given") is not True:
        return None
    at = said.get("at")
    if not isinstance(at, str) or not at.strip():
        return None
    try:
        moment = datetime.fromisoformat(at.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    if moment > datetime.now(timezone.utc) + timedelta(minutes=5):
        return None
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z")


@v1.post("/problems/report", summary="A tool reports an error to the node — only with the person's consent",
         tags=["node"], status_code=202,
         responses={400: {"description": "the body is not a JSON object, or has no `error`"},
                    401: {"description": "no signed-in person"},
                    403: {"description": "no consent, or no date for it: nothing is kept"},
                    404: {"description": "this node does not receive the tools' errors"},
                    413: {"description": "the report is too big: nothing is kept"},
                    429: {"description": "too many reports: nothing is kept (Retry-After)"}})
async def report_a_problem(request: Request) -> Dict[str, Any]:
    """MICRO-DTC9 · a tool (EMStudio) sends one error of its own, so that it sits
    beside the node's in the register — **only if the person said yes**.

    Body (JSON): `consent` = `{"given": true, "at": "<ISO 8601>"}` (required;
    without it: 403 and nothing is kept), then only `error` (required), `trace`,
    `version`, `system`, `gesture` (what the person was doing: the name of the
    action), `tool`. **Any other field is dropped unread.** Disk paths,
    addresses, tokens and e-mail addresses are blanked here too, whatever the
    tool did. At most `max_bytes`, and so many per person and per node in a
    window (`/v1/health` → `tool_errors`). The sender is kept as this node's
    internal id; `DELETE /v1/problems/consent` takes everything back."""
    if not _tool_reports_open():
        raise HTTPException(status_code=404, detail=(
            "this node does not receive the tools' errors"
            + ("" if problems_module.enabled() and problems_module.clients_enabled()
               else " (switched off)")))
    who = _signed_in_person(request)
    most = _tool_reports_max_bytes()
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > most:
        raise HTTPException(status_code=413, detail=f"a report is at most {most} bytes")
    raw = await request.body()
    if len(raw) > most:
        raise HTTPException(status_code=413, detail=f"a report is at most {most} bytes")
    import json as _json
    try:
        body = _json.loads(raw or b"null")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="the report is a JSON object")
    consent = _consent_at(body.get("consent"))
    if consent is None:
        raise HTTPException(status_code=403, detail=(
            "no consent: a report needs `consent: {\"given\": true, \"at\": "
            "\"<ISO 8601>\"}`, the date the person said yes. Nothing was kept."))
    kept: Dict[str, str] = {}
    for name in TOOL_REPORT_FIELDS:
        value = body.get(name)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            kept[name] = problems_module.scrub_client(value, _TOOL_FIELD_MAX[name])
    if not kept.get("error"):
        raise HTTPException(status_code=400, detail="`error` is required: what went wrong")
    wait = problems_module.LIMITER.admit(who)
    if wait is not None:
        raise HTTPException(status_code=429, headers={"Retry-After": str(wait)}, detail=(
            f"too many reports; try again in {wait} s. Nothing was kept."))
    sender = await asyncio.to_thread(problems_module.REGISTER.sender_id, who)
    tool = kept.get("tool") or "tool"
    gesture = kept.get("gesture", "")
    shaped = problems_module.shape(kept["error"])
    common = problems_module.fingerprint_of("client", tool, gesture, f"{tool}|{gesture}|{shaped}")
    occ = problems_module.event(
        "client", "ERROR", kept["error"],
        key=f"{tool}|{gesture}|{shaped}|{sender}", logger=tool, route=gesture,
        trace=kept.get("trace", ""), person_id=sender,
        detail={"tool": tool, "tool_version": kept.get("version", ""),
                "system": kept.get("system", ""), "gesture": gesture,
                "sender": sender, "consent_at": consent,
                "same_as": problems_module.case_number(common)})
    problems_module.record(occ)
    return {"problem": occ["case"], "kept": True,
            "keep_days": problems_module.client_keep_days()}


@v1.delete("/problems/consent", summary="Take the consent back: every error this person's tools sent is deleted",
           tags=["node"], responses={401: {"description": "no signed-in person"}})
async def withdraw_problem_consent(request: Request) -> Dict[str, Any]:
    """MICRO-DTC9 · the person who said yes says no: every report their tools
    sent to this node goes — written, queued, or in the writer's hands. It
    answers even when the node no longer receives reports: taking back is
    always possible. `deleted` is how many entries went."""
    who = _signed_in_person(request)
    done = await asyncio.to_thread(problems_module.REGISTER.withdraw, who)
    return {"withdrawn": True, "deleted": done["deleted"]}


class NodeArchiveIn(BaseModel):
    archived: bool = True
    #: the operator has to name the room again. A cross-room console with a
    #: one-click destructive-looking action on a list is how the wrong row gets
    #: clicked; the API asks for the name back, and the console asks the person.
    confirm_room_id: str = Field(default="")


@v1.post("/admin/rooms/{room_id}/archive", summary="Archive any room of the node (operators)", response_model=RoomOut, tags=["node"])
async def node_archive_room(room_id: str, body: NodeArchiveIn,
                            request: Request) -> RoomOut:
    """Archive (or restore) any room on the node — the lifecycle action.

    Same call the room's own admin makes (`RoomRegistry.archive`), and the same
    promise: **a mark, never a deletion**. There is no delete here either, and
    `GET /v1/admin/storage` is the report that tells an operator which rooms are
    dangling in the first place.

    `confirm_room_id` must match. Typed confirmation on a cross-room console is
    not ceremony: the operator is looking at a list of somebody else's rooms.
    """
    _require_operator(request)
    if body.confirm_room_id != room_id:
        raise HTTPException(
            status_code=400,
            detail=(f"confirm the room by name: send confirm_room_id={room_id!r}. "
                    f"On a console that lists other people's rooms, a single click "
                    f"is not consent."))
    registry = rooms()
    descriptor = registry.descriptor(room_id)
    if descriptor.implicit:
        # An undeclared room has no record to mark. Declaring it here would put a
        # title on somebody's study that nobody chose — so it is declared as
        # itself, which is what the implicit descriptor already says.
        registry.declare(descriptor)
    return _describe_room(registry.archive(room_id, archived=body.archived),
                          role=Role.OWNER, with_members=True)


# ── groups: a name for a set of people ────────────────────────────────────────
#
# A room grants a role to a NAME ("the excavation team") instead of to six
# ORCIDs it would then have to keep in step with reality. The registry is
# instance-wide; the grant stays in each room's ACL, where it belongs.
#
# Who may manage one: **whoever made it**. The same arrangement rooms use, and
# for the same reason — somebody has to be able to fix it, and "everybody" is
# not an answer. There is no global administrator in this service and inventing
# one here would be a bigger decision than a group list deserves.

class GroupIn(BaseModel):
    id: str = Field(description="short stable id, e.g. `scavo-2026`")
    name: str = Field(default="", description="how humans read it")
    members: List[str] = Field(default_factory=list)


class GroupOut(BaseModel):
    id: str
    name: str
    owner: Optional[str] = None
    members: List[str] = Field(default_factory=list)


def _caller(request: Request) -> Optional[str]:
    principal = authenticator.require_token(request)
    if principal.get("em_dev_mode"):
        return None            # dev mode has no identities; see `access.py`
    return identity_of(principal)


def _may_manage(group: Group, who: Optional[str], request: Request) -> None:
    """The owner of a group manages it. Dev mode manages everything, because dev
    mode has no identities to distinguish."""
    if not authenticator.settings.enforcing:
        return
    if group.owner and who and group.owner == who:
        return
    raise HTTPException(
        status_code=403,
        detail=f"the group {group.id!r} is managed by whoever created it "
               f"({group.owner or 'nobody recorded'})")


@v1.get("/groups", summary="Every group this node knows", response_model=List[GroupOut], tags=["access"])
def list_groups(request: Request) -> List[GroupOut]:
    """Every group this instance knows. Readable by any authenticated caller:
    a group is a name for a team, not a secret, and you cannot be granted a role
    through one you are not allowed to see the name of."""
    authenticator.require_token(request)
    return [GroupOut(**g.as_dict()) for g in sorted(groups().all().values(),
                                                    key=lambda g: g.id)]


@v1.put("/groups/{group_id}", summary="Create a group, or replace one you own", response_model=GroupOut, tags=["access"])
def put_group(group_id: str, body: GroupIn, request: Request) -> GroupOut:
    """Create a group, or replace the one you own.

    Idempotent: the same call twice leaves one group with those members. The
    creator becomes the owner, and only they may replace it afterwards.
    """
    who = _caller(request)
    registry = groups()
    existing = registry.get(group_id)
    if existing is not None:
        _may_manage(existing, who, request)
    elif authenticator.settings.enforcing:
        refusal = people_module.may_create(authenticator.require_token(request), "a group")
        if refusal:
            raise HTTPException(status_code=403, detail=refusal)
    group = Group(group_id, body.name or (existing.name if existing else group_id),
                  body.members, owner=(existing.owner if existing else who))
    registry.put(group)
    return GroupOut(**group.as_dict())


@v1.put("/groups/{group_id}/members/{orcid}", summary="Add a person to a group", response_model=GroupOut,
        tags=["access"])
def add_group_member(group_id: str, orcid: str, request: Request) -> GroupOut:
    who = _caller(request)
    registry = groups()
    group = registry.get(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail=f"no group {group_id!r}")
    _may_manage(group, who, request)
    group.add(orcid)
    registry.put(group)
    return GroupOut(**group.as_dict())


@v1.delete("/groups/{group_id}/members/{orcid}", summary="Take a person out of a group", response_model=GroupOut,
           tags=["access"])
def remove_group_member(group_id: str, orcid: str, request: Request) -> GroupOut:
    """Take somebody out. Removing who is not there is not an error — the state
    asked for is the state that results."""
    who = _caller(request)
    registry = groups()
    group = registry.get(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail=f"no group {group_id!r}")
    _may_manage(group, who, request)
    group.remove(orcid)
    registry.put(group)
    return GroupOut(**group.as_dict())


@v1.delete("/groups/{group_id}", summary="Delete a group", tags=["access"])
def delete_group(group_id: str, request: Request) -> Dict[str, Any]:
    """Drop the group. The grants that named it stay in the rooms' ACLs and stop
    resolving — reported rather than chased: a server that walked every room to
    scrub a name would be doing a migration nobody asked for, and the grant is
    visible in the room's member list, where somebody can decide."""
    who = _caller(request)
    registry = groups()
    group = registry.get(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail=f"no group {group_id!r}")
    _may_manage(group, who, request)
    return {"ok": registry.drop(group_id), "group": group_id,
            "note": "grants naming this group stay in the rooms' ACLs and now "
                    "resolve to nothing"}


# ── the HANDOFF: "open this room in <tool>" ──────────────────────────────────
#
# The contract lives in `app/handoff.py`, including the reason the link carries no
# token. What is here is the two faces of it: the JSON a UI asks for, and the
# plain page a person can paste anywhere.


class HandoffOut(BaseModel):
    room: str
    server: str
    #: `stratigraph://open?server=…&room=…`
    scheme: str
    #: the same handoff as an https link this server serves itself
    web: str
    tools: Dict[str, Any] = Field(default_factory=dict)
    #: asserted in the answer, and checked by a test that greps the URLs: a
    #: handoff names a place and never a permission
    carries_token: bool = False
    note: str = ""


class WhoAmI(BaseModel):
    """Who the token says you are. Identity, and nothing about capability."""

    orcid: Optional[str] = None
    name: Optional[str] = None
    #: False on a node with no OIDC: there is nobody to be, and saying so beats
    #: showing an empty name as if the sign-in had failed
    enforcing: bool = True
    #: HOW the token was obtained: `orcid` (verified by ORCID) · `node_password`
    #: (the iD and the node's offline password: attested by the node) · null when
    #: the realm does not say (`app/identity.py::auth_mode_of`)
    auth_mode: Optional[str] = None
    #: the node that stands as guarantor — set only for `node_password`
    attested_by: Optional[str] = None
    #: the iD is on this node's list of accredited ORCIDs (`EM_ACCREDITED_FILE`,
    #: `app/accredited.py`). An accredited iD signed in once with real ORCID
    #: before it could get an offline password, so an attested identity for it
    #: may publish. False when the node keeps no list
    accredited: bool = False
    #: the profile on the NODE (`app/people.py`, 30 Oct 2026): `super` ·
    #: `creator` · `user` — and whether this caller may create rooms and groups,
    #: so a page shows the create box exactly when the server would accept it
    profile: str = "user"
    may_create: bool = False
    #: E.D., 26 Dec 2026 — whether this iD is verified, as the node's register
    #: says (`PersonOut.verification`): `orcid` · `attested` · `unverified` ·
    #: `corrected` · `unknown`. A person added in the field without a network
    #: is `unverified`, signs and works, and is shown so wherever the name is
    verification: Optional[str] = None
    #: the trusted node that attests ORCID verified the iD (`attested`)
    verified_by: Optional[str] = None
    #: the sentence beside a person not verified, for the page to show
    unverified_note: Optional[str] = None
    #: the iD was corrected to this one (`corrected`)
    corrected_to: Optional[str] = None
    #: ISCRITTO A QUESTO NODO (1 gen 2027, MICRO-angolo-3): in the register
    #: because a person put them there, on the accredited list, an operator, or
    #: an editor by the deployment. False for whoever ORCID let in and the node
    #: does not know: they may ask for access (`GET /v1/access-request`)
    enrolled: bool = False


@v1.get("/whoami", summary="Who this token says you are", response_model=WhoAmI, tags=["meta"])
def member_whoami(request: Request) -> WhoAmI:
    """The MEMBER-facing identity — deliberately not `/v1/admin/whoami`.

    That one answers "may you administer this node", which is a capability and is
    gated as one. This answers "who am I", which every signed-in page needs to
    put a name in a corner, and which no page should have to pass an operator
    check to learn. Two questions, two endpoints — the same separation the
    console's own sign-in makes between identity and capability.
    """
    principal = authenticator.require_token(request)
    dev_mode = bool(principal.get("em_dev_mode"))
    orcid = None if dev_mode else identity_of(principal)
    mode = None if dev_mode else auth_mode_of(
        principal, orcid_aliases=(orcid_idp_alias(),))
    try:
        accredited = bool(orcid) and (accredited_module.is_accredited(orcid)
                                      or people_module.known_by_a_person(
                                          people_module.registry().get(orcid)))
    except (OSError, accredited_module.AccreditedListError) as exc:
        #: a list that is named and unreadable is a fault of the node, said as
        #: one — not a quiet «not accredited» for somebody who is
        raise HTTPException(
            status_code=503,
            detail=f"the node's accredited list cannot be read: {exc}")
    verification = verified_by = note = corrected_to = None
    if orcid:
        # an ORCID sign-in seen here is the first way of being verified, and
        # (E.D., 28 Dec 2026) the node keeps the name ORCID gave: an iD the
        # register does not know is added with it, a name written by hand is
        # never overwritten (`people.note_orcid_sign_in`). Computed BEFORE, so
        # an entry this sign-in creates does not make the iD accredited
        if mode == "orcid":
            people_module.note_orcid_sign_in(orcid, principal.get("name"))
        try:
            person = people_module.registry().get(orcid)
            verification = people_module.verification(person)
        except (OSError, ValueError):
            person = None
        if person is not None:
            verified_by = person.verified_by if verification == "attested" else None
            corrected_to = person.corrected_to
        if verification == "unverified":
            note = people_module.UNVERIFIED_NOTE
    return WhoAmI(
        verification=verification, verified_by=verified_by,
        unverified_note=note, corrected_to=corrected_to,
        orcid=orcid,
        name=principal.get("name") or None,
        enforcing=bool(authenticator.settings.enforcing),
        auth_mode=mode,
        attested_by=((node_name() or None)
                     if mode in ("node_password", "handoff") else None),
        accredited=accredited,
        profile=people_module.profile_of(principal),
        may_create=people_module.may_create(principal) is None,
        enrolled=_enrolled(principal, orcid, accredited))


def _enrolled(principal: Dict[str, Any], orcid: Optional[str], accredited: bool) -> bool:
    """Iscritto qui: dev mode (nessuna identità da distinguere), un operatore,
    un editor o super per il nodo, oppure nel registro per mano di una persona
    o nella lista degli accreditati (`accredited`)."""
    if principal.get("em_dev_mode"):
        return True
    if not orcid:
        return False
    return accredited or people_module.profile_of(principal) != "user"


# ── CHIEDERE L'ACCESSO (1 gen 2027, MICRO-angolo-3, `app/access_requests.py`) ──

class AccessRequestIn(BaseModel):
    #: due righe: chi sei e su che cosa lavorerai qui (500 caratteri)
    text: str = ""


def _refused(exc: "access_requests_module.RequestRefused") -> JSONResponse:
    return JSONResponse(status_code=exc.status, content=exc.body())


def _asker(request: Request) -> Tuple[Dict[str, Any], str, bool]:
    """`(principal, orcid, enrolled)` di chi parla della SUA richiesta. Serve un
    iD: il dev mode non ne ha, e una richiesta anonima non esiste."""
    principal = authenticator.require_token(request)
    if principal.get("em_dev_mode"):
        raise access_requests_module.RequestRefused(
            409, "no_identity",
            "Il nodo è in modo sviluppo: nessuna identità, nessuna richiesta.",
            "This node runs in dev mode: no identity, no request.")
    orcid = identity_of(principal)
    if not orcid:
        raise access_requests_module.RequestRefused(
            403, "no_orcid", "Questo accesso non porta un ORCID iD.",
            "This login carries no ORCID iD.")
    try:
        accredited = (accredited_module.is_accredited(orcid)
                      or people_module.known_by_a_person(people_module.registry().get(orcid)))
    except (OSError, accredited_module.AccreditedListError):
        accredited = False
    return principal, orcid, _enrolled(principal, orcid, accredited)


def _access_view(orcid: str, enrolled: bool) -> Dict[str, Any]:
    mine = access_requests_module.get(orcid)
    on = access_requests_module.receives()
    managed_by = _card_managed_by()
    state = mine.get("state") if mine else None
    if mine:
        mine = {k: mine.get(k) for k in ("orcid", "name", "text", "asked_at", "state",
                                           "decided_at", "note", "delete_after")}
        mine["state_words"] = dict(zip(("it", "en"),
                                       access_requests_module.STATE_WORDS[state]))
    may_ask = (on and not enrolled and state not in ("pending", "closed"))
    return {"orcid": orcid, "enrolled": enrolled, "on": on,
            "institutional": access_requests_module.institutional(),
            "may_ask": may_ask, "request": mine, "managed_by": managed_by,
            "text_max": access_requests_module.TEXT_MAX,
            "sentence": access_requests_module.sentence(
                state, enrolled=enrolled, on=on, managed_by=managed_by,
                note=str((mine or {}).get("note") or "")),
            "privacy": access_requests_module.privacy()}


@v1.get("/access-request", summary="Your request for access to this node, and whether you may make one",
        tags=["meta"], responses=_ACCESS_REFUSALS)
def my_access_request(request: Request):
    """For whoever signed in: `enrolled`, whether the node receives requests
    (`on`), `may_ask`, your request (`state`: `pending` · `accepted` ·
    `closed` · `withdrawn`, with the words in it and en, and `delete_after`),
    the sentence for your state and the privacy sentence (who reads it, how
    long it is kept), both in it and en."""
    try:
        _p, orcid, enrolled = _asker(request)
    except access_requests_module.RequestRefused as exc:
        return _refused(exc)
    return _access_view(orcid, enrolled)


@v1.post("/access-request", summary="Ask for access to this institutional node (after signing in with ORCID)",
         tags=["meta"], responses=_ACCESS_REFUSALS)
def ask_for_access(request: Request, body: AccessRequestIn = Body(...)):
    """One request per person: the iD and the name ORCID verified in THIS
    sign-in, two lines of your own (at most 500 characters), the date. Refused
    when the sign-in did not go through ORCID (403 `not_orcid`), when you are
    enrolled already (409 `enrolled`), when the node does not receive requests
    (409 `off`), with a request waiting or closed recently (409), and when the
    node has `OPEN_MAX` requests waiting (429 `full`). Every refusal carries
    `reason`, `it` and `en`."""
    try:
        principal, orcid, enrolled = _asker(request)
        mode = auth_mode_of(principal, orcid_aliases=(orcid_idp_alias(),))
        if mode != "orcid":
            raise access_requests_module.RequestRefused(
                403, "not_orcid",
                "La richiesta si fa dopo l'accesso con ORCID: così il nodo sa che l'iD è tuo.",
                "A request is made after logging in with ORCID: that is how the node "
                "knows the iD is yours.")
        if enrolled:
            raise access_requests_module.RequestRefused(
                409, "enrolled", "Fai già parte di questo nodo.",
                "You are already enrolled on this node.")
        if not access_requests_module.receives():
            who = _card_managed_by()
            it, en = access_requests_module._manager(who)
            raise access_requests_module.RequestRefused(
                409, "off",
                f"Questo nodo riceve le richieste da {it} direttamente: scrivigli.",
                f"This node takes requests through {en} directly: write to them.")
        person = people_module.registry().get(orcid)
        name = (str(principal.get("name") or "").strip()
                or (person.name if person is not None else ""))
        try:
            access_requests_module.ask(orcid, name, body.text, managed_by=_card_managed_by())
        except ValueError as exc:
            raise access_requests_module.RequestRefused(
                422, "text", "Scrivi una o due righe, al massimo "
                f"{access_requests_module.TEXT_MAX} caratteri: chi sei e su che cosa "
                "lavorerai qui.", str(exc)) from None
    except access_requests_module.RequestRefused as exc:
        return _refused(exc)
    return _access_view(orcid, enrolled)


@v1.delete("/access-request", summary="Withdraw your request for access to this node",
           tags=["meta"], responses=_ACCESS_REFUSALS)
def withdraw_access_request(request: Request):
    """Only a request that is waiting. Once withdrawn it is deleted after 30
    days, and you may ask again whenever you like."""
    try:
        _p, orcid, enrolled = _asker(request)
        access_requests_module.withdraw(orcid)
    except access_requests_module.RequestRefused as exc:
        return _refused(exc)
    return _access_view(orcid, enrolled)


# ══════════════════════════════════════════════════════════════════════════════
# IL MIO ACCOUNT QUI (1 gen 2027, MICRO-angolo-4) — i propri dati e la propria
# password. Le regole sono in `app/my_account.py`.
# ══════════════════════════════════════════════════════════════════════════════

_ACCOUNT_REFUSALS = {
    400: {"description": "`reason`: unknown_language, unknown_field, not_a_picture, "
                         "picture_too_large, too_short, same_as_before"},
    401: {"description": "`reason`: wrong_password (the current password is another)"},
    403: {"description": "`reason`: no_orcid, not_enrolled"},
    404: {"description": "`reason`: not_in_register, no_picture"},
    409: {"description": "`reason`: no_identity (dev mode), name_from_orcid, name_by_manager, "
                         "orcid_only, first_time"},
    413: {"description": "`reason`: picture_too_big (over 1 MB)"},
    429: {"description": "`reason`: too_many; `retry_after` seconds, as at the entrance"},
    501: {"description": "`reason`: no_pictures_here (Pillow is missing)"},
    503: {"description": "`reason`: not_ready (the node cannot check passwords now)"},
}


def _account_refused(exc: "my_account_module.AccountRefused") -> JSONResponse:
    headers = ({"Retry-After": str(exc.extra["retry_after"])}
               if exc.extra.get("retry_after") else None)
    return JSONResponse(status_code=exc.status, content=exc.body(), headers=headers)


def _me_person(request: Request, *, writing: bool = False
               ) -> Tuple[Dict[str, Any], str, Optional["people_module.Person"], bool]:
    """`(principal, orcid, person, enrolled)` di chi parla del SUO account. Serve
    un iD; per scrivere, una persona del registro, iscritta qui."""
    from . import my_account as my_account_module
    principal = authenticator.require_token(request)
    if principal.get("em_dev_mode"):
        raise my_account_module.AccountRefused(
            409, "no_identity",
            "Il nodo è in modo sviluppo: nessuna identità, nessun account.",
            "This node runs in dev mode: no identity, no account.")
    orcid = identity_of(principal)
    if not orcid:
        raise my_account_module.AccountRefused(
            403, "no_orcid", "Questo accesso non porta un ORCID iD.",
            "This log-in carries no ORCID iD.")
    try:
        person = people_module.registry().get(orcid)
        accredited = (accredited_module.is_accredited(orcid)
                      or people_module.known_by_a_person(person))
    except (OSError, ValueError, accredited_module.AccreditedListError):
        person, accredited = None, False
    if person is not None and person.corrected_to:
        person = None
    enrolled = _enrolled(principal, orcid, accredited)
    if writing and person is None:
        raise my_account_module.AccountRefused(
            404, "not_in_register",
            "Il registro di questo nodo non ti conosce ancora: il tuo account qui comincia "
            "quando chi gestisce il nodo ti aggiunge.",
            "This node's register does not know you yet: your account here begins when "
            "whoever manages the node adds you.")
    if writing and not enrolled:
        raise my_account_module.AccountRefused(
            403, "not_enrolled",
            "Su questo nodo non sei ancora iscritto: il tuo account qui comincia quando chi "
            "gestisce il nodo ti accoglie.",
            "You are not enrolled on this node yet: your account here begins when whoever "
            "manages the node lets you in.")
    return principal, orcid, person, enrolled


def _me_view(principal: Dict[str, Any], orcid: str,
             person: Optional["people_module.Person"], enrolled: bool) -> Dict[str, Any]:
    from . import my_account as my_account_module
    managed_by = _card_managed_by()
    name_from = person.name_from if person else None
    has_picture = bool(person and person.picture_sha
                       and my_account_module.PICTURES.get(orcid) is not None)
    if person is not None and person.name:
        name = person.name
    else:
        name = str(principal.get("name") or "")
    return {
        "orcid": orcid,
        "name": name,
        "name_from": name_from,
        #: il nome qui non si cambia: lo dice da dove viene e chi lo cambia
        "name_editable": False,
        "name_words": my_account_module.name_words(name_from, managed_by),
        #: IL NOME CHE VIAGGIA COME PROPOSTA (1 gen 2027): il nome che ORCID ti
        #: dà su un altro nodo, in attesa del gestore di qui — `{name, current,
        #: source: "orcid", from, at, arrived_at, waiting: true}`, o null
        "name_proposal": _my_name_proposal(person),
        "profile": people_module.profile_of(principal),
        "enrolled": enrolled,
        "in_register": person is not None,
        "lang": person.lang if person else None,
        "lang_at": person.lang_at if person else None,
        #: il nodo dove la persona l'ha scelta (la persona che viaggia, 1 gen 2027)
        "lang_from": person.lang_from if person else None,
        "languages": list(my_account_module.LANGUAGES),
        "picture": {
            "set": has_picture,
            "at": person.picture_at if has_picture else None,
            "sha": person.picture_sha if has_picture else None,
            "from": person.picture_from if has_picture else None,
            #: un'immagine annunciata da un altro nodo, i cui byte arrivano al
            #: prossimo giro: fino ad allora vale quella di prima
            "arriving": bool(person and person.picture_wait_sha),
            "url": "/v1/me/picture" if has_picture else None,
            "here": my_account_module.pillow_ok(),
            "max_bytes": my_account_module.PICTURE_MAX_BYTES,
            "side": my_account_module.PICTURE_SIDE,
            "formats": list(my_account_module.PICTURE_FORMATS),
        },
        "password": (my_account_module.password_here(person) if person is not None
                     else {"here": False, "reason": "not_in_register"}),
        "managed_by": managed_by,
    }


def _my_name_proposal(person: Optional["people_module.Person"]) -> Optional[Dict[str, Any]]:
    if person is None or not person.name_proposal:
        return None
    from . import travelling as travelling_module
    return travelling_module.proposal_view(person, for_manager=False)


@v1.get("/me/profile", summary="Your account here: name, language, picture, and whether you may change your password",
        tags=["meta"], responses=_ACCOUNT_REFUSALS)
def my_profile(request: Request):
    """What this node keeps about you, and what you may change here. The name
    follows where it came from (`name_from`): ORCID's is read-only, the one a
    manager wrote is changed by the manager — `name_words` says which, in it
    and en. `password.here` says whether this node gives passwords of its own to
    you (field and personal nodes, trial users), with the minimum."""
    from . import my_account as my_account_module
    try:
        principal, orcid, person, enrolled = _me_person(request)
    except my_account_module.AccountRefused as exc:
        return _account_refused(exc)
    return _me_view(principal, orcid, person, enrolled)


@v1.patch("/me/profile", summary="Change your language, or take your picture away",
          tags=["meta"], responses=_ACCOUNT_REFUSALS)
def my_profile_change(request: Request, body: Dict[str, Any] = Body(...)):
    """`{"lang": "it"}` (or null for none), `{"picture": null}` to take the
    picture away. A `name` different from the one here is refused with the
    reason (`name_from_orcid` · `name_by_manager`); the same name passes. The
    picture itself arrives with `PUT /v1/me/picture`."""
    from . import my_account as my_account_module
    try:
        principal, orcid, person, enrolled = _me_person(request, writing=True)
        assert person is not None
        unknown = sorted(set(body) - {"name", "lang", "picture"})
        if unknown:
            raise my_account_module.AccountRefused(
                400, "unknown_field",
                f"Qui si cambiano la lingua e l'immagine; non: {', '.join(unknown)}.",
                f"Here you change your language and your picture; not: {', '.join(unknown)}.")
        if "name" in body and str(body.get("name") or "").strip() != person.name:
            raise my_account_module.refuse_name(person.name_from, _card_managed_by())
        if "picture" in body and body["picture"] is not None:
            raise my_account_module.AccountRefused(
                400, "picture_elsewhere",
                "L'immagine si manda con PUT /v1/me/picture; qui si toglie, con null.",
                "The picture is sent with PUT /v1/me/picture; here it is taken away, with null.")
        if "lang" in body:
            lang = my_account_module.check_lang(body.get("lang"))
            if lang != person.lang:
                from . import travelling as travelling_module
                travelling_module.mark_lang(person, lang, node_name() or "")
                people_module.registry().put(person)
                people_module.log_event("person.lang_set", by=orcid, orcid=orcid, lang=lang)
        if "picture" in body:
            person = _forget_picture(orcid, person, by=orcid, by_manager=False)
    except my_account_module.AccountRefused as exc:
        return _account_refused(exc)
    return _me_view(principal, orcid, person, enrolled)


def _forget_picture(orcid: str, person: Optional["people_module.Person"], *,
                    by: Optional[str], by_manager: bool) -> Optional["people_module.Person"]:
    """La persona toglie la sua immagine, o la toglie il gestore. Resta una
    data senza impronta (la persona che viaggia, 1 gen 2027): quella della
    persona viaggia quanto un'immagine messa; quella del gestore vale qui e ferma
    le immagini più vecchie che arrivano da fuori (`app/travelling.py`)."""
    from . import my_account as my_account_module
    from . import travelling as travelling_module
    had = my_account_module.PICTURES.remove(orcid)
    if person is not None and (person.picture_sha or person.picture_wait_sha or had):
        travelling_module.mark_removed(person, node_name() or "", by_manager=by_manager)
        person = people_module.registry().put(person)
        had = True
    if had:
        people_module.log_event("person.picture_removed", by=by, orcid=orcid)
    return person


@v1.put("/me/picture", summary="Put your picture: PNG, JPEG or WebP, at most 1 MB; the node re-encodes it",
        tags=["meta"], responses=_ACCOUNT_REFUSALS,
        openapi_extra={"requestBody": {"required": True, "content": {
            "image/png": {"schema": {"type": "string", "format": "binary"}},
            "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
            "image/webp": {"schema": {"type": "string", "format": "binary"}}}}})
async def my_picture_put(request: Request):
    """The body is the file itself (`curl --data-binary @me.jpg`). The format is
    read from its first bytes, not from `Content-Type`. The node keeps a 256 px
    square JPEG, re-encoded: no metadata survives (no EXIF, no position)."""
    from . import my_account as my_account_module
    try:
        principal, orcid, person, enrolled = _me_person(request, writing=True)
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > my_account_module.PICTURE_MAX_BYTES:
            raise my_account_module.too_big()
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > my_account_module.PICTURE_MAX_BYTES:
                raise my_account_module.too_big()
            chunks.append(chunk)
        jpeg = my_account_module.reencode(b"".join(chunks))
        my_account_module.PICTURES.put(orcid, jpeg)
        person = people_module.registry().get(orcid) or person
        from . import travelling as travelling_module
        travelling_module.mark_picture(person, my_account_module.fingerprint(jpeg),
                                       node_name() or "")
        person = people_module.registry().put(person)
        people_module.log_event("person.picture_set", by=orcid, orcid=orcid,
                                bytes=len(jpeg))
    except my_account_module.AccountRefused as exc:
        return _account_refused(exc)
    return _me_view(principal, orcid, person, enrolled)


@v1.delete("/me/picture", summary="Take your picture away", tags=["meta"],
           responses=_ACCOUNT_REFUSALS)
def my_picture_delete(request: Request):
    """One gesture, and the file is gone from this node."""
    from . import my_account as my_account_module
    try:
        principal, orcid, person, enrolled = _me_person(request, writing=True)
        person = _forget_picture(orcid, person, by=orcid, by_manager=False)
    except my_account_module.AccountRefused as exc:
        return _account_refused(exc)
    return _me_view(principal, orcid, person, enrolled)


def _picture_response(orcid: str, request: Request):
    from . import my_account as my_account_module
    person = people_module.registry().get(orcid)
    jpeg = my_account_module.PICTURES.get(orcid) if person and person.picture_sha else None
    if jpeg is None:
        return JSONResponse(status_code=404, content={
            "detail": "no picture for this person on this node", "reason": "no_picture",
            "it": "Su questo nodo questa persona non ha un'immagine.",
            "en": "This person has no picture on this node."})
    tag = f'"{person.picture_sha or my_account_module.fingerprint(jpeg)}"'
    headers = {"ETag": tag, "Cache-Control": "private, no-cache",
               "X-Content-Type-Options": "nosniff"}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    return Response(content=jpeg, media_type=my_account_module.PICTURE_MEDIA_TYPE,
                    headers=headers)


@v1.get("/me/picture", summary="Your picture on this node (JPEG, 256 px)", tags=["meta"],
        responses={404: {"description": "`reason`: no_picture"}})
def my_picture_get(request: Request):
    from . import my_account as my_account_module
    try:
        _p, orcid, _person, _e = _me_person(request)
    except my_account_module.AccountRefused as exc:
        return _account_refused(exc)
    return _picture_response(orcid, request)


@v1.get("/people/{orcid}/picture", summary="A person's picture on this node (JPEG, 256 px), for whoever holds a token here",
        tags=["meta"], responses={404: {"description": "`reason`: no_picture"}})
def person_picture_get(orcid: str, request: Request):
    """So that the people present in a room recognise each other. Any token of
    THIS node reads it; never public, never on the node's card."""
    authenticator.require_token(request)
    key = accredited_module.normalize(orcid) or ""
    return _picture_response(key, request)


@v1.delete("/admin/people/{orcid}/picture", summary="Take a person's picture away (operators)",
           tags=["node"])
def node_remove_picture(orcid: str, request: Request) -> Dict[str, Any]:
    """An operator takes a picture away — an unsuitable one, or on request. The
    manager never PUTS a picture: it belongs to the person."""
    caller = _require_operator(request)
    key = accredited_module.normalize(orcid) or ""
    from . import my_account as my_account_module
    had = my_account_module.PICTURES.get(key) is not None
    person = people_module.registry().get(key)
    had = had or bool(person and person.picture_sha)
    _forget_picture(key, person, by=caller, by_manager=True)
    return {"orcid": key, "removed": had}


class MyPasswordIn(BaseModel):
    #: the password you use here now. Never logged, never returned
    current: str
    #: the one you choose. Never logged, never returned
    new: str


@v1.post("/me/password", summary="Change your own password on this node (where the node gives passwords)",
         tags=["meta"], responses=_ACCOUNT_REFUSALS)
def my_password(body: MyPasswordIn, request: Request):
    """Only where this node gives passwords of its own (field and personal
    nodes), or to a trial user. Asks for the current one, uses the minimum the
    node declares for you, and the SAME wait as the entrance by name: a wrong
    current password counts as a wrong password there. Changed, every session
    of yours closes — other windows, other phones — and the node opens a new
    one for you with the new password (`access_token`, `refresh_token`,
    renewed at `POST /v1/field-sign-in/refresh` on every node that gets here:
    E.D., 1 Jan 2027, 18:11; until then on a field node only)."""
    from . import my_account as my_account_module
    refused = my_account_module.password_refused
    try:
        _principal, orcid, person, _enrolled = _me_person(request, writing=True)
        info = my_account_module.password_here(person)
        if not info["here"]:
            raise refused("orcid_only")
        if not info.get("ready"):
            raise refused("not_ready")
        waits = field_entry_module.WAITS
        left = waits.left(orcid)
        if left:
            raise refused("too_many", retry_after=left)
        least = int(info["min_length"])
        if keycloak_admin.password_problem(body.new, orcid=orcid):
            raise refused("too_short", min_length=least)
        if body.new == body.current:
            raise refused("same_as_before")
        si = field_entry_module.signin()
        kc = keycloak_admin.admin()
        try:
            status, payload = si.grant(orcid, body.current)
        except keycloak_admin.KeycloakError:
            raise refused("not_ready") from None
        if payload.get("error") in ("unauthorized_client", "invalid_client"):
            raise refused("not_ready")
        temporary = field_entry_module.must_choose(payload)
        if not (status == 200 and payload.get("access_token")) and not temporary:
            if _has_password_here(orcid) is False:
                raise refused("first_time")
            wait, free = waits.fail(orcid)
            if wait:
                people_module.log_event("person.field_wait", by=None, orcid=orcid,
                                        seconds=waits.left(orcid))
                raise refused("wrong_password", seconds=wait, retry_after=wait)
            raise refused("wrong_password", tries_left=free)
        try:
            user = kc.user(orcid)
            if user is None:
                raise refused("first_time")
            # `set_password` closes every session of the person (1 Jan 2027)
            kc.set_password(user["id"], body.new, temporary=False)
            if temporary:
                kc.clear_update_password(user["id"])
        except keycloak_admin.KeycloakError:
            raise refused("not_ready") from None
        waits.clear(orcid)
        people_module.log_event("person.password_changed", by=orcid, orcid=orcid, via="me")
    except my_account_module.AccountRefused as exc:
        return _account_refused(exc)
    out: Dict[str, Any] = {
        "orcid": orcid, "password": "changed", "sessions_closed": True,
        "it": ("La password è cambiata. Le altre sessioni si sono chiuse: altre finestre e "
               "altri telefoni accedono di nuovo con la password nuova."),
        "en": ("Your password is changed. Your other sessions are closed: other windows and "
               "phones log in again with the new password."),
    }
    try:
        status, payload = si.grant(orcid, body.new)
    except keycloak_admin.KeycloakError:
        status, payload = 0, {}
    if status == 200 and payload.get("access_token"):
        out.update(field_entry_module.tokens_out(payload))
        # renewed on every node that gives passwords of its own — the only
        # nodes that get this far (E.D., 1 Jan 2027, 18:11)
        out["refresh_at"] = "POST /v1/field-sign-in/refresh"
    else:
        out["it"] += " Accedi di nuovo anche qui."
        out["en"] += " Log in again here too."
    return out


@v1.get("/rooms/{room_id}/open", summary="How to open this room in a tool, without typing anything", response_model=HandoffOut, tags=["rooms"])
async def room_handoff(room_id: str, request: Request) -> HandoffOut:
    """How to open this room in a tool, without typing anything.

    **Who may**: anybody with a grant here — the same rule the listing follows.
    A handoff for a room you may not enter would be a way to find out which rooms
    exist, and a listing is not a discovery service.

    The answer carries no credential. The tool that follows the link signs in by
    itself (OIDC + PKCE) and holds its token in memory.
    """
    from . import access
    from . import handoff as ho

    _acl, _room, role, who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(
            status_code=access.http_refusal_code(who),
            detail="no grant in this room: ask its owner for an invite link — "
                   "that one carries a role, which is what this one deliberately "
                   "does not")
    try:
        return HandoffOut(**ho.open_targets(room_id))
    except ho.HandoffError as exc:
        # a node that does not know its own public address cannot write a link
        # another machine could follow, and saying so beats writing localhost
        raise HTTPException(status_code=503, detail=str(exc)) from None


class TicketOut(BaseModel):
    ticket: str
    expires_in: int


@v1.post("/rooms/{room_id}/handoff-ticket", summary="A one-minute ticket to open this room in a tool without signing in again", response_model=TicketOut, tags=["rooms"])
async def room_handoff_ticket(room_id: str, request: Request) -> TicketOut:
    """Un biglietto d'ingresso per QUESTA stanza, valido un minuto e una volta.

    Lo chiede la pagina **al clic** su «Apri con EMStudio», non quando si
    disegna: un biglietto nell'HTML finirebbe nella cache, e un biglietto in
    cache è un biglietto che qualcun altro può leggere.

    Lo emette solo chi ha già un ruolo qui — la stessa domanda di `/open` —, e
    porta con sé **quella** identità: non è un invito (quello porta un ruolo e
    lo si manda a qualcun altro), è il modo di non rifare un login che è già
    stato fatto un momento fa sulla stessa macchina.
    """
    from . import access
    from .handoff_tickets import TICKETS, TICKET_TTL_SECONDS

    _acl, _room, role, who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(
            status_code=access.http_refusal_code(who),
            detail="no grant in this room: a ticket carries the identity you "
                   "already have here, and you have none")
    principal = authenticator.require_token(request)
    ticket = TICKETS.mint(room_id, who, str(principal.get("name") or ""))
    return TicketOut(ticket=ticket, expires_in=TICKET_TTL_SECONDS)


class WsTicketOut(BaseModel):
    ticket: str
    expires_in: int


@v1.post("/rooms/{room_id}/ws-ticket", summary="A one-use, thirty-second ticket to open this room's WebSocket without a token in the address", response_model=WsTicketOut, tags=["rooms"])
async def room_ws_ticket(room_id: str, request: Request) -> WsTicketOut:
    """Il biglietto del collegamento (1 gennaio 2027): `{ticket, expires_in}`.

    Un browser non può mandare intestazioni quando apre un WebSocket, e il
    gettone nell'indirizzo (`?token=`) finisce scritto: nel log del nodo, in
    quello di un proxy, nella console del browser quando il collegamento non
    si apre. Qui il gettone viaggia in `Authorization`, e la pagina apre poi
    `…/rooms/{room_id}/ws?ticket=…`. La porta lo consuma una volta sola,
    entro trenta secondi, per questa stanza, e ne ricava le pretese di chi
    l'ha chiesto, **con la scadenza del gettone originale**: un biglietto non
    allunga la vita di un gettone.

    **Non decide chi entra.** Lo emette a chiunque presenti un gettone valido:
    il ruolo nella stanza, e la politica di creazione per una stanza che non
    c'è ancora, li chiede la porta del socket come ha sempre fatto, con le
    stesse chiusure (4403, 4410). Chiederli anche qui sarebbe una seconda
    copia della stessa regola, che un giorno direbbe una cosa diversa. Solo
    un token di sessione nato per un'altra stanza (`em_room`) è rifiutato
    subito, perché alla porta lo sarebbe comunque.

    Il registro è a parte (`handoff_tickets.WS_TICKETS`): questo biglietto non
    si riscatta su `/v1/handoff/redeem`, e quello d'ingresso non apre il
    socket. Del segreto il nodo tiene solo l'impronta.
    """
    from . import handoff_tickets as biglietti

    principal = authenticator.require_token(request)
    suo = principal.get("em_room")
    if suo and suo != room_id:
        raise HTTPException(status_code=403,
                            detail="this session token belongs to another room")
    ticket = biglietti.WS_TICKETS.mint(
        room_id, principal.get("orcid"), str(principal.get("name") or ""),
        claims=principal)
    return WsTicketOut(ticket=ticket, expires_in=biglietti.WS_TICKET_TTL_SECONDS)


@v1_public.post("/handoff/redeem", summary="Spend an «Open in…» ticket: a token for that room", tags=["rooms"])
def redeem_handoff(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """`{ticket, room}` → un token di sessione del nodo per quella stanza.

    Pubblica per forza: chi la chiama un token ancora non ce l'ha, ed è tutto
    il punto. Il biglietto viaggia nel CORPO e non nel percorso, così il log
    d'accesso di uvicorn non lo vede passare; qui dentro non si scrive da
    nessuna parte.

    **Un biglietto sconosciuto risponde 410, mai 404**: EMStudio legge
    404/405/501 come «questo nodo non conosce i biglietti» e passa al login
    senza dire altro, il che per un biglietto scaduto sarebbe una bugia.
    """
    from .handoff_tickets import SESSIONS, SESSION_TTL_SECONDS, TICKETS, TicketRefused

    ticket = str(body.get("ticket") or "")
    room_id = str(body.get("room") or "")
    if not ticket or not room_id:
        raise HTTPException(status_code=400,
                            detail="a redemption needs {ticket, room}")
    try:
        spent = TICKETS.redeem(ticket, room_id)
    except TicketRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from None
    token = SESSIONS.mint(spent.room_id, spent.orcid, spent.name)
    return {"access_token": token, "token_type": "Bearer",
            "expires_in": SESSION_TTL_SECONDS,
            "orcid": spent.orcid, "name": spent.name or None}


class RecordingOut(BaseModel):
    ref: str
    graph_id: str = ""
    name: str = ""
    mode: str = "unknown"
    by: str = ""
    at: str = ""
    duration_seconds: Optional[float] = None
    media_type: str = ""
    size: Optional[int] = None
    held: bool = False
    units: List[Dict[str, Any]] = Field(default_factory=list)
    transcripts: List[Dict[str, Any]] = Field(default_factory=list)
    addresses_released: int = 0


class RecordingsOut(BaseModel):
    room: str
    recordings: List[RecordingOut] = Field(default_factory=list)


class AddressIn(BaseModel):
    #: a chi lo si sta per dare: il motore che leggerà l'audio. Dichiarato, non
    #: verificato — come il modello di una chiamata: chi mente ne risponde
    engine: str = ""
    seconds: Optional[int] = None


class AddressOut(BaseModel):
    ref: str
    url: str
    signed_by: str
    engine: str = ""
    expires_in: int
    expires_at: str
    max_seconds: int = recordings_module.MAX_SECONDS


class TodoOut(BaseModel):
    """Un promemoria della stanza: che cosa, su che unità, per quando, fatto o no."""

    id: str
    said: str
    about: Optional[str] = None
    due: Optional[str] = None
    done: bool = False
    at: Optional[str] = None
    by: Optional[str] = None
    graph_id: Optional[str] = None


class TodosOut(BaseModel):
    room: str
    todos: List[TodoOut] = Field(default_factory=list)
    open: int = 0


@v1.get("/rooms/{room_id}/todos", summary="The things to do that this room keeps", response_model=TodosOut, tags=["rooms"])
async def room_todos(room_id: str, request: Request,
                     open_only: bool = False, about: str = "") -> TodosOut:
    """«Ispezionare la sezione est prima di continuare»: cose da fare.

    **Non stanno nel grafo** (E.D., 15 dicembre 2026): il grafo è la
    documentazione del sito, e una cosa da fare organizza il lavoro invece di
    documentare un'unità. Vivono come i messaggi della stanza, volatili, fuori
    dal confine della pubblicazione — un promemoria non finisce in un export.

    **Chi può**: chi ha un ruolo qui. Si leggono da questa rotta e si scrivono
    dalle due vie di scrittura che ci sono già (il socket, o la porta REST
    delle operazioni), con le operazioni che `app/todos.py` compone: il
    `test_write_paths` resta a due, e un promemoria non ne apre una terza.
    """
    room, _who = await _reader(room_id, request)
    from . import todos as todos_module

    righe = todos_module.todos(room.document, open_only=bool(open_only),
                               about=str(about or ""))
    aperti = len([t for t in todos_module.todos(room.document) if not t["done"]])
    return TodosOut(room=room_id, todos=[TodoOut(**t) for t in righe], open=aperti)


@v1.get("/rooms/{room_id}/recordings", summary="The recordings this room keeps, and what has been made of them", response_model=RecordingsOut, tags=["rooms"])
async def room_recordings(room_id: str, request: Request) -> RecordingsOut:
    """Every recording of this room: its mode, who made it, the units it
    touches, and the transcriptions made from it with the engine of each.

    **Who may**: anybody with a role here. A room is exactly the set of things
    its people may see, and the door has already decided who is in — which is
    why this reads the room's own document and not the node's register.

    For StratiField it is the diary's list; for a reviewing tool it is what a
    person may open. The contract with whoever records is written in
    `app/recordings.py`, and a recording that does not declare its mode is
    `unknown` here: the node does not guess.
    """
    _acl, room, role, _who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(
            status_code=403,
            detail=f"the recordings of {room_id} are listed to the people of "
                   f"that room")
    rows = recordings_module.list_for(room.document, head=ASSET_STORE.head)
    for row in rows:
        row["addresses_released"] = len(
            recordings_module.ADDRESSES.released(ref=row["ref"], room_id=room_id))
    return RecordingsOut(room=room_id,
                         recordings=[RecordingOut(**row) for row in rows])


@v1.post("/rooms/{room_id}/recordings/{sha}/address", summary="An address for this recording that expires", response_model=AddressOut, tags=["rooms"])
async def room_recording_address(room_id: str, sha: str, request: Request,
                                 body: AddressIn = Body(default=AddressIn())
                                 ) -> AddressOut:
    """An address a transcription service can read the audio from, for a few
    minutes, without a credential of its own.

    Decided with ARC on 15 December 2026, and by E.D. on 28 November before
    that: **the field app puts the audio in the bucket and hands the engine the
    address of the data; the engine does not write to the bucket.** The
    alternative — a service identity with read access to the rooms' buckets —
    is a key that acts in nobody's name, and the register would stop being able
    to say which person had that audio read.

    So: whoever asks has a role in this room, the address lasts minutes, it is
    good for one object, and the release is written down (who, which engine,
    when, until when). Where the bytes live on an object store the address is
    signed by the store and the audio never passes through the node; where they
    live on a volume it is the node's own address with a pass that expires.
    `signed_by` says which, because a client that cannot tell them apart will
    one day blame the wrong thing.
    """
    _acl, _room, role, who = await _acting_role(room_id, request)
    if role is None:
        raise HTTPException(
            status_code=403,
            detail=f"an address for a recording of {room_id} is given to the "
                   f"people of that room")
    ref = sha if str(sha).startswith("sha256:") else f"sha256:{sha}"
    if not asset_ref_valid(ref):
        raise HTTPException(status_code=400,
                            detail=f"not an asset reference: {ref!r} "
                                   f"(expected 'sha256:<hex>')")
    if ASSET_STORE.head(ref) is None:
        raise HTTPException(
            status_code=404,
            detail=f"this node does not hold {ref}: an address is for bytes "
                   f"that are here")
    asked = int(body.seconds or recordings_module.DEFAULT_SECONDS)
    seconds = max(30, min(asked, recordings_module.MAX_SECONDS))
    signed = recordings_module.signed_by_store(ASSET_STORE, ref, seconds)
    if signed:
        release = recordings_module.Release(
            ref=ref, room_id=room_id, orcid=who, engine=str(body.engine or ""),
            issued_at=time.time(), expires_at=time.time() + seconds,
            signed_by="store")
        recordings_module.ADDRESSES.record(release)
        url = signed
    else:
        secret, release = recordings_module.ADDRESSES.issue(
            ref, room_id, who, engine=str(body.engine or ""), seconds=seconds,
            signed_by="node")
        base = (os.environ.get("EM_PUBLIC_BASE") or "").rstrip("/")
        url = (f"{base}/v1/rooms/{room_id}/recordings/{ref}/bytes?pass={secret}"
               if base else
               f"/v1/rooms/{room_id}/recordings/{ref}/bytes?pass={secret}")
    return AddressOut(ref=ref, url=url, signed_by=release.signed_by,
                      engine=release.engine, expires_in=seconds,
                      expires_at=recordings_module._iso(release.expires_at))


@v1_public.get("/rooms/{room_id}/recordings/{sha}/bytes", summary="The bytes of a recording, for whoever holds an address that has not expired", tags=["rooms"],
               responses={200: {"description": "the audio, with its media type"}, 206: {"description": "the piece a `Range` asked for"}, 403: {"description": "the address is expired, or for another object"}, 404: {"description": "the bytes are not here"}, 416: {"description": "that range is not in this object"}})
def room_recording_bytes(room_id: str, sha: str, request: Request):
    """The audio, to whoever carries a pass this node gave out minutes ago.

    Public by necessity — the service reading it has no token of this node, and
    that is the point of an address — and narrow by construction: the pass names
    one object in one room and dies in minutes. It is the second half of
    `POST …/address` for a node whose bytes are on a volume; where an object
    store signs its own addresses, nobody comes here at all.
    """
    from fastapi.responses import Response

    ref = sha if str(sha).startswith("sha256:") else f"sha256:{sha}"
    given = str(request.query_params.get("pass") or "")
    if not recordings_module.ADDRESSES.allows(given, ref, room_id):
        raise HTTPException(
            status_code=403,
            detail="this address is expired, already past its minutes, or for "
                   "another object: ask the room for another one")
    held = ASSET_STORE.head(ref)
    if held is None:
        raise HTTPException(status_code=404, detail=f"{ref} is not here")
    media_type = str(held.get("media_type") or "application/octet-stream")
    size = int(held.get("size") or 0)
    headers = {"Accept-Ranges": "bytes"}

    # A PEZZI, PERCHÉ UN DIARIO È LUNGO (15 dic 2026). Un comando di otto
    # secondi si manda intero senza pensarci; un'ora di diario letta tutta in
    # memoria a ogni richiesta è un nodo da campo che si ferma. I pezzi c'erano
    # già: `read_range` è in tutti e quattro i magazzini e `_byte_range` è lo
    # stesso lettore che la rotta degli asset usa per i `.3tz` letti dalla
    # coda. Qui non c'è `If-Range` perché non serve: l'indirizzo nomina un
    # digest, e byte con quel digest sono quei byte per sempre.
    wanted = _byte_range(request.headers.get("range"), size)
    if wanted == "416":
        return Response(status_code=416, media_type=media_type,
                        headers={**headers, "Content-Range": f"bytes */{size}"})
    if wanted is not None:
        start, end = wanted
        reader = getattr(ASSET_STORE, "read_range", None)
        if reader is not None:
            part = reader(ref, start, end - start + 1)
        else:                               # un magazzino che non sa saltare
            whole = ASSET_STORE.get(ref)
            part = None if whole is None else whole[start:end + 1]
        if part is None:
            raise HTTPException(status_code=404, detail=f"{ref} is not here")
        return Response(content=part, status_code=206, media_type=media_type,
                        headers={**headers,
                                 "Content-Range": f"bytes {start}-{end}/{size}"})

    data = ASSET_STORE.get(ref)
    if data is None:                        # sparito fra la testa e adesso
        raise HTTPException(status_code=404, detail=f"{ref} is not here")
    return Response(content=data, media_type=media_type, headers=headers)


class FeedbackIn(BaseModel):
    """Un riscontro dal campo su una frase: ha funzionato, o no, e perché."""

    phrase_id: str = ""
    text: str = ""
    language: str = ""
    worked: Optional[bool] = None
    note: str = ""
    room: str = ""
    tool: str = ""
    engine: str = ""


class FeedbackOut(BaseModel):
    kept: bool
    phrase_id: str = ""
    phrase_known: bool = False
    total: int = 0
    #: l'id del riscontro nell'archivio unico (`/v1/ai-feedback/{id}` lo
    #: cambia o lo toglie), e il suo meccanismo
    id: str = ""
    mechanism: str = ""


@v1.post("/phrasebook/feedback", summary="Say whether a phrase worked in the field", response_model=FeedbackOut, tags=["rooms"])
def phrasebook_feedback(request: Request, body: FeedbackIn = Body(...)) -> FeedbackOut:
    """What the field says about a phrase: it worked, or it did not, and why.

    A phrase of the phrasebook is `proposed` until somebody has said it to a
    microphone, in a real room, and seen whether the node understood. This is
    where that comes back, and it is kept beside the phrases themselves rather
    than in a room's graph: a phrase that fails is a fact about the vocabulary,
    not about the excavation.

    The identity is the token's — a feedback signed by nobody says nothing —
    and the phrase may be one the node does not know: `phrase_known` says so
    and the feedback is kept anyway, because a phrase somebody tried and the
    node had never heard of is exactly the kind of thing the task force wants.
    """
    principal = authenticator.require_token(request)
    who = None if principal.get("em_dev_mode") else identity_of(principal)
    said = (body.phrase_id or "").strip()
    if not said and not (body.text or "").strip():
        raise HTTPException(
            status_code=400,
            detail="a feedback names the phrase: its id (A21, or A21:it) or "
                   "the words that were actually said")
    known = phrasebook_module.phrase_known(said) if said else False
    # DAL 1 GEN 2027 nell'archivio unico dei riscontri sull'AI, come
    # `voice.understand`: pseudonimo, e spento se il nodo l'ha spento
    try:
        kept = feedback_module.add({
            "phrase_id": said, "language": (body.language or "").strip(),
            "text": body.text, "worked": body.worked, "note": body.note,
            "room": (body.room or "").strip(), "orcid": who,
            "tool": body.tool, "engine": body.engine}, check_switch=True)
    except ai_feedback_module.Refused as exc:
        raise _ai_feedback_refused(exc) from None
    return FeedbackOut(kept=True, phrase_id=said, phrase_known=known,
                       total=feedback_module.count(), id=str(kept.get("id") or ""),
                       mechanism="voice.understand")


@v1.get("/phrasebook/feedback.csv", summary="The field's feedback on the phrasebook, as a CSV for the task force", tags=["rooms"],
        responses={200: {"description": "a CSV: the phrasebook's columns plus the feedback's, with a pseudonymous speaker, the room and no names"}})
def phrasebook_feedback_csv(request: Request):
    """The phrasebook's columns plus the feedback's, ready for the task force.

    **No names, no ORCID** (since 1 January 2027): the person is the
    pseudonymous `speaker` of the voice archive, the same rule; the `room` stays
    (E.D., 1 Jan 2027: without it nobody knows what is being talked about). The rows are
    the `voice.understand` feedback of `/v1/ai-feedback` that name a phrase or
    the words said.
    """
    from fastapi.responses import Response

    authenticator.require_token(request)
    try:
        known = phrasebook_module.phrases()
    except phrasebook_module.PhrasebookMissing:
        known = []
    return Response(content=feedback_module.as_csv(known),
                    media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             'attachment; filename="phrasebook-feedback.csv"'})


# ══════════════════════════════════════════════════════════════════════════════
# GLI AUDIO CONSERVATI — e con quale permesso (E.D., 29 dic 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# Le regole stanno in `app/voice_archive.py`: un archivio accanto alle stanze e
# mai dentro, pseudonimo e non anonimo, la scadenza scritta su ogni oggetto, due
# interruttori letti a ogni registrazione, l'esportazione solo con consenso.

class VoiceKeptOut(BaseModel):
    """Una registrazione tenuta, o il perché non lo è stata."""

    kept: bool
    #: perché no: `node_off` (l'interruttore del nodo), `consent_withdrawn`
    #: (la persona l'ha tolto), `already_expired` (dichiarata più vecchia del
    #: periodo intero)
    why: str = ""
    id: str = ""
    kind: str = ""
    recorded_at: str = ""
    expires_at: str = ""
    retention_months: int = 0
    #: il giorno della scadenza (AAAA-MM-GG), come lo chiede il contratto
    expires: str = ""
    #: l'identificativo di parlante, pseudonimo (mai l'ORCID)
    speaker: Optional[str] = None
    phrase: str = ""
    outcome: Optional[str] = None
    engine: str = ""
    size: int = 0
    pseudonymous: bool = True


class VoiceCompleteIn(BaseModel):
    """Quello che arriva dopo: la trascrizione del diario, l'esito, la frase."""

    transcript: Optional[str] = None
    final_text: Optional[str] = None
    phrase: Optional[str] = None
    outcome: Optional[str] = None
    engine: Optional[str] = None
    language: Optional[str] = None


class VoiceConsentOut(BaseModel):
    """La forma del contratto di StratiField, più quello che il nodo sa."""

    consent: bool
    #: l'impostazione del nodo per chi non ha detto niente
    default: bool
    #: la persona (o un gestore per lei) l'ha detto; `false`: vale `default`
    said: bool
    changed_at: Optional[str] = None
    #: la versione del testo che la persona aveva davanti quando l'ha detto
    disclaimer_version: str = ""
    #: chi l'ha detto: la persona, o il gestore che l'ha detto per lei
    by: Optional[str] = None
    #: quanti suoi audio il nodo tiene adesso
    kept: int = 0
    #: quanti ne sono stati buttati con questa richiesta (`forget`)
    forgotten: int = 0
    node_enabled: bool = True
    retention_months: int = 0
    disclaimer: str = "/v1/voice/disclaimer"


class VoiceConsentIn(BaseModel):
    consent: bool
    #: la versione del testo che la persona aveva davanti
    disclaimer_version: str = ""
    #: togliendo il consenso, butta ADESSO anche gli audio già tenuti. Senza,
    #: restano fino alla loro scadenza e non escono più in nessuna esportazione
    forget: bool = False


class VoiceSettingsIn(BaseModel):
    enabled: Optional[bool] = None
    retention_months: Optional[int] = None
    consent_default: Optional[bool] = None
    #: la fine dichiarata della fase di raccolta (AAAA-MM-GG, o "" per toglierla)
    until: Optional[str] = None


class VoiceExportIn(BaseModel):
    #: per chi: `phrasebook-task-force`, `arc`, o le parole di chi esporta
    purpose: str
    kind: str = ""
    phrase: str = ""
    outcome: str = ""
    since: str = ""
    until: str = ""


def _voice_caller(request: Request) -> Optional[str]:
    principal = authenticator.require_token(request)
    return None if principal.get("em_dev_mode") else identity_of(principal)


#: i campi di `meta` (contratto di StratiField) → i nomi della scheda
_VOICE_META = {"mode": "kind", "kind": "kind", "heard": "transcript",
               "transcript": "transcript", "text": "final_text",
               "final_text": "final_text", "phrase": "phrase", "path": "path",
               "outcome": "outcome", "engine": "engine", "language": "language",
               "recorded_at": "recorded", "seconds": "seconds",
               "disclaimer_version": "disclaimer_version",
               "interpreter": "interpreter", "tool": "tool"}


def _voice_kept_out(record: Dict[str, Any]) -> VoiceKeptOut:
    fields = {k: v for k, v in record.items() if k in VoiceKeptOut.model_fields}
    fields["expires"] = str(record.get("expires_at") or "")[:10]
    return VoiceKeptOut(**fields)


@v1.post("/voice/archive", summary="Keep a voice recording for the quality of the voice tools, if the switches allow it",
         response_model=VoiceKeptOut, status_code=201, tags=["voice"],
         responses={403: {"description": "this person's consent is withdrawn: nothing kept"},
                    409: {"description": "the node's archive is switched off: nothing kept"},
                    413: {"description": "over the size the archive takes"}})
async def voice_archive_keep(request: Request,
                             kind: str = Query(default="", description="command or diary (or `mode` in `meta`)"),
                             media_type: str = Query(default="", description="the audio's type, when the body is raw"),
                             transcript: str = Query(default="", description="what the engine heard (`heard` in `meta`)"),
                             final_text: str = Query(default="", description="the text confirmed (`text` in `meta`)"),
                             phrase: str = Query(default="", description="source.phrase: the phrasebook phrase recognised"),
                             outcome: str = Query(default="", description="confirmed, corrected or cancelled"),
                             engine: str = Query(default=""),
                             language: str = Query(default=""),
                             recorded_at: str = Query(default="", description="when it was said (ISO 8601); the node's time if absent or in its future"),
                             tool: str = Query(default="")) -> VoiceKeptOut:
    """GLI AUDIO CONSERVATI (E.D., 29 dic 2026): commands too, for the project
    phase, to see where the system goes wrong and improve it.

    Two shapes of body. **Multipart**, as StratiField sends it: `audio` (the
    file) and `meta` (a JSON string: `mode`, `heard`, `text`, `phrase`, `path`,
    `outcome`, `engine`, `language`, `recorded_at`, `seconds`,
    `disclaimer_version`, `interpreter`). Or the **raw audio**, with the same
    fields in the query. `proposals` and any room are dropped on arrival: they
    would tie the voice back to a room and to who confirmed there.

    **The two switches are read now, before the body**: the node's
    (`PUT /v1/admin/voice-archive`, 409 when off) and the person's consent
    (`PUT /v1/me/voice-consent`, 403 when withdrawn). Nothing is written then.

    **Not in the room, not under a name.** The archive is beside the rooms, in
    its own namespace of the bucket; the entry carries a speaker code made
    from the iD with a secret of the node, never the ORCID, the name or the
    room. The data are pseudonymous, NOT anonymous: a voice identifies who
    speaks. Every object carries its own expiry date (`expires_at`, 24 rolling
    months by default) and the node's purge honours it.
    """
    import json
    from . import uploads
    who = _voice_caller(request)
    allowed, why = voice_archive_module.may_keep(who)
    if why == "node_off":
        raise HTTPException(status_code=409, detail=(
            "this node keeps no voice recordings now: its archive is switched off"))
    if not allowed:
        raise HTTPException(status_code=403, detail=(
            "this person has withdrawn consent to keep their voice: nothing kept"))
    told: Dict[str, Any] = {"kind": kind, "transcript": transcript,
                            "final_text": final_text, "phrase": phrase,
                            "outcome": outcome, "engine": engine,
                            "language": language, "recorded": recorded_at, "tool": tool}
    limit = voice_archive_module.MAX_BYTES
    content_type = (request.headers.get("content-type") or "").lower()
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("audio")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(status_code=400, detail=(
                "a multipart deposit has the file in `audio` and its facts in `meta`"))
        data = await upload.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(status_code=413, detail=(
                f"this audio is over the {limit} bytes the voice archive takes"))
        media_type = media_type or str(getattr(upload, "content_type", "") or "")
        raw_meta = form.get("meta") or "{}"
        try:
            meta = json.loads(raw_meta if isinstance(raw_meta, str) else "{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="`meta` is a JSON object") from None
        if not isinstance(meta, dict):
            raise HTTPException(status_code=400, detail="`meta` is a JSON object")
        for key, field in _VOICE_META.items():
            if meta.get(key) not in (None, ""):
                told[field] = meta[key]
    else:
        temp = uploads.SESSIONS.temp_file()
        try:
            size, over = await uploads.receive_stream(request.stream(), temp, limit=limit)
            if over:
                raise HTTPException(status_code=413, detail=(
                    f"this audio is over the {limit} bytes the voice archive takes"))
            data = pathlib.Path(temp).read_bytes() if size else b""
        finally:
            uploads.SESSIONS.drop_temp(temp)
    try:
        record = await asyncio.to_thread(
            voice_archive_module.keep, data, orcid=who,
            media_type=media_type or "application/octet-stream", **told)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not record.get("kept"):
        # gli interruttori riletti un istante dopo, o una data già scaduta
        status = {"node_off": 409, "consent_withdrawn": 403}.get(record.get("why"), 422)
        raise HTTPException(status_code=status, detail=f"not kept: {record.get('why')}")
    return _voice_kept_out(record)


@v1.patch("/voice/archive/{entry_id}", summary="Complete a kept recording: its transcript, outcome, phrase",
          response_model=VoiceKeptOut, tags=["voice"])
def voice_archive_complete(entry_id: str, request: Request,
                           body: VoiceCompleteIn = Body(...)) -> VoiceKeptOut:
    """The diary's transcript arrives later, a command's outcome after the
    confirmation. Only who spoke (the same speaker code) or an operator; the
    expiry date never moves."""
    principal = authenticator.require_token(request)
    who = None if principal.get("em_dev_mode") else identity_of(principal)
    try:
        record = voice_archive_module.complete(
            entry_id, who, body.model_dump(exclude_unset=True),
            operator=ops.is_operator(principal))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if record is None:
        raise HTTPException(status_code=404, detail=f"no kept recording {entry_id}")
    return _voice_kept_out({**record, "kept": True})


@v1_public.get("/voice/disclaimer", summary="What the node says to whoever speaks: what is kept, how long, why — a DRAFT",
               tags=["voice"])
def voice_disclaimer(lang: str = Query(default="", description="it, en; absent: all")) -> Dict[str, Any]:
    """The text StratiField and the other clients show before the voice is
    kept, in Italian and English. **A draft, declared as such**
    (`status: "draft"`, `approved: false`): the final wording goes through
    the project's ethics work and CNR's data protection officer. It says that
    the data are pseudonymous, not anonymous, because that is what they are."""
    return voice_archive_module.disclaimer(lang)


def _voice_consent_out(orcid: Optional[str], forgotten: int = 0) -> VoiceConsentOut:
    told = voice_archive_module.consent(orcid)
    speaker = voice_archive_module.speaker_of(orcid)
    kept = len(voice_archive_module.select(speaker=speaker)) if speaker else 0
    s = voice_archive_module.settings()
    return VoiceConsentOut(consent=told["given"], default=s["consent_default"],
                           said=told["basis"] == "explicit", changed_at=told["at"],
                           disclaimer_version=told["disclaimer_version"], by=told["by"],
                           kept=kept, forgotten=forgotten, node_enabled=s["enabled"],
                           retention_months=s["retention_months"])


@v1.get("/me/voice-consent", summary="Your consent to keep your voice recordings, and how many are kept",
        response_model=VoiceConsentOut, tags=["voice"])
def my_voice_consent(request: Request) -> VoiceConsentOut:
    who = _voice_caller(request)
    if not who:
        raise HTTPException(status_code=400, detail=(
            "a consent belongs to somebody: this token names nobody (dev mode)"))
    return _voice_consent_out(who)


@v1.put("/me/voice-consent", summary="Give or withdraw your consent to keep your voice recordings",
        response_model=VoiceConsentOut, tags=["voice"])
def put_my_voice_consent(request: Request, body: VoiceConsentIn = Body(...)) -> VoiceConsentOut:
    """Read at every recording, not once: withdrawn now, the next recording is
    not kept. The recordings already kept leave every export at once; with
    `forget: true` they are deleted now as well, otherwise at their expiry."""
    who = _voice_caller(request)
    if not who:
        raise HTTPException(status_code=400, detail=(
            "a consent belongs to somebody: this token names nobody (dev mode)"))
    voice_archive_module.set_consent(who, body.consent, by=who,
                                     disclaimer_version=body.disclaimer_version)
    gone = voice_archive_module.forget(who) if (body.forget and not body.consent) else []
    return _voice_consent_out(who, forgotten=len(gone))


@v1.get("/admin/voice-archive", summary="The voice archive: the switch, the period, what it holds (operators)",
        tags=["node"])
def voice_archive_admin(request: Request) -> Dict[str, Any]:
    _require_operator(request)
    return {**voice_archive_module.settings(), **voice_archive_module.summary(),
            "store": voice_archive_module.describe(voice_archive_module.blobs()),
            "exports": len(voice_archive_module.exports()),
            "pseudonymous": True, "anonymous": False,
            "disclaimer_status": "draft"}


@v1.put("/admin/voice-archive", summary="Switch the voice archive on or off for everybody, set its period (operators)",
        tags=["node"])
def put_voice_archive_admin(request: Request, body: VoiceSettingsIn = Body(...)) -> Dict[str, Any]:
    """`enabled: false` stops keeping for everybody from the next recording.
    `retention_months` (1–60, default 24) applies to recordings kept from now
    on: each object already kept carries its own date and keeps it."""
    caller = _require_operator(request)
    try:
        voice_archive_module.set_settings(enabled=body.enabled,
                                          retention_months=body.retention_months,
                                          consent_default=body.consent_default,
                                          until=body.until, by=caller)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return voice_archive_admin(request)


@v1.put("/admin/voice-archive/consents/{orcid}", summary="Give or withdraw a person's consent on their behalf (operators)",
        response_model=VoiceConsentOut, tags=["node"])
def put_voice_consent_for(orcid: str, request: Request,
                          body: VoiceConsentIn = Body(...)) -> VoiceConsentOut:
    """For whoever asks the node's manager instead of using StratiField."""
    caller = _require_operator(request)
    try:
        voice_archive_module.set_consent(orcid, body.consent, by=caller or "operator",
                                         disclaimer_version=body.disclaimer_version)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    gone = voice_archive_module.forget(orcid) if (body.forget and not body.consent) else []
    return _voice_consent_out(orcid, forgotten=len(gone))


@v1.get("/admin/voice-archive/entries", summary="The kept recordings, newest first (operators)",
        tags=["node"])
def voice_archive_entries(request: Request, kind: str = "", phrase: str = "",
                          outcome: str = "", speaker: str = "", since: str = "",
                          until: str = "", limit: int = 200) -> Dict[str, Any]:
    _require_operator(request)
    try:
        found = voice_archive_module.select(kind=kind, phrase=phrase, outcome=outcome,
                                            speaker=speaker, since=since, until=until)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"total": len(found), "entries": found[:max(1, min(int(limit), 5000))]}


@v1.get("/admin/voice-archive/phrases", summary="Per phrase: the kept recordings, their outcomes, the field's feedback (operators)",
        tags=["node"])
def voice_archive_phrases(request: Request) -> Dict[str, Any]:
    """The phrases that go wrong most often first, so they can be listened to
    (`GET …/entries?phrase=A21`). Linked to the phrasebook feedback by the
    PHRASE, never by the feedback's row, which carries an ORCID."""
    _require_operator(request)
    try:
        told = feedback_module.rows()
    except OSError:
        told = []
    return {"phrases": voice_archive_module.by_phrase(told)}


@v1.get("/admin/voice-archive/entries/{entry_id}/audio", summary="Listen to a kept recording (operators)",
        tags=["node"], responses={200: {"description": "the audio"}})
def voice_archive_audio(entry_id: str, request: Request):
    from fastapi.responses import Response as _Response
    _require_operator(request)
    got = voice_archive_module.audio(entry_id)
    if got is None:
        raise HTTPException(status_code=404, detail=f"no kept recording {entry_id}")
    return _Response(content=got[0], media_type=got[1])


@v1.delete("/admin/voice-archive/entries/{entry_id}", summary="Delete a kept recording now (operators)",
           tags=["node"])
def voice_archive_delete(entry_id: str, request: Request) -> Dict[str, Any]:
    _require_operator(request)
    if not voice_archive_module.remove(entry_id):
        raise HTTPException(status_code=404, detail=f"no kept recording {entry_id}")
    return {"removed": entry_id}


@v1.post("/admin/voice-archive/purge", summary="Delete now what has expired, reading the date on each object (operators)",
         tags=["node"])
def voice_archive_purge(request: Request) -> Dict[str, Any]:
    _require_operator(request)
    return voice_archive_module.purge()


@v1.post("/admin/voice-archive/export", summary="A test set for the phrasebook task force or ARC, from consented recordings only (operators)",
         tags=["node"], responses={200: {"description": "a zip: manifest.csv, manifest.jsonl, README.txt, audio/"}})
def voice_archive_export(request: Request, body: VoiceExportIn = Body(...)):
    """Only recordings whose speaker has not withdrawn consent, then or since.
    Who exported, when, for what and which entries stays written
    (`GET /v1/admin/voice-archive/exports`)."""
    from fastapi.responses import Response as _Response
    caller = _require_operator(request)
    if not (body.purpose or "").strip():
        raise HTTPException(status_code=400, detail=(
            "an export says what it is for: phrasebook-task-force, arc, or in words"))
    try:
        data, logged = voice_archive_module.export(
            by=caller, purpose=body.purpose.strip(),
            filters={"kind": body.kind, "phrase": body.phrase, "outcome": body.outcome,
                     "since": body.since, "until": body.until})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    stamp = logged["at"].replace(":", "").replace("-", "")
    return _Response(content=data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="voice-archive-{stamp}.zip"',
        "X-EM-Export-Count": str(logged["count"])})


@v1.get("/admin/voice-archive/exports", summary="Who exported the voice archive, when, for what (operators)",
        tags=["node"])
def voice_archive_exports(request: Request) -> Dict[str, Any]:
    _require_operator(request)
    return {"exports": voice_archive_module.exports()}


# ══════════════════════════════════════════════════════════════════════════════
# I RISCONTRI SULL'AI — un pollice in su o in giù (E.D., 29 dic 2026; 1 gen 2027)
# ══════════════════════════════════════════════════════════════════════════════
#
# Le regole stanno in `app/ai_feedback.py`: un posto solo per ogni meccanismo in
# cui c'è l'AI, i riscontri del frasario dentro, pseudonimi con la regola
# dell'archivio audio, fuori dal grafo, la stanza mai nelle esportazioni.

class AiFeedbackIn(BaseModel):
    """Un riscontro: che cosa si giudica, su o giù, e perché se la persona vuole."""

    #: `voice.transcription`, `voice.understand`, `ask`, `assistant.proposal`,
    #: `extraction`, `image.reading`
    mechanism: str
    #: `up` o `down` (anche `true`/`false`)
    verdict: Any = None
    #: facoltativo: un riscontro senza commento vale
    comment: str = ""
    #: l'oggetto giudicato: `archive`, `recording`, `transcript_version`,
    #: `proposals`, `call`, `phrase`, `asset`, `path`, `text`
    ref: Dict[str, Any] = Field(default_factory=dict)
    engine: str = ""
    engine_version: str = ""
    phrasebook_version: str = ""
    role: str = ""
    tool: str = ""
    language: str = ""
    room: str = ""
    #: chi manda: `stratifield/0.9`, `emstudio/…`
    client: str = ""


class AiFeedbackChangeIn(BaseModel):
    verdict: Any = None
    comment: Optional[str] = None


class AiFeedbackSettingsIn(BaseModel):
    enabled: Optional[bool] = None
    mechanisms: Optional[List[str]] = None


class AiFeedbackExportIn(BaseModel):
    #: per chi: `phrasebook-task-force`, `arc`, o le parole di chi esporta
    purpose: str
    mechanism: str = ""
    verdict: str = ""
    since: str = ""
    until: str = ""
    phrase: str = ""
    #: con gli audio a cui i riscontri si riferiscono (solo quelli con consenso)
    with_audio: bool = True


def _ai_feedback_refused(exc: "ai_feedback_module.Refused") -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


def _ai_feedback_operator(request: Request) -> bool:
    """Un gestore del nodo (o il modo di sviluppo) tocca qualunque riscontro."""
    try:
        _require_operator(request)
        return True
    except HTTPException:
        return False


@v1.post("/ai-feedback", summary="Say whether what an AI tool did was right: thumb up or down, a comment if you like",
         status_code=201, tags=["voice"],
         responses={409: {"description": "the node does not collect feedback on this mechanism now"},
                    403: {"description": "a room named without a role in it"}})
async def give_ai_feedback(request: Request, body: AiFeedbackIn = Body(...)) -> Dict[str, Any]:
    """One feedback on one result of an AI tool: the transcription of a voice,
    the action the node understood, an answer of `/v1/ask`, an assistant's
    proposal, an extraction, the reading of an image.

    **The comment is optional**: a thumb without words is a feedback. The
    person is never written: a pseudonymous `speaker`, the same rule and the
    same code as the voice archive. The same person on the same object
    (`mechanism` + `ref`) CHANGES their feedback rather than adding one —
    `replaced: true` says so. A `ref.call` the node remembers fills the model
    and the role from the node's own receipt; one it does not is kept and
    marked (`checks.call_known: false`). A room takes a role in it.
    """
    principal = authenticator.require_token(request)
    who = None if principal.get("em_dev_mode") else identity_of(principal)
    room_id = (body.room or "").strip()
    if room_id:
        room = await _room_to_read(room_id)
        if authorize(room, _ws._identity(principal) or "",
                     dev_mode=bool(principal.get("em_dev_mode"))) is None:
            raise HTTPException(status_code=403, detail=(
                f"a feedback in the name of {room_id} takes a role in that room"))
    try:
        return ai_feedback_module.give(
            orcid=who, mechanism=body.mechanism, verdict=body.verdict,
            comment=body.comment, ref=body.ref, engine=body.engine,
            engine_version=body.engine_version,
            phrasebook_version=body.phrasebook_version, role=body.role,
            tool=body.tool, language=body.language, room=room_id,
            client=body.client)
    except ai_feedback_module.Refused as exc:
        raise _ai_feedback_refused(exc) from None


@v1.patch("/ai-feedback/{feedback_id}", summary="Change your feedback: the verdict, the comment",
          tags=["voice"])
def change_ai_feedback(feedback_id: str, request: Request,
                       body: AiFeedbackChangeIn = Body(...)) -> Dict[str, Any]:
    who = _voice_caller(request)
    try:
        record = ai_feedback_module.change(
            feedback_id, who, verdict=body.verdict, comment=body.comment,
            operator=_ai_feedback_operator(request))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ai_feedback_module.Refused as exc:
        raise _ai_feedback_refused(exc) from None
    if record is None:
        raise HTTPException(status_code=404, detail=f"no feedback {feedback_id!r} here")
    return record


@v1.delete("/ai-feedback/{feedback_id}", summary="Take your feedback back", tags=["voice"])
def remove_ai_feedback(feedback_id: str, request: Request) -> Dict[str, Any]:
    who = _voice_caller(request)
    try:
        gone = ai_feedback_module.remove(feedback_id, who,
                                         operator=_ai_feedback_operator(request))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    if not gone:
        raise HTTPException(status_code=404, detail=f"no feedback {feedback_id!r} here")
    return {"removed": feedback_id}


@v1.get("/me/ai-feedback", summary="The feedback you gave on this node", tags=["voice"])
def my_ai_feedback(request: Request) -> Dict[str, Any]:
    who = _voice_caller(request)
    if not who:
        raise HTTPException(status_code=400, detail=(
            "a feedback belongs to somebody: this token names nobody (dev mode)"))
    held = ai_feedback_module.mine(who)
    return {"total": len(held), "feedback": held, "pseudonymous": True}


@v1.delete("/me/ai-feedback", summary="Delete every feedback you gave on this node, now", tags=["voice"])
def forget_my_ai_feedback(request: Request) -> Dict[str, Any]:
    """The deletion on request. Found by the pseudonymous speaker, which the
    node — and only the node — can make from your iD."""
    who = _voice_caller(request)
    if not who:
        raise HTTPException(status_code=400, detail=(
            "a feedback belongs to somebody: this token names nobody (dev mode)"))
    gone = ai_feedback_module.forget(who)
    return {"forgotten": len(gone), "ids": gone}


@v1.get("/admin/ai-feedback", summary="The feedback on the AI tools: the switch, the mechanisms, the picture (operators)",
        tags=["node"])
def ai_feedback_admin(request: Request, mechanism: str = "", since: str = "",
                      until: str = "", room: str = "") -> Dict[str, Any]:
    _require_operator(request)
    try:
        picture = ai_feedback_module.summary(mechanism=mechanism, since=since,
                                             until=until, room=room)
    except ai_feedback_module.Refused as exc:
        raise _ai_feedback_refused(exc) from None
    return {**ai_feedback_module.settings(), "picture": picture,
            "known_mechanisms": [
                {"id": m, "it": ai_feedback_module.MECHANISM_WORDS[m][0],
                 "en": ai_feedback_module.MECHANISM_WORDS[m][1]}
                for m in ai_feedback_module.MECHANISMS],
            "legacy": ai_feedback_module.legacy(),
            "exports": len([e for e in voice_archive_module.exports()
                            if e.get("what") == "ai-feedback"]),
            "pseudonymous": True, "anonymous": False}


@v1.get("/admin/ai-feedback/summary", summary="The feedback, counted per mechanism and per version (operators)",
        tags=["node"])
def ai_feedback_summary(request: Request, mechanism: str = "", since: str = "",
                        until: str = "", room: str = "", last: int = 20) -> Dict[str, Any]:
    _require_operator(request)
    try:
        return ai_feedback_module.summary(mechanism=mechanism, since=since,
                                          until=until, room=room, last=last)
    except ai_feedback_module.Refused as exc:
        raise _ai_feedback_refused(exc) from None


@v1.put("/admin/ai-feedback", summary="Switch the feedback on or off, and for which mechanisms (operators)",
        tags=["node"])
def put_ai_feedback_admin(request: Request, body: AiFeedbackSettingsIn = Body(...)) -> Dict[str, Any]:
    caller = _require_operator(request)
    try:
        ai_feedback_module.set_settings(enabled=body.enabled,
                                        mechanisms=body.mechanisms, by=caller)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return ai_feedback_admin(request)


@v1.get("/admin/ai-feedback/entries", summary="The feedback, newest first (operators)", tags=["node"])
def ai_feedback_entries(request: Request, mechanism: str = "", verdict: str = "",
                        speaker: str = "", room: str = "", engine: str = "",
                        phrase: str = "", since: str = "", until: str = "",
                        with_comment: bool = False, limit: int = 200) -> Dict[str, Any]:
    _require_operator(request)
    try:
        found = ai_feedback_module.select(
            mechanism=mechanism, verdict=verdict, speaker=speaker, room=room,
            engine=engine, phrase=phrase, since=since, until=until,
            with_comment=with_comment)
    except ai_feedback_module.Refused as exc:
        raise _ai_feedback_refused(exc) from None
    return {"total": len(found), "entries": found[:max(1, min(int(limit), 5000))]}


@v1.delete("/admin/ai-feedback/people/{orcid}", summary="Delete every feedback of a person, on their request (operators)",
           tags=["node"])
def forget_ai_feedback_for(orcid: str, request: Request) -> Dict[str, Any]:
    """For whoever asks the node's manager instead of using StratiField."""
    _require_operator(request)
    gone = ai_feedback_module.forget(orcid)
    return {"forgotten": len(gone), "ids": gone}


@v1.post("/admin/ai-feedback/export", summary="The feedback and the consented recordings it is about, for the phrasebook task force or ARC (operators)",
         tags=["node"], responses={200: {"description": "a zip: feedback.csv, feedback.jsonl, README.txt, audio/, audio-manifest.csv"}})
def ai_feedback_export(request: Request, body: AiFeedbackExportIn = Body(...)):
    """Pseudonymous, with the room. The recordings go only when their
    speaker has not withdrawn consent, taken by the voice archive's own export.
    Written in the voice archive's register of exports (`what: ai-feedback`)."""
    from fastapi.responses import Response as _Response
    caller = _require_operator(request)
    if not (body.purpose or "").strip():
        raise HTTPException(status_code=400, detail=(
            "an export says what it is for: phrasebook-task-force, arc, or in words"))
    try:
        data, logged = ai_feedback_module.export(
            by=caller, purpose=body.purpose.strip(), with_audio=body.with_audio,
            filters={"mechanism": body.mechanism, "verdict": body.verdict,
                     "since": body.since, "until": body.until, "phrase": body.phrase})
    except ai_feedback_module.Refused as exc:
        raise _ai_feedback_refused(exc) from None
    stamp = logged["at"].replace(":", "").replace("-", "")
    return _Response(content=data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="ai-feedback-{stamp}.zip"',
        "X-EM-Export-Count": str(logged["count"]),
        "X-EM-Export-Audio": str(len(logged["ids"]))})


class ProposalsActIn(BaseModel):
    """Una selezione di proposte, in un gesto solo."""

    action: str = "confirm"
    ids: Optional[List[str]] = None
    gesture: str = ""


@v1.post("/rooms/{room_id}/proposals", summary="Confirm a selection of proposals, or throw the rest away", response_model=OpsOut, tags=["rooms"])
async def room_proposals_act(room_id: str, request: Request,
                             body: ProposalsActIn = Body(...)) -> OpsOut:
    """«Accept selected» and «Keep diary only», in one action.

    A diary read back at the desk can produce a dozen proposals, and confirming
    them one by one is not a review: it is twelve clicks that stop meaning
    anything by the fourth. So: a selection, one gesture, one signature.

    **The rule does not move.** Every write is still a proposal confirmed by a
    person, every delicate one still needs an explicit gesture, and the author
    of what lands is still whoever confirms. What changes is only how many
    proposals one gesture may carry — and the gesture is checked against ALL of
    them BEFORE any is taken, so a selection with one delicate operation in it
    is refused whole instead of landing half.

    `ids` left out means every proposal waiting in this room: that is what
    «Keep diary only» sends, with `discard`.
    """
    _acl, room, role, who = await _acting_role(room_id, request)
    if role is None or not role.can_write:
        raise HTTPException(
            status_code=403,
            detail=f"confirming proposals in {room_id} takes editor or above")
    action = (body.action or "").strip().lower()
    if action not in ("confirm", "discard"):
        raise HTTPException(status_code=400, detail="`action` is confirm or discard")
    gesture = (body.gesture or "").strip().lower()
    waiting = proposals_module.PROPOSALS.waiting(room_id)
    chosen = ([p for p in waiting if p.get("id") in set(body.ids or [])]
              if body.ids is not None else list(waiting))
    missing = sorted(set(body.ids or []) - {str(p.get("id")) for p in chosen})
    if missing:
        raise HTTPException(
            status_code=404,
            detail=f"not waiting in this room: {', '.join(missing)} — they were "
                   f"confirmed, discarded, or they expired")
    if not chosen:
        return OpsOut(applied=0, refused=[], kept=None)
    if action == "confirm":
        # IL GESTO CONTRO TUTTE, PRIMA DI PRENDERNE UNA: una selezione che
        # contiene una delicata senza gesto esplicito si rifiuta intera, perché
        # una conferma a metà è la cosa che non si può disfare.
        for item in chosen:
            refused = proposals_module.confirmation_refused(item, gesture)
            if refused:
                raise HTTPException(status_code=409, detail=refused)
    applied, refused_ops, kept = 0, [], None
    for item in chosen:
        taken = proposals_module.PROPOSALS.take(room_id, str(item.get("id")))
        if action == "discard":
            continue
        outcome = await mcp_module.apply_now(
            room, mcp_module.confirmed_ops(taken, gesture), request=request,
            who=who, graph_id=taken.get("graph_id") or "")
        applied += int(outcome.get("applied") or 0)
        refused_ops.extend(outcome.get("refused") or [])
        kept = outcome.get("kept") or kept
    return OpsOut(applied=applied, refused=refused_ops, kept=kept)


@v1_public.post("/handoff/parse", summary="Read an «Open in…» link: which server, which room", tags=["rooms"])
def parse_handoff(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """`{link}` → `{server, room}`, or the reason it is not a handoff.

    Public and read-only: it parses a string and reaches nothing. It exists so
    that the THREE consumers (this server's own page, EMStudio, the field
    assistant) can be measured against one implementation of the grammar rather
    than three that drift — the same argument the wire's `read()` makes.
    """
    from . import handoff as ho

    try:
        return {"ok": True, **ho.parse(str(body.get("link") or ""))}
    except ho.HandoffError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.get("/open", summary="The web half of an «Open in…» link (an HTML page)", response_class=HTMLResponse, tags=["rooms"])
def open_page(server: str = Query(default=""),
              room: str = Query(default="")) -> HTMLResponse:
    """The web half of the handoff: a page that tries the scheme, then explains.

    Outside `/v1` and unauthenticated, deliberately — it is the thing a person
    pastes into a browser, and a 401 on it would be a blank page with a status
    code. It carries no data about the room: the parameters came from the caller
    and go straight back out, and every real check happens when the tool that
    opens signs in.

    Why a page at all, rather than a bare redirect to the scheme: on a machine
    with no handler registered a redirect does NOTHING, silently, and looks like
    the user's fault. This says what happened and what to install.
    """
    from . import handoff as ho

    safe_room = html_escape(str(room or ""))
    safe_server = html_escape(str(server or ""))
    try:
        link = ho.scheme_url(server or ho.public_base(), room)
    except ho.HandoffError:
        link = ""
    safe_link = html_escape(link)
    return HTMLResponse(f"""<!doctype html>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Open room {safe_room}</title>
<style>
 :root {{ color-scheme: light dark; }}
 body {{ font: 16px/1.55 system-ui, sans-serif; max-width: 34rem;
        margin: 12vh auto; padding: 0 1.2rem; }}
 code {{ background: rgba(127,127,127,.18); padding: .1em .35em; border-radius: 3px;
        word-break: break-all; }}
 a.go {{ display: inline-block; margin: 1.2rem 0; padding: .6rem 1.1rem;
        border: 1px solid currentColor; border-radius: 6px;
        text-decoration: none; font-weight: 600; }}
 p.small {{ opacity: .75; font-size: .9em; }}
</style>
<h1>Room <code>{safe_room}</code></h1>
<p>on <code>{safe_server or '(this server)'}</code></p>
<a class="go" id="go" href="{safe_link}">Open in a StratiGraph tool</a>
<p class="small" id="said"></p>
<p class="small">
  This link names a <strong>place</strong>, not a permission — there is no token
  in it. Whichever tool opens it signs you in itself and keeps the token in
  memory. If you are not a member of this room yet, ask its owner for an
  <em>invite</em> link: that one carries a role.
</p>
<script>
  // Try the handler, then SAY what happened. A page that only redirected would
  // be a blank tab on every machine with no handler registered.
  const said = document.getElementById("said");
  const go = document.getElementById("go");
  if (!go.getAttribute("href")) {{
    said.textContent = "This server does not know its own public address, so it "
      + "cannot write a link another machine could follow (EM_PUBLIC_BASE).";
    go.remove();
  }} else {{
    let left = false;
    window.addEventListener("blur", () => {{ left = true; }});
    setTimeout(() => {{ go.click(); }}, 120);
    setTimeout(() => {{
      if (left) return;
      said.textContent = "Nothing opened — no StratiGraph tool is registered for "
        + "this link on this machine. Install EMStudio, or open the room from "
        + "inside it, or copy the link above.";
    }}, 1800);
  }}
</script>
""")


# ── static, and never stale ──────────────────────────────────────────────────
#
# MEASURED 2026-08-30, while restyling: an edited `console.css` did NOT reach a
# browser that already had the page open — it kept parsing yesterday's rules and
# the new theme simply did not appear. The mount sends an `ETag` and a
# `Last-Modified` but no `Cache-Control`, so a browser applies HEURISTIC
# freshness and may serve a stale copy without asking.
#
# `no-cache` does not mean "do not store": it means "store, but revalidate". With
# the ETag already there, that is a 304 and a few bytes — and the operator never
# opens a console that is a version behind, which for an instrument panel is the
# failure that matters. The fonts and the logos pay the same conditional request
# and are answered 304 too; a device that is offline still gets them out of its
# own cache, because that is what a failed revalidation falls back to.
class _FreshStatic(StaticFiles):
    async def get_response(self, path: str, scope):        # type: ignore[override]
        response = await super().get_response(path, scope)
        response.headers.setdefault("Cache-Control", "no-cache")
        return response


# ── the NODE CONSOLE, served by the process it administers ───────────────────
#
# Static files, no build step, mounted OUTSIDE `/v1` because it is not the API: it
# is a face on the API, and the same one an operator opens in a browser.
#
# It is deliberately NOT behind the router's auth dependency. A 401 on the HTML
# would be a blank page with a status code; the page loads, asks the node
# `GET /v1/admin/whoami`, and then either draws the console or says — in a
# sentence — that this identity is not an operator and who grants that. The
# *data* is behind the capability, which is where a gate belongs; the shell is
# just a shell.
_CONSOLE = pathlib.Path(__file__).resolve().parent / "node_admin"

# ── LA CASA E IL SUO NOME (9 novembre 2026) ──────────────────────────────────
#
# La casa unica del 31 ottobre era riuscita — una pagina d'ingresso per tutti,
# fuori dall'autenticazione, che chiede `whoami` e disegna le sezioni che
# spettano a chi la guarda — ma stava su `/admin/`: una casa chiamata «admin»
# sembra chiusa anche quando è aperta a tutti. Adesso si chiama `/home/`.
# «home» e non «casa»: gli indirizzi del nodo sono inglesi (`/tools/`,
# `/v1/…`), la lingua è un fatto della pagina, non dell'URL.
#
# La cartella NON si sposta: cambia il nome del montaggio, non la directory.
if _CONSOLE.is_dir():
    app.mount("/home", _FreshStatic(directory=str(_CONSOLE), html=True),
              name="node-home")
    # `/admin` NON è più montata, nemmeno come cartella di file (12 novembre
    # 2026). Lo era per il catalogo, che importava `${nodeUrl}/admin/bar.js`; dal
    # commit `6155bcd` di stratigraph-catalog chiede al nodo dove sta la casa
    # (`/v1/node` → `faces`, `home`) e importa `/home/bar.js` — misurato in
    # Chromium sul catalogo servito. Le PAGINE di quell'indirizzo vanno in casa,
    # qui sotto; i file, da oggi, solo da `/home/`.

# The BRAND both faces wear, served beside them. Vendored from
# `stratigraph-brand/` by `sync-brand.sh` — same-origin and never a CDN, because
# a node may be deployed where there is no route out and a console that lost its
# typeface with the uplink would lose it exactly when somebody is trying to find
# out why.
#
# Mounted rather than listed file by file: the set is data, and adding a font
# weight to the brand should not mean editing this module.
_BRAND = pathlib.Path(__file__).resolve().parent / "brand"
if _BRAND.is_dir():
    app.mount("/brand", _FreshStatic(directory=str(_BRAND)), name="brand")

# ── GLI INDIRIZZI VECCHI (11 novembre 2026) ──────────────────────────────────
#
# Il 31 ottobre `/rooms/`, `/work/` e `/tools/` portavano in casa con la loro
# query. E.D., 11 novembre: «non mi servono, non li ho mandati a nessuno». Quindi
# `/rooms/` non esiste più, e `/tools/` torna una pagina sua (qui sotto).
#
# NE RESTA UNO, per una ragione misurata e non per prudenza:
#
# * `/admin/` → la casa, PERMANENTE (301): era l'indirizzo della casa fino
#   all'11 novembre, e la guida del nodo da campo ci punta ancora.
#
# `/work/` se n'è andato il 12 novembre: portava in casa (302) perché EMStudio
# fabbricava `${node}/work/?room=…`. Dal commit `a9c6bf5` («Ask the node where
# its house is», dentro la desktop v1.6.0-dev.115) EMStudio chiede al nodo dove
# sta la casa, e in `frontend/src` non c'è più un `/work/` fabbricato. Adesso
# `/work/` è un 404 come ogni indirizzo che non esiste.
#
# RELATIVI, perché il nodo non sa sotto quale prefisso lo serve il proxy (`/em/`).
_OLD_FACES = {"/admin": ("home/", 301), "/admin/": ("../home/", 301),
              "/admin/index.html": ("../home/", 301)}


@app.middleware("http")
async def _to_the_house(request: Request, call_next):
    found = _OLD_FACES.get(request.url.path) if request.method in ("GET", "HEAD") else None
    if found is None:
        return await call_next(request)
    from fastapi.responses import RedirectResponse
    target, code = found
    query = request.url.query
    return RedirectResponse(target + (f"?{query}" if query else ""), status_code=code)


# ── IL REGISTRO DEI PROBLEMI: ogni 5xx (MICRO-DTC8, punto 4) ─────────────────
#
# Una risposta 5xx è una voce del registro, raggruppata per rotta (il modello,
# non l'indirizzo), stato e — quando un'eccezione l'ha fatta — tipo e posto
# dell'eccezione. Chi l'ha avuta riceve il numero di pratica: `X-EM-Problem`
# sempre, e `problem` nel corpo quando la risposta la fa questo strato (un'
# eccezione che nessuno ha preso: 500). Il corpo della richiesta non si legge
# mai, e niente di ciò che la richiesta portava entra nel registro.

_http_log = logging.getLogger("stratigraph.http")


def _route_of(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return f"{request.method} {path or problems_module.scrub(request.url.path, 200)}"


@app.middleware("http")
async def _problems_of_the_answers(request: Request, call_next):
    if not problems_module.enabled():
        return await call_next(request)
    try:
        response = await call_next(request)
    except Exception as exc:  # noqa: BLE001 — an exception nobody caught: a 500
        route = _route_of(request)
        exc_info = (type(exc), exc, exc.__traceback__)
        occ = problems_module.event(
            "http", "ERROR", f"500 on {route}: {type(exc).__name__}: {exc}",
            key=f"500|{type(exc).__name__}|{problems_module._frames_key(exc_info)}",
            route=route, status=500, trace=problems_module.trace_of(exc))
        problems_module.record(occ)
        _http_log.error("500 on %s (%s): %s", route, occ["case"], type(exc).__name__,
                        exc_info=exc_info, extra={"problem_skip": True})
        return JSONResponse(status_code=500, headers={"X-EM-Problem": occ["case"]},
                            content={"detail": (
                                "Something went wrong on this node. The problem is "
                                f"recorded as {occ['case']}: give that number to whoever "
                                "looks after the node. — Qualcosa non è andato su questo "
                                f"nodo: il problema è registrato come {occ['case']}."),
                                "problem": occ["case"]})
    if response.status_code >= 500:
        route = _route_of(request)
        repairing = response.headers.get("X-EM-Repairing") == "true"
        unreadable = response.headers.get("X-EM-Room-Unreadable") == "true"
        occ = problems_module.event(
            "http", "WARNING" if response.status_code in (502, 503, 504) else "ERROR",
            f"{response.status_code} on {route}"
            + (" (a room's rights cannot be checked)" if repairing else "")
            + (" (a room does not open)" if unreadable else ""),
            key=f"{response.status_code}|{repairing}|{unreadable}", route=route,
            status=response.status_code)
        problems_module.record(occ)
        response.headers["X-EM-Problem"] = occ["case"]
    return response


# ── LA LIBRERIA DEL QR, dove vive davvero (11 novembre 2026) ─────────────────
#
# Era `rooms_ui/vendor/`, e il montaggio `/rooms` esisteva ormai solo per lei:
# la casa la carica (`modules/home.js`) per disegnare il QR di StratiField. Una
# cartella chiamata `rooms_ui` che contiene soltanto la libreria del QR della
# casa è una mappa che mente. File, non pagine.
_VENDOR = pathlib.Path(__file__).resolve().parent / "vendor"
if _VENDOR.is_dir():
    app.mount("/vendor", _FreshStatic(directory=str(_VENDOR)), name="vendor")

# ── GLI STRUMENTI, una pagina loro (E.D., 11 novembre 2026) ──────────────────
#
# Erano una sezione della casa raggiunta da un frammento (`/admin/#tools`).
# Adesso hanno un indirizzo: quello che si installa sul proprio computer, con la
# sua descrizione di base, pubblico — non serve aver firmato per sapere come si
# scarica EMStudio. I manuali stanno online; il nodo porta la riga e il pulsante.
_TOOLS_PAGE = pathlib.Path(__file__).resolve().parent / "tools_ui"
if _TOOLS_PAGE.is_dir():
    app.mount("/tools", _FreshStatic(directory=str(_TOOLS_PAGE), html=True),
              name="node-tools")

# ── LA VETRINA DEL NODO (E.D., 11 novembre 2026) ─────────────────────────────
#
# `/` — cioè `/em/` dietro Caddy — è la pagina che un link al nodo apre: che
# cos'è questo nodo e che cosa ci gira, composto da `/v1/node` (`offers`), non da
# una lista scritta a mano. L'accesso è un gesto dentro di essa («Accedi» porta in
# casa); un link mandato a qualcuno MOSTRA il servizio, non una schermata di
# login. La pagina è un file solo; i suoi script e il suo foglio stanno in
# `/vetrina/`, file e non pagina.
_SHOWCASE = pathlib.Path(__file__).resolve().parent / "vetrina"
if _SHOWCASE.is_dir():
    app.mount("/vetrina", _FreshStatic(directory=str(_SHOWCASE)), name="showcase-files")


@app.get("/", include_in_schema=False)
def showcase_page():
    page = _SHOWCASE / "index.html"
    if not page.is_file():                               # pragma: no cover
        raise HTTPException(status_code=404, detail="this build carries no showcase page")
    from fastapi.responses import FileResponse
    return FileResponse(str(page), media_type="text/html",
                        headers={"Cache-Control": "no-cache"})

# ── THE NODE'S OWN FACES, listed where they are MOUNTED ──────────────────────
#
# The entrance page has to be able to say «here is where you start again» without
# owning a list of addresses — the same rule as `/v1/auth-config` and `/v1/node`:
# the node declares, the page composes. So the faces are enumerated HERE, three
# lines under the `mount` calls and the routes they name, because a list that
# lives beside what it describes is the one that gets updated when that thing
# moves.
#
# It is still a list, so it can still drift. Which is why
# `tests/test_node_map.py` resolves every `path` in here against the app's real
# route table and fails the suite when one of them does not exist. Without that
# test this would be the fifth copy to keep aligned — exactly the mistake this
# whole arc has been undoing.
#
# NOT a new endpoint: this rides on `/v1/admin/health`, which is already the
# operator's infrastructure map.
#: `key` names the face for a dictionary (`node_admin/i18n.js`, `face.*`) so a
#: bar can be drawn in somebody's language without this list carrying prose in
#: six of them. `needs` is what a VIEWER must be able to do to use the face, and
#: it is structured rather than said in `what`: a bar has to decide whether to
#: draw a row, and deciding it by reading a sentence would be a bar that guesses.
#: `page` separates the four faces a person opens from the four a machine calls
#: — a bar shows the first kind, `/v1/admin/health` shows all of them.
ENTRANCES: List[Dict[str, str]] = [
    # ── 11 NOVEMBRE 2026: LA VETRINA, LA CASA, GLI STRUMENTI ─────────────────
    #
    # `/rooms/` («the front door») e `/work/` non sono più facce: non esistono
    # (`/work/` portava in casa per EMStudio fino al 12 novembre, vedi
    # `_OLD_FACES`). `/admin/` è diventata `/home/`. Cambiano QUI, nello
    # stesso passo della rimozione, perché `tests/test_node_map.py` risolve ogni
    # `path` di questa lista contro le rotte vere: è esattamente la ragione per
    # cui quel test esiste.
    {"path": "/", "key": "showcase", "needs": "", "page": "yes",
     "label": "This node",
     "what": "what this node is and what runs on it — the page a link to the "
             "node opens, composed from `/v1/node`"},
    {"path": "/home/", "key": "home", "needs": "", "page": "yes",
     "label": "Your rooms",
     "what": "the house: your rooms and their doors for everybody who signed "
             "in; the node's own sections (people, storage, lifecycle) for an "
             "operator"},
    {"path": "/tools/", "key": "tools", "needs": "", "page": "yes",
     "label": "Tools",
     "what": "what you install on your own machine to work with this node, "
             "one line and one button each"},
    {"path": "/docs", "key": "docs", "needs": "", "page": "",
     "label": "OpenAPI",
     "what": "every route this build serves, with its shapes — the answer to "
             "«what can I call» that does not need a person"},
    {"path": "/health", "key": "probe", "needs": "", "page": "",
     "label": "Public probe",
     "what": "is the process up and what can this build do. Unauthenticated, "
             "for an orchestrator"},
    {"path": "/v1/node", "key": "offers", "needs": "", "page": "",
     "label": "What this node offers",
     "what": "the neighbours and their states, reduced — no internal hostname, "
             "no latency. What the front door composes itself from"},
    {"path": "/v1/auth-config", "key": "signin", "needs": "", "page": "",
     "label": "How to log in",
     "what": "the realm, the client and the endpoints a browser needs for "
             "OIDC + PKCE. Empty of secrets by construction"},
]


def entrances(public_base: str) -> List[Dict[str, str]]:
    """The faces above, each with the address another machine can reach.

    `url` is empty when this node has no public name — `handoff.public_base()`
    returns "" rather than guessing, and a page that printed `http://localhost:8000`
    would be handing an operator a link that works only where it was written.
    The path is always there, which is what makes the row useful anyway.
    """
    base = (public_base or "").rstrip("/")
    return [{**face, "url": f"{base}{face['path']}" if base else ""}
            for face in ENTRANCES]


#: The vocabularies this node has (MICRO-PL02): reads public — a tier A/B package
#: is made to travel, tier C never leaves —, the bridge's writes inside `v1` and
#: behind the operator capability. `app/vocabularies.py`.
vocabularies_module.mount(v1_public, v1)
#: LA SCORTA DEL NODO (E.D., 23–24 dic 2026): le risorse pubbliche di
#: StratiGraph tenute in casa e servite — i percorsi di training con il motore
#: di EMStudio preso com'è, `GET /v1/scorta` con i buchi detti, e
#: l'aggiornamento al gestore. `app/scorta.py`.
from . import scorta as scorta_module  # noqa: E402
scorta_module.mount(v1_public, v1)
#: The one door an object comes in through with its story (`app/objects.py`,
#: decision of E.D. 27 Nov 2026). Its own router, mounted here rather than
#: written into this module: the deposit is a protocol of its own, and the
#: day it grows a resumable door and a stamp route they belong beside it.
from . import objects as objects_module  # noqa: E402
objects_module.mount(v1)
#: LA SUPERFICIE MCP DEL NODO (`app/mcp.py`, passi 5 e 6 della parte AI, 30 nov
#: 2026): una rotta sola, sul router che porta il token, perché non ci sia una
#: seconda strada per entrarci e nessuna chiave che non sia di una persona.
from . import mcp as mcp_module  # noqa: E402
mcp_module.mount(v1)
#: LE VERSIONI FISSATE (MICRO-LF2): fissare, elencare, aprire in sola lettura,
#: eliminare, ripristinare. `app/versions.py`, il registro in `app/pinned.py`.
from . import versions as versions_module  # noqa: E402
versions_module.mount(v1)
#: LA VERIFICA DEL DEPOSITO (MICRO-LF2, punto 5): `app/store_check.py`.
from . import store_check as store_check_module  # noqa: E402
store_check_module.mount(v1)
app.include_router(v1_public)
app.include_router(v1)


# ── /docs and /redoc, and the definition they read ───────────────────────────

import json as _json_openapi
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute as _APIRoute

#: Responses captured LIVE on the dev-stack (room `rest-2026-10-16`, 17 Oct
#: 2026), not written by hand: `…/_rest-2026-10-16/lavoro/crea_e_cattura.py`.
_EXAMPLES_FILE = pathlib.Path(__file__).with_name("openapi_examples.json")


@app.get("/docs", include_in_schema=False)
def swagger_page() -> HTMLResponse:
    # `openapi.json` RELATIVE: `/em/docs` reads `/em/openapi.json`, `/docs`
    # reads `/openapi.json`. The absolute path FastAPI writes is the 404.
    return get_swagger_ui_html(
        openapi_url="openapi.json", title="StratiGraph Server — API",
        swagger_ui_parameters={"persistAuthorization": True,
                               "displayRequestDuration": True,
                               "docExpansion": "none"})


@app.get("/redoc", include_in_schema=False)
def redoc_page() -> HTMLResponse:
    return get_redoc_html(openapi_url="openapi.json",
                          title="StratiGraph Server — API")


def _authenticated_operations() -> set:
    """(path, method) of every route that hangs off `v1` — the router that
    carries `AuthDependency`. Read from the router, not listed by hand: a new
    route is locked on /docs because of where it is declared, exactly as it
    is locked on the wire."""
    return {(route.path_format, method.lower())
            for route in v1.routes if isinstance(route, _APIRoute)
            for method in route.methods}


def custom_openapi() -> Dict[str, Any]:
    """FastAPI's definition, plus what it cannot infer: the bearer token, and
    the examples captured live."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version=app.version,
                         summary=app.summary, description=app.description,
                         routes=app.routes, tags=app.openapi_tags,
                         servers=app.servers)
    schema.setdefault("components", {}).setdefault("securitySchemes", {})[
        "bearerAuth"] = {
            "type": "http", "scheme": "bearer", "bearerFormat": "JWT",
            "description": "A token from this node's identity service "
                           "(Keycloak). `/v1/auth-config` says where to get "
                           "one."}
    locked = _authenticated_operations()
    for path, operations in schema.get("paths", {}).items():
        for method, operation in operations.items():
            if (path, method) in locked:
                operation["security"] = [{"bearerAuth": []}]
            # ONE operationId PER OPERATION. A route declared for GET and HEAD
            # (`api_route`) gets one id from FastAPI for both, ending in
            # whichever method the set yields first — measured on 17 Oct: the
            # same build gave `…_head` in one process and `…_get` in another,
            # and both operations the same id (FastAPI warns «Duplicate
            # Operation ID»). The suffix is the operation's own method.
            ident = operation.get("operationId") or ""
            stem, _, tail = ident.rpartition("_")
            if stem and tail in ("get", "head", "post", "put", "patch",
                                 "delete") and tail != method:
                operation["operationId"] = f"{stem}_{method}"
    try:
        examples = _json_openapi.loads(_EXAMPLES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):                       # pragma: no cover
        examples = {}
    for key, named in examples.items():
        method, _, path = key.partition(" ")
        operation = schema.get("paths", {}).get(path, {}).get(method.lower())
        if not operation:
            continue
        media = (operation.setdefault("responses", {}).setdefault("200", {})
                 .setdefault("content", {}).setdefault("application/json", {}))
        media["examples"] = named
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi
#: P4.2 · the relay. A router of its own because it is a different KIND of thing:
#: everything above is stateless request/response, and this holds connections. It
#: authenticates in the handshake rather than through the router dependency —
#: a WebSocket has no place to put a 401 body, so the refusal is a close code.
app.include_router(ws_router)


class Reachability(BaseModel):
    at: Optional[str] = None
    why: str = ""
    summary: Dict[str, int] = Field(default_factory=dict)
    dependencies: List[Dict[str, Any]] = Field(default_factory=list)


@v1.post("/health/reach", summary="Knock now on every dependency, and refresh the health", response_model=Reachability, tags=["meta"])
def knock_now() -> Reachability:
    """Bussa adesso a ogni dipendenza dichiarata, e aggiorna la salute.

    **POST e non GET**, anche se non scrive niente nel grafo: apre connessioni
    verso l'object store e verso il realm e sostituisce l'osservazione del processo. Un
    verbo che dice «fa qualcosa» tiene questa rotta fuori da ciò che un
    monitoraggio interroga per abitudine — che è precisamente il ciclo che
    martella da cui `/health` è stato tenuto lontano.

    Sotto `/v1`, quindi vuole un token: bussare a costo di chi ospita è una
    cosa da operatore, non da passante.
    """
    return Reachability(**knock("request").as_dict())


@app.get("/health", response_model=Health, tags=["meta"],
         summary="Unversioned probe alias — same payload as /v1/health")
def health_probe() -> Health:
    """The orchestrator's health check.

    Deliberately outside `/v1`: a Docker HEALTHCHECK, a k8s probe or a Caddy
    upstream check is infrastructure, and it must not need editing when the API
    version moves. Same function, same payload — there is nothing to keep in sync.
    """
    return health()


# ── what this build deliberately does NOT do ──────────────────────────────────
# No write op, no upload, no asset store, no WebSocket. Each is a phase of its own
# with a decision attached (which bucket layout, which conflict policy), and
# shipping a placeholder for any of them would be worse than the absence: a stub
# endpoint gets called.
#
#   P1 — DONE: Keycloak bearer tokens on the shared realm (`app/auth.py`). ORCID as
#        the user identity is configured in the realm, not here.
#   P2 — S3 assets: the same stable-ID resolver s3Dgraphy already has
#   P3 — the op-log WebSocket (ADR-002: one host per session, CRDT later)
#   P4 — deployment (WP6)


def main() -> None:  # pragma: no cover — entry point
    """`python -m app.main` for a quick local run; production uses uvicorn."""
    import uvicorn
    uvicorn.run("app.main:app", host=os.environ.get("EM_SERVER_HOST", "127.0.0.1"),
                port=int(os.environ.get("EM_SERVER_PORT", "8000")), reload=False)


if __name__ == "__main__":  # pragma: no cover
    main()
